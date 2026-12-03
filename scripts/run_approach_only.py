"""Run the on-board face approach without greeting."""
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from misty_app.config import MISTY_IP, load_knobs
from misty_app.robot import MistyRobot
from misty_app.perception.onboard_face import OnboardFacePerceptor
from misty_app.behaviours.approach import ApproachController

def main():
    robot = MistyRobot(MISTY_IP)
    cfg = load_knobs()
    perceptor = OnboardFacePerceptor(robot, cfg)
    controller = ApproachController(robot.base, robot.head, cfg)
    try:
        perceptor.start()
        while True:
            arrived, _ = controller.step(perceptor.observation())
            if arrived:
                controller.halt()
            time.sleep(cfg.LOOP_PERIOD)
    except KeyboardInterrupt:
        pass
    finally:
        perceptor.stop()
        robot.shutdown()

if __name__ == "__main__":
    main()
