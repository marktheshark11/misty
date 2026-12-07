"""Print Misty's face-distance estimate without moving her, to calibrate FACE_WIDTH_M.

Stand a person at a measured distance in front of her (e.g. 1.5 m) and run this.
If the estimate reads too far, she drives too close: scale FACE_WIDTH_M in
src/misty_app/perception/pc_vision/perceptor.py by actual / estimated.
"""
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.config import MISTY_IP, StreamConfig, load_knobs
from misty_app.perception.pc_vision import PcFacePerceptor
from misty_app.perception.pc_vision.sources import MistyRtspSource
from misty_app.robot import MistyRobot


def main(seconds=float(sys.argv[1]) if len(sys.argv) > 1 else 60):
    robot, stream = MistyRobot(MISTY_IP), StreamConfig()
    perceptor = PcFacePerceptor(MistyRtspSource(robot.camera, MISTY_IP, stream), stream, load_knobs())
    perceptor.start()
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            obs = perceptor.observation()
            fresh = obs is not None and time.monotonic() - obs.seen_at < 1.0
            print(f"estimate {obs.raw_distance:.2f} m (smoothed {obs.distance_m:.2f})" if fresh else "no face", flush=True)
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        perceptor.stop()
        robot.events.close()


if __name__ == "__main__":
    main()
