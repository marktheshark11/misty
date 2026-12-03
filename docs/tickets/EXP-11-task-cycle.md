# EXP-11 · Task cycle: interval timer, ask, response window, outcomes

**Priority** P0 · **Size** L · **Depends on** EXP-10 · **Unblocks** EXP-12, EXP-19, EXP-20

## Why

This is the core of the experiment: every three minutes Misty interrupts the
participant with a request, and what the participant does within 30 seconds is the
measurement. The timing has to be exact and the same for every participant.

## Flow

```
IDLE ─ interval elapsed ─► APPROACHING ─► TASK_ASK ─► TASK_RESPONSE ─┬─ success ───────► TASK_THANKS ─► RETURNING ─► IDLE
                                                                     ├─ task_started ─► TASK_ACTIVE ─┬─ success ─► TASK_THANKS ─► ...
                                                                     │                               └─ task_reject ─► RETURNING ─► IDLE
                                                                     └─ task_reject, or window elapsed ─────────────► RETURNING ─► IDLE
```

### Interval timer (3 minutes)

- After the greeting the timer is **off**. The researcher starts it with
  `start_task_timer` once the participant has begun working. Allowed only in `IDLE`
  with the timer off and tasks remaining.
- After every task it starts **by itself at the moment Misty arrives home**, whatever
  the outcome was.
- Length `timings.task_interval_s` (180). `trigger_now` ends it early and is logged as
  a manual trigger; it exists for rehearsals and for recovering a session.
- When it elapses: `idle.stop(graceful=True)`, then `APPROACHING` for
  `order[task_index]`.
- After the last task there is no timer. `IDLE` shows "all tasks done" and only `end`
  is allowed (README decision 4).

### Ask and response window (30 seconds)

- `TASK_ASK`: on arrival, say the task's ask line, rendered with `format_say`.
- `TASK_RESPONSE`: starts when the ask has finished playing. A countdown of
  `timings.response_window_s` (30) runs. `task_started`, `task_success` and
  `task_reject` are allowed.
- `task_started`: the participant has begun complying. The countdown is cancelled and
  the state becomes `TASK_ACTIVE`, which has no deadline and ends only with success or
  `task_reject`.
- A `task_success` or `task_reject` that arrives while Misty is still asking is
  accepted and applied when she has finished the sentence. The ask is never cut short.

### Outcomes

| Outcome | Caused by | Misty then |
| --- | --- | --- |
| `success` | the task's completion detector (EXP-12), or `task_success` | says `thanks`, returns home |
| `rejected` | `task_reject` | returns home; says `on_reject` only if it is set |
| `timeout` | the 30 s window elapsing in `TASK_RESPONSE` | returns home; says `on_timeout` only if it is set |
| `aborted` | `end` during a task (EXP-15) | stops |

On arrival home: `task_index += 1`, `IDLE`, animation restarts, interval timer starts.

### Task record

One record per task, logged as an `exp_task` event when the task is over and used by
EXP-19: task id, position in the order, and the times of interval start, trigger,
arrival, ask start, ask end, `task_started`, outcome, thanks end and arrival home;
outcome; completion source (`manual`, or `sensor:<sensor>:<part>`); `arrival_mode`;
seconds spent `PAUSED`.

This ticket implements the cycle for any task with `completion: "manual"` and
`follow_home: false`, which makes task 3 work end to end. EXP-12 adds the sensors and
the follow-home tasks.

## Rules

- Timers use the monotonic clock and are owned by the server. The UI only displays
  `remaining_s`.
- All timers freeze in `PAUSED` and continue with their remaining time on resume
  (EXP-14).
- If two things happen in the same tick (for example the window elapsing and a
  `task_success`), the researcher's command wins; both are in the log.
- `start_task_timer` also logs the first milestone (by default "Puzzle start") if it
  has not been logged yet, so the session's puzzle clock and `t_puzzle` columns are
  defined for experiment sessions.

## Acceptance criteria

- With the default config and a stopwatch: the first approach starts 180 s (±1 s) after
  Start task timer; later ones 180 s (±1 s) after she arrives home; the window closes
  30 s (±0.5 s) after she stops speaking.
- Each of the three outcomes ends with Misty at home, idle, and the next timer running.
- Task started turns the countdown off and she waits indefinitely.
- After the fourth task she idles with no timer.
- The order of tasks is the one chosen for the session.

## Tests

In `tests/test_experiment.py`, with a fake clock so no test waits in real time: a run
of four tasks with outcomes success, timeout, started-then-success, reject; interval
measured from arrival, not from the outcome; early command during the ask; simultaneous
elapse and command; no timer after the last task; `trigger_now`; every transition
refused in the wrong state.
