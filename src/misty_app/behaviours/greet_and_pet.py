"""Six-state scan, approach, compliment and pet interaction."""
import time
from enum import Enum, auto
from misty_app.robot.eyes import Expression
from misty_app.robot.connection import best_effort
from .approach import ApproachController
from .greeting_worker import GreetingWorker
from .scan import HeadScanner, MOVE_DURATION

RETRY_DELAY = 10.0
MISSING_DISTANCE_TIMEOUT = 10.0
FACE_ACTIVE_WINDOW = 8.0
FACE_LOST_PHRASE = "Oh, where did you go?"

class State(Enum):
    SCANNING = auto()
    CAPTURING_PHOTO = auto()
    APPROACHING = auto()
    ARRIVED = auto()
    WAITING_FOR_PET = auto()
    PETTED = auto()

class GreetAndPetBehaviour:
    def __init__(self, robot, perceptor, vision_llm, config=None, wait=None):
        self.robot, self.perceptor = robot, perceptor
        self.config = config
        self.approach = ApproachController(robot.base, robot.head, config)
        self.greeting = GreetingWorker(robot, perceptor, vision_llm)
        self.scanner = HeadScanner()
        self.wait = wait or time.sleep
        self.state = State.SCANNING
        self.detection_started = self.greeting_started_for_face = self.face_announced = False
        self.returning_to_scan = False
        self.next_attempt_at = 0.0
        self.missing_distance_since = None

    def reset_to_scan(self, retry_delay=0.0):
        self.approach.halt()
        self.robot.eyes.set_expression(Expression.IDLE)
        self.robot.head.center()
        self.greeting_started_for_face = False
        self.next_attempt_at = time.monotonic() + retry_delay
        self.state = State.SCANNING

    def _say_face_lost(self):
        self.face_announced = False
        best_effort("say face-lost line", lambda: self.robot.voice.speak(FACE_LOST_PHRASE))

    def _enter_petted(self):
        self.approach.halt()
        self.robot.eyes.set_expression(Expression.LOVE)
        self.state = State.PETTED

    def _reset_to_idle(self):
        self.greeting.stop()
        self.approach.halt()
        if self.greeting_started_for_face:
            while not self.greeting.done.is_set():
                self._wait(0.1)
        self.reset_to_scan()
        self.returning_to_scan = False

    def _wait(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.perceptor.poll_ui() if hasattr(self.perceptor, "poll_ui") else None
            self.wait(min(0.05, max(0, deadline - time.monotonic())))

    def tick(self):
        if self.robot.sensors.bump_reset_requested.is_set():
            self.robot.sensors.bump_reset_requested.clear()
            self._reset_to_idle()
            return
        if self.state is State.WAITING_FOR_PET and self.greeting.petted.is_set() and self.greeting.done.is_set():
            self._enter_petted()
            return
        if self.state is State.PETTED:
            self._wait(0.5)
            return
        face_visible = self.perceptor.face_seen_recently(FACE_ACTIVE_WINDOW)
        if self.state is State.SCANNING:
            if face_visible:
                self.robot.eyes.set_expression(Expression.JOY)
                if time.monotonic() < self.next_attempt_at:
                    self._wait(self.approach.config.LOOP_PERIOD)
                    return
                self.greeting.start(announce=not self.face_announced)
                self.face_announced = self.greeting_started_for_face = True
                self.state = State.CAPTURING_PHOTO
                return
            self.robot.eyes.set_expression(Expression.IDLE)
            pitch, yaw = self.scanner.step_pose()
            self.robot.head.move(pitch=pitch, roll=0, yaw=yaw, duration=MOVE_DURATION)
            deadline = time.monotonic() + MOVE_DURATION
            while time.monotonic() < deadline and not self.perceptor.face_seen_recently(FACE_ACTIVE_WINDOW):
                self._wait(0.1)
            if not self.perceptor.face_seen_recently(FACE_ACTIVE_WINDOW):
                self.scanner.advance()
            return
        if not face_visible and not self.returning_to_scan:
            self.approach.halt()
            self.greeting.stop()
            self.robot.eyes.set_expression(Expression.IDLE)
            self.robot.head.center()
            self.returning_to_scan = True
        if self.returning_to_scan:
            if self.greeting.done.is_set():
                self.returning_to_scan = False
                self._say_face_lost()
                self.reset_to_scan()
            else:
                self._wait(0.1)
            return
        if self.state is State.CAPTURING_PHOTO:
            if self.greeting.photo_capture_done.is_set():
                if self.greeting.photo_captured.is_set():
                    self.approach.face_forward(self.scanner.current_pitch)
                    self.missing_distance_since = None
                    self.state = State.APPROACHING
                else:
                    self.reset_to_scan(RETRY_DELAY)
            else:
                self._wait(0.1)
            return
        if self.state is State.APPROACHING:
            self.robot.eyes.set_expression(Expression.JOY)
            arrived, fresh = self.approach.step(self.perceptor.observation())
            if arrived:
                self.approach.halt()
                self.greeting.start_arrival_interaction()
                self.state = State.ARRIVED
            elif fresh:
                self.missing_distance_since = None
            else:
                if self.missing_distance_since is None:
                    self.missing_distance_since = time.monotonic()
                elif time.monotonic() - self.missing_distance_since >= MISSING_DISTANCE_TIMEOUT:
                    self.greeting.stop()
                    self.approach.halt()
                    self.reset_to_scan(RETRY_DELAY)
            self._wait(self.approach.config.LOOP_PERIOD)
            return
        if self.state is State.ARRIVED:
            if self.greeting.compliment_done.is_set():
                self.state = State.WAITING_FOR_PET
            elif self.greeting.done.is_set():
                self.reset_to_scan(RETRY_DELAY)
            self._wait(self.approach.config.LOOP_PERIOD)
            return
        if self.state is State.WAITING_FOR_PET:
            if self.greeting.done.is_set():
                if self.greeting.petted.is_set(): self._enter_petted()
                else: self.reset_to_scan(RETRY_DELAY)
            else:
                self._wait(self.approach.config.LOOP_PERIOD)

    def run(self):
        try:
            self.robot.eyes.set_expression(Expression.IDLE)
            self.greeting.register()
            self.robot.sensors.start()
            self.detection_started = True
            self.perceptor.start()
            while True:
                self.tick()
        except KeyboardInterrupt:
            print("Stopping Misty...")
        finally:
            self.greeting.stop()
            self.approach.halt()
            if self.detection_started:
                best_effort("stop face detection cleanly", self.perceptor.stop)
            self.robot.shutdown()
