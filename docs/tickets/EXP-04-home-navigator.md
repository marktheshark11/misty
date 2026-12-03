# EXP-04 · Home navigator: set home, retrace, return

**Priority** P0 · **Size** L · **Depends on** EXP-03 · **Unblocks** EXP-06, EXP-10, EXP-12

## Why

After the greeting and after every task Misty "retraces her steps to her original
location". This ticket turns the pose from EXP-03 into that behaviour, using the method
chosen in EXP-01.

## Scope

New module `src/misty_app/behaviours/navigator.py`.

```python
class NavStatus(Enum): IDLE, MOVING, ARRIVED, BLOCKED, LOST

class HomeNavigator:
    def __init__(self, base, odometry, config): ...
    def set_home(self) -> None                 # odometry.reset(); clear breadcrumbs
    def record(self) -> None                   # call every tick while away from home
    def start_return(self, speed_scale=1.0)    # retrace breadcrumbs, then face home heading
    def start_go_to(self, pose, speed_scale=1.0)
    def step(self) -> NavStatus                # one control step; non-blocking
    def cancel(self) -> None                   # stop the wheels, status IDLE
    def at_home(self) -> bool
```

- **Breadcrumbs.** While Misty is away, `record()` stores a waypoint whenever she has
  moved 0.25 m or turned 20° since the last one. Returning visits them in reverse and
  ends at `(0, 0)`, then turns to heading 0 so she faces the room again. This is the
  "retrace her steps" of the brief, done on measured positions. For a straight approach
  it collapses to turn, drive, turn.
- **Legs.** Turn in place to the bearing of the next waypoint (tolerance 5°), drive
  straight while holding that heading, slow down inside 0.3 m, stop inside 5 cm or when
  the remaining distance starts growing. Either PC-side control with `Base.drive` or
  one `drive_heading` / `drive_arc` call per leg, as EXP-01 decided.
- **Step-style API**, like `ApproachController.step`, so the experiment's `tick()` stays
  in charge and the class can be tested without threads.
- **Failure handling.** `odometry.age() > 0.5 s` while moving: stop, `LOST`. A leg that
  takes more than twice its expected time plus 3 s, or no progress for 2 s: stop,
  `BLOCKED`. The experiment turns both into PAUSED (EXP-14).
- **Speeds and tolerances** come from the experiment config (`nav` section, EXP-08), not
  from `ApproachConfig`: the 19 approach knobs are a tested API contract. Cap every
  speed at the session's `drive_cap` setting, like cue and manual driving.
- **Leading the participant** (tasks 2 and 4) is `start_return(speed_scale=...)` with a
  slower speed from the config.
- Add any missing `Base` methods here (`drive_heading`, `drive_arc`, `drive_time`):
  `Base` stays the only sender of wheel commands.

## Lab constraint to record in the runbook

The session's safety stop fires when a front range sensor reads under 0.30 m while
driving (`SensorMonitor._safety`). If the spot is closer than that to a wall in the
direction Misty drives home, every return ends in a safety stop. Keep at least 0.6 m of
clear floor ahead of the last leg, or choose a spot she re-enters while facing the room.

## Acceptance criteria

- On the robot, 10 round trips (face approach out, navigator back) meet the EXP-01
  target: at most 10 cm and 10° per trip, at most 25 cm after five in a row.
- A joystick nudge during the outbound leg does not make the return worse.
- `cancel()` stops the wheels within one control step.
- Pulling the Wi-Fi mid-return stops the wheels and yields `LOST`, not a runaway.

## Tests

`tests/test_navigator.py` with a small kinematic simulator standing in for `base` and
`odometry` (no robot, no sleeping): return from several poses including behind and
beside home; with 5 % encoder noise; breadcrumb path with a dog-leg; `cancel()`
mid-leg; stale odometry; blocked wheels (commands sent, pose not changing).
