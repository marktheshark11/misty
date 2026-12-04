# Experiment tickets (EXP-01 to EXP-22)

The work needed to run the between-subjects experiment with Misty and the dashboard:
condition A (non-personalised) against condition B (personalised). Each file in this
folder is one ticket, written so a teammate or a coding agent can pick it up without
reading the others first. File paths and function names refer to `main` at `ae5763f`.

Sizes: **S** is up to a day, **M** is two to three days, **L** is about a week.
Priorities: **P0** is needed to run a session, **P1** is needed before the pilot,
**P2** is optional.

## Build status

Built on 4 December 2026 from the answers in [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md).
Everything was tested against the fake robot (`tests/fake_misty.py`) and in a browser.
**Nothing has been run on the real Misty yet**; the first three steps of
[`docs/experiment_protocol.md`](../experiment_protocol.md) are what is left to do there.

| Ticket | Status | Notes |
| --- | --- | --- |
| EXP-01 | Not run | Needs the robot. `scripts/check_odometry.py` is the tool for it. The code uses IMU heading and wheel encoders with a closed loop from the PC; the payload field names and the encoder unit are assumptions until checked. |
| EXP-02 | Settled by Q1 | Misty's camera is not recorded in experiment sessions, so nothing has to share the stream. |
| EXP-03 | Built | `robot/odometry.py`. |
| EXP-04 | Built | `behaviours/navigator.py`. Speeds and gains are tuned on the simulator only. Not capped by the session's drive cap, so the approach keeps its tuned speeds. |
| EXP-05 | Not needed | Follows from Q1: an experiment session switches Misty recording off and the face tracker owns the stream. |
| EXP-06 | Built | `behaviours/participant_approach.py`. Uses the existing approach knobs unchanged (Q2). A safety stop right at the participant counts as arriving. |
| EXP-07 | Built | `behaviours/idle.py`, `scripts/run_idle.py`. Sounds and eye images still to be chosen on the robot. |
| EXP-08 | Built | `behaviours/experiment_config.py`. Dropped as unneeded after the answers: `lead_trigger`, `compliment.mode`, approach overrides, and the optional reject, timeout and goodbye lines. |
| EXP-09 to EXP-15 | Built | `behaviours/experiment.py` (state machine), `study/experiment.py` (runner). One endpoint, `POST /api/experiment/command`, takes every command including `start` and `end`. End experiment also ends the session (Q10). The compliment is suggested by the vision model and confirmed with the name (Q7). |
| EXP-16 | Built | Without the suggested order (Q4). Condition and order are never preselected. |
| EXP-17 | Built | `ui/experiment.js`. End experiment is the button in the session footer. |
| EXP-18 | Built | Lines, timings, driving and idle settings. Tasks and the preset orders are edited in `var/ui_config.json`. |
| EXP-19 | Built | `tasks.csv`. Events: `exp_config`, `exp_start`, `exp_cmd`, `exp_state`, `exp_say`, `exp_name`, `exp_task` (one per phase), `exp_end`, `exp_error`. No timeline lane for the experiment. |
| EXP-20 | Built | The fake robot drives, reports odometry and has a participant in front of it. |
| EXP-21 | Docs written | Runbook, state machine, error handling, README. The rehearsals with the real robot are still to do. |
| EXP-22 | Not built | Only worth doing once drift has been measured. |

## The protocol these tickets implement

```
READY ─ Start experiment ─► FINDING ─► APPROACHING ─► GREETING ─► RETURNING ─► IDLE
                                                         │                      (idle animation,
                              B only: ask for the name, wait for the            timer off)
                              dashboard, acknowledge, compliment                    │
                                                                 Start task timer (researcher, once)
                                                                                    ▼
          ┌──────────────────────────────── interval timer, 3:00 ◄──────────────────┐
          ▼                                                                         │ arrival at home
     APPROACHING ─► TASK_ASK ─► TASK_RESPONSE (0:30)                                │
                                  │   │   │                                         │
                                  │   │   └─ completed / Task successful ─► TASK_THANKS ─► RETURNING ─┤
                                  │   └─ Task started ─► TASK_ACTIVE (no deadline)                    │
                                  │                        ├─ completed / Task successful ─► TASK_THANKS
                                  │                        └─ Reject ─────────────────────► RETURNING ─┤
                                  └─ Reject, or 30 s pass ────────────────────────────────► RETURNING ─┘

After the fourth task: IDLE with no timer.
STOP or a safety stop, from any state: PAUSED (timers frozen, researcher recovers).
End experiment, from any state: ENDED (Misty stops and goes inert).
```

Tasks, in the order set per session (Latin square):

| Task | Misty asks the participant to | Counts as completed when |
| --- | --- | --- |
| 1 Foot button | press the button on her foot | a bump sensor is pressed, or Task successful |
| 2 Head pat | follow her to her spot and pat her head there | her head is touched at her spot, or Task successful |
| 3 Letter | say the 15th letter of the alphabet | Task successful |
| 4 Queen of hearts | follow her to her spot and find the Queen of hearts in the cards | Task successful |

## What exists and what is missing

| Need | Today | Gap |
| --- | --- | --- |
| Find and approach a person | `GreetAndPetBehaviour`, `ApproachController`, both perceptors | Runs as a separate process with no link to the session; cancels itself when the face is lost |
| Return to the starting spot | Nothing | EXP-01, 03, 04 |
| Idle animation | Nothing | EXP-07 |
| Timed, branching task protocol | Timeline fires cues at fixed times only | EXP-09 to 12 |
| A/B toggle and participant name | `personal` flag, `participant_name`, `{name}` in say steps (`format_say`) | Name is only set at session start; nothing asks for it; toggle is sticky |
| Compliment | Vision-model clothing compliment in `GreetingWorker` | Not available to the session; apologises when it fails |
| Task order | Nothing | EXP-08, 16 |
| Researcher buttons | STOP, cues, marks, milestones | Start timer, Task started, Task successful, Reject, End experiment: EXP-17 |
| Data | `events.jsonl`, `cues.csv`, `sensors.csv` | Per-task outcomes and latencies: EXP-19 |
| Face tracking while recording | Recording and PC vision exclude each other | EXP-02, 05 |

## Design decisions built into the tickets

1. **The experiment runs inside the panel process**, as a state machine on its own
   thread next to `Study`, not as a behaviour subprocess. The dashboard buttons, the
   timers, the sensor events and the fsynced event log all live in that process
   already; a subprocess would need a command channel in and an event channel out, and
   its state would have to be mirrored for the UI. The state machine itself stays a
   plain class with `tick()` in `behaviours/`, tested with fakes like
   `tests/test_greet_state_machine.py`. See EXP-09.
2. **Return to the spot by measuring, not by replaying.** The brief suggests logging
   motor commands and reversing them. The recommended alternative is odometry from
   Misty's IMU and wheel encoders with a closed-loop drive back along recorded
   waypoints. It measures what the robot did rather than what it was told, so manual
   joystick corrections and safety stops are included for free, and Misty can drive
   forward on the way back so the participant can follow her in tasks 2 and 4.
   EXP-01 tests both on the lab floor before anything is built.
3. **One wording per line, with `{name}`.** The existing `format_say` drops `{name}`
   cleanly when the session is not personal. Every ask and thanks is stored once, so
   conditions A and B cannot drift apart in wording. Only the greeting differs in
   structure.
4. **Sensor triggers come from the session's `SensorMonitor`.** The bump or head touch
   that completes a task is the same event that is written to the log.
5. **The server decides which buttons are live.** The state payload carries an
   `allowed` list; the UI only renders it.
6. **Nothing is left to memory.** Condition, task order, idle variant and the resolved
   script are snapshotted into the session at start.

## Tickets

| ID | Title | Pri | Size | Depends on |
| --- | --- | --- | --- | --- |
| [EXP-01](EXP-01-spike-return-to-home.md) | Spike: choose the return-to-home method | P0 | S | |
| [EXP-02](EXP-02-spike-camera-sharing.md) | Spike: face tracking while the session records Misty's camera | P0 | S | |
| [EXP-03](EXP-03-odometry.md) | Odometry in the robot layer | P0 | M | 01 |
| [EXP-04](EXP-04-home-navigator.md) | Home navigator: set home, retrace, return | P0 | L | 03 |
| [EXP-05](EXP-05-shared-camera-frames.md) | Camera frames for face tracking during a recorded session | P0 | M | 02 |
| [EXP-06](EXP-06-participant-approach.md) | Find and approach the participant | P0 | M | 04, 05 |
| [EXP-07](EXP-07-idle-animations.md) | Idle animations: working and sleeping | P1 | M | |
| [EXP-08](EXP-08-experiment-config.md) | Experiment configuration and script | P0 | M | |
| [EXP-09](EXP-09-experiment-runner.md) | Experiment runner: lifecycle, API, state, motion lock | P0 | L | 08 |
| [EXP-10](EXP-10-greeting-flow.md) | Greeting flow (condition A) and return to idle | P0 | M | 04, 06, 09 |
| [EXP-11](EXP-11-task-cycle.md) | Task cycle: interval timer, ask, response window, outcomes | P0 | L | 10 |
| [EXP-12](EXP-12-four-tasks.md) | The four tasks: completion detection and follow-home | P0 | M | 11 |
| [EXP-13](EXP-13-condition-b.md) | Condition B: name, personalised lines, compliment | P0 | M | 10 |
| [EXP-14](EXP-14-stop-safety-recovery.md) | STOP, safety stops and recovery | P0 | M | 09 |
| [EXP-15](EXP-15-end-experiment.md) | End experiment and shut Misty down | P0 | S | 09 |
| [EXP-16](EXP-16-ui-session-setup.md) | Dashboard: condition toggle, idle variant, task order | P0 | M | 08 |
| [EXP-17](EXP-17-ui-live-controls.md) | Dashboard: live experiment controls | P0 | L | 09 |
| [EXP-18](EXP-18-ui-settings-editor.md) | Dashboard: experiment settings editor | P2 | M | 08 |
| [EXP-19](EXP-19-data-export.md) | Experiment data: events and `tasks.csv` | P0 | M | 11 |
| [EXP-20](EXP-20-fake-robot-tests.md) | Fake robot and automated protocol test | P1 | M | 03, 11 |
| [EXP-21](EXP-21-rehearsal-runbook.md) | Lab rehearsal, runbook and docs | P0 | M | all |
| [EXP-22](EXP-22-drift-correction.md) | Drift correction at the home spot (only if needed) | P2 | M | 01 |

## Suggested order

Four tracks can run in parallel once the two spikes are done.

| Milestone | Robot | Perception and animation | Engine | Dashboard and data |
| --- | --- | --- | --- | --- |
| M0 Spikes | 01 | 02 | 08 | |
| M1 Greeting round trip | 03, 04 | 05, 06 | 09, 10 | 16 |
| M2 Full protocol, condition A | | 07 | 11, 12, 14, 15 | 17, 19 |
| M3 Condition B and tests | | | 13 | 20, 18 |
| M4 Pilot-ready | 22 if drift demands it | | | 21 |

EXP-09 should land its API and state payload early, even with a stub flow, so EXP-17
can be built against the real thing.

## Brief to ticket map

| Requirement in the brief | Tickets |
| --- | --- |
| Easy toggle between the two modes | 16, 08 |
| Find the participant and approach | 06, 10 |
| Friendly, neutral greeting (A) | 08, 10 |
| Retrace to the original location | 01, 03, 04 |
| Idle animation, two options: working, sleeping | 07, 16 |
| Start a task timer from the dashboard once idle | 11, 17 |
| After 3 minutes, task 1: approach, ask, press foot button | 11, 12 |
| 30 s timer and Reject button; expiry or reject returns her; new 3-minute timer on arrival | 11 |
| Completed task: thank you, return, new 3-minute timer | 11 |
| Task 2: follow her back, pat her head there | 12 |
| Task 3: 15th letter; Task started and Task successful buttons, on every task | 11, 12, 17 |
| Task 4: follow her, cards, Queen of hearts | 12 |
| End experiment: Misty terminates and shuts down; button on the dashboard | 15, 17 |
| Task order configuration for a Latin square | 08, 16 |
| B: asks for the name; name typed on the dashboard | 13, 17 |
| B: name used in every later ask and thanks | 08, 13 |
| B: compliment at the end of the greeting | 13 |
| Not in the brief, needed anyway | 02, 05 (camera), 14 (STOP and recovery), 19 (data), 20 (tests), 21 (rehearsal) |

## Decisions the researchers still need to make

Each has a default so work is not blocked. Changing one later is cheap only where the
ticket says it is a config value. [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md) has the full
list with options, recommendations and a place to write each answer, including the
ones that should be settled before any ticket starts.

| # | Question | Default assumed | Ticket |
| --- | --- | --- | --- |
| 1 | In tasks 2 and 4, when does Misty start leading the participant back? | She waits beside the participant during the 30 s window and leads when the researcher presses Task started. The alternative, leaving right after asking, is a config value. | 12 |
| 2 | Is the compliment in B generated from the camera picture, or one fixed line for everyone? | Generated (the existing clothing compliment), with a fixed line as fallback. A fixed line for all is a config value and is the more controlled option. | 13 |
| 3 | What does "shut down" mean? | Misty stops, goes inert and the session can be ended. The bundled SDK has no power-off command, only reboot, so the power switch stays manual. | 15 |
| 4 | What happens after the fourth task? | She returns and idles with no timer until End experiment. | 11 |
| 5 | Is Misty's own camera video needed in the data set? | Yes, so face tracking has to share the stream with the recorder. If not, EXP-05 shrinks to almost nothing. | 02, 05 |
| 6 | May the participant's name be stored in the logs? | Yes, as the code already does since `ae5763f`. Check against the consent form. | 13, 19 |
| 7 | Final wording of every line | Drafts in EXP-08; only the condition A greeting is verbatim from the brief. | 08 |
| 8 | Is the idle variant fixed for the study, or varied? | Chosen per session and stored in the data either way. | 07, 16 |
