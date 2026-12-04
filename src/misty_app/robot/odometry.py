"""Where Misty is relative to her spot, from her IMU heading and wheel encoders.

The payload fields used here (`yaw`, `leftDistance`, `rightDistance`) and the assumption
that the encoder distances are running totals have not been confirmed on our robot.
Run `scripts/check_odometry.py` once to confirm them (ticket EXP-01).
"""
import math
import threading
import time
from dataclasses import dataclass

from mistyPy.Events import Events
from .connection import get_prop

ENCODER_UNIT_M = 0.001  # encoder distances arrive in millimetres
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
    def __init__(self, events):
        self.events = events
        self._lock = threading.Lock()
        self._pose = Pose()
        self._last_yaw = None
        self._last_wheels = None  # (left, right) encoder totals
        self._updated_at = None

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

    def pose(self) -> Pose:
        with self._lock:
            return self._pose

    def age(self) -> float:
        """Seconds since the last sensor update; infinite before the first one."""
        with self._lock:
            return math.inf if self._updated_at is None else time.monotonic() - self._updated_at

    def _on_imu(self, event):
        yaw = _number(get_prop(event, "message", default={}), "yaw")
        if yaw is None:
            return
        with self._lock:
            if self._last_yaw is not None:
                turned = turn_between(self._last_yaw, yaw)
                self._pose = Pose(self._pose.x, self._pose.y, self._pose.heading + turned)
            self._last_yaw = yaw
            self._updated_at = time.monotonic()

    def _on_encoders(self, event):
        message = get_prop(event, "message", default={})
        left, right = _number(message, "leftDistance"), _number(message, "rightDistance")
        if left is None or right is None:
            return
        with self._lock:
            if self._last_wheels is not None:
                travelled = ((left - self._last_wheels[0]) + (right - self._last_wheels[1])) / 2 * ENCODER_UNIT_M
                heading = math.radians(self._pose.heading)
                self._pose = Pose(self._pose.x + travelled * math.cos(heading),
                                  self._pose.y + travelled * math.sin(heading), self._pose.heading)
            self._last_wheels = (left, right)
            self._updated_at = time.monotonic()


def _number(message, key):
    value = get_prop(message, key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
