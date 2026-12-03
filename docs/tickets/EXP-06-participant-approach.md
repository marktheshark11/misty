# EXP-06 · Find and approach the participant

**Priority** P0 · **Size** M · **Depends on** EXP-04, EXP-05 · **Unblocks** EXP-10, EXP-11

## Why

Misty approaches the participant five times: once to greet, then once per task. The
existing scan and approach (`HeadScanner`, `ApproachController`) do the driving well,
but `GreetAndPetBehaviour` wraps them in rules that do not suit an experiment: it gives
up and says "Oh, where did you go?" when the face is lost for 8 s, and it has no notion
of a place to go back to. During a task the participant is seated and looking at their
work, so a face may not be visible at all.

## Scope

New class in `src/misty_app/behaviours/participant_approach.py`, composed from the
existing parts. No change to `GreetAndPetBehaviour`.

```python
class ApproachStatus(Enum): SEARCHING, DRIVING, ARRIVED, NEEDS_OPERATOR

class ParticipantApproach:
    def __init__(self, robot, perceptor, navigator, config): ...
    def start(self) -> None
    def step(self) -> ApproachStatus
    def cancel(self) -> None
    def mark_arrived(self) -> None       # operator override: "she is there now"
    arrival_mode: str | None             # "face" | "memory" | "manual"
    participant_pose: Pose | None
```

**First approach (greeting).** Scan with `HeadScanner` until a face is seen, then drive
with `ApproachController.step(perceptor.observation())` until it reports arrival.
`navigator.record()` runs every step. On arrival, store `participant_pose` and the head
pitch that was looking at the face.

**Later approaches (tasks).** Drive to the stored `participant_pose` with
`navigator.start_go_to(...)`. As soon as a face has been seen within the last second
with a fresh distance, hand over to `ApproachController` to finish on the face. Arrival
is whichever comes first: the face is inside the stop band, or the stored pose is
reached. Record which in `arrival_mode`. On arrival, point the head at the face if
there is one, otherwise at the stored pitch.

**When it does not work.**

| Situation | Behaviour |
| --- | --- |
| No face within `find_timeout_s` (default 20 s) on the first approach | `NEEDS_OPERATOR`. The experiment pauses; the researcher drives her with the Setup-view joystick and presses Mark arrived (EXP-14, EXP-17). |
| Face lost mid-drive | Wheels stop after `FACE_LOST_AFTER`, as today. Keep scanning in place for 5 s. Then go to the stored pose if there is one, otherwise `NEEDS_OPERATOR`. No speech. |
| No usable distance for 10 s | Same as face lost. |
| Navigator reports `BLOCKED` or `LOST` | Pass it up as `NEEDS_OPERATOR`. |

**Stop distance.** The current band (`BACKUP_DISTANCE` 1.0 m to `STOP_DISTANCE` 1.5 m)
is measured from camera to face, which for a seated person is mostly height. For task 1
the participant has to reach a bumper. Take the band from the experiment config
(`approach` section, EXP-08) by building the controller with
`dataclasses.replace(load_knobs(), STOP_DISTANCE=..., BACKUP_DISTANCE=...)`, and tune
it in rehearsal with a seated stand-in. Do not change the shared knob defaults.

## Acceptance criteria

- First approach: from 2 to 3 m, with the participant seated and looking at Misty, she
  arrives inside the configured band in 9 of 10 runs.
- Later approaches: with the participant looking down at the table the whole time, she
  arrives within 15 cm of where she stood for the greeting, `arrival_mode == "memory"`.
- With the participant looking up, later approaches end with `arrival_mode == "face"`.
- An empty chair on the first approach produces `NEEDS_OPERATOR` after the timeout, with
  the wheels stopped and no speech.
- `mark_arrived()` stores the current pose as the participant pose.

## Tests

`tests/test_participant_approach.py` with a fake perceptor and the kinematic simulator
from EXP-04: face present → arrives by face; no face → `NEEDS_OPERATOR`; repeat approach
with no face → arrives by memory; face appears halfway → switches to face; face lost
then never returns → falls back to memory; `cancel()` stops the wheels.
