"""The experiment state machine, with a fake robot and a clock the test controls."""
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.behaviours.experiment import CommandRejected, ExperimentBehaviour, State, progress_from_events
from misty_app.behaviours.experiment_config import load_experiment_config
from misty_app.behaviours.navigator import NavStatus
from misty_app.behaviours.participant_approach import ApproachStatus

ORDER = ["foot_button", "head_pat", "letter", "queen_of_hearts"]
CONFIG = load_experiment_config()[0]


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class AnyPart:
    """A robot part that accepts every command."""

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class Voice(AnyPart):
    def __init__(self):
        self.said = []

    def speak_and_wait(self, text, cancel=None):
        self.said.append(text)
        return True


class Navigator:
    status, returns, speed_scale = NavStatus.IDLE, 0, None

    def set_home(self):
        pass

    def start_return(self, speed_scale=1.0):
        self.status, self.returns, self.speed_scale = NavStatus.MOVING, self.returns + 1, speed_scale

    def step(self):
        return self.status

    def cancel(self):
        self.status = NavStatus.IDLE


class Approach:
    status, arrival_mode, near = ApproachStatus.DRIVING, None, False

    def start(self):
        self.status = ApproachStatus.DRIVING

    def step(self):
        return self.status

    def cancel(self):
        pass

    def mark_arrived(self, mode="manual"):
        self.arrival_mode = mode

    def near_participant(self):
        return self.near


class Session:
    """One experiment with fakes, and the steps a test needs to walk it through the protocol."""

    def __init__(self, personal=False, order=ORDER):
        self.clock, self.voice, self.nav, self.approach, self.events = Clock(), Voice(), Navigator(), Approach(), []
        robot = SimpleNamespace(base=AnyPart(), head=AnyPart(), arms=AnyPart(), eyes=AnyPart(), voice=self.voice)
        self.b = ExperimentBehaviour(
            robot, self.approach, self.nav, SimpleNamespace(capture_person_jpeg=lambda: b"jpeg"),
            SimpleNamespace(describe_person=lambda photo: "blue shirt"), CONFIG,
            order=order, personal=personal, idle_variant="working", clock=self.clock,
            log=lambda type_, **fields: self.events.append({"type": type_, **fields}))

    def run_until(self, state):
        for _ in range(3000):
            self.b.tick()
            if self.b.state is state:
                return
            time.sleep(0.001)  # speech runs on a worker thread
        raise AssertionError(f"still {self.b.state.value}, expected {state.value}")

    def arrive(self, then):
        self.approach.status = ApproachStatus.ARRIVED
        self.run_until(then)

    def come_home(self):
        self.nav.status = NavStatus.ARRIVED
        self.run_until(State.IDLE)

    def greet(self):
        self.b.command("start")
        self.arrive(State.RETURNING)
        self.come_home()

    def ask_next_task(self):
        """From idle: let the interval run out and have her ask."""
        self.clock.now += CONFIG.task_interval_s
        self.run_until(State.APPROACHING)
        self.arrive(State.TASK_RESPONSE)

    def tearDown(self):
        self.b.end()


class TestExperiment(unittest.TestCase):
    def session(self, **kwargs):
        s = Session(**kwargs)
        self.addCleanup(s.tearDown)
        return s

    def test_condition_a_greets_returns_and_waits_for_the_researcher(self):
        s = self.session()
        s.greet()
        self.assertEqual(s.voice.said, [CONFIG.lines["greeting_a"]])
        self.assertIsNone(s.b.snapshot()["timer"])  # no countdown until Start task timer
        s.clock.now += 1000
        s.b.tick()
        self.assertIs(s.b.state, State.IDLE)
        self.assertIn("start_task_timer", s.b.allowed())

    def test_each_outcome_sends_her_home_and_restarts_the_interval_on_arrival(self):
        s = self.session()
        s.greet()
        s.b.command("start_task_timer")

        s.ask_next_task()                                   # task 1: completed by pressing a bumper
        s.b.on_sensor("bump", "front_left")
        s.run_until(State.RETURNING)
        self.assertEqual(s.voice.said[-1], "Thank you for your help!")
        s.clock.now += 50                                   # the drive home does not eat into the next interval
        s.come_home()
        self.assertEqual(s.b.snapshot()["timer"]["remaining_s"], CONFIG.task_interval_s)

        s.ask_next_task()                                   # task 2: nobody reacts for 30 s
        s.clock.now += CONFIG.response_window_s
        s.run_until(State.RETURNING)
        s.come_home()

        s.ask_next_task()                                   # task 3: the researcher rejects
        said_before = len(s.voice.said)
        s.b.command("task_reject")
        self.assertIs(s.b.state, State.RETURNING)
        s.come_home()
        self.assertEqual(len(s.voice.said), said_before)    # no thanks after a reject

        s.ask_next_task()                                   # task 4, the last one
        s.b.command("task_success")
        s.run_until(State.RETURNING)
        s.come_home()
        self.assertEqual(s.b.outcomes, ["success", "timeout", "rejected", "success"])
        self.assertIsNone(s.b.snapshot()["timer"])          # nothing follows the last task
        self.assertEqual(s.b.allowed(), ["end", "say_again"])  # only repeating a line is left

    def test_task_started_removes_the_deadline(self):
        s = self.session(order=["letter", "foot_button", "head_pat", "queen_of_hearts"])
        s.greet()
        s.b.command("trigger_now")
        s.arrive(State.TASK_RESPONSE)
        s.b.command("task_started")
        s.clock.now += 10 * CONFIG.response_window_s
        s.b.tick()
        self.assertIs(s.b.state, State.TASK_ACTIVE)
        s.b.on_sensor("bump", "front_left")                 # this task is not completed by a bumper
        self.assertIs(s.b.state, State.TASK_ACTIVE)
        s.b.command("task_success")
        s.run_until(State.RETURNING)

    def test_follow_home_task_leads_slowly_and_counts_a_pat_only_at_her_spot(self):
        s = self.session(order=["head_pat", "foot_button", "letter", "queen_of_hearts"])
        s.greet()
        s.b.command("trigger_now")
        s.arrive(State.TASK_RESPONSE)
        s.b.on_sensor("touch", "head_front")                # patted at the participant's place: not yet
        self.assertIs(s.b.state, State.TASK_RESPONSE)
        s.b.command("task_started")
        s.run_until(State.TASK_ACTIVE)
        while not s.b.leading:                              # she says "Follow me." first
            s.b.tick()
            time.sleep(0.001)
        self.assertEqual(s.nav.speed_scale, CONFIG.nav.lead_speed_scale)
        s.nav.status = NavStatus.ARRIVED
        s.b.tick()
        self.assertTrue(s.b.at_home)
        returns = s.nav.returns
        s.b.on_sensor("touch", "head_front")
        s.run_until(State.IDLE)
        self.assertEqual(s.b.outcomes[0], "success")
        self.assertEqual(s.nav.returns, returns)            # already home: no second drive

    def test_condition_b_asks_for_the_name_and_uses_it_from_then_on(self):
        s = self.session(personal=True)
        s.b.command("start")
        s.b.tick()                                          # driving up: she looks once for a compliment to suggest
        s.arrive(State.AWAITING_NAME)
        self.assertEqual(s.voice.said, [CONFIG.lines["greeting_b_open"]])
        for _ in range(1000):
            if s.b.compliment_suggestion:
                break
            time.sleep(0.001)
        self.assertEqual(s.b.snapshot()["compliment_suggestion"], "blue shirt")
        s.b.command("confirm_name", name="Alex", compliment="red scarf")  # the researcher corrected the suggestion
        s.run_until(State.RETURNING)
        self.assertIn("Nice to meet you, Alex.", s.voice.said[1])
        self.assertEqual(s.voice.said[2], "I like your red scarf.")
        s.come_home()
        s.b.command("trigger_now")
        s.arrive(State.TASK_RESPONSE)
        s.b.command("task_success")
        s.run_until(State.RETURNING)
        self.assertTrue(all("Alex" in line for line in s.voice.said[3:]), s.voice.said)

    def test_name_can_be_set_before_the_start(self):
        s = self.session(personal=True)
        s.b.command("confirm_name", name="Alex", compliment="green jacket")
        self.assertEqual((s.b.name, s.b.snapshot()["compliment"]), ("Alex", "green jacket"))
        self.assertIs(s.b.state, State.READY)
        self.assertNotIn("confirm_name", self.session().b.allowed())  # condition A never says a name
        s.b.command("start")
        s.arrive(State.AWAITING_NAME)
        s.b.command("confirm_name", name="Alex")             # confirming without a description keeps the one set before
        s.run_until(State.RETURNING)
        self.assertEqual(s.voice.said[2], "I like your green jacket.")

    def test_say_again_repeats_a_line_only_when_she_is_not_speaking(self):
        s = self.session()
        self.assertNotIn("say_again", s.b.allowed())        # nothing said yet
        s.greet()
        s.b.command("start_task_timer")
        s.ask_next_task()
        said = s.b.snapshot()["said"]
        self.assertEqual(said, [CONFIG.lines["greeting_a"], s.voice.said[-1]])
        s.b.command("say_again")                            # the last line
        s.b.command("say_again", index=0)
        for _ in range(1000):
            if len(s.voice.said) >= 4:
                break
            time.sleep(0.001)
        self.assertEqual(s.voice.said[2:], [said[1], said[0]] if s.voice.said[2] == said[1] else [said[0], said[1]])
        self.assertTrue(any(e.get("repeat") for e in s.events if e["type"] == "exp_say"))
        with self.assertRaises(CommandRejected):
            s.b.command("say_again", index=5)
        s.b.command("task_success")                         # she says thank you: no repeat over it
        self.assertNotIn("say_again", s.b.allowed())

    def test_pause_freezes_the_timer_and_resume_carries_on(self):
        s = self.session()
        s.greet()
        s.b.command("start_task_timer")
        s.clock.now += 100
        s.b.pause("stop")
        s.clock.now += 500                                  # a long pause
        s.b.tick()
        self.assertIs(s.b.state, State.PAUSED)
        self.assertEqual(s.b.snapshot()["timer"], {"kind": "interval", "total_s": 180, "remaining_s": 80, "running": False})
        s.b.command("resume")
        self.assertIs(s.b.state, State.IDLE)
        s.clock.now += 80
        s.run_until(State.APPROACHING)

    def test_operator_can_take_over_an_approach_that_fails(self):
        s = self.session()
        s.b.command("start")
        s.approach.status = ApproachStatus.NEEDS_OPERATOR
        s.b.tick()
        self.assertEqual((s.b.state, s.b.pause_reason), (State.PAUSED, "participant not found"))
        s.b.command("mark_arrived")
        s.run_until(State.RETURNING)
        self.assertEqual(s.voice.said, [CONFIG.lines["greeting_a"]])

    def test_obstacle_right_at_the_participant_counts_as_arriving(self):
        s = self.session()
        s.b.command("start")
        s.approach.near = True
        s.b.pause("safety: front obstacle")
        s.run_until(State.RETURNING)
        self.assertEqual(s.approach.arrival_mode, "obstacle")

    def test_end_aborts_the_running_task_and_refuses_everything_after(self):
        s = self.session()
        s.greet()
        s.b.command("trigger_now")
        s.arrive(State.TASK_RESPONSE)
        s.b.command("end")
        self.assertEqual((s.b.state, s.b.outcomes[0], s.b.allowed()), (State.ENDED, "aborted", []))
        with self.assertRaises(CommandRejected):
            s.b.command("task_success")

    def test_after_a_restart_progress_comes_back_from_the_log(self):
        s = self.session(personal=True)
        s.b.command("start")
        s.arrive(State.AWAITING_NAME)
        s.b.command("confirm_name", name="Alex", compliment="")
        s.run_until(State.RETURNING)
        s.come_home()
        s.b.command("trigger_now")
        s.arrive(State.TASK_RESPONSE)
        s.b.command("task_success")
        s.run_until(State.RETURNING)
        s.come_home()
        s.b.command("trigger_now")                          # the panel dies while task 2 is under way

        again = self.session(personal=True)
        again.b.restore(**progress_from_events(s.events, len(ORDER)))
        self.assertEqual((again.b.name, again.b.outcomes[:2], again.b.task_index), ("Alex", ["success", "aborted"], 2))
        self.assertEqual(sorted(again.b.allowed()), ["confirm_name", "end", "set_home_here"])
        again.b.command("set_home_here")
        self.assertIs(again.b.state, State.IDLE)
        self.assertEqual(again.b.snapshot()["timer"]["remaining_s"], CONFIG.task_interval_s)


class TestExperimentConfig(unittest.TestCase):
    def test_default_orders_form_a_balanced_latin_square(self):
        orders = CONFIG.orders
        for position in zip(*orders):                       # every task once in every position
            self.assertEqual(sorted(position), sorted(CONFIG.tasks))
        follows = [(order[i], order[i + 1]) for order in orders for i in range(len(order) - 1)]
        self.assertEqual(len(set(follows)), len(follows))   # every task follows every other task exactly once

    def test_mistakes_in_the_settings_are_reported_not_raised(self):
        config, problems = load_experiment_config({
            "timings": {"task_interval_s": 0}, "lines": {"thanks": "Thanks {nmae}"},
            "orders": [["letter", "letter", "head_pat", "foot_button"]]})
        self.assertEqual(len(problems), 3, problems)
        self.assertEqual(config.task_interval_s, 180)       # the defaults stand in for broken settings
        self.assertEqual(load_experiment_config({"timings": {"task_interval_s": 20}})[0].standard_timings, False)


if __name__ == "__main__":
    unittest.main()


class NudgeAndGoHomeTest(unittest.TestCase):
    """At the participant the researcher may nudge her closer and send her home; the way home stays intact."""

    def at_participant(self):
        s = Session()
        self.addCleanup(s.tearDown)
        s.b.command("start")
        s.b.command("start_now")                 # the 120 s wait is skipped
        s.arrive(State.RETURNING)                # greeted, now driving home
        s.come_home()
        s.b.command("trigger_now")
        s.arrive(State.TASK_ACTIVE)
        return s

    def test_can_be_nudged_at_the_participant_but_not_at_home_or_while_leading(self):
        s = self.at_participant()
        self.assertTrue(s.b.snapshot()["nudge"])
        self.assertIn("go_home", s.b.allowed())
        s.b.leading = True
        self.assertFalse(s.b.snapshot()["nudge"])
        s.b.leading = False
        s.b.at_home = True
        self.assertFalse(s.b.snapshot()["nudge"])
        self.assertNotIn("go_home", s.b.allowed())

    def test_go_home_aborts_the_task_and_drives_back(self):
        s = self.at_participant()
        returns = s.nav.returns
        s.b.command("go_home")
        self.assertIs(s.b.state, State.RETURNING)
        self.assertEqual((s.b.outcomes[0], s.nav.returns), ("aborted", returns + 1))
        self.assertFalse(s.b.snapshot()["nudge"])
        s.come_home()
        self.assertEqual(s.b.task_index, 1)

    def test_go_home_is_refused_at_home(self):
        s = Session()
        self.addCleanup(s.tearDown)
        with self.assertRaises(CommandRejected):
            s.b.command("go_home")


class NoNameGivenTest(unittest.TestCase):
    """A participant who will not say their name: she carries on non-personalised, and the condition stays B."""

    def test_no_name_greets_without_name_or_compliment_and_stays_b(self):
        s = Session(personal=True)
        self.addCleanup(s.tearDown)
        s.b.command("start")
        s.b.command("start_now")
        s.arrive(State.AWAITING_NAME)
        self.assertIn("no_name", s.b.allowed())
        s.b.command("no_name")
        s.run_until(State.RETURNING)
        self.assertEqual(s.voice.said[1:], ["Nice to meet you. I will be over in the corner doing my own tasks while you work."])
        snap = s.b.snapshot()
        self.assertEqual((snap["condition"], snap["name_refused"], snap["personal"]), ("B", True, False))
        self.assertNotIn("confirm_name", s.b.allowed())
        self.assertNotIn("no_name", s.b.allowed())

    def test_later_lines_have_no_name(self):
        s = Session(personal=True)
        self.addCleanup(s.tearDown)
        s.b.command("start")
        s.b.command("start_now")
        s.arrive(State.AWAITING_NAME)
        s.b.command("no_name")
        s.run_until(State.RETURNING)
        s.come_home()
        s.b.command("trigger_now")
        s.arrive(State.TASK_ACTIVE)
        s.b.command("task_success")
        s.run_until(State.RETURNING)
        self.assertIn("Thank you for your help!", s.voice.said)
        self.assertTrue(all("{name}" not in line and "Alex" not in line for line in s.voice.said))

    def test_the_refusal_survives_a_restart(self):
        events = [{"type": "exp_name", "name": "", "compliment": "", "refused": True}]
        progress = progress_from_events(events, 4)
        self.assertTrue(progress["refused"])
        s = Session(personal=True)
        self.addCleanup(s.tearDown)
        s.b.restore(**progress)
        self.assertEqual((s.b.snapshot()["condition"], s.b.personal, s.b.name_refused), ("B", False, True))


class ApproachDistanceSettingTest(unittest.TestCase):
    def test_defaults_and_overrides(self):
        config, problems = load_experiment_config()
        self.assertEqual((config.stop_distance_m, config.backup_distance_m, problems), (0.8, 0.5, []))
        config, problems = load_experiment_config({"approach": {"stop_distance_m": 1.0}})
        self.assertEqual((config.stop_distance_m, config.backup_distance_m, problems), (1.0, 0.5, []))

    def test_backing_off_must_start_closer_than_the_stop_distance(self):
        _, problems = load_experiment_config({"approach": {"backup_distance_m": 0.9}})
        self.assertEqual(len(problems), 1)
        self.assertIn("backup_distance_m", problems[0])


class ManualDriveWhilePausedTest(unittest.TestCase):
    """Joystick drive during a pause must reach odometry and the breadcrumb trail, and only during a pause."""

    def _runner(self, state):
        import threading
        from misty_app.study.experiment import ExperimentRunner
        calls = []
        exp = SimpleNamespace(
            thread=object(), lock=threading.Lock(), snapshot={"state": state},
            robot=SimpleNamespace(odometry=SimpleNamespace(note_drive=lambda l, a: calls.append(("drive", l, a)))),
            behaviour=SimpleNamespace(navigator=SimpleNamespace(record=lambda: calls.append(("record",)))))
        runner = ExperimentRunner()
        runner.exp = exp
        return runner, calls

    def test_paused_drive_is_tracked(self):
        runner, calls = self._runner(State.PAUSED.value)
        runner.experiment_manual_drive(-15, None)
        self.assertEqual(calls, [("drive", -15, 0.0), ("record",)])

    def test_tracked_while_nudging_at_the_participant(self):
        runner, calls = self._runner(State.TASK_ACTIVE.value)
        runner.exp.snapshot["nudge"] = True
        runner.experiment_manual_drive(15, 0)
        self.assertEqual(calls, [("drive", 15, 0), ("record",)])

    def test_ignored_while_she_drives_herself(self):
        runner, calls = self._runner(State.RETURNING.value)
        runner.experiment_manual_drive(15, 0)
        self.assertEqual(calls, [])


class ProxyFilterTest(unittest.TestCase):
    """The 30 cm front stop must not be armed by joystick driving during the override, but the bumpers must."""

    def drive(self, drive_ok):
        import json
        from misty_app.study.cues import CueRunner
        fake = SimpleNamespace(sess=True, last_drive=-1e9, last_forward_drive=-1e9, volume=None,
                               cap_drive=lambda d: d, experiment_manual_drive=lambda l, a: None,
                               experiment_drive_ok=lambda: drive_ok)
        CueRunner.proxy_filter(fake, "drive/time", json.dumps({"LinearVelocity": 15, "AngularVelocity": 0}).encode())
        return fake

    def test_override_arms_bumpers_only(self):
        fake = self.drive(True)
        self.assertGreater(fake.last_drive, 0)
        self.assertLess(fake.last_forward_drive, 0)

    def test_normal_forward_drive_arms_both(self):
        fake = self.drive(False)
        self.assertGreater(fake.last_forward_drive, 0)
