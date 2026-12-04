"""Drive up to the participant: by face when one is in view, otherwise to where they were last time."""
import math
import time
from enum import Enum

from .approach import ApproachController
from .navigator import NavStatus
from .scan import HeadScanner, MOVE_DURATION

FACE_IN_VIEW_S = 1.0      # a sighting this recent is good enough to steer by
FACE_PATIENCE_S = 3.0     # after losing the face, wait this long before falling back
NEAR_PARTICIPANT_M = 0.5


class ApproachStatus(Enum):
    SEARCHING = "searching"
    DRIVING = "driving"
    ARRIVED = "arrived"
    NEEDS_OPERATOR = "needs_operator"


class ParticipantApproach:
    def __init__(self, robot, perceptor, navigator, approach_config, find_timeout_s, clock=time.monotonic):
        self.robot, self.perceptor, self.navigator, self.clock = robot, perceptor, navigator, clock
        self.controller = ApproachController(robot.base, robot.head, approach_config, clock)
        self.scanner = HeadScanner()
        self.find_timeout_s = find_timeout_s
        self.participant = None        # pose where she last stood in front of them
        self.arrival_mode = None       # "face", "memory", "manual" or "obstacle"
        self._head_pitch = None        # head pitch that had the participant's face in view
        self._mode = None              # "face", "memory" or "search"
        self._face_seen_at = 0.0
        self._next_scan_at = 0.0

    def start(self):
        self.arrival_mode = None
        self._mode = None
        self._face_seen_at = self.clock()
        self._next_scan_at = 0.0

    def cancel(self):
        self.navigator.cancel()
        self.controller.halt()

    def step(self) -> ApproachStatus:
        self.navigator.record()
        now = self.clock()
        observation = self.perceptor.observation()
        if observation is not None and now - observation.seen_at <= FACE_IN_VIEW_S:
            self._face_seen_at = now
            return self._drive_by_face(observation)
        if self._mode == "face" and now - self._face_seen_at <= FACE_PATIENCE_S:
            self.controller.step(None)  # stops the wheels while she waits for the face to come back
            return ApproachStatus.DRIVING
        if self.participant is not None:
            return self._drive_by_memory()
        return self._search(now)

    def mark_arrived(self, mode="manual"):
        """She is in front of the participant now, however she got there."""
        self.cancel()
        self.arrival_mode = mode
        if mode != "memory":
            self.participant = self.robot.odometry.pose()
            self._head_pitch = self.robot.head.pitch
        return ApproachStatus.ARRIVED

    def near_participant(self) -> bool:
        """True when something in her way is most likely the participant."""
        observation = self.perceptor.observation()
        if observation is not None and self.clock() - observation.seen_at <= 2 * FACE_IN_VIEW_S:
            return True
        if self.participant is None:
            return False
        pose = self.robot.odometry.pose()
        return math.dist((pose.x, pose.y), (self.participant.x, self.participant.y)) <= NEAR_PARTICIPANT_M

    def _drive_by_face(self, observation):
        if self._switch_to("face"):
            self.navigator.cancel()
            self.controller.face_forward(self.robot.head.pitch)
        arrived, _ = self.controller.step(observation)
        return self.mark_arrived("face") if arrived else ApproachStatus.DRIVING

    def _drive_by_memory(self):
        if self._switch_to("memory"):
            self.controller.face_forward(self._head_pitch)
            self.navigator.start_go_to(self.participant.x, self.participant.y)
        status = self.navigator.step()
        if status is NavStatus.ARRIVED:
            return self.mark_arrived("memory")
        if status in (NavStatus.BLOCKED, NavStatus.LOST):
            return ApproachStatus.NEEDS_OPERATOR
        return ApproachStatus.DRIVING

    def _search(self, now):
        if self._switch_to("search"):
            self.controller.halt()
        if now - self._face_seen_at > self.find_timeout_s:
            return ApproachStatus.NEEDS_OPERATOR
        if now >= self._next_scan_at:
            pitch, yaw = self.scanner.step_pose()
            self.robot.head.move(pitch=pitch, roll=0, yaw=yaw, duration=MOVE_DURATION)
            self.scanner.advance()
            self._next_scan_at = now + MOVE_DURATION
        return ApproachStatus.SEARCHING

    def _switch_to(self, mode) -> bool:
        changed, self._mode = self._mode != mode, mode
        return changed
