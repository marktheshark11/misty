import sys
import unittest
from pathlib import Path
from types import MethodType
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.perception.pc_vision.tracker import FaceTracker, TrackerConfig, Face, SEARCHING, TRACKING, COASTING, REACQUIRING

class TestTracker(unittest.TestCase):
    def make_tracker(self):
        tracker = FaceTracker.__new__(FaceTracker)
        tracker.cfg = TrackerConfig()
        tracker._reset()
        tracker._update_template = lambda frame, face: None
        return tracker

    def test_world_geometry(self):
        tracker = self.make_tracker()
        row = np.array([300, 220, 40, 40] + [0] * 11, dtype=np.float32)
        self.assertEqual(tracker._to_world(row, (480, 640, 3), 10, -5), (10, -5))
        self.assertGreater(tracker.focal_px((480, 640, 3)), 400)

    def test_lock_coast_reacquire_search(self):
        tracker = self.make_tracker()
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        face = Face(np.array([300, 220, 40, 40] + [0] * 11, dtype=np.float32), 0, 0, 40)
        seen = [face]
        tracker.detect = lambda *a: seen
        self.assertEqual(tracker.update(frame, 0, 0, t=1).state, SEARCHING)
        self.assertEqual(tracker.update(frame, 0, 0, t=1.1).state, TRACKING)
        seen.clear()
        self.assertEqual(tracker.update(frame, 0, 0, t=1.5).state, COASTING)
        self.assertEqual(tracker.update(frame, 0, 0, t=2.1).state, REACQUIRING)
        self.assertEqual(tracker.update(frame, 0, 0, t=6).state, SEARCHING)

if __name__ == "__main__": unittest.main()
