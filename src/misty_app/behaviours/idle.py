"""What Misty does at her spot between interactions: look busy, or doze.

Neither animation moves the wheels, so the spot she returned to stays her spot.
"""
import random
import threading
from dataclasses import dataclass

from misty_app.robot.connection import best_effort
from misty_app.robot.eyes import Expression

VARIANTS = ("sleeping",)
ARMS_AT_REST = 90        # degrees; arms hanging down
HEAD_DOWN_PITCH = 22     # positive pitch looks down
STOP_WAIT_S = 2.0
SLEEP_SOUND_INTERVAL_S = 10.0


@dataclass(frozen=True)
class IdleConfig:
    sleeping_sounds: tuple = ("s_SleepySnore.wav",)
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
        self._thread = threading.Thread(target=self._sleep, args=(self._stop,), name="idle-animation", daemon=True)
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

    # ----- sleeping: head down, eyes closed, a brief look around now and then

    def _sleep(self, stop):
        self._do(lambda: self.robot.eyes.set_blinking(False))
        while not stop.is_set():
            self._do(self._doze_off)
            nap_duration = self.random.uniform(45, 120)
            elapsed = 0.0
            while elapsed < nap_duration and not stop.is_set():
                if self.config.sleeping_sounds:
                    self._do(lambda: self.robot.voice.play_clip(self.random.choice(self.config.sleeping_sounds),
                                                                self.config.sound_volume))
                pause = min(SLEEP_SOUND_INTERVAL_S, nap_duration - elapsed)
                if stop.wait(pause):
                    return
                elapsed += pause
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
