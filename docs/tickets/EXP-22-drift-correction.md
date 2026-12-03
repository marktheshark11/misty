# EXP-22 · Drift correction at the home spot (only if needed)

**Priority** P2, becomes P0 if EXP-01 or the rehearsals miss the drift target · **Size** M · **Depends on** EXP-01 · **Unblocks** nothing

## Why

Dead reckoning accumulates error. Each return re-aligns Misty's heading to the IMU, but
her position is only as good as the encoders, and five round trips add up. If she ends
the session 40 cm from her marks, the card table for task 4 is no longer "at her spot"
and the scene differs between the first and last task.

Do this ticket only if the numbers demand it: more than 10 cm after one trip or more
than 25 cm after five, measured in EXP-01 or EXP-21.

## Options

| | Option | How | Notes |
| --- | --- | --- | --- |
| 1 | **Wall distances.** | Define home as "d1 from the wall ahead, d2 from the wall behind or beside", read from the range sensors the session already subscribes to (`TimeOfFlight`). After arriving, nudge until the readings match. | No new hardware. Needs the spot to be near flat walls, and must not fight the 0.30 m safety stop. Corrects one or two axes depending on which sensors see a wall. |
| 2 | **A printed marker seen by the PC.** | Put an ArUco marker on the wall at the spot. Detect it in the frames from EXP-05 (`cv2.aruco`), compute Misty's offset, correct the last leg. | Works while recording, since it uses the shared frames. Needs the marker in view on the final approach, which means arriving facing the wall and then turning to face the room. |
| 3 | **Misty's own tag detector.** | `start_ar_tag_detector` and `ArTagDetection` events exist in the bundled SDK. | Unknown whether it runs while the AV stream is on. Test before choosing. |
| 4 | **The researcher.** | Between tasks, if she is visibly off: STOP, joystick, Set home here, Resume (already built in EXP-14). | Zero code, but it is an intervention the participant can see, and it depends on the researcher noticing. Acceptable as a rare fallback, not as the plan. |

## What to do

1. From the EXP-01 and EXP-21 measurements, decide which axis drifts and by how much.
2. Pick the cheapest option that fixes that axis; prototype it on the real spot.
3. Build it into `HomeNavigator` as a final "dock" step after `ARRIVED`, with a time
   limit, so a failed correction leaves her where dead reckoning put her rather than
   hunting forever.
4. Log the correction applied on each return, so drift can be reported.

## Acceptance criteria

- Twenty consecutive round trips end within 10 cm and 10° of the marks.
- The docking step adds at most 5 s to a return and is not noticeable as hunting.
- If the reference (wall or marker) is not found, she stops where she is, the return
  still counts as arrived, and the miss is logged.
