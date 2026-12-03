# EXP-12 · The four tasks: completion detection and follow-home

**Priority** P0 · **Size** M · **Depends on** EXP-11 · **Unblocks** EXP-20, EXP-21

## Why

EXP-11 gives every task the same skeleton. This ticket adds what makes each task
itself: how Misty knows it was done, and, for tasks 2 and 4, leading the participant
back to her spot.

## The tasks

| # | id | Misty asks the participant to | `completion` | `follow_home` |
| --- | --- | --- | --- | --- |
| 1 | `foot_button` | press the button on her foot | `bump` | no |
| 2 | `head_pat` | follow her back to her work spot and pat her head there | `head_touch` | yes |
| 3 | `letter` | say the 15th letter of the alphabet | `manual` | no |
| 4 | `queen_of_hearts` | follow her back to her spot, where a table holds a stack of cards, and find the Queen of hearts | `manual` | yes |

Task started, Task successful and Reject work on all four, as the brief requires. The
sensors are an addition, not a replacement.

## Completion detectors

Fed by `ExperimentBehaviour.on_sensor`, which receives presses from the session's
`SensorMonitor` (EXP-09).

- **`bump`** (task 1). Any bump-sensor press while the state is `TASK_RESPONSE` or
  `TASK_ACTIVE` is a success, with source `sensor:bump:<part>`. A bump in any other
  state is never a completion. This matters because a bump while driving is the
  session's safety stop (`SensorMonitor._safety`, armed for 1.5 s after a drive
  command); the two must not be confused. Misty has no separate button: "the button on
  her foot" is a bumper.
- **`head_touch`** (task 2). A press on a head sensor (`head_front`, `head_back`,
  `head_left`, `head_right`, `scruff`; not `chin`) counts **only once Misty is at
  home**, because the request is to pat her head there. An earlier touch is in the
  sensor log but does not complete the task; the researcher can still press Task
  successful.
- **`manual`** (tasks 3 and 4). Only Task successful. For task 3 the button means "the
  participant answered"; whether the answer was right is recorded with a response code
  or a note, which already exist.

## Follow-home (tasks 2 and 4)

Config value `lead_trigger` (README decision 1):

- **`on_started`** (default). Misty asks and waits beside the participant for the 30 s
  window, exactly like the other tasks. When the researcher presses Task started
  (the participant is getting up), she says `follow_me` if it is set, turns and drives
  home with `navigator.start_return(speed_scale=nav.lead_speed_scale)`. At home she
  turns to face the room, looks up (the person is standing), and stays in `TASK_ACTIVE`
  until success or Reject. If the window elapses or Reject is pressed before Task
  started, she returns alone, as in any other task.
- **`after_ask`**. She starts leading `timings.lead_delay_s` after the ask, while the
  30 s window is still running. If the window elapses or Reject is pressed on the way,
  she simply continues home.

In both modes:

- an outcome reached at home skips the drive: `TASK_THANKS` (if success) goes straight
  to `IDLE`, and the interval timer starts then;
- Reject while she is leading lets her finish the drive home, outcome `rejected`;
- the payload reports a sub-status (`leading`, `waiting_at_home`) so the dashboard can
  show where she is.

## Acceptance criteria

- Task 1: pressing a bumper after the ask produces thanks and the return, with no
  button press on the dashboard. Pressing a bumper while she is still driving up does
  not count as completion.
- Task 2: after Task started she leads at walking-follow speed, turns to face the
  participant at her spot, and a head pat there produces thanks with no second drive.
  A head pat at the participant's seat does not complete the task.
- Task 3: Task successful after the answer produces thanks and the return.
- Task 4: as task 2 up to arriving home; Task successful ends it.
- Reject and timeout behave as in EXP-11 for all four.
- Switching `lead_trigger` to `after_ask` changes only when she starts driving.

## Tests

In `tests/test_experiment.py`: bump during `TASK_RESPONSE` → success with source; bump
during `APPROACHING` → no completion; head touch before home ignored, after home →
success; chin ignored; follow-home success ends in `IDLE` with exactly one drive home;
reject while leading; both `lead_trigger` modes including a timeout on the way.
