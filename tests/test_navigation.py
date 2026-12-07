"""Odometry, the way home and the approach, against a simulated robot instead of hardware."""
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.behaviours.navigator import HomeNavigator, NavStatus
from misty_app.behaviours.participant_approach import ApproachStatus, ParticipantApproach
from misty_app.config import ApproachConfig
from misty_app.perception.base import FaceObservation
from misty_app.robot.odometry import Odometry, Pose

STEP_S = 0.1


class SimRobot:
    """A differential-drive robot that moves when the clock is advanced. Stands in for base, head and odometry."""

    def __init__(self):
        self.now, self.x, self.y, self.heading = 0.0, 0.0, 0.0, 0.0
        self.linear = self.angular = 0.0
        self.is_driving = self.frozen = self.silent = False
        self.pitch = -15.0
        self.base = self.head = self.odometry = self

    def clock(self):
        return self.now

    def advance(self, seconds=STEP_S):
        self.now += seconds
        if not self.frozen:
            self.heading += self.angular * seconds          # 1 % of turn speed = 1 degree per second
            self.x += self.linear / 100 * seconds * math.cos(math.radians(self.heading))  # 100 % = 1 m/s
            self.y += self.linear / 100 * seconds * math.sin(math.radians(self.heading))

    def drive(self, linear, angular):
        self.linear, self.angular, self.is_driving = linear, angular, True

    def stop(self, force=False):
        self.linear = self.angular = 0.0
        self.is_driving = False

    def reset(self):
        self.x = self.y = self.heading = 0.0

    def pose(self):
        return Pose(self.x, self.y, self.heading)

    def age(self):
        return math.inf if self.silent else 0.0

    def move(self, pitch, roll=0.0, yaw=0.0, duration=0.5):
        self.pitch = pitch

    def adjust_pitch(self, delta, limits=None):
        pass


def run(robot, step, limit_s=120):
    """Call `step()` every tick of simulated time until it returns something final."""
    for _ in range(int(limit_s / STEP_S)):
        status = step()
        if status not in (NavStatus.MOVING, ApproachStatus.SEARCHING, ApproachStatus.DRIVING):
            return status
        robot.advance()
    raise AssertionError("did not finish")


class TestOdometry(unittest.TestCase):
    def test_integrates_heading_and_distance_across_the_360_wrap(self):
        odometry = Odometry(events=None)
        imu = lambda yaw: odometry._on_imu({"message": {"yaw": yaw}})
        wheels = lambda left, right: odometry._on_encoders({"message": {"leftDistance": left, "rightDistance": right}})
        imu(350), wheels(5000, 5000)                # first readings only set the reference
        wheels(6000, 6000)                          # 1 m straight ahead
        imu(20)                                     # 30 degrees left, through 0
        wheels(5900, 6100)                          # turning on the spot adds no distance
        wheels(6900, 7100)                          # 1 m along the new heading
        pose = odometry.pose()
        self.assertAlmostEqual(pose.heading, 30)
        self.assertAlmostEqual(pose.x, 1 + math.cos(math.radians(30)))
        self.assertAlmostEqual(pose.y, math.sin(math.radians(30)))
        odometry.reset()
        self.assertEqual(odometry.pose(), Pose())

    def test_falls_back_to_commanded_velocity_when_encoders_stay_zero(self):
        now = 0.0
        odometry = Odometry(events=None, clock=lambda: now)
        imu = lambda yaw: odometry._on_imu({"message": {"yaw": yaw}})
        wheels = lambda left, right: odometry._on_encoders({"message": {"leftDistance": left, "rightDistance": right}})

        self.assertEqual(odometry.age(), math.inf)
        wheels(0, 0)                                # encoders alone without IMU heading are not enough
        self.assertEqual(odometry.age(), math.inf)
        imu(10)
        self.assertEqual(odometry.age(), 0.0)

        # Outbound: two 0.25 s bursts separated by a turn in place while encoders keep reporting 0
        odometry.note_drive(20, 0)
        now += 0.25
        wheels(0, 0), imu(10)
        odometry.note_drive(0, 20)
        now += 0.2
        imu(10)
        odometry.note_drive(20, 0)
        for _ in range(18):
            now += 0.1
            wheels(0, 0), imu(10)
            odometry.note_drive(20, 0)
        odometry.note_drive(0, 0)
        away = odometry.pose()
        self.assertGreater(away.x, 0.15)
        self.assertAlmostEqual(away.y, 0.0, places=3)

    def test_age_tracks_encoder_dropout_once_encoders_have_moved(self):
        now = 0.0
        odometry = Odometry(events=None, clock=lambda: now)
        odometry._on_imu({"message": {"yaw": 0}})
        odometry._on_encoders({"message": {"leftDistance": 100, "rightDistance": 100}})
        odometry._on_encoders({"message": {"leftDistance": 250, "rightDistance": 250}})
        now += 2.0
        odometry._on_imu({"message": {"yaw": 0}})   # IMU stays fresh, encoders went silent
        self.assertAlmostEqual(odometry.age(), 2.0)

    def test_real_misty_payload_integrates_velocities_despite_resetting_distances(self):
        now = 0.0
        odometry = Odometry(events=None, clock=lambda: now)
        odometry._on_imu({"message": {"yaw": 13.6}})

        def enc(t_s, left_d, right_d, left_v, right_v):
            frac = f"{t_s % 1:.7f}"[2:]
            created = f"2026-12-07T13:33:{10 + int(t_s):02d}.{frac}Z"
            odometry._on_encoders({"message": {
                "created": created, "leftDistance": left_d, "rightDistance": right_d,
                "leftVelocity": left_v, "rightVelocity": right_v, "sensorId": "enc",
            }})

        enc(0.0, -4.0, 4.0, 0.0, 0.0)
        odometry.note_drive(25, 0)
        # Every 0.2 s DriveEncoders reports ~200 mm/s while per-command leftDistance/rightDistance reset repeatedly
        for step, dist in enumerate((42.0, 15.0, 38.0, 8.0, 40.0), start=1):
            now = step * 0.2
            enc(now, dist, dist, 200.0, 200.0)
        now = 1.2
        odometry.note_drive(0, 0)
        enc(now, 0.0, 0.0, 0.0, 0.0)
        self.assertAlmostEqual(odometry.pose().x, 1.0 * 0.2, delta=0.05)  # ~0.20 m, NOT telescoped to 0

        # In-place turn with resetting (-4, +4) distances and even unsigned wheel speeds adds zero translation
        before_x = odometry.pose().x
        odometry.note_drive(0, 30)
        now = 1.4
        enc(now, -4.0, 4.0, 120.0, 120.0)
        self.assertAlmostEqual(odometry.pose().x, before_x, places=4)

    def test_falls_back_when_distances_reset_and_velocities_stay_zero(self):
        now = 0.0
        odometry = Odometry(events=None, clock=lambda: now)
        odometry._on_imu({"message": {"yaw": 0.0}})
        for step, dist in enumerate((0.0, 35.0, 12.0, 40.0, -4.0, 0.0)):
            now = step * 0.2
            odometry.note_drive(25, 0)
            odometry._on_encoders({"message": {
                "leftDistance": dist, "rightDistance": dist, "leftVelocity": 0.0, "rightVelocity": 0.0,
            }})
        odometry.note_drive(0, 0)
        self.assertGreater(odometry.pose().x, 0.1)


class TestHomeNavigator(unittest.TestCase):
    def away_from_home(self):
        robot = SimRobot()
        navigator = HomeNavigator(robot.base, robot.odometry, clock=robot.clock)
        navigator.set_home()
        robot.drive(20, 8)                          # a curved trip out
        for _ in range(100):
            navigator.record()
            robot.advance()
        robot.stop()
        self.assertGreater(math.hypot(robot.x, robot.y), 1.0)
        return robot, navigator

    def test_returns_to_her_spot_facing_the_way_she_started(self):
        robot, navigator = self.away_from_home()
        navigator.start_return()
        self.assertIs(run(robot, navigator.step), NavStatus.ARRIVED)
        self.assertLess(math.hypot(robot.x, robot.y), 0.1)
        self.assertLess(abs((robot.heading + 180) % 360 - 180), 6)
        self.assertFalse(robot.is_driving)

    def test_straight_approach_reverses_directly_home_without_turning_around_or_snaking(self):
        robot = SimRobot()
        navigator = HomeNavigator(robot.base, robot.odometry, clock=robot.clock)
        navigator.set_home()
        robot.drive(25, -0.5)                       # ~1.3 m approach with a small -3 deg drift, as in real sessions
        for _ in range(52):
            navigator.record()
            robot.advance()
        robot.stop()

        navigator.start_return()
        self.assertEqual(navigator._route, [(0.0, 0.0)])  # collapsed straight corridor: no 25 cm slalom waypoints
        max_abs_heading, max_abs_y = 0.0, abs(robot.y)
        for _ in range(300):
            status = navigator.step()
            if status is NavStatus.ARRIVED:
                break
            self.assertLessEqual(robot.linear, 0.0)       # never drives forward or spins 180 deg
            robot.advance()
            max_abs_heading = max(max_abs_heading, abs(robot.heading))
            max_abs_y = max(max_abs_y, abs(robot.y))
        self.assertIs(status, NavStatus.ARRIVED)
        self.assertLess(max_abs_heading, 15.0)            # no 180-degree turns
        self.assertLess(max_abs_y, abs(0.10))             # no left-right snaking
        self.assertLess(math.hypot(robot.x, robot.y), 0.08)

    def test_preserves_remaining_breadcrumbs_across_cancel_and_resume(self):
        robot, navigator = self.away_from_home()
        initial_count = len(navigator._breadcrumbs)
        self.assertGreaterEqual(initial_count, 4)
        navigator.start_return()
        for _ in range(15):                         # begin turning / driving back, then pause
            navigator.step()
            robot.advance()
        navigator.cancel()
        self.assertGreater(len(navigator._breadcrumbs), 0)
        navigator.start_return()                    # resume from remaining breadcrumbs
        self.assertGreater(len(navigator._route), 1)
        self.assertIs(run(robot, navigator.step), NavStatus.ARRIVED)
        self.assertEqual(navigator._breadcrumbs, [])
        self.assertLess(math.hypot(robot.x, robot.y), 0.1)

    def test_stops_when_odometry_goes_quiet_or_the_wheels_do_nothing(self):
        robot, navigator = self.away_from_home()
        navigator.start_return()
        robot.silent = True
        self.assertIs(navigator.step(), NavStatus.LOST)
        self.assertFalse(robot.is_driving)

        robot.silent, robot.frozen = False, True    # commands go out, the pose does not change
        navigator.start_return()
        self.assertIs(run(robot, navigator.step), NavStatus.BLOCKED)
        self.assertFalse(robot.is_driving)


class TestParticipantApproach(unittest.TestCase):
    def make(self, find_timeout_s=20):
        robot = SimRobot()
        navigator = HomeNavigator(robot.base, robot.odometry, clock=robot.clock)
        self.face = None                            # (bearing, distance in metres) while a face is in view
        observation = lambda: self.face and FaceObservation(self.face[0], 0, self.face[1], None, robot.now, robot.now)
        approach = ParticipantApproach(robot, SimpleNamespace(observation=observation), navigator,
                                       ApproachConfig(), find_timeout_s, clock=robot.clock)
        return robot, approach

    def test_asks_for_the_operator_when_nobody_is_found(self):
        robot, approach = self.make()
        approach.start()
        self.assertIs(run(robot, approach.step), ApproachStatus.NEEDS_OPERATOR)
        self.assertGreaterEqual(robot.now, 20)
        self.assertFalse(robot.is_driving)

    def test_first_by_face_then_back_to_the_same_place_from_memory(self):
        robot, approach = self.make()
        approach.start()
        self.face = (0.0, 1.2)                      # in view, already at stopping distance
        self.assertIs(run(robot, approach.step), ApproachStatus.ARRIVED)
        self.assertEqual(approach.arrival_mode, "face")

        robot.x, self.face = 2.0, None              # later she starts 2 m away and the participant looks down
        approach.start()
        self.assertIs(run(robot, approach.step), ApproachStatus.ARRIVED)
        self.assertEqual(approach.arrival_mode, "memory")
        self.assertLess(abs(robot.x - approach.participant.x), 0.1)


if __name__ == "__main__":
    unittest.main()
