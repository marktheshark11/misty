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
