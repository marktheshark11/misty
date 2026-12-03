# EXP-07 · Idle animations: working and sleeping

**Priority** P1 · **Size** M · **Depends on** nothing · **Unblocks** EXP-10

## Why

Between interactions Misty is "over in the corner doing her own tasks". The brief asks
for two selectable versions of that:

- **Working:** staying almost entirely in place with small motions, looking around with
  different facial expressions, making small thinking noises.
- **Sleeping:** head down, eyes closed, occasionally waking for a moment, looking
  around, then back to sleep.

## Scope

New module `src/misty_app/behaviours/idle.py`.

```python
class IdleAnimator:
    def __init__(self, robot, variant: str, seed: int, config): ...
    def start(self) -> None                 # own daemon thread
    def stop(self, graceful=True) -> None   # returns once the posture is neutral again
```

**Working.** Every 3 to 8 s, one of: look down at the "desk" (pitch a little positive,
yaw ±15 to 30°); glance to one side (yaw ±40°) and back; small head tilt (roll ±10°);
small arm movement around the rest position; change of eye image. Every 20 to 40 s, one
short "thinking" sound at low volume.

**Sleeping.** Head down (positive pitch, towards the +25° limit: in this code base
negative pitch looks up), closed-eye image, arms at rest, chest LED off or dim. Every
45 to 120 s: open the eyes, lift the head, look left and right for 2 to 4 s, then back
down. Switch off automatic blinking while asleep (`set_blinking`) and restore it on
stop.

**Rules for both.**

- **No wheel commands.** "Almost entirely in place" is head, arms, eyes, LED and sound
  only, so the home pose from EXP-04 stays valid. If the researchers want a visible
  body wiggle, add it later as paired left and right turns through the navigator.
- **Interruptible.** Every pause is an `Event.wait`, never `time.sleep`.
  `stop(graceful=True)` plays a short finish (for sleeping: eyes open, head up; at most
  2 s) and returns with head centred, default eyes, arms at rest. `stop(graceful=False)`
  is for STOP and returns within 0.3 s.
- **Never talks over Misty.** The animator is stopped before any speech and plays no
  sound within 2 s of being started.
- **Reproducible.** All randomness comes from `random.Random(seed)`. The seed is chosen
  at experiment start and logged; individual movements are not logged.
- **Assets from config** (`idle` section, EXP-08): lists of eye images and sound clips
  per variant. Stock candidates to audition on the robot: `e_Sleeping.jpg`,
  `e_SleepingZZZ.jpg`, `e_Sleepy.jpg`, `e_ContentLeft.jpg`, `e_ContentRight.jpg`,
  `e_DefaultContent.jpg`, and for sounds `s_Boredom.wav`, `s_Distraction.wav`,
  `s_Awe.wav`. These names are from memory of Misty's stock assets: check them against
  `GET /api/images/list` and `GET /api/audio/list` on our robot, or upload three or
  four short custom clips. Missing files are skipped with a log line, never an error.

**Robot layer additions** (keeping one owner per body part): `Voice.play_clip(name,
volume)` wrapping `play_audio`; `Eyes.set_blinking(on)`; new `Expression` members for
the images actually used.

**Tuning script.** `scripts/run_idle.py --variant working|sleeping [--seed N]`, like
`scripts/run_approach_only.py`, so the animations can be judged without the panel.

## Acceptance criteria

- Each variant runs for 10 minutes on the robot; she has not moved from her tape marks.
- A bystander can tell which variant is which without being told.
- `stop()` during any movement returns within 2 s (graceful) or 0.3 s (not) and leaves
  head centred, default eyes, blinking on.
- Two runs with the same seed produce the same sequence of commands.
- The sound level is judged acceptable in the lab with the participant's task running;
  the chosen volume is written into the config.

## Tests

`tests/test_idle.py` with a recording fake robot and a fake clock: no `drive` call is
ever made; same seed gives the same command list; `stop()` restores posture from every
phase; a missing asset is skipped.
