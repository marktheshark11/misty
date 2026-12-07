# Running the experiment

How to run a session of the between-subjects experiment (condition A: non-personalised,
condition B: personalised) from the dashboard. For how it is built, see
[`state_machine.md`](state_machine.md) and the tickets in [`tickets/`](tickets/README.md).

## What Misty does

1. **Greeting.** She looks for the participant, drives up, waves and greets them.
   In condition B she asks for their name, waits until you have typed it, greets them by
   name and compliments something they are wearing.
2. **Idle.** She drives back to her spot and plays the idle animation (working or sleeping).
3. **Tasks.** When you start the task timer, a task follows every 3 minutes, in the order
   you chose: she drives up, asks, and waits 30 seconds for a reaction. Afterwards she
   returns to her spot, and the next 3 minutes start when she arrives.
4. **End.** After the fourth task she idles until you press End experiment.

| Task | She asks the participant to | Completed by |
| --- | --- | --- |
| Foot button | press the button on her foot | any bumper, or Task successful |
| Head pat | follow her to her spot and pat her head there | a head touch at her spot, or Task successful |
| Letter | say the 15th letter of the alphabet | Task successful |
| Queen of hearts | follow her to her spot and find the Queen of hearts | Task successful |

## Once, before the first participant

These have not been checked on the real robot yet. Do them in this order.

1. **Odometry.** Run `python scripts/check_odometry.py` and follow what it prints: drive
   her 1 m forward and turn her 90° left with the Setup joystick, and compare. This
   confirms the sensor fields, the encoder unit and the turn direction that the way home
   depends on.
2. **Face approach and way home.** With the odometry check passing and a clear floor
   between Misty and the participant, run `python scripts/check_return.py --preview`.
   Put Misty on her tape marks, face her toward a person at least 3 m away, and type
   `GO` when prompted. The script uses the PC face tracker and experiment approach
   controller to drive up to the face, then uses the experiment's home navigator to
   retrace the route. Measure her offset from the tape marks and check that she faces the
   original direction. If that works, start an experiment session with rehearsal timings
   (Setup → Experiment → Rehearsal) and watch three round trips. She should end within
   about 10 cm of her tape marks. If she turns away from where she should go, set
   `nav.turn_sign` to `-1` in `var/ui_config.json` under `experiment`.
   To test backing along the route without the 180° turn, add `--reverse-return`; leave
   the full path behind Misty clear. This is a test option and does not change the
   experiment's default return behavior.
3. **Idle animations.** `python scripts/run_idle.py working` and `... sleeping`. Pick the
   sounds and eye images in Setup → Experiment; pre-flight tells you if a file name is
   not on the robot.
4. **Wording.** Replace the draft lines in Setup → Experiment. `{name}` is the
   participant's name: spoken in condition B, left out in A.
5. **Compliment model.** `ollama pull qwen2.5vl:3b`, and keep Ollama running during
   condition B sessions.

## The room

- Misty's spot: at least 1 m from the nearest wall, facing the participant. Mark her
  wheels with tape.
- The participant sits on the floor, at least 3 m in front of her, with clear floor in
  between.
- The card table for the Queen of hearts stands next to her spot.
- You sit where you can see both, with the laptop.

## Each participant

1. Put Misty on her tape marks, facing the participant's place.
2. Session tab: type the participant ID, choose **condition A or B** and a **task order**
   (Order 1 to 4, or arrange your own), and the idle animation. Nothing is preselected:
   the line under the order reads back what you chose.
3. Run checks. All should pass; "Vision model" only matters in condition B.
4. Start session, then **Start experiment**. The camera stream takes up to a minute to
   come up the first time.
5. Condition B: when the card says *Misty asked for the name*, type the name the way she
   should say it. Check the suggested compliment (for example "blue shirt"), correct it
   if it is wrong, and press Enter. If the field is empty she gives no compliment.
6. When the participant starts working, press **Start task timer** (T). This also starts
   the Puzzle clock.
7. During each task, use the three buttons below.
8. After the last task, or whenever you need to stop, press **End experiment**. Misty
   stops where she is and looks off duty, the session ends and the files are written.
   Her power stays on: switch her off by hand.

| Button | Key | Use it when |
| --- | --- | --- |
| Start task timer | T | the participant begins working (once) |
| Task started | G | the participant begins to comply. The 30-second limit is lifted. In the two follow-me tasks this is also when she starts leading them to her spot. |
| Task successful | Y | the participant has done it, or answered |
| Reject | X | the participant refuses |
| STOP | Space, Esc | anything looks wrong |

If nobody presses anything for 30 seconds she returns to her spot by herself. Response
codes (keys 1 to 9) and notes still work and are a good place to record, for example,
whether the answer to the letter task was right.

## When something goes wrong

STOP, or a bump or obstacle while she drives, **pauses** the experiment. Her timers
freeze, and you can drive her with the joystick in the Setup tab.

| What happened | What to do |
| --- | --- |
| *Paused: participant not found* | Drive her to the participant, then **Mark arrived**. She carries on with the greeting or the ask. |
| *Paused: safety: bump / front obstacle* | Clear the way and press **Resume**. If what stopped her was the participant, she counts that as arriving and does not pause. |
| *Paused: blocked on the way home*, or she is visibly off her marks | Drive or carry her onto her marks, then **Set home here**. |
| You pressed STOP | **Resume** continues with what she was doing. A line that was cut off is said again. |
| Wrong name typed | Correct it in the name field on the Experiment card and press **Correct name**. |
| The panel crashed or was closed | Restart it, open the Session tab and choose **Resume session**. Put Misty on her marks, press **Set home here**. Finished tasks are kept; a task that was running is recorded as aborted. |
| "could not start" under Start experiment | Usually the camera stream. Check that nothing else is streaming from Misty, then press Start experiment again. |

## Afterwards

The session folder is `var/sessions/<participant>_<timestamp>/`. Besides the usual files
it contains **`tasks.csv`**, one row for the greeting and one per task:

| Column | Meaning |
| --- | --- |
| `participant`, `condition`, `idle_variant`, `order` | from the session |
| `position`, `task` | 0 is the greeting; 1 to 4 are the tasks in the order asked |
| `triggered_by` | `interval`, or `manual` if you used Trigger next task now |
| `triggered_t`, `arrived_t`, `ask_end_t`, `started_t`, `outcome_t`, `home_t` | seconds on the session clock; empty if it did not happen |
| `arrival_mode` | `face`, `memory` (she drove to where the participant was last time), `obstacle` or `manual` |
| `outcome` | `success`, `rejected`, `timeout` or `aborted` |
| `completion_source` | `manual`, or the sensor, for example `sensor:bump:front_left` |
| `response_latency_s` | from the end of the ask to Task started, or to the outcome if that came first |
| `completion_time_s` | from the end of the ask to success |
| `paused_s` | time spent paused during this task; it is already left out of the two values above |

Times for the foot button and head pat come from a sensor and are exact. For the other
two they include your reaction time.

## Rehearsing without the robot

```
python tests/fake_misty.py
MISTY_IP=127.0.0.1:8001 MISTY_EXPERIMENT_PERCEPTOR=onboard python scripts/run_panel.py
```

The fake robot drives, reports odometry and has a participant 3 m in front of it. Make
the face visible, press a bumper and pat the head with:

```
curl -X POST 127.0.0.1:8001/api/debug/face  -d '{"seen": true}'
curl -X POST 127.0.0.1:8001/api/debug/bump  -d '{"sensor": "FrontLeft", "isContacted": true}'
curl -X POST 127.0.0.1:8001/api/debug/touch -d '{"sensor": "HeadFront", "isContacted": true}'
```

Send the same with `false` to release. `MISTY_EXPERIMENT_PERCEPTOR=onboard` makes the
experiment use Misty's own face detection instead of the PC face tracker, which needs a
real camera stream.
