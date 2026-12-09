"""The experiment protocol as a state machine.

    READY -> FINDING/APPROACHING -> GREETING (-> AWAITING_NAME -> GREETING) -> RETURNING -> IDLE
    IDLE -> APPROACHING -> TASK_ASK -> TASK_ACTIVE -> (TASK_THANKS) -> RETURNING -> IDLE

One instance runs one session. It owns no HTTP and no loop: the caller calls `tick()`
about ten times a second, passes researcher commands to `command()` and sensor presses
to `on_sensor()`, and shows `snapshot()` on the dashboard. All of those must be called
from one thread at a time.
"""
import threading
import time
from enum import StrEnum

from misty_app.robot.connection import best_effort
from misty_app.robot.eyes import Expression
from .idle import ARMS_AT_REST, HEAD_DOWN_PITCH, IdleAnimator
from .lines import format_say
from .navigator import NavStatus
from .participant_approach import ApproachStatus

HEAD_PARTS = {"head_front", "head_back", "head_left", "head_right", "scruff"}
LOOK_UP_PITCH = -30  # at her spot, towards a participant standing over her


class State(StrEnum):
    READY = "READY"
    WAITING = "WAITING"
    FINDING = "FINDING"
    APPROACHING = "APPROACHING"
    GREETING = "GREETING"
    AWAITING_NAME = "AWAITING_NAME"
    RETURNING = "RETURNING"
    IDLE = "IDLE"
    TASK_ASK = "TASK_ASK"
    TASK_RESPONSE = "TASK_RESPONSE"
    TASK_ACTIVE = "TASK_ACTIVE"
    TASK_THANKS = "TASK_THANKS"
    PAUSED = "PAUSED"
    ENDED = "ENDED"


APPROACH_STATES = (State.FINDING, State.APPROACHING)
TASK_STATES = (State.TASK_ASK, State.TASK_RESPONSE, State.TASK_ACTIVE)
# Standing next to the participant: the researcher may nudge her with the joystick.
NUDGE_STATES = (State.GREETING, State.AWAITING_NAME, State.TASK_ASK, State.TASK_RESPONSE, State.TASK_ACTIVE, State.TASK_THANKS)


class CommandRejected(Exception):
    """The researcher's command is not allowed in the current state."""


class Timer:
    """A countdown that can be paused. `remaining` is None while it is not set."""

    def __init__(self, clock):
        self._clock = clock
        self.total = None
        self._ends_at = None   # while running
        self._left = None      # while paused

    def start(self, seconds):
        self.total, self._ends_at, self._left = seconds, self._clock() + seconds, None

    def clear(self):
        self.total = self._ends_at = self._left = None

    def pause(self):
        if self._ends_at is not None:
            self._left, self._ends_at = self.remaining, None

    def resume(self):
        if self._left is not None:
            self._ends_at, self._left = self._clock() + self._left, None

    @property
    def remaining(self):
        return self._left if self._ends_at is None else max(0.0, self._ends_at - self._clock())

    @property
    def running(self):
        return self._ends_at is not None

    @property
    def elapsed(self):
        return self.running and self._clock() >= self._ends_at


class Performance:
    """Runs speech and gestures off the calling thread, so `tick()` never waits for Misty to finish talking."""

    def __init__(self):
        self._cancel = threading.Event()
        self._thread = None

    def start(self, act):
        """`act(cancel)` runs on a worker thread and should return soon after `cancel` is set."""
        self.cancel()
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=act, args=(self._cancel,), name="experiment-speech", daemon=True)
        self._thread.start()

    def cancel(self):
        self._cancel.set()

    @property
    def done(self):
        return self._thread is None or not self._thread.is_alive()


class ExperimentBehaviour:
    def __init__(self, robot, approach, navigator, perceptor, vision, config, *, order, personal, idle_variant,
                 name="", seed=None, log=None, on_name=None, clock=time.monotonic):
        self.robot, self.approach, self.navigator = robot, approach, navigator
        self.perceptor, self.vision, self.config = perceptor, vision, config
        self.order, self.personal, self.idle_variant = list(order), personal, idle_variant
        self.condition = "B" if personal else "A"   # as assigned: stays B when the participant gives no name
        self.name_refused = False
        self.log = log or (lambda type_, **fields: None)
        self.on_name = on_name or (lambda name: None)
        self.idle = IdleAnimator(robot, idle_variant, config.idle, seed)
        self.interval, self.response, self.approach_delay = Timer(clock), Timer(clock), Timer(clock)

        self.state = State.READY
        self.name = name
        self.compliment = ""              # the detail the researcher confirmed, e.g. "blue shirt"
        self.compliment_suggestion = ""   # what the vision model saw, offered to the researcher
        self.task_index = 0
        self.outcomes = [None] * len(self.order)
        self.timer_started = False        # the researcher has started the first interval
        self.at_home = True
        self.leading = False              # driving home with the participant following
        self.last_line = ""
        self.said = []                    # [{"key", "text"}]: each different line she has said, oldest first
        self.pause_reason = None

        self._trip = None                 # "greeting" or "task" while she is away from her spot
        self._begin = lambda: None        # (re)starts what the current state does; run again on resume
        self._speech = Performance()
        self._repeat = Performance()      # a line said again on request, outside the protocol's own speech
        self._after_speech = None         # what happens when she has finished speaking
        self._early_outcome = None        # an outcome that arrived while she was still asking
        self._paused_from = None          # (state, begin) to go back to on resume
        self._looked_at_participant = False
        self._tick_by_state = {
            State.WAITING: self._tick_waiting, State.FINDING: self._tick_approach, State.APPROACHING: self._tick_approach,
            State.RETURNING: self._tick_returning, State.IDLE: self._tick_idle,
            State.TASK_RESPONSE: self._tick_response, State.TASK_ACTIVE: self._tick_active,
        }

    # ------------------------------------------------------------------ public

    def tick(self):
        if self._after_speech:
            if self._speech.done:
                then, self._after_speech = self._after_speech, None
                then()
            return
        self._tick_by_state.get(self.state, lambda: None)()

    def command(self, command, /, **arguments):
        """Apply a researcher command, or raise CommandRejected. Every attempt is logged first."""
        accepted = command in self.allowed()
        self.log("exp_cmd", command=command, accepted=accepted, state=self.state.value, arguments=arguments or None)
        if not accepted:
            raise CommandRejected(f"{command} is not possible while {self.state.value}")
        getattr(self, "_cmd_" + command)(**arguments)

    def allowed(self) -> list[str]:
        state = self.state
        if state is State.READY:
            return ["start", "end"] + (["confirm_name"] if self.personal else [])
        if state is State.ENDED:
            return []
        commands = ["end"]
        if self.personal:
            commands.append("confirm_name")
        if self.said and self._after_speech is None:  # never over her own protocol speech
            commands.append("say_again")
        if not self.at_home and (state in NUDGE_STATES or (state is State.PAUSED and self._paused_from)):
            commands.append("go_home")
        if state is State.AWAITING_NAME:
            commands.append("no_name")
        if state is State.PAUSED:
            paused_state = self._paused_from[0] if self._paused_from else None
            if paused_state:
                commands.append("resume")
            if paused_state in APPROACH_STATES:
                commands.append("mark_arrived")
            if paused_state in (None, State.RETURNING, State.IDLE):
                commands.append("set_home_here")
        elif state is State.WAITING:
            commands.append("start_now")
        elif state is State.IDLE and self.tasks_left:
            commands.append("trigger_now")
            if not self.timer_started:
                commands.append("start_task_timer")
        elif state in TASK_STATES:
            commands += ["task_success", "task_reject"]
        return commands

    def on_sensor(self, sensor, part):
        """A bumper or touch sensor was pressed. Completes the current task if that is what it asks for."""
        if self.state not in TASK_STATES:
            return
        wanted = self.task.completion
        pressed_bumper = wanted == "bump" and sensor == "bump"
        patted_at_home = wanted == "head_touch" and sensor == "touch" and part in HEAD_PARTS and self.at_home
        if pressed_bumper or patted_at_home:
            self._finish_task("success", f"sensor:{sensor}:{part}")

    def pause(self, reason):
        """Stop everything and wait for the researcher. Timers freeze."""
        if self.state in (State.READY, State.PAUSED, State.ENDED):
            return
        if reason.startswith("safety") and self.state in APPROACH_STATES and self.approach.near_participant():
            self.approach.mark_arrived("obstacle")  # what stopped her is the participant: she has arrived
            return self._arrived()
        self._halt()
        self.interval.pause()
        self.response.pause()
        self.approach_delay.pause()
        self._paused_from = (self.state, self._begin)
        self.pause_reason = reason
        self._enter(State.PAUSED, reason=reason)

    def end(self):
        """Stop where she is, look off duty, and accept nothing more."""
        if self.state is State.ENDED:
            return
        self._halt()
        self.interval.clear()
        self.response.clear()
        if self._trip == "task" and self.outcomes[self.task_index] is None:
            self.outcomes[self.task_index] = "aborted"
            self._log_task("outcome", outcome="aborted")
        self._look_off_duty()
        self._enter(State.ENDED, reason="end")
        self.log("exp_end", outcomes=self.outcomes)

    def restore(self, *, name, outcomes, timer_started, interrupted, refused=False):
        """Continue a session after the panel restarted. Home is unknown until the researcher sets it."""
        self.name, self.outcomes, self.timer_started = name, list(outcomes), timer_started
        if refused:
            self._drop_personalisation()
        if interrupted is not None:  # the task that was running when the panel went down
            self.outcomes[interrupted] = "aborted"
            self.log("exp_task", task=self.order[interrupted], position=interrupted + 1, phase="outcome", outcome="aborted")
        self.task_index = sum(outcome is not None for outcome in self.outcomes)
        self.pause_reason = "restarted: put Misty on her spot, then press Set home here"
        self._paused_from = None
        self._enter(State.PAUSED, reason="restarted")

    def snapshot(self) -> dict:
        timer = None
        for kind, countdown in (("approach_delay", self.approach_delay), ("interval", self.interval), ("response", self.response)):
            if countdown.remaining is not None:
                timer = {"kind": kind, "total_s": countdown.total, "remaining_s": round(countdown.remaining, 2),
                         "running": countdown.running}
        return {
            "state": self.state.value,
            "paused": self.pause_reason if self.state is State.PAUSED else None,
            "condition": self.condition,
            "personal": self.personal,
            "name_refused": self.name_refused,
            "participant_name": self.name,
            "compliment": self.compliment,
            "compliment_suggestion": self.compliment_suggestion,
            "idle_variant": self.idle_variant,
            "tasks": [{"id": task_id, "label": self.config.tasks[task_id].label, "outcome": outcome}
                      for task_id, outcome in zip(self.order, self.outcomes)],
            "task_index": self.task_index,
            "on_task": self._trip == "task",
            "timer": timer,
            "timer_started": self.timer_started,
            "leading": self.leading,
            "at_home": self.at_home,
            "nudge": self.can_nudge,
            "last_line": self.last_line,
            "repeat_text": self._repeat_target()[1] if self.said else "",
            "said": [line["text"] for line in self.said],
            "allowed": self.allowed(),
        }

    @property
    def task(self):
        return self.config.tasks[self.order[self.task_index]]

    @property
    def can_nudge(self) -> bool:
        return self.state in NUDGE_STATES and not self.at_home and not self.leading

    @property
    def tasks_left(self) -> bool:
        return self.task_index < len(self.order)

    # ------------------------------------------------------------------ commands

    def _cmd_start(self, delay_s=120):
        self.navigator.set_home()
        self.log("exp_start", order=self.order, condition="B" if self.personal else "A", idle_variant=self.idle_variant)
        self._trip = "greeting"
        self._log_task("triggered")
        self.approach_delay.start(max(0, float(delay_s)))
        self._enter(State.WAITING, reason="start")

    def _tick_waiting(self):
        if self.approach_delay.elapsed:
            self.approach_delay.clear()
            self._enter(State.FINDING, self.approach.start, "wait complete")

    def _cmd_start_now(self):
        self.approach_delay.clear()
        self._enter(State.FINDING, self.approach.start, "started early")

    def _cmd_confirm_name(self, name="", compliment=None):
        self.name = str(name).strip()[:60]
        self.on_name(self.name)
        if compliment is not None:
            self.compliment = str(compliment).strip()[:60]
        if self.state is not State.AWAITING_NAME:  # set before the start, or a later correction of the name
            return self.log("exp_name", name=self.name, compliment=self.compliment)
        self.log("exp_name", name=self.name, compliment=self.compliment, suggested=self.compliment_suggestion)
        lines = ["greeting_b_ack"] + (["compliment"] if self.compliment else [])
        self._speak(State.GREETING, lines, then=self._go_home)

    def _cmd_no_name(self):
        """The participant would not say their name: carry on as the non-personalised version, with the condition still B."""
        self._drop_personalisation()
        self.on_name("")
        self.log("exp_name", name="", compliment="", refused=True)
        self._speak(State.GREETING, ["greeting_b_ack"], then=self._go_home)

    def _drop_personalisation(self):
        self.personal, self.name_refused = False, True
        self.name = self.compliment = ""

    def _cmd_start_task_timer(self):
        self.timer_started = True
        self.interval.start(self.config.task_interval_s)

    def _cmd_trigger_now(self):
        self.timer_started = True
        self._trigger_task("manual")

    def _mark_task_started(self):
        self.response.clear()
        self._log_task("started")
        self._enter(State.TASK_ACTIVE, self._lead_home if self.task.follow_home else None, "started")

    def _cmd_task_success(self):
        self._finish_task("success", "manual")

    def _cmd_task_reject(self):
        self._finish_task("rejected", "manual")

    def _cmd_resume(self):
        (state, begin), self._paused_from = self._paused_from, None
        self.interval.resume()
        self.response.resume()
        self.approach_delay.resume()
        self._enter(state, begin, "resumed")

    def _cmd_mark_arrived(self):
        self._paused_from = None
        self.approach.mark_arrived("manual")
        self._arrived()

    def _cmd_set_home_here(self):
        self._paused_from = None
        self.navigator.set_home()
        self.interval.resume()
        self._arrive_home()

    def _cmd_go_home(self):
        """Drop what she is doing at the participant and drive back to her spot. An unfinished task counts as aborted."""
        self._halt()
        self._paused_from = None
        self.response.clear()
        self.interval.resume()
        self.approach_delay.clear()
        if self._trip == "task" and self.outcomes[self.task_index] is None:
            self.outcomes[self.task_index] = "aborted"
            self._log_task("outcome", outcome="aborted", source="go_home")
        self._go_home()

    def _cmd_say_again(self, index=None):
        """Repeat a line she has said, the last one by default, when the participant did not hear it."""
        if index is None:
            key, text = self._repeat_target()
        else:
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.said):
                raise CommandRejected(f"there is no line {index!r} to say again")
            line = self.said[index]
            key, text = line["key"], line["text"]

        def perform(cancel):
            self.log("exp_say", line=key, text=text, repeat=True)
            best_effort("say again", lambda: self.robot.voice.speak_and_wait(text, cancel))
        self._repeat.start(perform)

    def _repeat_target(self):
        """Return the exact text the default repeat action will say."""
        if self.state in TASK_STATES and self.task.repeat:
            key = self.task.repeat
            return key, self._line(key)
        if self.said:
            line = self.said[-1]
            return line["key"], line["text"]
        return "", ""

    def _cmd_end(self):
        self.end()

    # ------------------------------------------------------------------ going to the participant

    def _tick_approach(self):
        status = self.approach.step()
        if status is ApproachStatus.ARRIVED:
            return self._arrived()
        if status is ApproachStatus.NEEDS_OPERATOR:
            return self.pause("participant not found")
        self._relabel(State.FINDING if status is ApproachStatus.SEARCHING else State.APPROACHING)
        if status is ApproachStatus.DRIVING and self.personal and self._trip == "greeting":
            self._suggest_compliment()

    def _arrived(self):
        self.at_home = False
        self._log_task("arrived", arrival_mode=self.approach.arrival_mode)
        if self._trip == "greeting":
            self._greet()
        else:
            self._early_outcome = None
            self._speak(State.TASK_ASK, [self.task.ask], then=self._open_response_window)

    def _greet(self):
        best_effort("show joy", lambda: self.robot.eyes.set_expression(Expression.JOY))
        if self.personal:
            self._speak(State.GREETING, ["greeting_b_open"], then=lambda: self._enter(State.AWAITING_NAME),
                        wave=self.config.greeting_wave)
        else:
            self._speak(State.GREETING, ["greeting_a"], then=self._go_home, wave=self.config.greeting_wave)

    def _suggest_compliment(self):
        """Look at the participant once, off this thread, and offer the researcher a compliment to confirm."""
        if self._looked_at_participant:
            return
        self._looked_at_participant = True

        def look():
            try:
                detail = self.vision.describe_person(self.perceptor.capture_person_jpeg())
            except Exception as error:
                return print(f"No compliment suggestion: {error}")
            if detail != "clothes":  # the model's word for "nothing I am sure about"
                self.compliment_suggestion = detail
        threading.Thread(target=look, name="compliment-suggestion", daemon=True).start()

    # ------------------------------------------------------------------ going home and idling

    def _go_home(self):
        best_effort("restore eyes", lambda: self.robot.eyes.set_expression(Expression.IDLE))
        self._enter(State.RETURNING, self.navigator.start_return)

    def _tick_returning(self):
        status = self.navigator.step()
        if status is NavStatus.ARRIVED:
            self._arrive_home()
        elif status in (NavStatus.BLOCKED, NavStatus.LOST):
            self.pause("blocked on the way home" if status is NavStatus.BLOCKED else "lost track of her position")

    def _arrive_home(self):
        self.at_home = True
        self._log_task("home")
        if self._trip == "task":
            self.task_index += 1
        self._trip = None
        self._enter(State.IDLE, self.idle.start, "home")
        if self.timer_started and self.tasks_left and self.interval.remaining is None:
            self.interval.start(self.config.task_interval_s)

    def _tick_idle(self):
        if self.interval.elapsed:
            self._trigger_task("interval")

    # ------------------------------------------------------------------ one task

    def _trigger_task(self, by):
        self.interval.clear()
        self.idle.stop()
        self._trip = "task"
        self._log_task("triggered", by=by)
        self._enter(State.APPROACHING, self.approach.start, by)

    def _open_response_window(self):
        self._log_task("ask_end")
        early_outcome, self._early_outcome = self._early_outcome, None
        self._mark_task_started()
        if early_outcome:
            self._finish_task(*early_outcome)

    def _tick_response(self):
        if self.response.elapsed:
            self._finish_task("timeout")

    def _lead_home(self):
        """Tasks where the participant follows her: say so, then drive home slowly."""
        if self.at_home:
            return

        def start_driving():
            self.leading = True
            self.navigator.start_return(self.config.nav.lead_speed_scale)
        self._say(["follow_me"], then=start_driving)

    def _tick_active(self):
        if not self.leading:
            return
        status = self.navigator.step()
        if status is NavStatus.ARRIVED:
            self.leading, self.at_home = False, True
            self._log_task("led_home")
            best_effort("look up", lambda: self.robot.head.move(pitch=LOOK_UP_PITCH, duration=1.0))
        elif status in (NavStatus.BLOCKED, NavStatus.LOST):
            self.pause("blocked on the way home" if status is NavStatus.BLOCKED else "lost track of her position")

    def _finish_task(self, outcome, source=None):
        if self.state is State.TASK_ASK:  # let her finish the sentence first
            self._early_outcome = (outcome, source)
            return
        self.response.clear()
        self.outcomes[self.task_index] = outcome
        self._log_task("outcome", outcome=outcome, source=source)
        if self.leading:
            self.leading = False
            self.navigator.cancel()
        if outcome == "success":
            self._speak(State.TASK_THANKS, ["thanks"], then=self._after_task)
        else:
            self._after_task()

    def _after_task(self):
        if self.at_home:
            self._arrive_home()
        else:
            self._go_home()

    # ------------------------------------------------------------------ helpers

    def _enter(self, state, begin=None, reason=""):
        """Move to `state`. `begin` starts what the state does, and is run again when a pause is resumed."""
        if state in APPROACH_STATES:
            best_effort("open eyes before searching", lambda: self.robot.eyes.set_blinking(True))
            best_effort("show awake eyes before searching", lambda: self.robot.eyes.set_expression(Expression.IDLE))
        self._relabel(state, reason)
        self._begin = begin or (lambda: None)
        self._begin()

    def _relabel(self, state, reason=""):
        if state is not self.state:
            self.log("exp_state", **{"from": self.state.value, "to": state.value, "reason": reason})
            self.state = state

    def _speak(self, state, line_keys, then, wave=False):
        """Enter `state`, say the lines, then call `then`."""
        self._enter(state, lambda: self._say(line_keys, then, wave))

    def _say(self, line_keys, then, wave=False):
        def perform(cancel):
            if wave:
                best_effort("wave", lambda: self.robot.arms.wave(cancel))
            for key in line_keys:
                text = self._line(key)
                if cancel.is_set() or not text:
                    continue
                self.last_line = text
                self.said = [line for line in self.said if line["text"] != text] + [{"key": key, "text": text}]
                self.log("exp_say", line=key, text=text)
                best_effort(f"say {key}", lambda: self.robot.voice.speak_and_wait(text, cancel))
        self._after_speech = then
        self._speech.start(perform)

    def _line(self, key):
        text = self.config.lines[key].replace("{detail}", self.compliment)
        return format_say(text, self.name, self.personal)

    def _log_task(self, phase, **extra):
        if hasattr(self.robot, "odometry"):
            p = self.robot.odometry.pose()
            extra.setdefault("pose", [round(p.x, 3), round(p.y, 3), round(p.heading, 1)])
        if self._trip == "greeting":
            self.log("exp_task", task="greeting", position=0, phase=phase, **extra)
        elif self._trip == "task":
            self.log("exp_task", task=self.task.id, position=self.task_index + 1, phase=phase, **extra)

    def _halt(self):
        """Stop moving and talking, without changing where the protocol is."""
        self._after_speech = None
        self._speech.cancel()
        self._repeat.cancel()
        self.leading = False
        self.idle.stop(graceful=False)
        best_effort("stop the approach", self.approach.cancel)
        best_effort("stop the wheels", lambda: self.robot.base.stop(force=True))
        best_effort("stop speaking", self.robot.voice.stop)

    def _look_off_duty(self):
        robot = self.robot
        best_effort("close eyes", lambda: robot.eyes.set_expression(self.config.off_duty_eyes))
        best_effort("lower head", lambda: robot.head.move(pitch=HEAD_DOWN_PITCH, duration=1.5))
        best_effort("rest arms", lambda: robot.arms.both(ARMS_AT_REST, ARMS_AT_REST))
        best_effort("switch LED off", lambda: robot.eyes.set_led(0, 0, 0))


def progress_from_events(events, task_count):
    """Read back from a session's event log how far its experiment got, as the arguments for `restore()`."""
    name, timer_started, interrupted, outcomes, refused = "", False, None, [None] * task_count, False
    for event in events:
        kind, position = event.get("type"), event.get("position", 0) - 1
        if kind == "exp_name":
            name = event.get("name", "")
            refused = refused or bool(event.get("refused"))
        elif kind == "exp_cmd" and event.get("accepted") and event.get("command") in ("start_task_timer", "trigger_now"):
            timer_started = True
        elif kind == "exp_task" and position >= 0 and event.get("phase") == "triggered":
            interrupted = position
        elif kind == "exp_task" and position >= 0 and event.get("phase") == "outcome":
            outcomes[position], interrupted = event.get("outcome"), None
    return {"name": name, "outcomes": outcomes, "timer_started": timer_started, "interrupted": interrupted, "refused": refused}
