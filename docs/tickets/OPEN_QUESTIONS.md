# Open questions before development starts

Decisions the tickets in this folder depend on. Each has a default, so nobody is
blocked by silence, but the first four change what gets built and are cheap to answer
now and expensive to reverse later. Write the answer on the **Answer** line under each
question; the tickets named there should then be edited to match.

The numbers in brackets, such as (README 5), point at the short decision table in
[README.md](README.md).

## At a glance

| # | Question | Who | Holds up | If nobody answers |
| --- | --- | --- | --- | --- |
| Q1 | Is Misty's own camera video part of the data? | Researchers | EXP-05; scope of EXP-02 | We build stream sharing (EXP-05, about three days) |
| Q2 | What is the room layout, and how exactly must she return? | Researchers | EXP-01, tuning in EXP-04 and EXP-06 | The spike runs on whatever floor is free and may need repeating |
| Q3 | Is the team happy for the experiment to run inside the panel process? | Whoever owns the panel and the refactor | EXP-09 and everything after it | In-process, as ticketed |
| Q4 | When is the pilot, and who is building? | Researchers | What gets cut | Full scope, about 55 person-days |
| Q5 | How are condition, task order and idle variant assigned to a participant? | Researchers | EXP-16 | Picked by hand with a suggested order |
| Q6 | Tasks 2 and 4: when does Misty start leading? | Researchers | EXP-12 | Both ways are built, switchable |
| Q7 | Compliment in B: generated, fixed, or confirmed by the researcher? | Researchers | EXP-13 | Generated, with a fixed fallback |
| Q8 | What personal data may be stored? | Researchers, with the consent form | EXP-13, EXP-19 | Name in the logs, compliment picture on disk |
| Q9 | What exactly counts as completing each task? | Researchers | EXP-12, EXP-19 | Rules as listed under Q9 |
| Q10 | What happens at the end? | Researchers | EXP-11, EXP-15 | She idles after task 4; "shut down" means inert, not powered off |

---

## Answer before any ticket starts

### Q1 · Is Misty's own camera video part of the data? (README 5)

**Why it matters.** Misty has one camera stream. Today the session recorder and the
PC face tracker cannot both use it, and switching the stream on disables her on-board
face detection. So recording her camera and approaching by face tracking, at the same
time, needs new code.

| Option | What gets built | What you get |
| --- | --- | --- |
| a. Yes, her video is data | EXP-05: the recorder shares its frames with the tracker. EXP-02 first checks whether two readers on one stream already work. | First-person video of the participant while she faces them, plus the stream's audio. One more thing that can go wrong on Wi-Fi. |
| b. No, a room camera is enough | Experiment sessions run with Record Misty off; the tracker owns the stream. EXP-05 shrinks to a few lines. | The laptop camera's view of participant and robot together. Audio from the laptop microphone. |

**Recommendation.** Choose (b) if what you will code from video is what the participant
does (gets up, presses, follows, ignores): a room view shows that better than Misty's
own camera, which only sees the participant while she is facing them. Choose (a) if you
want faces or gaze during the ask.

> **Answer: There is no need to record video from Misty's own camera beyond doing the compliment**

### Q2 · What is the room layout, and how exactly must she return?

**Why it matters.** Four things about the room decide whether the navigation and
approach tickets work as written:

- The return-to-home spike (EXP-01) is only worth running on the real floor, over the
  real distance.
- During a session her front range sensors stop her when anything is closer than
  0.30 m while she drives. A spot tight against the wall she drives towards would end
  every return in a safety stop.
- She is about knee height. If the participant sits behind a desk, the desk hides
  their face from her and blocks her path, so she has to come up **beside** the chair
  across open floor. The first approach relies on the participant looking at her;
  later approaches go to the remembered position (EXP-06).
- For task 1 the participant has to reach a bumper on her base. For tasks 2 and 4 a
  standing person, the robot and a card table all have to fit at her spot.

**What I need from you:** a sketch with distances showing

1. her spot, which way she faces there, and the distance to the nearest wall ahead of
   and behind her;
2. the participant's chair and desk, and which side of the chair is open floor;
3. where she should stop relative to the chair, and whether the participant is
   expected to stay seated to press the bumper;
4. the card table;
5. where the researcher sits;
6. the floor surface (carpet, vinyl, thresholds, cables).

And one number: **how far from her marks may she end up before it matters to you?**
The tickets assume 10 cm after one trip and 25 cm after five. If "roughly back in her
corner", say within 40 cm, is good enough, EXP-22 can be dropped now.

**Recommendation.** Spot at least 0.6 m clear of any wall on the line she drives home
along; chair 2 to 3 m from the spot in a straight line with nothing on the floor
between; card table to the side of the spot, not behind it.

> **Answer: She will be at least 3m away from the participant on start and at least 1m away from the nearest wall facing the participant. Participants are expected to sit on the floor. She should stop using the current distance of around 50cm. The card table is close enough to her idle spot that she doesn't need to approach specifically that.**

### Q3 · Is the team happy for the experiment to run inside the panel process?

**Why it matters.** This is the foundation under EXP-09 to EXP-17. Today anything that
drives Misty by itself runs as a separate process started from the Behaviours panel,
and the dashboard can only start it, stop it and read its printed output. The
experiment needs much more: buttons that change what she does next, timers shown live,
sensor presses that complete tasks, and every step written to the session log.

| Option | Cost | Trade-off |
| --- | --- | --- |
| a. Inside the panel process, as a state machine on its own thread (ticketed) | Nothing extra | Shares the buttons, timers, sensor stream and crash-safe log directly. A bug in it runs in the same process as the panel; EXP-09 contains it by stopping the wheels and pausing. |
| b. A separate behaviour process, like the others | Roughly one more medium ticket: a command channel in, an event channel out, and a copy of its state for the UI | Crash isolation and consistency with the Behaviours panel; more moving parts and harder recovery after a crash. |

**Recommendation.** (a).

> **Answer: Yeah let's do a**

### Q4 · When is the pilot, and who is building?

**Why it matters.** Going by the sizes on the tickets, which are estimates and not
measurements, the P0 tickets come to about 50 person-days and P0 plus P1 to about 55.
With three people on the parallel tracks in the README that is four to five weeks. If
the date is closer than that, something has to go, and it is better chosen now.

**What I would cut first, in this order:**

1. EXP-18, the settings editor: edit `var/ui_config.json` by hand (already P2).
2. The generated compliment: use one fixed line (see Q7). Removes the picture, the
   vision model and its pre-flight check from EXP-13.
3. EXP-05, if Q1 is answered (b).
4. The suggested task order in EXP-16: use an assignment sheet on paper and pick the
   order by hand.
5. Rebuilding the experiment after a panel crash (part of EXP-14): accept that a crash
   loses that participant's session.
6. One of the two idle animations: build "working" first, "sleeping" after the pilot.

What I would not cut: the two spikes, STOP and pause (EXP-14), the remembered-position
approach (EXP-06), `tasks.csv` (EXP-19) and the rehearsals (EXP-21).

> **Answer: Bro do not fucking remove the generated compliment. It's already done and the basis of everything wtf. We can remove suggested task order yeh. Have the rebuild tho.**

---

## Answer before the named ticket starts

### Q5 · How are condition, task order and idle variant assigned? (README 8) · EXP-16

**Why it matters.** In a between-subjects study the worst dashboard mistake is running
a participant in the wrong cell. The ticket removes the remembered default and makes
the researcher choose each time, with the next Latin-square row suggested by counting
earlier sessions. That still leaves three choices to a person under time pressure.

| Option | How it works |
| --- | --- |
| a. Chosen by hand (ticketed) | Condition toggle, order presets with a suggestion, idle select. |
| b. Assignment sheet | You prepare a CSV in advance (participant ID, condition, order, idle variant) and load it in Setup. Typing the participant ID fills in everything; an override is possible and logged. About the same effort as (a). |

Also needed either way:

- how many participants per condition (a multiple of four keeps the Latin square
  balanced within each condition);
- whether the idle variant is one choice for the whole study or a second factor. If it
  is a factor, the order rotation has to be balanced per condition and variant, not
  just per condition.

**Recommendation.** (b), if you will randomise in advance anyway.

> **Answer: A is good enough**

### Q6 · Tasks 2 and 4: when does Misty start leading? (README 1) · EXP-12

| Option | What the participant sees | Effect on the data |
| --- | --- | --- |
| a. When the researcher presses Task started (ticketed default) | She asks, then waits beside them like in the other tasks. When they get up, she turns and leads. If they do nothing for 30 s she leaves alone. | The 30 s window means the same thing in all four tasks, so latencies are comparable. Her departure depends on the researcher's key press, equally in both conditions. |
| b. Right after asking | She asks, turns and drives off. They follow or they do not. | More natural "follow me". A timeout has no visible consequence because she has already gone, and following a moving robot is a different decision from answering a waiting one. |

Both are built unless you decide now; deciding removes one code path and its tests.

**Recommendation.** (a).

> **Answer: Let's do a**

### Q7 · Compliment in B: generated, fixed, or confirmed? (README 2) · EXP-13

| Option | How it works | Weakness |
| --- | --- | --- |
| a. Generated, fixed fallback (ticketed default) | The existing vision model looks at a picture and names a piece of clothing: "I like your blue shirt." If it fails or is slow, a fixed line is used. | Nobody checks what the model said before Misty says it. Participants who get the fallback form a second kind of condition B. It is logged, but it is a split inside the cell. |
| b. One fixed line for everyone | You write it. No picture, no model. | Kind rather than personal. |
| c. Generated, confirmed by the researcher | The model's suggestion appears next to the name field, editable; one Enter confirms name and compliment. | One more thing to glance at during the greeting. Small addition to EXP-13 and EXP-17. |

**Recommendation.** (c) if noticing something about this particular person is part of
what "personalised" means in your design; (b) if the compliment is only there to be
warm. I would avoid (a) on its own.

> **Answer: Let's do c**

### Q8 · What personal data may be stored? (README 6) · EXP-13, EXP-19

Three things to check against the consent form and data plan:

- **The name in the logs.** Since `ae5763f` the name is written to `meta.json` and
  `events.jsonl`, and from there to the CSV exports. The tickets keep that. Leaving it
  out of the logs is a small change if decided before EXP-19, but note the recordings
  will contain it regardless, because Misty says it aloud.
- **The picture for the compliment** (only if Q7 is a or c). It is analysed by a model
  running on the laptop, so it does not leave the machine, but it is saved to
  `var/recent_images/` and overwritten at the next participant.
- **Video and audio** of the participant, from Misty, the laptop, or both (Q1).

> **Answer: All these are ok**

### Q9 · What exactly counts as completing each task? · EXP-12, EXP-19

| Sub-question | Assumed |
| --- | --- |
| Do sensors complete tasks 1 and 2 by themselves, or does the researcher always press Task successful? | Sensors do, and the button also works. |
| Task 1: which bumpers count? | Any of the four. |
| Task 1: will a bumper be marked as "the button"? | Not assumed. Affects only the wording of the ask. |
| Task 2: does a head pat at the participant's seat count? | No, only at her spot. |
| Task 3: does any answer count, or only "O"? | Any answer; right or wrong is recorded with a response code. |
| Should a wrong or partial attempt be recordable as its own outcome? | No. Outcomes are success, rejected, timeout, aborted. |

One consequence to be aware of: completion times for tasks 1 and 2 come from a sensor
and are exact; for tasks 3 and 4 they include the researcher's reaction time. That is
the same in both conditions, so it does not bias A against B, but it does affect
comparisons between tasks.

> **Answer: Assumptions are ok**

### Q10 · What happens at the end? (README 3, 4) · EXP-11, EXP-15

| Sub-question | Assumed |
| --- | --- |
| After the fourth task | She returns and idles with no timer until End experiment. |
| "Shut down" | She stops where she is, takes an off-duty look and does nothing more. Her power stays on: the bundled SDK has a reboot command but no power-off, so the switch is manual. |
| Does she say goodbye? | No, unless you write a line. |
| Does End experiment also end the session and export? | No. It offers to, so a debrief can still be recorded. |

> **Answer: End experiment ends the session and exports. Otherwise assumption is ok**

---

## Can wait until the pilot

These are config values or rehearsal findings. Development does not depend on them.

| Item | Where | Note |
| --- | --- | --- |
| Final wording of every line (README 7) | EXP-08 | Only the condition A greeting is yours verbatim; the rest are my drafts. |
| Which idle sounds and eye images, and how loud | EXP-07 | Needs listening on the robot. |
| Where she stops relative to the chair | EXP-06 | Tuned with a seated stand-in. |
| Whether she waves in the greeting | EXP-08 | On, in both conditions. |
| Whether she says anything on reject or timeout | EXP-08 | Nothing. |
| Keys for the three task buttons | EXP-17 | G, Y, X, and T for the timer. |
| Language | | English assumed: the brief's line is English and speech is fixed to `en-US`. Tell me now if not, because that one is not a config value. |
| Where the tickets live | | Files in this folder. I can file them as GitHub issues. |

## Not yours to decide: the spikes settle these

They need about half a day each with the robot in the lab, which is the only thing to
arrange.

| Question | Settled by |
| --- | --- |
| Reverse the motor commands, or measure position with the IMU and wheel encoders? | EXP-01 |
| Can two readers share the camera stream, or must the recorder hand frames to the tracker? | EXP-02 (only if Q1 is a) |
| Is drift correction at the spot needed? | EXP-01 numbers against the Q2 tolerance, then EXP-22 |
| Do the stock sound and image names in EXP-07 exist on our robot? | A look at the robot's lists during EXP-07 |
