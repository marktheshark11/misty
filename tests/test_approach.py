import sys
import time
import shutil
import uuid
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.config import ApproachConfig, knobs_api_payload, save_knobs, load_knobs
from misty_app.behaviours.approach import ApproachController, drive_command
from misty_app.perception.base import FaceObservation

class TestApproach(unittest.TestCase):
    def test_drive_command_bands(self):
        cfg = ApproachConfig()
        self.assertEqual(drive_command(0, None, cfg), (0, 0))
        self.assertEqual(drive_command(0, 0.8, cfg), (-10, 0))
        self.assertEqual(drive_command(0, 1.2, cfg), (0, 0))
        self.assertEqual(drive_command(0, 2.5, cfg), (25, 0))
        self.assertEqual(drive_command(9, 2.5, cfg), (0, 22.5))

    def test_stale_distance_stops_forward_motion(self):
        base = SimpleNamespace(drives=[], stops=0)
        base.drive = lambda linear, angular: base.drives.append((linear, angular))
        base.stop = lambda: setattr(base, "stops", base.stops + 1)
        head = SimpleNamespace(adjust_pitch=lambda *a: None, move=lambda **kw: None)
        ctl = ApproachController(base, head)
        now = time.monotonic()
        obs = FaceObservation(0, 0, 2.5, 250, now, now - 2)
        self.assertEqual(ctl.step(obs), (False, False))
        self.assertEqual(base.drives, [])
        self.assertEqual(base.stops, 1)
        self.assertEqual(ctl.step(FaceObservation(0, 0, 1.2, 120, now, now)), (True, True))

    def test_knob_validation_and_tuple_roundtrip(self):
        path = ROOT / "var" / ("unit_knobs_" + uuid.uuid4().hex)
        path.mkdir(parents=True)
        try:
            self.assertEqual(len(knobs_api_payload(path)["knobs"]), 19)
            payload = save_knobs(path, {"PITCH_LIMITS": [-30, 20], "STOP_DISTANCE": 1.25})
            self.assertEqual(load_knobs(path).PITCH_LIMITS, (-30, 20))
            self.assertEqual(next(k for k in payload["knobs"] if k["name"] == "PITCH_LIMITS")["value"], [-30, 20])
            for value in (True, "2"):
                with self.assertRaises(ValueError):
                    save_knobs(path, {"STOP_DISTANCE": value})
            with self.assertRaises(ValueError):
                save_knobs(path, {"PITCH_LIMITS": [1]})
            self.assertEqual(save_knobs(path, {})["knobs"][0]["value"], 1.0)
        finally:
            shutil.rmtree(path)

if __name__ == "__main__": unittest.main()
