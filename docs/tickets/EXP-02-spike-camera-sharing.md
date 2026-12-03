# EXP-02 · Spike: face tracking while the session records Misty's camera

**Priority** P0 · **Size** S · **Depends on** nothing · **Unblocks** EXP-05, EXP-06

## Why

The experiment needs two things from Misty's camera at once: the session recording
(`misty.mp4`) and face tracking for the approach. Today they exclude each other.

- `MistyRecorder` (`src/misty_app/study/recorder.py`) switches on AV streaming and reads
  `rtsp://<misty>:1936`. `BUSY_WITH = {"main_remote"}` makes the panel refuse the
  PC-vision behaviour while a recording runs, and the README lists this under Limits.
- Switching on AV streaming turns off Misty's camera service, so on-board face detection
  (`OnboardFacePerceptor`) and `Camera.take_jpeg()` stop working while recording.
  `PROJECT_GUIDE.md` section 6.1 says so and `Camera.stop_av_stream()` re-enables the
  service afterwards; confirm it on the robot as part of this spike.

## Options

| | Option | Cost | Risk |
| --- | --- | --- | --- |
| 1 | A second RTSP client: the perceptor opens the same URL the recorder is reading. | Almost none: skip starting and stopping the stream when the recorder owns it. | Misty's RTSP server may not serve two clients, or may drop frames for both. |
| 2 | Tap the recorder: it already decodes every video packet for the 5 fps preview (`MistyRecorder._preview`). Publish those frames to the perceptor through the `FrameSource` protocol. | Moderate (EXP-05). | Tracking CPU in the panel process; must not disturb the recording. |
| 3 | Do not record Misty's camera in experiment sessions; record the room with the laptop camera only, and let the perceptor own the stream. | None. | Loses Misty's point of view and the stream audio. Needs the researchers' agreement (README decision 5). |
| 4 | On-board face detection with no recording. | None. | Slow and laggy, which is why PC vision was built. |

## What to do

1. Confirm the camera-service fact above: start a session with Record Misty on, then
   call `faces/detection/start` and watch for `FaceRecognition` events.
2. Try option 1 for ten minutes: session recording on, plus a second reader on the same
   URL (`ffplay`, or `python scripts/run_remote.py` with the stream start and stop
   skipped). Note frame rates on both, recorder dropouts (`recording` events with action
   `dropout`, and `audio.dropouts` in the state payload), and whether a reconnect of one
   client disturbs the other.
3. Measure the tracker's cost: run `FaceTracker` at 24, 12 and 8 fps on recorded frames
   and note CPU use and whether tracking still holds a walking person.
4. Ask the researchers whether Misty's own video is required.

## Acceptance criteria

- The four findings above are written into this ticket.
- One option is chosen and EXP-05 is updated to match: either "two clients work, EXP-05
  is a small change" or "tap the recorder, EXP-05 as written" or "no Misty recording in
  experiment sessions".
- The chosen frame rate for tracking during a recording is stated.
