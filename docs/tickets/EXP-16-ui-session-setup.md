# EXP-16 · Dashboard: condition toggle, idle variant, task order

**Priority** P0 · **Size** M · **Depends on** EXP-08 · **Unblocks** EXP-17, EXP-21

## Why

Three things in the brief are chosen once per participant, before the session starts:
the condition ("an easy toggle between two modes"), the idle animation ("create two
options") and the task order ("so we can set up a latin square"). They belong in the
existing pre-session form, and they must be impossible to get wrong by accident.

## Where

- UI: `buildPre()`, `renderPre()` and `startSession()` in `ui/session.js`.
- Server: `Study.start_session` in `src/misty_app/study/coordinator.py`,
  `Preflight.preflight` in `src/misty_app/study/preflight.py`.

## Scope

### Protocol

A switch "Run the experiment protocol", on by default. When on, the Timeline selector
is hidden and the fields below appear. The request gains `protocol: "experiment"`.

### Condition toggle

The form already has a "Misty mode" control (Personal / Not personal, commit
`ae5763f`). Turn it into the condition toggle:

- labels "A · Non-personalised" and "B · Personalised";
- it sets `personal` and writes `condition` as `"A"` or `"B"`; the free-text Condition
  field is hidden while the protocol switch is on;
- **no remembered default.** Today the choice is restored from `localStorage`
  (`misty-personal`). For a between-subjects study a sticky default is how a
  participant gets run in the wrong condition. With the protocol on, nothing is
  preselected and Start session stays disabled until the researcher picks one;
- Name field: hidden in A; in B optional, with the hint "Misty will ask; you can type
  it during the greeting".

### Idle animation

A select: Working / Sleeping, defaulting to `idle.default_variant` from the config.
Sent as `idle_variant`.

### Task order

- Four preset buttons, "Order 1" to "Order 4", from `experiment.orders` (the Latin
  square), plus a custom order made by reordering four rows with up and down buttons.
- The chosen sequence is spelled out by task label: "Foot button → Head pat → Queen of
  hearts → Letter".
- **Suggested order.** `GET /api/experiment/suggest_order?condition=B` counts earlier
  sessions with that condition whose experiment reached at least one task (from
  `var/sessions/*/meta.json`) and returns the next row in rotation. The UI preselects
  it and says why ("3 earlier sessions in condition B → Order 4"). The researcher can
  override; an override is recorded in the session. Pilot or aborted sessions will
  skew the count, so it is a suggestion, never enforced.
- Sent as `task_order`, a list of task ids.

### Server

`start_session` accepts and validates `protocol`, `idle_variant` and `task_order`
(400 with a clear message for an unknown variant or an order that is not a permutation
of the configured tasks; 400 for `timeline` together with the experiment protocol),
stores them in `meta.json` and in the `session_start` event.

### Pre-flight additions

When the protocol is on, add to the checklist (`ITEMS` in `ui/session.js`, results
from `Preflight.preflight`):

| Item | Passes when |
| --- | --- |
| Experiment config | `load_experiment_config` reports no problems; otherwise list them |
| Standard timings | interval and window equal 180 s and 30 s; otherwise a visible warning, so a rehearsal config is never used for a real participant by mistake |
| Odometry | IMU and encoder events seen in the last 2 s |
| Face tracking | models present in `var/models`, and a camera frame arrives |
| Idle assets | the configured eye images and clips exist on the robot |
| Vision model | condition B with `compliment.mode: "vision"` only: Ollama answers and the model is present |

### Confirmation

Above Start session, one line that reads back the choices, for example:
**P07 · Condition B (personalised) · Order 2 · Idle: working**.

## Acceptance criteria

- With the protocol on, a session cannot be started without choosing a condition.
- The stored session has `personal`, `condition`, `idle_variant`, `task_order` and
  `protocol`, and they match what was on screen.
- Reloading the page does not preselect a condition.
- Choosing a preset and choosing the same order by hand store the same list.
- Every control is reachable and operable by keyboard, and the selected condition is
  not shown by colour alone.

## Tests

`tests/test_server.py`: start with the protocol stores the fields; bad order and bad
variant → 400; timeline plus protocol → 400; A and B map to `personal` false and true;
`suggest_order` rotates with the number of earlier sessions in the same condition.
