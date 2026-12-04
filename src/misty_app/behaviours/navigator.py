"""Remember where home is, drop breadcrumbs on the way out, and drive back along them."""
import math
import time
from dataclasses import dataclass
from enum import Enum

from misty_app.robot.odometry import turn_between

HOME = (0.0, 0.0)
BREADCRUMB_SPACING_M = 0.25
WAYPOINT_REACHED_M = 0.15      # passing a breadcrumb
DESTINATION_REACHED_M = 0.07   # stopping at the end of the route
HEADING_REACHED_DEG = 5.0
TURN_ON_THE_SPOT_ABOVE_DEG = 20.0
SLOW_DOWN_WITHIN_M = 0.4
MIN_DRIVE_SPEED = 10.0
MIN_TURN_SPEED = 8.0
TURN_GAIN = 1.0                # percent of full turn speed per degree of error
ODOMETRY_STALE_AFTER_S = 1.0
STUCK_AFTER_S = 3.0


class NavStatus(Enum):
    IDLE = "idle"
    MOVING = "moving"
    ARRIVED = "arrived"
    BLOCKED = "blocked"   # commanded to move, but the pose is not changing
    LOST = "lost"         # no odometry updates


@dataclass(frozen=True)
class NavConfig:
    drive_speed: float = 20.0       # percent of full speed on straight legs
    turn_speed: float = 20.0        # percent of full speed when turning on the spot
    lead_speed_scale: float = 0.6   # slower, so a participant can follow her
    turn_sign: int = 1              # flip to -1 if she turns away from where she should go


class HomeNavigator:
    def __init__(self, base, odometry, config: NavConfig | None = None, clock=time.monotonic):
        self.base, self.odometry, self.clock = base, odometry, clock
        self.config = config or NavConfig()
        self._breadcrumbs = []
        self._route = []            # (x, y) points still to visit
        self._final_heading = None
        self._speed_scale = 1.0
        self._status = NavStatus.IDLE
        self._progress = None       # (pose, time) when she last visibly moved

    def set_home(self):
        """Call with Misty standing on her spot, facing the room."""
        self.cancel()
        self.odometry.reset()
        self._breadcrumbs = []

    def record(self):
        """Call on every step while she drives away from home."""
        pose = self.odometry.pose()
        last = self._breadcrumbs[-1] if self._breadcrumbs else HOME
        if math.dist(last, (pose.x, pose.y)) >= BREADCRUMB_SPACING_M:
            self._breadcrumbs.append((pose.x, pose.y))

    def start_return(self, speed_scale=1.0):
        """Retrace the breadcrumbs to home and face the way she faced when home was set."""
        route = self._breadcrumbs[::-1] + [HOME]
        self._breadcrumbs = []
        self._start(route, final_heading=0.0, speed_scale=speed_scale)

    def start_go_to(self, x, y):
        self._start([(x, y)], final_heading=None, speed_scale=1.0)

    def cancel(self):
        self._halt(NavStatus.IDLE)

    def step(self) -> NavStatus:
        """One control step. Call repeatedly until it stops returning MOVING."""
        if self._status is not NavStatus.MOVING:
            return self._status
        if self.odometry.age() > ODOMETRY_STALE_AFTER_S:
            return self._halt(NavStatus.LOST)
        pose = self.odometry.pose()
        if self._stuck(pose):
            return self._halt(NavStatus.BLOCKED)
        while self._route and self._reached(pose, self._route[0], is_destination=len(self._route) == 1):
            self._route.pop(0)
        if self._route:
            self._drive_towards(pose, self._route[0])
        elif self._final_heading is not None and abs(self._turn_to(pose, self._final_heading)) > HEADING_REACHED_DEG:
            self._turn(self._turn_to(pose, self._final_heading))
        else:
            return self._halt(NavStatus.ARRIVED)
        return NavStatus.MOVING

    def _start(self, route, final_heading, speed_scale):
        self._route, self._final_heading, self._speed_scale = route, final_heading, speed_scale
        self._status = NavStatus.MOVING
        self._progress = None

    def _halt(self, status):
        self.base.stop()
        self._route = []
        self._status = status
        return status

    def _reached(self, pose, point, is_destination):
        distance = math.dist((pose.x, pose.y), point)
        if not is_destination:
            return distance <= WAYPOINT_REACHED_M
        overshot = abs(self._turn_to(pose, _bearing(pose, point))) > 90 and distance <= 3 * DESTINATION_REACHED_M
        return distance <= DESTINATION_REACHED_M or overshot

    def _drive_towards(self, pose, point):
        turn = self._turn_to(pose, _bearing(pose, point))
        if abs(turn) > TURN_ON_THE_SPOT_ABOVE_DEG:
            return self._turn(turn)
        top_speed = self.config.drive_speed * self._speed_scale
        distance = math.dist((pose.x, pose.y), point)
        linear = max(MIN_DRIVE_SPEED, min(top_speed, top_speed * distance / SLOW_DOWN_WITHIN_M))
        steer = max(-self.config.turn_speed, min(self.config.turn_speed, TURN_GAIN * turn))
        self.base.drive(linear, self.config.turn_sign * steer)

    def _turn(self, turn_deg):
        speed = max(MIN_TURN_SPEED, min(self.config.turn_speed, TURN_GAIN * abs(turn_deg)))
        self.base.drive(0, self.config.turn_sign * math.copysign(speed, turn_deg))

    @staticmethod
    def _turn_to(pose, heading):
        return turn_between(pose.heading, heading)

    def _stuck(self, pose):
        now = self.clock()
        if self._progress is None:
            self._progress = (pose, now)
            return False
        before, since = self._progress
        moved = math.dist((before.x, before.y), (pose.x, pose.y)) > 0.02 or abs(before.heading - pose.heading) > 2
        if moved:
            self._progress = (pose, now)
        return not moved and now - since > STUCK_AFTER_S


def _bearing(pose, point):
    return math.degrees(math.atan2(point[1] - pose.y, point[0] - pose.x))
