"""What Misty does at her spot between interactions: look busy, or doze.

Neither animation moves the wheels, so the spot she returned to stays her spot.
"""
import random
import threading
from dataclasses import dataclass

from misty_app.robot.connection import best_effort
from misty_app.robot.eyes import Expression

VARIANTS = ("working", "sleeping")
ARMS_AT_REST = 90        # degrees; arms hanging down
HEAD_DOWN_PITCH = 22     # positive pitch looks down
STOP_WAIT_S = 2.0


@dataclass(frozen=True)
class IdleConfig:
    working_eyes: tuple = ("e_ContentLeft.jpg", "e_ContentRight.jpg", "e_DefaultContent.jpg")
    working_sounds: tuple = ("s_Awe.wav",)
    sleeping_eyes: str = "e_Sleeping.jpg"
    sound_volume: int = 20


class IdleAnimator:
    def __init__(self, robot, variant: str, config: IdleConfig | None = None, seed=None):
        self.robot, self.variant = robot, variant
        self.config = config or IdleConfig()
        self.random = random.Random(seed)
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self.stop(graceful=False)
        self._stop = threading.Event()
        loop = self._sleep if self.variant == "sleeping" else self._work
        self._thread = threading.Thread(target=loop, args=(self._stop,), name="idle-animation", daemon=True)
        self._thread.start()

    def stop(self, graceful=True):
        """End the animation. A graceful stop also wakes her and returns her to a neutral posture."""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        self._stop.set()
        thread.join(STOP_WAIT_S)
        if graceful:
            self._neutral_posture()

    # ----- working: small movements, changing looks, an occasional thinking sound

    def _work(self, stop):
        next_sound_at = self.random.uniform(20, 40)
        waited = 0.0
        while not stop.is_set():
            self._do(self.random.choice((self._look_at_desk, self._glance_aside, self._tilt_head,
                                         self._shift_arms, self._change_eyes)))
            pause = self.random.uniform(3, 8)
            waited += pause
            if stop.wait(pause):
                return
            if waited >= next_sound_at and self.config.working_sounds:
                self._do(lambda: self.robot.voice.play_clip(self.random.choice(self.config.working_sounds),
                                                            self.config.sound_volume))
                waited, next_sound_at = 0.0, self.random.uniform(20, 40)

    def _look_at_desk(self):
        self.robot.head.move(pitch=self.random.uniform(8, 18), yaw=self.random.uniform(-25, 25), duration=1.5)

    def _glance_aside(self):
        self.robot.head.move(pitch=-5, yaw=self.random.choice((-40, 40)), duration=1.2)

    def _tilt_head(self):
        self.robot.head.move(pitch=5, roll=self.random.uniform(-10, 10), yaw=0, duration=1.0)

    def _shift_arms(self):
        self.robot.arms.both(ARMS_AT_REST - self.random.uniform(0, 20), ARMS_AT_REST - self.random.uniform(0, 20))

    def _change_eyes(self):
        if self.config.working_eyes:
            self.robot.eyes.set_expression(self.random.choice(self.config.working_eyes))

    # ----- sleeping: head down, eyes closed, a brief look around now and then

    def _sleep(self, stop):
        self._do(lambda: self.robot.eyes.set_blinking(False))
        while not stop.is_set():
            self._do(self._doze_off)
            if stop.wait(self.random.uniform(45, 120)):
                return
            self._do(self._wake_briefly, stop)

    def _doze_off(self):
        self.robot.eyes.set_expression(self.config.sleeping_eyes)
        self.robot.head.move(pitch=HEAD_DOWN_PITCH, roll=0, yaw=0, duration=2.0)
        self.robot.arms.both(ARMS_AT_REST, ARMS_AT_REST)

    def _wake_briefly(self, stop):
        self.robot.eyes.set_expression(Expression.IDLE)
        self.robot.head.move(pitch=-5, yaw=0, duration=1.0)
        for yaw in (-30, 30):
            if stop.wait(self.random.uniform(1.0, 2.0)):
                return
            self.robot.head.move(pitch=-5, yaw=yaw, duration=1.0)
        stop.wait(1.0)

    # ----- shared

    def _neutral_posture(self):
        self._do(lambda: self.robot.eyes.set_blinking(True))
        self._do(lambda: self.robot.eyes.set_expression(Expression.IDLE))
        self._do(self.robot.head.center)
        self._do(lambda: self.robot.arms.both(ARMS_AT_REST, ARMS_AT_REST))

    @staticmethod
    def _do(action, *args):
        """Run one movement; a failed command is reported and the animation carries on."""
        best_effort("play idle animation step", lambda: action(*args))
