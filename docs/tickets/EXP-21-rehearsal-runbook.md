# EXP-21 · Lab rehearsal, runbook and docs

**Priority** P0 · **Size** M · **Depends on** all P0 tickets · **Unblocks** the pilot

## Why

Code that passes against a fake robot is not yet an experiment. The remaining risks are
physical and human: the floor, the room layout, a seated participant, the researcher's
hands on the keyboard. This ticket is the acceptance test for the whole suite, plus the
documents someone needs to run a session without the people who wrote the code.

## Scope

### 1. Runbook: `docs/experiment_protocol.md`

- **Room.** Where Misty's spot is, marked with tape at her wheels and facing the
  participant's seat; at least 0.6 m of clear floor on the line she drives home along
  (the front range sensors stop her at 0.30 m, EXP-04); participant's seat 2 to 3 m
  straight ahead; the card table beside her spot; nothing on the floor between them;
  where the researcher sits.
- **Before each participant.** Power, battery, volume, cards stacked with the Queen of
  hearts in, Ollama running (condition B with vision compliment), pre-flight, Misty on
  her marks.
- **Running a session.** Condition and order (and how the suggested order works), Start
  experiment, the name in condition B, when to press Start task timer, the three task
  buttons and their keys, what each state on the card means.
- **When something goes wrong.** One short recipe each: participant not found; safety
  stop; Misty off course or not on her marks after a return (STOP, joystick in Setup,
  Set home here, Resume); wrong name typed; a task button pressed by mistake; lost
  Wi-Fi; panel crash (restart, Resume session, Set home here).
- **After.** End experiment, End session, which files to copy, switching Misty off by
  hand (there is no power-off command, EXP-15).
- **The manual check list** for the dashboard from EXP-17.

### 2. Other docs

- `docs/state_machine.md`: add the experiment's states and transitions.
- `README.md`: a "Running the experiment" section linking to the runbook; the new
  environment switches; the `tasks.csv` columns (EXP-19); the new project files.
- `docs/error_handling.md`: the pause and recovery rules from EXP-14.

### 3. Rehearsals on the real robot

With a stand-in participant, seated, doing a real task on the table:

- three complete sessions in condition A and three in condition B, using different
  orders and both idle variants;
- across them, every outcome for every task at least once (success by sensor, success
  by button, Task started then success, reject, timeout);
- one STOP and Resume, one safety stop, one "participant not found", one panel restart;
- two sessions back to back without restarting anything.

Measure and write into this ticket:

| Check | Target |
| --- | --- |
| Interval from arrival home to the next approach | 180 s ± 1 s |
| Response window from end of ask | 30 s ± 0.5 s |
| Position after each return, and after the fifth | within 10 cm; within 25 cm |
| Arrival at the participant: can they reach a bumper from the chair? | yes, every time |
| Approach succeeds without the researcher's help | at least 9 in 10 |
| Misty's lines intelligible from the participant's seat; idle sounds not intrusive | judged by the stand-in |
| Name pronounced acceptably for five test names | judged by the stand-in |
| Recordings complete (`misty.mp4`, laptop, on-robot audio) with face tracking running | yes |
| `tasks.csv` matches what happened | yes, checked against the video |

### 4. Sign-off

The README's "Decisions the researchers still need to make" all answered and the
answers written into the config; final wording of every line entered; the consent form
checked against what is recorded (video, name, picture for the compliment).

## Acceptance criteria

- The table above is filled in and every target is met, or a follow-up ticket exists
  for each miss (EXP-22 for drift).
- Someone who did not write the code runs a full session in each condition from the
  runbook alone.
- The docs listed in part 2 are updated in the same pull request as the runbook.
