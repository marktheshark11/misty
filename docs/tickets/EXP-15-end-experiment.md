# EXP-15 · End experiment and shut Misty down

**Priority** P0 · **Size** S · **Depends on** EXP-09 · **Unblocks** EXP-17, EXP-21

## Why

The brief: "On end experiment Misty should terminate and shut down. This button should
also exist on the dashboard." The researcher needs one action that ends everything
Misty is doing, from any state, and leaves her visibly off duty.

## What "shut down" means here

Misty stops and goes inert; her power stays on. The bundled SDK has no power-off
command (`restart_robot`, a reboot, is the closest), so switching her off remains a
hand on the power switch. This is README decision 3; say so in the runbook (EXP-21).

## Scope

Command `end`, allowed in every state except `ENDED`. In order:

1. Log `exp_cmd`, then `exp_state` → `ENDED`.
2. Cancel all timers. If a task is in progress, record it with outcome `aborted`.
3. `base.stop(force=True)`, stop speech, `idle.stop(graceful=False)`, cancel the
   navigator and the approach. She stops where she is and does not drive home.
4. If `lines.goodbye` is set, say it. It is empty by default.
5. Off-duty look: head down, arms at rest, chest LED off, and the eye image named in
   the config (`shutdown.eyes`; a sleeping or black image from the robot's image list).
6. Stop the perceptor. It must release the camera stream only if it owns it; the
   session recording keeps running until the session ends.
7. Close the robot stack's event subscriptions (`MistyRobot.shutdown()` does most of
   this, but it also centres the head and restores default eyes, so apply step 5 after
   it or split the method).
8. Log `exp_end` with a summary: tasks attempted, outcome of each, total time paused.
9. Release the motion lock.

Also:

- `Study.end_session()` while an experiment is running performs `end` first, so End
  session can never leave Misty acting.
- The panel's own shutdown path (`shutdown()` and the `atexit` hook in
  `panel/server.py`) does the same, so Ctrl+C on the server stops the wheels.
- After `ENDED`, the dashboard offers to end the session and export (EXP-17). The two
  are separate so a debrief can still be recorded if wanted.
- A new session, with a new experiment, can be started without restarting the panel.

## Acceptance criteria

- End experiment pressed while she is driving, speaking, idling and waiting for a
  response: each time the wheels stop within 0.5 s, she says nothing further (unless a
  goodbye is configured), takes the off-duty look, and never moves again.
- The session's recordings are intact and continue until End session.
- End session pressed directly, without End experiment, also stops her.
- Two complete sessions run back to back without restarting the panel, the second
  showing no leftovers from the first (name, order, task progress, event
  subscriptions).

## Tests

`tests/test_experiment.py`: `end` from every state; task in progress becomes
`aborted`; no command is accepted after `ENDED`. `tests/test_server.py`: end during a
drive against the fake robot (a `drive/stop` request follows, no further `drive`
requests); `end_session` implies end; second session starts clean.
