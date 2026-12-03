# EXP-17 · Dashboard: live experiment controls

**Priority** P0 · **Size** L · **Depends on** EXP-09 for the API; grows with EXP-11, 13, 14, 15 · **Unblocks** EXP-21

## Why

During a session the researcher watches the participant, not the screen
(`docs/PRODUCT.md`). They need to see at a glance what Misty is doing and how long is
left, and to press the right one of very few buttons without looking twice.

## Where

A new "Experiment" card at the top of the Now column in the Session live view:
`buildLive()` and `renderLive()` in `ui/session.js`, styles in `ui/style.css`. It is
shown only when the state payload has an `experiment` object.

## Scope

### State and countdown

- One large line saying what is happening, in words:
  "Idle · next task in 02:14", "Task 2 of 4 · Head pat · waiting for a response 0:21",
  "Task 3 of 4 · Letter · in progress (no time limit)", "Paused · safety stop (front
  obstacle)", "All tasks done".
- A countdown bar under it for the interval and response timers. The number is
  interpolated between polls from `remaining_s` (the page already polls `/api/study`
  every 500 ms in Session mode and interpolates the puzzle clock the same way) and
  re-synchronised on every poll. A frozen timer is visibly frozen.
- A strip of four chips, one per task in this session's order, each showing pending,
  current, success, rejected or timeout by icon and word, not colour alone.
- "Next line": what Misty will say next (`next_line` from the payload), so a wrong name
  is caught before she says it.

### Buttons

Enabled strictly from `experiment.allowed`; no state logic in the browser.

| Button | Command | Key | Shown |
| --- | --- | --- | --- |
| Start experiment | `POST /api/experiment/start` | | `READY` |
| Confirm name (with the name field) | `confirm_name` | Enter in the field | condition B |
| Start task timer | `start_task_timer` | T | `IDLE`, timer off |
| Task started | `task_started` | G | during a task |
| Task successful | `task_success` | Y | during a task |
| Reject | `task_reject` | X | during a task |
| Trigger next task now | `trigger_now` | | `IDLE`; small, asks for confirmation |
| Resume / Mark arrived / Set home here | `resume`, `mark_arrived`, `set_home_here` | | `PAUSED` only |
| End experiment | `end` | | always; red; confirmed with the existing `ask()` dialog |

- **Keys.** Session mode already uses Space and Esc (STOP), 1 to 9 (response codes),
  P and N (timeline), C, R, K, Q (re-entry) and one letter per cue. The keys above are
  free of the fixed ones; cue hotkeys are user-defined, so when an experiment session
  is live the experiment keys win and the cue editor warns about a clash. Keys are
  ignored while typing, using the existing `typing(e.target)` guard in `hooks.key`.
- Each button is disabled from click until the next poll confirms the change. A 409
  from the server shows the server's message as a toast (existing `sact` helper).
- After `ENDED`, the card offers "End session and export", which is the existing End
  session flow.

### Condition B name entry

When the state is `AWAITING_NAME`: a banner "Misty asked for the name", the name field
focused, Enter confirms. The field stays available afterwards as "Correct name".
Nothing else on the page may take the keyboard focus away while this banner is up.

### Small changes elsewhere

- The footer already shows "Mode: Personal / Not personal" (`L.fM`); show
  "Condition A" or "Condition B" instead for experiment sessions.
- The header's Puzzle clock keeps working because Start task timer logs the first
  milestone (EXP-11).
- Timeline card: hidden in experiment sessions (there is no timeline).

## Product rules that apply

- Nothing here plays a sound on the laptop.
- Running, paused, waiting and the reason for a pause are always visible (principle 2).
- Readable at arm's length; every action reachable by keyboard; focus visible.

## Acceptance criteria

- A complete session in each condition can be run from this card alone, by keyboard
  alone.
- No button is ever enabled when the server would refuse it.
- The countdown on screen and Misty's behaviour agree within half a second.
- With the browser tab reloaded mid-task, the card comes back showing the correct
  state, timer and task progress.
- With a narrow window (the laptop screen split with a notes app) nothing overlaps or
  is cut off.

## Tests

No UI test harness exists in the repo. Cover the contract instead: `tests/test_server.py`
asserts `allowed` for each state, which is what the buttons render. Add a manual check
list to the runbook (EXP-21): each button, each key, reload mid-task, name correction.
