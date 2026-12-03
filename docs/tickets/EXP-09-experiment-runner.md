# EXP-09 · Experiment runner: lifecycle, API, state, motion lock

**Priority** P0 · **Size** L · **Depends on** EXP-08 · **Unblocks** EXP-10 to EXP-15, EXP-17, EXP-19

## Why

The protocol is event-driven and branching (timers that start on arrival, a 30 s window,
success, reject, researcher overrides). The existing timeline only fires cues at fixed
times, and the existing behaviours run as a separate process the dashboard cannot talk
to. This ticket adds the skeleton that everything else plugs into: a state machine, a
thread to run it, an HTTP surface, a state payload for the UI, logging, and the lock
that keeps manual driving out of the way.

## Design

Two pieces, following the layering in `MIGRATION_PLAN.md`.

**1. `src/misty_app/behaviours/experiment.py`: `ExperimentBehaviour`.** A plain class
with no threads and no HTTP, in the style of `GreetAndPetBehaviour`:

```python
class ExperimentBehaviour:
    def __init__(self, robot, approach, navigator, idle_factory, config, session, *,
                 log, clock=time.monotonic): ...
    def tick(self) -> None                      # one step; never blocks longer than ~50 ms
    def command(self, name: str, **args) -> None  # raises CommandRejected(state) when not allowed
    def snapshot(self) -> dict                  # see "State payload"
    def on_sensor(self, sensor: str, part: str) -> None   # bump / touch presses
```

States: `READY, FINDING, APPROACHING, GREETING, AWAITING_NAME, RETURNING, IDLE,
TASK_ASK, TASK_RESPONSE, TASK_ACTIVE, TASK_THANKS, PAUSED, ENDED`. This ticket
implements `READY`, `IDLE`, `PAUSED`, `ENDED`, the command plumbing and the timers as
reusable objects (start, pause, resume, remaining). The flows arrive in EXP-10 to 15.
Until then `start` goes straight from `READY` to `IDLE`, which is enough for EXP-17 to
be built against the real API.

Speech is a non-blocking helper: start `robot.voice.speak_and_wait(text, cancel)` on a
worker thread and let `tick()` poll for completion, as `GreetingWorker` does. A speech
timeout counts as finished and is logged.

**2. `src/misty_app/study/experiment.py`: `ExperimentRunner`,** mixed into `Study`
(`study/coordinator.py`) like the other components:

- builds the robot stack on `start` (`MistyRobot(MISTY_IP)`, the perceptor through the
  EXP-05 factory, `HomeNavigator`, `ParticipantApproach`) and tears it down at the end;
- runs `behaviour.tick()` on a daemon thread every 0.1 s; any exception stops the wheels
  (`base.stop(force=True)`), moves to `PAUSED` with the error as the reason, and is
  logged, so the panel keeps serving;
- queues commands from HTTP threads and applies them at the start of a tick;
- forwards presses from `SensorMonitor._contact` to `behaviour.on_sensor`, so the event
  that completes a task is the one already written to the log. No second subscription,
  and not `Sensors.bump_reset_requested`, which belongs to the greeting behaviour;
- passes `self.ev` as `log`.

Why in the panel process rather than a behaviour subprocess: the buttons, timers,
sensor stream and fsynced log are already there. A subprocess would need a command
channel in, an event channel out, and a mirrored copy of its state for the UI.

## HTTP

Route methods in `src/misty_app/panel/server.py` follow the existing naming.

| Route | Body | Result |
| --- | --- | --- |
| `POST /api/experiment/start` | `{}` | Needs an active session started with `protocol: "experiment"` (EXP-16). 409 otherwise, or if a behaviour subprocess is running. |
| `POST /api/experiment/command` | `{"command": "...", ...}` | 200 `{ok, state}`; 409 `{error, state, allowed}` when the command is not allowed now; 400 for an unknown command. |
| `GET /api/study` | | Existing state payload gains an `experiment` key. |

Commands defined here: `start_task_timer`, `task_started`, `task_success`,
`task_reject`, `trigger_now`, `confirm_name`, `resume`, `mark_arrived`, `set_home_here`,
`end`. Every command is logged as `exp_cmd` **before** it is applied
(`docs/PRODUCT.md`, principle 3), including rejected ones.

## State payload

```json
"experiment": {
  "state": "TASK_RESPONSE", "since_s": 12.4,
  "condition": "B", "personal": true, "participant_name": "Alex",
  "idle_variant": "working",
  "order": ["head_pat", "letter", "foot_button", "queen_of_hearts"],
  "task_index": 1,
  "tasks": [{"id": "head_pat", "label": "Head pat", "outcome": "success"},
            {"id": "letter", "label": "Letter", "outcome": null}, "..."],
  "timer": {"kind": "response", "total_s": 30, "remaining_s": 17.6, "running": true},
  "allowed": ["task_started", "task_success", "task_reject", "end"],
  "next_line": "Thank you for your help, Alex!",
  "paused": null
}
```

`allowed` is the single source of truth for which buttons are live. `null` when no
experiment exists in this session.

## Motion lock

`running()` in `server.py` is what locks the `/misty/drive|head|arms` proxy and the
motion steps of cues. Make it return `"experiment"` while the state is anything other
than `READY`, `PAUSED` or `ENDED`. Consequences to verify:

- manual drive, head and arm requests get 409 while Misty is acting, and work again in
  `PAUSED` so the researcher can recover her by joystick;
- `POST /api/behaviour/start` returns 409 during an experiment;
- the `BEHAVIOURS` list and `GET /api/state` are unchanged (UI contract);
- the Setup view's lock message reads sensibly for `"experiment"` (`behLabel` in
  `ui/app.js`).

Experiment sessions have no timeline: `start_session` rejects `timeline` together with
`protocol: "experiment"` with 400. Manual cues stay available; their motion steps are
refused by the lock.

## Acceptance criteria

- Start, command and state work end to end against `tests/fake_misty.py`.
- A command that is not in `allowed` returns 409 and changes nothing but the log.
- An exception thrown inside `tick()` leaves the wheels stopped, the state `PAUSED`, the
  reason visible in the payload, and the panel responsive.
- Two sessions can be run one after the other without restarting the panel.

## Tests

- `tests/test_experiment.py` (unit, fake clock, fake robot): command acceptance per
  state; timer start, pause, resume, elapse; snapshot shape; exception handling.
- `tests/test_server.py` additions: start without a session → 409; proxy drive locked
  while running and unlocked in `PAUSED`; behaviour start refused; state payload present.
