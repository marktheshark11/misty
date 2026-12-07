"""Where Misty is relative to her spot, from her IMU heading and wheel encoders.

On Misty II hardware, every `POST /api/drive` command resets `DriveEncoders` `leftDistance`
and `rightDistance` back to 0, so differencing `leftDistance` across 10 Hz drive commands
telescopes to 0 m. When `leftVelocity` and `rightVelocity` (mm/s) are present in the
`DriveEncoders` payload, we integrate those continuous wheel speeds over each sample
interval instead. Payloads without velocity fields (such as `tests/fake_misty.py`) use
cumulative distance deltas, and if encoders fail to report motion altogether while
`Base.drive` commands linear travel, we fall back to integrating commanded speed.
"""
from datetime import datetime
import math
import re
import threading
import time
from dataclasses import dataclass

from mistyPy.Events import Events
from .connection import get_prop

ENCODER_UNIT_M = 0.001           # encoder distances (mm) and velocities (mm/s) to metres
MIN_ACTIVE_VEL_MM_S = 10.0       # ignores sub-cm/s noise when checking whether velocity encoders work
MAX_ENCODER_DT_S = 0.5           # caps integration step across a delayed packet or reconnect
FULL_SPEED_M_S = 0.45            # Misty II's ~450 mm/s top track speed, used when encoders do not advance
ENCODER_FALLBACK_AFTER_S = 0.4   # cumulative linear drive time with zero encoder motion before fallback engages
UPDATE_EVERY_MS = 100


@dataclass(frozen=True)
class Pose:
    x: float = 0.0        # metres ahead of where reset() was called
    y: float = 0.0        # metres to the left of it
    heading: float = 0.0  # degrees, counter-clockwise positive, not wrapped at 360


def turn_between(from_deg: float, to_deg: float) -> float:
    """Shortest turn from one heading to another, in the range -180 to 180."""
    return (to_deg - from_deg + 180) % 360 - 180


class Odometry:
    def __init__(self, events, clock=time.monotonic):
        self.events = events
        self._clock = clock
        self._lock = threading.Lock()
        self._pose = Pose()
        self._last_yaw = None
        self._last_wheels = None      # (left, right) encoder totals when velocity is not provided
        self._last_vel_m_s = None     # previous linear wheel speed (m/s) from leftVelocity/rightVelocity
        self._last_vel_stamp = None   # robot timestamp (seconds) of previous velocity sample, if present
        self._imu_at = None
        self._encoders_at = None
        self._encoders_moved = False  # True once DriveEncoders has reported real wheel motion
        self._fallback_active = False
        self._cmd_linear = 0.0
        self._cmd_angular = 0.0
        self._last_cmd_at = None
        self._unconfirmed_drive_s = 0.0
        self._pending_fallback = []   # [(distance_m, heading_deg)] buffered during initial 0.4 s check

    def start(self):
        self.events.subscribe(Events.IMU, "OdometryImu", self._on_imu, debounce=UPDATE_EVERY_MS)
        self.events.subscribe(Events.DriveEncoders, "OdometryEncoders", self._on_encoders, debounce=UPDATE_EVERY_MS)

    def stop(self):
        self.events.unsubscribe("OdometryImu")
        self.events.unsubscribe("OdometryEncoders")

    def reset(self):
        """Make the current position and heading the origin."""
        with self._lock:
            self._pose = Pose()
            if self._last_vel_m_s is not None:
                self._last_vel_m_s = 0.0
            self._last_cmd_at = self._clock() if self._cmd_linear else None
            self._unconfirmed_drive_s = 0.0
            self._pending_fallback.clear()

    def note_drive(self, linear: float, angular: float = 0.0):
        """Record a commanded velocity from `Base`, used for turn/reverse sign guards and dead-reckoning fallback."""
        with self._lock:
            now = self._clock()
            self._advance_fallback(now)
            self._cmd_linear = float(linear)
            self._cmd_angular = float(angular)
            self._last_cmd_at = now if self._cmd_linear != 0.0 else None

    def pose(self) -> Pose:
        with self._lock:
            self._advance_fallback(self._clock())
            return self._pose

    def age(self) -> float:
        """Seconds since the last required sensor update; infinite before the first IMU reading."""
        with self._lock:
            if self._imu_at is None:
                return math.inf
            now = self._clock()
            imu_age = now - self._imu_at
            if self._encoders_moved and self._encoders_at is not None:
                return max(imu_age, now - self._encoders_at)
            return imu_age

    def _on_imu(self, event):
        yaw = _number(get_prop(event, "message", default={}), "yaw")
        if yaw is None:
            return
        with self._lock:
            now = self._clock()
            self._advance_fallback(now)
            if self._last_yaw is not None:
                turned = turn_between(self._last_yaw, yaw)
                self._pose = Pose(self._pose.x, self._pose.y, self._pose.heading + turned)
            self._last_yaw = yaw
            self._imu_at = now

    def _on_encoders(self, event):
        message = get_prop(event, "message", default={})
        left_vel, right_vel = _number(message, "leftVelocity"), _number(message, "rightVelocity")
        left, right = _number(message, "leftDistance"), _number(message, "rightDistance")
        if (left_vel is None or right_vel is None) and (left is None or right is None):
            return
        stamp = _created_seconds(message)
        with self._lock:
            now = self._clock()
            if left_vel is not None and right_vel is not None:
                if self._cmd_linear == 0.0 and self._cmd_angular != 0.0 and left_vel * right_vel > 0:
                    speed_m_s = 0.0  # guard against firmware reporting unsigned wheel speed during an in-place turn
                elif self._cmd_linear < 0.0 and left_vel > 0.0 and right_vel > 0.0:
                    speed_m_s = -(left_vel + right_vel) / 2 * ENCODER_UNIT_M
                else:
                    speed_m_s = (left_vel + right_vel) / 2 * ENCODER_UNIT_M
                if self._last_vel_m_s is not None:
                    raw_dt = (stamp - self._last_vel_stamp) if (stamp is not None and self._last_vel_stamp is not None) \
                        else (now - self._encoders_at if self._encoders_at is not None else 0.0)
                    dt = min(MAX_ENCODER_DT_S, max(0.0, raw_dt))
                    if abs(left_vel) >= MIN_ACTIVE_VEL_MM_S or abs(right_vel) >= MIN_ACTIVE_VEL_MM_S:
                        self._encoders_moved = True
                        self._fallback_active = False
                        self._pending_fallback.clear()
                    if self._encoders_moved and dt > 0.0:
                        travelled = (self._last_vel_m_s + speed_m_s) / 2 * dt
                        self._move_along(travelled, self._pose.heading)
                self._last_vel_m_s = speed_m_s
                self._last_vel_stamp = stamp
            else:
                if self._last_wheels is not None:
                    dl, dr = left - self._last_wheels[0], right - self._last_wheels[1]
                    if dl != 0.0 or dr != 0.0:
                        self._encoders_moved = True
                        self._fallback_active = False
                        self._pending_fallback.clear()
                        travelled = (dl + dr) / 2 * ENCODER_UNIT_M
                        self._move_along(travelled, self._pose.heading)
                self._last_wheels = (left, right)
            self._encoders_at = now

    def _advance_fallback(self, now):
        if self._encoders_moved or self._cmd_linear == 0.0 or self._last_cmd_at is None:
            return
        dt = max(0.0, now - self._last_cmd_at)
        self._last_cmd_at = now
        if dt == 0.0:
            return
        travelled = (self._cmd_linear / 100.0) * FULL_SPEED_M_S * dt
        if self._fallback_active:
            self._move_along(travelled, self._pose.heading)
            return
        self._unconfirmed_drive_s += dt
        self._pending_fallback.append((travelled, self._pose.heading))
        if self._unconfirmed_drive_s >= ENCODER_FALLBACK_AFTER_S:
            self._fallback_active = True
            for step_m, heading_deg in self._pending_fallback:
                self._move_along(step_m, heading_deg)
            self._pending_fallback.clear()

    def _move_along(self, distance_m: float, heading_deg: float):
        heading = math.radians(heading_deg)
        self._pose = Pose(
            self._pose.x + distance_m * math.cos(heading),
            self._pose.y + distance_m * math.sin(heading),
            self._pose.heading,
        )


def _number(message, key):
    value = get_prop(message, key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _created_seconds(message) -> float | None:
    raw = get_prop(message, "created")
    if not isinstance(raw, str) or not raw:
        return None
    normalized = re.sub(r"(\.\d{6})\d+", r"\1", raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None
