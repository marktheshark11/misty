# EXP-03 · Odometry in the robot layer

**Priority** P0 · **Size** M · **Depends on** EXP-01 · **Unblocks** EXP-04, EXP-20

## Why

Returning home, re-approaching the participant from memory, and noticing that Misty has
stopped making progress all need to know where she is relative to her spot. The robot
layer has no pose today: `Base` only remembers whether it sent a drive command.

## Scope

New module `src/misty_app/robot/odometry.py`, exposed as `MistyRobot.odometry`.

```python
@dataclass(frozen=True)
class Pose:
    x: float            # metres, forward from home at reset
    y: float            # metres, left of home at reset
    heading: float      # degrees, 0 at reset, counter-clockwise positive, unwrapped

class Odometry:
    def start(self) -> None          # subscribe IMU + DriveEncoders
    def stop(self) -> None
    def reset(self) -> None          # current pose becomes (0, 0, 0)
    def pose(self) -> Pose
    def age(self) -> float           # seconds since the last update of either sensor
    def raw_yaw(self) -> float       # absolute IMU yaw, for heading-hold commands
```

- Heading comes from the IMU yaw, unwrapped across the 0/360 boundary. Distance comes
  from the mean of the two encoder deltas. `x += d·cos(heading)`, `y += d·sin(heading)`.
  Use the field names, units and signs recorded in EXP-01.
- Callbacks arrive on SDK threads: guard the pose with a lock, as
  `OnboardFacePerceptor` does.
- Parse payloads with `get_prop` (case-insensitive), in line with the rule in
  `MIGRATION_PLAN.md` that only the robot layer reads raw sensor messages.
- `EventBus.subscribe` has no debounce argument today, although the SDK's
  `register_event` accepts one. Add it and pass the rate chosen in EXP-01.
- If EXP-01 showed the encoders are unusable, integrate the commanded velocities from
  `Base.drive` instead and say so in the module docstring. The interface stays the same.

## Fake robot

`tests/fake_misty.py` must answer the same events so the protocol can be rehearsed
without a robot: keep a simulated pose, advance it from the last drive command with
simple differential-drive kinematics, and publish `IMU` and `DriveEncoders` messages in
the real units. (EXP-20 builds on this.)

## Acceptance criteria

- On the robot: drive a rough 1 m square by joystick from the Setup view and end on the
  start marks; `pose()` reads within 10 cm and 10° of zero.
- `scripts/check_odometry.py` prints the live pose.
- With the event link cut (Wi-Fi off for a few seconds) `age()` grows, and the pose
  resumes without a jump in heading when the link returns.
- No module in `misty_app.robot` imports from a higher layer.

## Tests

`tests/test_odometry.py`, feeding synthetic events: straight 1 m; 90° turn then 1 m;
yaw wrapping 359 → 1 and 1 → 359; reverse driving; `reset()` mid-run; `age()` after
silence; out-of-order or missing fields ignored without raising.
