# EXP-10 · Greeting flow (condition A) and return to idle

**Priority** P0 · **Size** M · **Depends on** EXP-04, EXP-06, EXP-09 (EXP-07 for the animation itself) · **Unblocks** EXP-11, EXP-13

## Why

The first thing a participant sees: Misty finds them, drives over, greets them, goes
back to her corner and settles into her idle animation. This is the first complete
round trip and the milestone that proves approach, speech, navigation and the runner
work together.

## Flow

```
READY ─ start ─► FINDING ─► APPROACHING ─► GREETING ─► RETURNING ─► IDLE
```

| Step | What happens | Leaves when |
| --- | --- | --- |
| `start` (from `READY`) | `navigator.set_home()`; perceptor started; default eyes; idle seed chosen; `exp_start` logged with the config snapshot. Misty must be standing on her marks, facing the participant's seat. | immediately |
| `FINDING` | `ParticipantApproach` scans for a face. | face seen, or `NEEDS_OPERATOR` → `PAUSED` |
| `APPROACHING` | Drives to the participant; breadcrumbs recorded. | arrived, or `NEEDS_OPERATOR` → `PAUSED` |
| `GREETING` | Wave if `greeting.wave` is on (`Arms.wave`), joy eyes, then say `greeting_a` rendered with `format_say`. | speech finished |
| `RETURNING` | Default eyes, head centred, `navigator.start_return()`. | `ARRIVED` → `IDLE`; `BLOCKED` or `LOST` → `PAUSED` |
| `IDLE` | `IdleAnimator(variant, seed).start()`. Interval timer is **off**. `allowed` contains `start_task_timer`. | EXP-11 |

Condition B replaces the `GREETING` step (EXP-13); everything else is shared.

## Rules

- **The protocol does not react to the face disappearing.** Unlike the greeting
  behaviour, there is no "Oh, where did you go?" and no restart. Once she has arrived,
  the greeting is spoken in full.
- **Every spoken line is logged** as `exp_say` with the line key, the template and the
  rendered text, and whether the end of speech was confirmed or timed out.
- **Every transition is logged** as `exp_state` with `from`, `to` and `reason`.
- The wave and the greeting are identical in A and B up to the first word that differs.
- If the animation ticket (EXP-07) is not merged yet, `IDLE` simply holds a neutral
  posture; the flow must not depend on it.

## Acceptance criteria

- Against the fake robot: pressing Start produces the states in order, exactly one
  `tts/speak` request whose text is the configured `greeting_a`, and ends in `IDLE`
  with the timer off.
- On the robot: from her marks, with a seated participant 2 to 3 m ahead, she greets
  and returns inside the EXP-01 tolerance, then starts the selected idle animation.
- Changing `greeting_a` in the config changes what is said in the next session.
- If no participant is found she pauses silently, and after Mark arrived the greeting
  continues from where it should.

## Tests

Unit tests in `tests/test_experiment.py` with fake approach and navigator: happy path;
`NEEDS_OPERATOR` during finding and during approach; navigator `BLOCKED` on return;
speech timeout still advances; log contains `exp_start`, the transitions and one
`exp_say`.
