"""Run the on-board face greeting interaction."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.config import MISTY_IP, load_knobs
from misty_app.robot import MistyRobot
from misty_app.perception.onboard_face import OnboardFacePerceptor
from misty_app.perception import vision_llm
from misty_app.behaviours.greet_and_pet import GreetAndPetBehaviour

def main():
    robot = MistyRobot(MISTY_IP)
    cfg = load_knobs()
    GreetAndPetBehaviour(robot, OnboardFacePerceptor(robot, cfg), vision_llm, cfg).run()

if __name__ == "__main__":
    main()
