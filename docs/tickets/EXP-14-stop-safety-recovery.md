# EXP-14 · STOP, safety stops and recovery

**Priority** P0 · **Size** M · **Depends on** EXP-09 · **Unblocks** EXP-21

## Why

`docs/PRODUCT.md`, principle 1: STOP takes over instantly and continuing afterwards is
foolproof. With a robot driving itself around a seated participant for twenty minutes,
something will go wrong in some session: a chair leg, a lost face, a Wi-Fi blip. The
session must survive it without losing the participant's data.

## What exists and where it falls short

- **STOP** (button, Space, Esc) calls `POST /api/behaviour/stop` → `ProcessManager.stop()`:
  posts `drive/stop`, runs the stop hooks (`study.stop`), kills a behaviour subprocess
  and posts the `CLEANUP` list (`faces/detection/stop`, and unless Misty is being
  recorded, `avstreaming/stop`, `services/avstreaming/disable`,
  `services/camera/enable`). The experiment thread is none of these: nothing stops it.
- **Safety stop** (`SensorMonitor._safety`): a bump, or a front range reading under
  0.30 m, posts `drive/stop`, but only if `last_drive` was set in the last 1.5 s.
  `last_drive` is set by cue drive steps and by `/misty/drive` proxy calls. Drive
  commands sent by the experiment through the robot layer do not set it, so **the
  safety stop would not be armed while the experiment drives.**

## Scope

**Entering `PAUSED`.** From any state except `READY` and `ENDED`:

| Trigger | Reason shown |
| --- | --- |
| STOP: add an experiment hook to `pm.stop_hooks` | `stop` |
| Safety stop: experiment drive commands update `last_drive` (inject a callback into `Base`, or wrap it), and `_safety` notifies the runner | `safety: bump` / `safety: front obstacle` |
| `ParticipantApproach` returns `NEEDS_OPERATOR` | `participant not found` |
| Navigator returns `BLOCKED` or `LOST` | `blocked` / `lost position` |
| Event link offline while moving (`odometry.age()`, `Study.connected`) | `link` |
| Exception in `tick()` (EXP-09) | `internal error: ...` |

On entry: `base.stop(force=True)`, stop speech, `idle.stop(graceful=False)`, cancel the
navigator and the approach, freeze every timer with its remaining time, remember the
interrupted state, log `exp_state` with the reason. The motion lock is released, so the
Setup-view joystick works (capped by the session's `drive_cap`).

**Leaving `PAUSED`.** Commands, shown as buttons by EXP-17:

| Command | Meaning |
| --- | --- |
| `resume` | Carry on with the interrupted step from where Misty is now. Driving steps continue towards their target (odometry kept counting during manual driving, so the way home is still known). A line that was cut off is said again from the start. Timers continue with their remaining time. |
| `mark_arrived` | Only when the interrupted step was finding or approaching: "she is at the participant now". Stores the participant pose and moves on to the speech. |
| `set_home_here` | "She is on her marks now." Resets home. If the interrupted step was returning, moves on to `IDLE`. |
| `end` | EXP-15. |

Because STOP's `CLEANUP` may have stopped the camera stream or face detection, `resume`
restarts the perceptor before any driving step.

**After a panel crash.** The session can already be resumed
(`Study.resume_session`). Extend it: rebuild the experiment from the `exp_*` events in
`events.jsonl` (config snapshot, order, name, which tasks are finished) and come back
in `PAUSED` with reason `restarted`. Home is unknown, so the only way forward is to put
Misty on her marks and press Set home here; she then goes to `IDLE` with a fresh
interval timer. A task that was in progress at the crash is recorded as `aborted`.

## Acceptance criteria

- STOP during each of: scanning, approaching, speaking, leading, returning, idling. In
  every case the wheels stop within 0.5 s, she falls silent, the state is `PAUSED`, and
  the countdown on screen stops.
- Resume after each of those continues the protocol; the interval and response timers
  have lost no time other than the pause itself, and the pause length is in the log.
- A hand in front of the range sensors while she drives home stops her and pauses the
  experiment. A bump while she is standing in `TASK_RESPONSE` for task 1 does **not**
  pause it (that is the task being completed, EXP-12).
- After joysticking her somewhere else during a pause, Resume while returning still
  brings her home.
- Killing the panel mid-session, restarting and resuming restores the task progress and
  the name, and the session can be finished.

## Tests

`tests/test_experiment.py`: pause and resume from every state; timer arithmetic across
a pause; `mark_arrived`; `set_home_here`; rebuild from an event list.
`tests/test_server.py`: STOP mid-approach against the fake robot (a `drive/stop`
request is seen, state `PAUSED`); `/api/debug/tof` during a return triggers the safety
path; manual drive is accepted in `PAUSED` and refused otherwise.

## Out of scope

Rear obstacle handling. `_safety` looks at the front range sensors only. If EXP-01
chose a method that drives backwards, add the rear sensor there.
