"""Runs the experiment protocol inside the panel process.

`ExperimentRunner` is mixed into `Study`. For a session that uses the experiment protocol
it builds the robot stack, ticks the state machine on its own thread, hands it the
researcher's commands and the sensor presses, and logs what it does to the session.

Locking: a `LiveExperiment.lock` guards the state machine. It may be held while taking
`Study.lock` (logging), never the other way round. Other threads therefore reach the
state machine through the inbox or the published snapshot.
"""
import dataclasses
import json
import os
import queue
import threading
import time

import requests

from misty_app.behaviours.experiment import CommandRejected, ExperimentBehaviour, State, progress_from_events
from misty_app.behaviours.experiment_config import load_experiment_config, order_problem
from misty_app.behaviours.idle import VARIANTS as IDLE_VARIANTS
from misty_app.behaviours.navigator import HomeNavigator
from misty_app.behaviours.participant_approach import ParticipantApproach
from misty_app.config import OLLAMA_HOST, OLLAMA_MODEL, StreamConfig, load_knobs
from misty_app.perception import vision_llm
from misty_app.robot import MistyRobot
from misty_app.robot.connection import best_effort
from .common import pick
from .errors import HttpError

TICK_S = 0.1
COMMANDS_WITH_ARGUMENTS = {"confirm_name": ("name", "compliment"), "say_again": ("index",)}


class LiveExperiment:
    """One session's experiment: the robot stack, the state machine and the thread that ticks it."""

    def __init__(self, robot, perceptor, behaviour):
        self.robot, self.perceptor, self.behaviour = robot, perceptor, behaviour
        self.lock = threading.Lock()
        self.inbox = queue.SimpleQueue()   # ("sensor", sensor, part) and ("pause", reason) from other threads
        self.snapshot = behaviour.snapshot()
        self.thread = None
        self.starting = False              # the camera stream and sensors are still coming up
        self.start_requested_at = None
        self.error = None

    def open(self):
        self.robot.odometry.start()
        self.perceptor.start()

    def close(self):
        best_effort("stop face tracking", self.perceptor.stop)
        self.robot.events.close()


class ExperimentRunner:

    # ------------------------------------------------------------------ called by the panel

    def experiment_state(self):
        """What the dashboard shows, or None when this session has no experiment."""
        exp = self.exp
        if not exp:
            return None
        allowed = ["end"] if exp.starting else exp.snapshot["allowed"]
        return {**exp.snapshot, "allowed": allowed, "starting": exp.starting, "error": exp.error}

    def experiment_command(self, body):
        exp = self.exp
        if not exp:
            raise HttpError(409, "this session does not run the experiment protocol")
        name = body.get("command")
        if name == "start":
            return self._exp_start(exp)
        if name == "end":
            return self.end_session()
        if not isinstance(name, str) or not hasattr(ExperimentBehaviour, "_cmd_" + name):
            raise HttpError(400, f"unknown command {name!r}")
        arguments = {key: body[key] for key in COMMANDS_WITH_ARGUMENTS.get(name, ()) if key in body}
        previous = exp.snapshot.get("state")
        try:
            self._exp_call(exp, lambda behaviour: behaviour.command(name, **arguments))
        except CommandRejected as error:
            raise HttpError(409, str(error), state=exp.snapshot["state"], allowed=exp.snapshot["allowed"])
        self._sync_puzzle_pause(previous, exp.snapshot.get("state"))
        if name == "start_task_timer":
            self._exp_mark_work_started()
        return {"ok": True, "state": exp.snapshot["state"]}

    def experiment_busy(self):
        """The name that locks manual motion while Misty is acting by herself, else None."""
        exp = self.exp
        if not exp or not exp.thread or exp.snapshot["state"] in (State.PAUSED, State.ENDED):
            return None
        return "experiment"

    def experiment_live(self) -> bool:
        """True while the experiment holds Misty's camera stream and event sockets."""
        return bool(self.exp and self.exp.thread)

    def pause_experiment(self):
        """STOP hook."""
        if self.experiment_live():
            previous = self.exp.snapshot.get("state")
            self._exp_call(self.exp, lambda behaviour: behaviour.pause("STOP pressed"))
            self._sync_puzzle_pause(previous, self.exp.snapshot.get("state"))

    def experiment_drive_ok(self) -> bool:
        """True while the researcher may drive Misty by hand: the experiment is paused, or she stands next to the participant."""
        if not self.experiment_live():
            return False
        snap = self.exp.snapshot
        return snap.get("state") == State.PAUSED.value or bool(snap.get("nudge"))

    def experiment_manual_drive(self, linear, angular):
        """Joystick drive during the override: keep odometry's sign guards right and drop breadcrumbs, so the way home still holds."""
        exp = self.exp
        if not self.experiment_drive_ok():
            return
        linear = linear if isinstance(linear, (int, float)) else 0.0
        angular = angular if isinstance(angular, (int, float)) else 0.0
        with exp.lock:
            exp.robot.odometry.note_drive(linear, angular)
            exp.behaviour.navigator.record()

    def _sync_puzzle_pause(self, previous, current):
        if previous != State.PAUSED.value and current == State.PAUSED.value:
            if not self.puzzle_paused and not self.puzzle_ended:
                self.puzzle_action("pause")
        elif previous == State.PAUSED.value and current != State.PAUSED.value:
            if self.puzzle_paused and not self.puzzle_ended:
                self.puzzle_action("resume")

    def experiment_config_report(self):
        """The resolved settings and what is wrong with them, for the Setup editor."""
        config, problems = load_experiment_config(self.load_cfg().get("experiment"))
        return {"config": config.raw, "problems": problems}

    def experiment_checks(self, put):
        """Pre-flight items for an experiment session."""
        config, problems = load_experiment_config(self.load_cfg().get("experiment"))
        problems = problems + self._exp_missing_assets(config)
        if not config.standard_timings:
            problems.append(f"timings are {config.task_interval_s:g} s and {config.response_window_s:g} s, "
                            "not the standard 180 s and 30 s")
        put("experiment", not problems, "; ".join(problems) or "settings valid, standard timings")
        put("odometry", *self._exp_odometry_check())
        put("vision_model", *_vision_model_check())

    # ------------------------------------------------------------------ session lifecycle, called by Study

    def _exp_session_fields(self, body):
        """Validate the experiment part of a session-start request. Returns (fields for meta.json, config)."""
        config, problems = load_experiment_config(self.load_cfg().get("experiment"))
        if problems:
            raise HttpError(400, "experiment settings: " + "; ".join(problems))
        order = body.get("task_order")
        if problem := order_problem(order, config):
            raise HttpError(400, problem)
        variant = body.get("idle_variant") or config.default_idle_variant
        if variant not in IDLE_VARIANTS:
            raise HttpError(400, f"idle_variant must be one of {', '.join(IDLE_VARIANTS)}")
        if body.get("timeline"):
            raise HttpError(400, "an experiment session cannot also run a timeline")
        return {"protocol": "experiment", "task_order": order, "idle_variant": variant}, config

    def _exp_prepare(self, config):
        """Called once the session is open. The settings are logged so the session keeps what it ran with."""
        self.ev("exp_config", config=config.raw)
        self.exp = self._exp_build(config)

    def _exp_resume(self, past):
        """Called when a session is resumed after a panel restart."""
        logged = next((e["config"] for e in reversed(past) if e["type"] == "exp_config"), None)
        if self.sess.get("protocol") != "experiment" or logged is None:
            return
        self.exp = exp = self._exp_build(load_experiment_config(logged)[0])
        if any(e["type"] == "exp_start" for e in past):
            progress = progress_from_events(past, len(self.sess["task_order"]))
            self._exp_call(exp, lambda behaviour: behaviour.restore(**progress))
            self._exp_launch(exp, first_command=None)

    def _exp_finish(self):
        """End the experiment, if there is one: Misty stops and the robot stack is closed."""
        exp, self.exp = self.exp, None
        if not exp:
            return
        self._exp_call(exp, lambda behaviour: behaviour.end())
        if exp.thread:
            exp.thread.join(5)  # the loop closes the stack on its way out
        else:
            exp.close()

    # ------------------------------------------------------------------ called from other Study threads

    def _exp_post(self, *item):
        """Queue a sensor press or a pause request for the experiment thread."""
        if self.exp:
            self.exp.inbox.put(item)

    # ------------------------------------------------------------------ internals

    def _exp_build(self, config) -> LiveExperiment:
        session = self.sess
        robot = MistyRobot(self.ip)
        robot.base.on_motion = lambda driving, base=robot.base: self._exp_note_motion(driving, base.linear)
        knobs = load_knobs(self.data)
        perceptor = _make_perceptor(robot, self.ip, knobs)
        navigator = HomeNavigator(robot.base, robot.odometry, config.nav)
        # The experiment stops closer than the shared knobs say; only the approach gets the narrower band.
        band = dataclasses.replace(knobs, STOP_DISTANCE=config.stop_distance_m, BACKUP_DISTANCE=config.backup_distance_m,
                                   SLOW_DISTANCE=max(knobs.SLOW_DISTANCE, config.stop_distance_m + 0.3))
        approach = ParticipantApproach(robot, perceptor, navigator, band, config.find_timeout_s)
        behaviour = ExperimentBehaviour(
            robot, approach, navigator, perceptor, vision_llm, config,
            order=session["task_order"], personal=session["personal"], idle_variant=session["idle_variant"],
            name=session["participant_name"], seed=session["id"], log=self.ev, on_name=self._exp_store_name)
        return LiveExperiment(robot, perceptor, behaviour)

    def _exp_start(self, exp):
        if self.running():
            raise HttpError(409, f"{self.running()} is running; stop it first")
        with exp.lock:
            if exp.thread:
                raise HttpError(409, "the experiment has already been started")
            exp.start_requested_at = time.monotonic()
            exp.behaviour.approach_delay.start(120)
            exp.snapshot = exp.behaviour.snapshot()
        self.start_puzzle()
        self._exp_launch(exp, first_command="start")
        return {"ok": True, "state": exp.snapshot["state"]}

    def _exp_launch(self, exp, first_command):
        exp.starting, exp.error = True, None
        exp.thread = threading.Thread(target=self._exp_run, args=(exp, first_command), name="experiment", daemon=True)
        exp.thread.start()

    def _exp_run(self, exp, first_command):
        try:
            exp.open()
        except Exception as error:
            exp.close()
            exp.error, exp.starting, exp.thread = f"could not start: {error}", False, None
            self.ev("exp_error", detail=str(error))
            return
        deadline = time.monotonic() + 3.0
        while exp.robot.odometry.age() > 1.0 and time.monotonic() < deadline:
            if exp.behaviour.state is State.ENDED:
                exp.close()
                return
            time.sleep(0.05)
        exp.starting = False
        behaviour = exp.behaviour
        if first_command and behaviour.state is State.READY:
            delay_s = max(0.0, 120.0 - (time.monotonic() - exp.start_requested_at)) if first_command == "start" else None
            self._exp_call(exp, lambda b: b.command(first_command, **({"delay_s": delay_s} if delay_s is not None else {})))
        while behaviour.state is not State.ENDED:
            self._exp_tick(exp)
            time.sleep(TICK_S)
        exp.close()

    def _exp_tick(self, exp):
        with exp.lock:
            behaviour = exp.behaviour
            previous = behaviour.state.value
            try:
                while not exp.inbox.empty():
                    kind, *details = exp.inbox.get()
                    if kind == "sensor":
                        behaviour.on_sensor(*details)
                    else:
                        behaviour.pause(*details)
                behaviour.tick()
            except Exception as error:  # a bug or a lost robot must stop her, not the panel
                self.plog(f"[experiment] {type(error).__name__}: {error}")
                behaviour.pause(f"internal error: {error}")
            exp.snapshot = behaviour.snapshot()
            current = behaviour.state.value
        self._sync_puzzle_pause(previous, current)

    def _exp_call(self, exp, action):
        with exp.lock:
            previous = exp.behaviour.state.value
            try:
                action(exp.behaviour)
            finally:
                exp.snapshot = exp.behaviour.snapshot()
            current = exp.behaviour.state.value
        self._sync_puzzle_pause(previous, current)

    def _exp_note_motion(self, driving, linear=0.0):
        """Arm bump safety while she drives, and front-obstacle safety only while she drives forward."""
        now = time.monotonic()
        self.last_drive = now if driving else -1e9
        self.last_forward_drive = now if (driving and linear > 0) else -1e9

    def _exp_store_name(self, name):
        with self.lock:
            self.sess["participant_name"] = name
            (self.dir / "meta.json").write_text(json.dumps(self.sess, indent=2))

    def _exp_mark_work_started(self):
        """Starting the task timer is when the participant starts working: it starts the session's puzzle clock."""
        with self.lock:
            already = self.p0 is not None
        if not already:
            self.milestone(self.settings()["milestones"][0])

    def _exp_missing_assets(self, config):
        """Eye images and sound clips named in the settings that are not on the robot."""
        wanted = {"images": [config.idle.sleeping_eyes, config.off_duty_eyes],
                  "audio": list(config.idle.sleeping_sounds)}
        missing = []
        for kind, names in wanted.items():
            ok, _, response = self._robot("GET", f"{kind}/list", timeout=2)
            try:
                on_robot = {str(item["name"]).lower() for item in response.json()["result"]} if ok else None
            except (ValueError, KeyError, TypeError):
                on_robot = None
            if on_robot is None:
                missing.append(f"could not read Misty's {kind} list")
            else:
                missing += [f"{name} is not on Misty" for name in names if name.lower() not in on_robot]
        return missing

    def _exp_odometry_check(self):
        """Do the IMU and the wheel encoders report in the form `robot/odometry.py` reads?"""
        import websocket
        wanted = {"IMU": "yaw", "DriveEncoders": "leftVelocity"}
        seen = set()
        try:
            socket = websocket.create_connection(f"ws://{self.ip}/pubsub", timeout=2)
            for event_type in wanted:
                socket.send(json.dumps({"Operation": "subscribe", "Type": event_type, "DebounceMs": 100,
                                        "EventName": event_type, "Message": ""}))
            deadline = time.monotonic() + 3
            while seen != set(wanted) and time.monotonic() < deadline:
                event = json.loads(socket.recv())
                payload = event.get("message")
                if isinstance(payload, dict) and pick(payload, wanted.get(event.get("eventName"), "")) is not None:
                    seen.add(event["eventName"])
            socket.close()
        except Exception as error:
            return False, str(error) or type(error).__name__
        missing = sorted(set(wanted) - seen)
        return not missing, f"no usable {' or '.join(missing)} events" if missing else "IMU and wheel encoders reporting"


def _make_perceptor(robot, misty_ip, knobs):
    """PC face tracking on Misty's camera stream, or her own face detection with MISTY_EXPERIMENT_PERCEPTOR=onboard."""
    if os.getenv("MISTY_EXPERIMENT_PERCEPTOR") == "onboard":
        from misty_app.perception.onboard_face import OnboardFacePerceptor
        return OnboardFacePerceptor(robot, knobs)
    from misty_app.perception.pc_vision import PcFacePerceptor  # heavy imports (OpenCV), only when needed
    from misty_app.perception.pc_vision.sources import MistyRtspSource
    stream = StreamConfig()
    return PcFacePerceptor(MistyRtspSource(robot.camera, misty_ip, stream), stream, knobs)


def _vision_model_check():
    """Is the model that suggests the compliment available?"""
    try:
        models = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=2).json().get("models", [])
    except (requests.RequestException, ValueError):
        return False, f"Ollama is not answering at {OLLAMA_HOST}; the compliment would have to be typed by hand"
    found = any(str(model.get("name", "")).startswith(OLLAMA_MODEL) for model in models)
    return found, f"{OLLAMA_MODEL} is ready" if found else f"{OLLAMA_MODEL} has not been pulled"
