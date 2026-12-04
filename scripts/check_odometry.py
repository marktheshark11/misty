"""Check that odometry reads Misty's IMU and wheel encoders correctly (ticket EXP-01).

Run it, then move Misty with the joystick in the panel's Setup view:
  - 1 m straight ahead: x should end near 1.00 and y near 0
  - a 90 degree turn to her left: heading should end near +90
If x is off by a constant factor, correct ENCODER_UNIT_M in src/misty_app/robot/odometry.py.
If heading goes negative on a left turn, set nav.turn_sign to -1 in the experiment settings.
If nothing is printed for a sensor, its payload does not have the fields odometry.py expects:
compare with the raw message shown at the start.
"""
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))
from mistyPy.Events import Events
from misty_app.config import MISTY_IP
from misty_app.robot import MistyRobot


def main():
    robot = MistyRobot(MISTY_IP)
    shown = set()

    def show_first(kind):
        def on_event(event):
            if kind not in shown:
                shown.add(kind)
                print(f"raw {kind} message: {event.get('message')}")
        return on_event

    robot.events.subscribe(Events.IMU, "CheckImu", show_first("IMU"), debounce=500)
    robot.events.subscribe(Events.DriveEncoders, "CheckEncoders", show_first("DriveEncoders"), debounce=500)
    robot.odometry.start()
    try:
        while True:
            pose, age = robot.odometry.pose(), robot.odometry.age()
            status = "no data yet" if age == float("inf") else f"updated {age:.1f} s ago"
            print(f"x {pose.x:+.2f} m   y {pose.y:+.2f} m   heading {pose.heading:+.0f} deg   ({status})")
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        robot.events.close()


if __name__ == "__main__":
    main()
