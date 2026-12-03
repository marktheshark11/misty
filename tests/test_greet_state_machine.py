import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.behaviours.greet_and_pet import GreetAndPetBehaviour, State
from misty_app.config import ApproachConfig

class TestGreetStateMachine(unittest.TestCase):
    def make_behaviour(self, face_seen=False):
        calls = []
        robot = SimpleNamespace(
            base=SimpleNamespace(stop=lambda: calls.append("stop")),
            head=SimpleNamespace(center=lambda: calls.append("center")),
            eyes=SimpleNamespace(set_expression=lambda expr: calls.append(str(expr))),
            sensors=SimpleNamespace(bump_reset_requested=threading.Event()),
            voice=SimpleNamespace(speak=lambda text: calls.append(text)),
        )
        perceptor = SimpleNamespace(face_seen_recently=lambda *a: face_seen, observation=lambda: None)
        behaviour = GreetAndPetBehaviour(robot, perceptor, SimpleNamespace(), ApproachConfig(LOOP_PERIOD=0), wait=lambda _: None)
        return behaviour, robot, calls

    def test_front_bump_resets_even_when_petted(self):
        behaviour, robot, calls = self.make_behaviour()
        behaviour.state = State.PETTED
        robot.sensors.bump_reset_requested.set()
        behaviour.tick()
        self.assertEqual(behaviour.state, State.SCANNING)
        self.assertFalse(robot.sensors.bump_reset_requested.is_set())
        self.assertIn("center", calls)

    def test_face_loss_waits_for_worker_then_returns_to_scan(self):
        behaviour, robot, calls = self.make_behaviour()
        behaviour.state = State.APPROACHING
        behaviour.greeting.done.set()
        behaviour.tick()
        self.assertEqual(behaviour.state, State.SCANNING)
        self.assertIn("Oh, where did you go?", calls)
        self.assertFalse(behaviour.returning_to_scan)

    def test_missing_distance_retries_after_timeout(self):
        behaviour, robot, calls = self.make_behaviour(face_seen=True)
        behaviour.state = State.APPROACHING
        behaviour.approach.step = lambda obs: (False, False)
        behaviour.missing_distance_since = time.monotonic() - 11
        behaviour.tick()
        self.assertEqual(behaviour.state, State.SCANNING)
        self.assertGreater(behaviour.next_attempt_at, time.monotonic() + 9)

if __name__ == "__main__": unittest.main()
