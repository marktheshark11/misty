# EXP-05 · Camera frames for face tracking during a recorded session

**Priority** P0 · **Size** M (S if EXP-02 found that two RTSP clients work) · **Depends on** EXP-02 · **Unblocks** EXP-06

## Why

Implements the outcome of EXP-02 so `PcFacePerceptor` can track a face while the session
is recording Misty's camera. Written here for the expected outcome, "tap the recorder";
adjust if the spike decided otherwise.

## Scope

- **`RecorderFrameSource`** implementing the `FrameSource` protocol from
  `src/misty_app/perception/pc_vision/sources.py` (`start`, `wait_for_frame(after_seq,
  timeout) -> FramePacket | None`, `close`).
- **Tap in `MistyRecorder._preview`** (`src/misty_app/study/recorder.py`). Every packet
  is already decoded there; today only every Nth frame is converted for the JPEG
  preview. Publish frames to registered taps at the rate chosen in EXP-02, as BGR
  arrays **before** the preview rotation, because `PcFacePerceptor` applies its own
  `OrientationResolver` using `StreamConfig.rotate`.
- **Ownership.** `RecorderFrameSource.close()` must not stop the AV stream or re-enable
  the camera service: the recorder owns the stream. `MistyRtspSource.close()` does both,
  which is why it cannot be reused here.
- **Selection.** A small factory used by the experiment runner: recording active →
  `RecorderFrameSource`; otherwise → `MistyRtspSource(robot.camera, MISTY_IP,
  StreamConfig())`, so rehearsals with Record Misty off still work. `--webcam` style
  `LocalWebcamSource` stays available for desk testing.
- **Gaps.** While the recorder is reconnecting, `wait_for_frame` returns `None`; the
  perceptor already treats that as "no data" and the approach stops the wheels after
  `FACE_LOST_AFTER`.
- `PcFacePerceptor` picks its rotation from the source's class name
  (`type(source).__name__ == "LocalWebcamSource"`). Replace that with an explicit
  attribute on the source while here, so a third source type cannot be mis-detected.

## Acceptance criteria

- With a session recording Misty, the perceptor tracks a face at the rate from EXP-02
  for ten minutes, and `misty.mp4` plays back complete.
- Recorder dropouts over those ten minutes are no higher than in a run without tracking.
- Stopping the experiment's perceptor leaves the recording running; ending the session
  leaves no stream behind (`avstreaming/stop` and `services/camera/enable` sent once).
- With Record Misty off, the same experiment code tracks through `MistyRtspSource`.

## Tests

- Unit: a fake recorder pushing synthetic frames; `wait_for_frame` ordering, timeout,
  and that `close()` sends no robot commands.
- Integration, using the existing `MISTY_RECORD_SOURCE` file hook: start a recording
  from a video file and assert the frame source delivers frames while the MP4 grows.
