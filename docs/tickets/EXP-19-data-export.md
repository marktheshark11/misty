# EXP-19 · Experiment data: events and `tasks.csv`

**Priority** P0 · **Size** M · **Depends on** EXP-09, EXP-11 · **Unblocks** EXP-21

## Why

The point of the session is the data: for each task, whether the participant helped and
how quickly. The session log already survives crashes (`events.jsonl`, fsynced line by
line) and exports `events.csv`, `cues.csv` and `sensors.csv`. None of them answers
"what was the outcome of task 2 for P07, and how long did they take?" without
hand-processing.

## Scope

### Events

All written through `EventLogger.ev` in `src/misty_app/study/event_log.py`, so they get
`seq`, `t_wall`, `t_session` and `t_puzzle` like every other event. This ticket fixes
the names and fields that EXP-09 to EXP-15 emit.

| Type | When | Fields |
| --- | --- | --- |
| `exp_start` | Start experiment | config snapshot, `order`, `condition`, `idle_variant`, `idle_seed`, `order_source` (`preset:N`, `suggested`, `custom`) |
| `exp_cmd` | every researcher command, before it is applied | `command`, arguments, `accepted`, `state` |
| `exp_state` | every transition | `from`, `to`, `reason` |
| `exp_say` | every line Misty speaks | `line`, `template`, `text`, `speech_end` (`event` or `timeout`) |
| `exp_timer` | timer start, pause, resume, elapse, manual trigger | `kind` (`interval`, `response`), `action`, `remaining_s` |
| `exp_name` | name confirmed or corrected | `name`, `declined` |
| `exp_task` | a task is over | the task record from EXP-11 |
| `exp_end` | End experiment | summary |

`events.csv` needs no change: the exporter already puts unknown keys into the `extra`
column.

### `tasks.csv`

Written by `EventLogger.export` at End session and on download, built from the
`exp_task` events. One row per task attempted, plus one row for the greeting with
`position` 0.

| Column | Meaning |
| --- | --- |
| `participant`, `condition`, `idle_variant` | from the session |
| `order` | the session's full order, e.g. `head_pat-letter-foot_button-queen_of_hearts` |
| `position` | 1 to 4 (0 for the greeting) |
| `task_id`, `task_label` | |
| `interval_start_t`, `triggered_t`, `arrived_t`, `ask_start_t`, `ask_end_t`, `started_t`, `outcome_t`, `home_t` | session-clock seconds; blank if it did not happen |
| `outcome` | `success`, `rejected`, `timeout`, `aborted` |
| `completion_source` | `manual`, or `sensor:bump:front_left`, `sensor:touch:head_front`, ... |
| `response_latency_s` | from `ask_end_t` to the first of Task started or the outcome |
| `completion_time_s` | from `ask_end_t` to success; blank otherwise |
| `approach_s` | from `triggered_t` to `arrived_t` |
| `arrival_mode` | `face`, `memory`, `manual` |
| `paused_s` | time spent `PAUSED` inside this task; exclude it from the latencies and say so in the README |
| `name_used` | whether the lines of this task contained the name |

Greeting row: `approach_s`, and for condition B the time from the question to
`confirm_name` and which compliment line was used.

Also:

- add `tasks.csv` to the `SESSION_FILES` pattern in `study/common.py` and to the
  on-demand export in `Study.session_file`, so it downloads like the other CSVs;
- add an `experiment` summary to `meta.json` at End session: order and outcome per task;
- undone marks and notes stay as they are; response codes can still be used during a
  task (for example to record whether the answer in task 3 was correct) and are tied
  to the session clock, so they can be joined to `tasks.csv` by time.

### On screen

- Post-session summary and Recent sessions → Overview: a small table of the tasks with
  outcome and latency, and `tasks.csv` in the download list.
- Optional (P1): an "Experiment" lane on the Misty events timeline (`LANES` and
  `deriveItems` in `ui/session.js`) with a bar per task and ticks for commands.

### Personal data

If the researchers decided (EXP-13) that the name must not be stored, `exp_say` logs
`line` and `template` only and `exp_name` logs `declined` only. Implement whichever was
decided; do not leave both paths half-built.

## Acceptance criteria

- A scripted session with outcomes success, timeout, started-then-success and reject
  yields four task rows with exactly those outcomes, timestamps in increasing order,
  and latencies that match a stopwatch within 0.5 s.
- An experiment ended during task 2 yields a row for task 1, an `aborted` row for
  task 2 and no rows for tasks 3 and 4.
- A session that crashed and was resumed still exports correctly.
- `tasks.csv` opens cleanly in R or pandas with no manual fixing; README documents each
  column.

## Tests

`tests/test_server.py`: run the scripted session against the fake robot with short
timers, end the session, read `tasks.csv` and assert rows, outcomes, sources and
ordering of the time columns; download route returns it; a non-experiment session
produces no `tasks.csv`.
