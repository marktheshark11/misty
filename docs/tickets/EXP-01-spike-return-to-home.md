# EXP-01 · Spike: choose the return-to-home method

**Priority** P0 · **Size** S (half a day with the robot) · **Depends on** nothing · **Unblocks** EXP-03, EXP-04, EXP-22

## Why

Misty leaves her spot five times per session (greeting plus four tasks) and must end up
back on it each time, facing the room. Nothing in the code does this today. The brief
proposes recording the motor commands on the way out and reversing them. Before building
anything, measure that idea against the alternatives on the real robot and the real
floor, because the choice decides what EXP-03 and EXP-04 look like.

## Candidates

| | Method | How the way back is driven | Concern to test |
| --- | --- | --- | --- |
| A | **Command replay** (the brief's idea). Log every `Base.drive(linear, angular)` with its timestamp during the approach; play the log backwards with the velocities negated. | Backwards, open loop | Errors add up twice: commands are held for one loop period (`LOOP_PERIOD`, 0.15 s) plus Wi-Fi jitter, and the wheels do not follow commands exactly. Driving backwards has one rear range sensor and no camera, and the participant cannot follow a reversing robot in tasks 2 and 4. Anything not sent through the log (a joystick correction, a safety stop) breaks it. |
| B | **Odometry.** Integrate a pose `(x, y, heading)` from the `IMU` yaw and `DriveEncoders` events. Drive back with turn, straight, turn legs, closing the loop on the measured pose from the PC. | Forwards, closed loop | Unknown payload units and rates; Wi-Fi delay in the control loop near the target. |
| C | **Odometry plus Misty's own heading-hold commands.** Same pose as B, but each leg is one `drive_heading` (`POST drive/hdt`: heading, distance, timeMs, reverse) or `drive_arc` (`POST drive/arc`) call, which hold an IMU heading on the robot itself. | Forwards, closed loop on the robot | Whether these commands behave on our firmware, and how accurate `distance` is. |

B or C is the expected winner. They measure what the robot did, so manual corrections
count automatically, the heading is re-aligned to an absolute IMU yaw on every return
instead of accumulating turn errors, and Misty faces forward while the participant
follows her. Misty's SLAM mapping is out of scope: too heavy for a two-metre trip.

## What to do

1. Add `scripts/check_odometry.py`, in the style of `scripts/check_head.py`: subscribe to
   `IMU` and `DriveEncoders`, print the raw payloads, and write them to a CSV under
   `var/`.
2. Establish the facts EXP-03 needs:
   - encoder fields and units: drive a taped 1.00 m and compare;
   - yaw range (0 to 360, or ±180), wrap behaviour and sign (does a left turn increase yaw?): rotate 90° and 360° by hand;
   - event rates at debounce 50 ms and 100 ms, and typical delay;
   - whether both events keep arriving while the AV stream is running (session recording) and while face detection is on.
3. Write throwaway versions of A, B and C. For each, run 10 round trips: out about 2 m
   to a target 20° off straight ahead, using the real `ApproachController`, then back.
   Mark the wheel positions with tape at the start; measure position error with a tape
   measure and heading error with a protractor or a phone compass.
4. Run 5 consecutive round trips without re-homing, to see the accumulated drift a full
   session would produce.
5. Repeat the best method once with a joystick nudge in the middle of the outbound leg.

## Acceptance criteria

- A results table (method × mean and worst position error, heading error, 5-trip drift)
  is added to this ticket, with the raw CSVs kept under `var/`.
- The payload facts from step 2 are written down here, with one sample message each.
- A method is chosen. Target: at most 10 cm and 10° after one trip, at most 25 cm after
  five. If nothing meets it, EXP-22 becomes P0 and is scheduled with EXP-04.
- If C is chosen, the ticket states which firmware version it was tested on.

## Out of scope

Production code. `scripts/check_odometry.py` stays as a diagnostic; the throwaway
drivers are deleted.
