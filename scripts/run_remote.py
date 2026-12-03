"""Run PC-vision greeting with Misty's RTSP camera or a local webcam."""
import argparse
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.config import MISTY_IP, StreamConfig, load_knobs
from misty_app.robot import MistyRobot
from misty_app.perception import vision_llm
from misty_app.perception.pc_vision import PcFacePerceptor, StopRequested
from misty_app.perception.pc_vision.sources import MistyRtspSource, LocalWebcamSource
from misty_app.behaviours.greet_and_pet import GreetAndPetBehaviour

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--webcam", type=int, nargs="?", const=0, default=None, metavar="INDEX")
    args = parser.parse_args()
    robot = MistyRobot(MISTY_IP)
    cfg, stream = load_knobs(), StreamConfig()
    source = LocalWebcamSource(args.webcam, stream.width, stream.height) if args.webcam is not None else MistyRtspSource(robot.camera, MISTY_IP, stream)
    try:
        GreetAndPetBehaviour(robot, PcFacePerceptor(source, stream, cfg, args.preview), vision_llm, cfg).run()
    except StopRequested:
        print("Stopped from the preview window.")

if __name__ == "__main__":
    main()
