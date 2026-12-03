# EXP-20 · Fake robot and automated protocol test

**Priority** P1 · **Size** M · **Depends on** EXP-03, EXP-11 (extend as EXP-12 to 15 land) · **Unblocks** EXP-21

## Why

A full session takes twenty minutes on a real robot with a person in the chair. The
protocol has to be checkable in seconds, on a laptop, every time someone changes it,
and the researchers need a way to rehearse the dashboard without the robot.
`tests/fake_misty.py` and `tests/test_server.py` already do this for the control panel.

## Scope

### `tests/fake_misty.py`

- **Simulated pose.** Keep `(x, y, heading)`; advance it from the last drive command
  (`drive`, `drive/time`, `drive/stop`, and `drive/hdt` / `drive/arc` if EXP-04 uses
  them); publish `IMU` and `DriveEncoders` on the pubsub socket in the units recorded
  in EXP-01. (Started in EXP-03; finish here.)
- **Debug endpoints**, next to the existing `/api/debug/face`, `/api/debug/tof` and
  `/api/debug/battery`: `/api/debug/bump` and `/api/debug/touch` with
  `{"part": "...", "pressed": true}` (the `state["bump"]` and `state["touch"]`
  dictionaries exist but nothing sets them), and `/api/debug/pose` to read the
  simulated pose.
- Accept whatever else the experiment sends (image display, audio play, blink
  settings, LED) and record it in `/api/requests` as it does for other calls.

### A perceptor for tests

PC vision needs video. For the fake, select `OnboardFacePerceptor` (driven by the
fake's `FaceRecognition` events through `/api/debug/face`) with an environment switch
read by the runner's factory, for example `MISTY_EXPERIMENT_PERCEPTOR=onboard`, in the
spirit of the existing `MISTY_RECORD_SOURCE` and `MISTY_UI_TEST_BEHAVIOUR` hooks. The
vision model is replaced by a stub the same way, so tests never need Ollama.

### Tests

- **`tests/test_experiment.py`** (unit, milliseconds): the state machine with a fake
  clock and fake collaborators. Each of EXP-09 to EXP-15 adds its cases here.
- **`tests/test_server.py`** (end to end over HTTP, against the fake robot, with
  interval 2 s and window 1 s in the config):
  1. Condition A, order 1: greeting; task 1 completed by `/api/debug/bump`; task 2 with
     Task started, arrival home, `/api/debug/touch`; task 3 left to time out; task 4
     rejected; End experiment. Assert the sequence of `tts/speak` texts (as the
     existing personal-mode test does with `fake_reqs()`), that no text contains a
     name, the simulated pose is back within tolerance of home after each return, the
     final states, and `tasks.csv`.
  2. Condition B, order 3: name confirmed; assert every ask and the thanks contain the
     name and the compliment line is the fixed fallback (no vision model in tests).
  3. STOP mid-approach, then Resume; safety stop through `/api/debug/tof` during a
     return; End experiment mid-drive.
  4. Two sessions back to back in one panel process.

### Rehearsal without a robot

Extend the README's "To try it without a robot" paragraph: start `tests/fake_misty.py`,
run the panel against it with the test perceptor switch and a rehearsal config, and
walk the whole protocol in the browser, pressing bumpers through the debug endpoints
(or a tiny helper page or `curl` lines given in the README).

## Acceptance criteria

- `python -m unittest discover -s tests -p "test_*.py"` and `python tests/test_server.py`
  both pass and together cover every state transition in the README diagram at least
  once.
- The whole experiment suite adds less than 60 s to the test run.
- No test needs the robot, a camera, the network or Ollama.
- A teammate can follow the README paragraph and click through a complete fake session
  in under five minutes.
