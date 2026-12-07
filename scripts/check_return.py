"""Approach a face with PC tracking, then return to Misty's starting spot.

Run with Misty on her marked spot and a person standing in clear view:
  python scripts/check_return.py --preview

This uses the same remote face tracker, participant approach and home navigator
as the experiment. Press q in the preview or Ctrl+C to stop the robot.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "misty-python-sdk"))

from mistyPy.Events import Events
from misty_app.behaviours.experiment_config import load_experiment_config
from misty_app.behaviours.navigator import BREADCRUMB_SPACING_M, HomeNavigator, NavStatus, ODOMETRY_STALE_AFTER_S
from misty_app.behaviours.participant_approach import ApproachStatus, ParticipantApproach
from misty_app.config import DATA_DIR, MISTY_IP, StreamConfig, load_knobs
from misty_app.perception.pc_vision import PcFacePerceptor, StopRequested
from misty_app.perception.pc_vision.sources import MistyRtspSource
from misty_app.robot import MistyRobot


def experiment_nav_config():
    try:
        settings = json.loads((DATA_DIR / "ui_config.json").read_text()).get("experiment")
    except (OSError, ValueError):
        settings = None
    config, problems = load_experiment_config(settings)
    for problem in problems:
        print(f"Experiment settings ignored: {problem}")
    return config


def raw_reporter(kind):
    last_report = [0.0]

    def report(event):
        now = time.monotonic()
        if now - last_report[0] >= 2.0:
            print(f"Raw {kind}: {event.get('message')}")
            last_report[0] = now

    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--preview", action="store_true", help="show tracking window; press q there to stop")
    parser.add_argument("--reverse-return", action="store_true", help="back along the route instead of turning to face home")
    args = parser.parse_args()

    print(f"Misty: {MISTY_IP}")
    return_style = "back along" if args.reverse_return else "turn and drive along"
    print(f"This will move Misty toward the tracked face, then {return_style} her measured path home.")
    print("Put her on her marked spot, face her toward a person at least 3 m away, and clear the whole route.")
    if args.reverse_return:
        print("Reverse mode needs clear space behind Misty for the full return path.")
    if input("Type GO when the area is clear and you are ready: ").strip().upper() != "GO":
        print("Cancelled; Misty was not moved.")
        return

    robot = MistyRobot(MISTY_IP)
    returning = [False]
    next_command_report = [0.0]
    drive = robot.base.drive

    def trace_return_drive(linear, angular):
        now = time.monotonic()
        if returning[0] and now >= next_command_report[0]:
            print(f"Return drive command: linear={linear:+.1f}, angular={angular:+.1f}")
            next_command_report[0] = now + 1.0
        drive(linear, angular)

    robot.base.drive = trace_return_drive
    knobs = load_knobs()
    stream = StreamConfig()
    config = experiment_nav_config()
    perceptor = PcFacePerceptor(MistyRtspSource(robot.camera, MISTY_IP, stream), stream, knobs, args.preview)
    navigator = HomeNavigator(robot.base, robot.odometry, config.nav)
    approach = ParticipantApproach(robot, perceptor, navigator, knobs, config.find_timeout_s)
    try:
        robot.events.subscribe(Events.IMU, "ReturnCheckImu", raw_reporter("IMU"), debounce=500)
        robot.events.subscribe(Events.DriveEncoders, "ReturnCheckEncoders", raw_reporter("DriveEncoders"), debounce=500)
        robot.odometry.start()
        perceptor.start()
        deadline = time.monotonic() + 10
        while robot.odometry.age() > ODOMETRY_STALE_AFTER_S:
            if time.monotonic() >= deadline:
                print("No fresh odometry received within 10 seconds; not moving Misty.")
                return
            time.sleep(0.1)

        navigator.set_home()
        start = robot.odometry.pose()
        print(f"Starting approach. Home pose: x={start.x:+.2f} m, y={start.y:+.2f} m, heading={start.heading:+.1f}°")
        approach.start()
        last_status = None
        next_approach_report = 0.0
        while True:
            status = approach.step()
            if status is not last_status:
                print(f"Approach: {status.value}")
                last_status = status
            now = time.monotonic()
            if now >= next_approach_report:
                pose = robot.odometry.pose()
                print(f"Approach pose: x={pose.x:+.2f} m, y={pose.y:+.2f} m, heading={pose.heading:+.1f}°")
                next_approach_report = now + 1.0
            perceptor.poll_ui()
            if status is ApproachStatus.ARRIVED:
                break
            if status is ApproachStatus.NEEDS_OPERATOR:
                print("No face approach completed. Misty stopped; no return was started.")
                return
            if robot.odometry.age() > ODOMETRY_STALE_AFTER_S:
                print("Odometry stopped updating during approach; stopping Misty.")
                return
            time.sleep(knobs.LOOP_PERIOD)

        away = robot.odometry.pose()
        distance_from_home = ((away.x - start.x) ** 2 + (away.y - start.y) ** 2) ** 0.5
        print(f"Reached face stopping distance. Pose: x={away.x:+.2f} m, y={away.y:+.2f} m, "
              f"heading={away.heading:+.1f}°; odometry says {distance_from_home:.2f} m from home.")
        if distance_from_home < BREADCRUMB_SPACING_M:
            print("FAIL: outbound motion was not recorded in odometry, so the navigator has no return path.")
            print("Misty may have physically moved, but the code still sees her at home. Check encoder events and units with:")
            print("  python scripts/check_odometry.py")
            return

        returning[0] = True
        navigator.start_return(reverse=args.reverse_return)
        print("Returning along the recorded approach path.")
        deadline = time.monotonic() + 60
        next_report = 0.0
        while True:
            status = navigator.step()
            pose = robot.odometry.pose()
            now = time.monotonic()
            if status is not NavStatus.MOVING or now >= next_report:
                print(f"Return: {status.value}; x={pose.x:+.2f} m, y={pose.y:+.2f} m, heading={pose.heading:+.1f}°")
                next_report = now + 1.0
            perceptor.poll_ui()
            if status is not NavStatus.MOVING:
                break
            if robot.odometry.age() > ODOMETRY_STALE_AFTER_S:
                print("Odometry stopped updating during return.")
                break
            if now >= deadline:
                print("Return timed out; stopping Misty.")
                break
            time.sleep(0.1)

        if status is NavStatus.ARRIVED:
            end = robot.odometry.pose()
            offset = (end.x ** 2 + end.y ** 2) ** 0.5
            if offset <= 0.15:
                print(f"Navigator reports return complete. Odometry offset from start: {offset:.2f} m; "
                      f"heading {end.heading:+.1f}° (start was {start.heading:+.1f}°).")
            else:
                print(f"FAIL: navigator stopped, but odometry still shows {offset:.2f} m from home.")
        else:
            print(f"Return did not complete (navigator status: {status.value}).")
    except StopRequested:
        print("Stopped from the tracking preview.")
    except KeyboardInterrupt:
        print("Interrupted; stopping Misty.")
    finally:
        approach.cancel()
        robot.base.stop(force=True)
        perceptor.stop()
        robot.shutdown()


if __name__ == "__main__":
    main()
