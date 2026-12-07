"""Remember where home is, drop breadcrumbs on the way out, and drive back along them."""
import math
import time
from dataclasses import dataclass
from enum import Enum

from misty_app.robot.odometry import turn_between

HOME = (0.0, 0.0)
BREADCRUMB_SPACING_M = 0.40
STRAIGHT_CORRIDOR_M = 0.20          # skip intermediate breadcrumbs when the outbound trip was essentially straight
WAYPOINT_REACHED_M = 0.22           # passing a breadcrumb
DESTINATION_REACHED_M = 0.07        # stopping at the end of the route
NO_BEARING_CHASE_WITHIN_M = 0.10    # stop chasing singular atan2(dy, dx) once virtually on top of the destination
HEADING_REACHED_DEG = 5.5
TURN_ON_THE_SPOT_ABOVE_DEG = 35.0
SLOW_DOWN_WITHIN_M = 0.30
MIN_DRIVE_SPEED = 14.0
MIN_TURN_SPEED = 14.0
STEER_GAIN = 0.55                   # gentle proportional steering while moving, so Wi-Fi IMU lag does not oscillate
MAX_DRIVE_STEER = 14.0              # cap angular correction while translating
TURN_GAIN = 0.8                     # proportional turn speed when rotating on the spot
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
    drive_speed: float = 28.0       # percent of full speed on straight legs
    turn_speed: float = 28.0        # percent of full speed when turning on the spot
    lead_speed_scale: float = 0.75  # slower, so a participant can follow her
    turn_sign: int = 1              # flip to -1 if she turns away from where she should go
    reverse: bool = True            # back straight to her spot instead of turning 180 degrees twice


class HomeNavigator:
    def __init__(self, base, odometry, config: NavConfig | None = None, clock=time.monotonic):
        self.base, self.odometry, self.clock = base, odometry, clock
        self.config = config or NavConfig()
        self._breadcrumbs = []
        self._route = []            # (x, y) points still to visit
        self._returning = False
        self._reverse = False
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

    def start_return(self, speed_scale=1.0, reverse: bool | None = None):
        """Drive back to home (reversing by default) and face the way she faced when home was set."""
        use_reverse = self.config.reverse if reverse is None else bool(reverse)
        pose = self.odometry.pose()
        if _within_corridor(self._breadcrumbs, (pose.x, pose.y), HOME, STRAIGHT_CORRIDOR_M):
            self._breadcrumbs = []
        route = self._breadcrumbs[::-1] + [HOME]
        self._start(route, final_heading=0.0, speed_scale=speed_scale, returning=True, reverse=use_reverse)

    def start_go_to(self, x, y):
        self._start([(x, y)], final_heading=None, speed_scale=1.0, returning=False, reverse=False)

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
            is_breadcrumb = self._returning and len(self._route) > 1
            self._route.pop(0)
            if is_breadcrumb and self._breadcrumbs:
                self._breadcrumbs.pop()
        if self._route:
            self._drive_towards(pose, self._route[0], is_destination=len(self._route) == 1)
        elif self._final_heading is not None and abs(self._turn_to(pose, self._final_heading)) > HEADING_REACHED_DEG:
            self._turn(self._turn_to(pose, self._final_heading))
        else:
            return self._halt(NavStatus.ARRIVED)
        return NavStatus.MOVING

    def _start(self, route, final_heading, speed_scale, returning=False, reverse=False):
        self._route, self._final_heading, self._speed_scale = route, final_heading, speed_scale
        self._returning, self._reverse = returning, reverse
        self._status = NavStatus.MOVING
        self._progress = None

    def _halt(self, status):
        self.base.stop()
        self._route = []
        if status is NavStatus.ARRIVED and self._returning:
            self._breadcrumbs = []
        self._returning = self._reverse = False
        self._status = status
        return status

    def _reached(self, pose, point, is_destination):
        distance = math.dist((pose.x, pose.y), point)
        if not is_destination:
            return distance <= WAYPOINT_REACHED_M
        travel_heading = pose.heading + 180.0 if self._reverse else pose.heading
        overshot = abs(turn_between(travel_heading, _bearing(pose, point))) > 90 and distance <= 3 * DESTINATION_REACHED_M
        return distance <= DESTINATION_REACHED_M or overshot

    def _drive_towards(self, pose, point, is_destination=True):
        distance = math.dist((pose.x, pose.y), point)
        travel_heading = pose.heading + 180.0 if self._reverse else pose.heading
        if is_destination and distance < NO_BEARING_CHASE_WITHIN_M:
            turn = 0.0
        else:
            turn = turn_between(travel_heading, _bearing(pose, point))
            if abs(turn) > TURN_ON_THE_SPOT_ABOVE_DEG:
                return self._turn(turn)
        top_speed = self.config.drive_speed * self._speed_scale
        speed = max(MIN_DRIVE_SPEED, min(top_speed, top_speed * distance / SLOW_DOWN_WITHIN_M)) if is_destination else top_speed
        linear = -speed if self._reverse else speed
        max_steer = min(MAX_DRIVE_STEER, self.config.turn_speed)
        steer = max(-max_steer, min(max_steer, STEER_GAIN * turn))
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


def _within_corridor(points, start, end, max_offset_m) -> bool:
    """True when every intermediate point lies within `max_offset_m` of the straight line from `start` to `end`."""
    if not points:
        return True
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return all(math.dist(p, end) <= max_offset_m for p in points)
    return all(abs(dy * (p[0] - start[0]) - dx * (p[1] - start[1])) / length <= max_offset_m for p in points)
