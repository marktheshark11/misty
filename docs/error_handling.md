# Error handling and recovery

This records the recovery behavior of the on-board and PC-vision greeting modes. The implementation now lives in `src/misty_app/behaviours/`, with entry points in `scripts/`; legacy filenames cited below identify the source of the original rules. It covers exceptions, invalid data, timeouts, cancellation, fallback behavior, and cleanup. It does not inventory the bundled Misty SDK's internal error handling.

## Returning to scanning

The shared state machine in `main.py` handles these situations:

| Situation | What the code does | Next state and retry |
| --- | --- | --- |
| Photo attempt finishes without success | Resets movement, eyes, and head position. | `SCANNING`; next interaction attempt is delayed by 10 seconds. |
| Face is lost during capture, approach, greeting, or waiting for a pet | Halts movement, calls `greeting.stop()`, shows idle eyes, and returns the head to neutral. Waits for `greeting.done`, then says "Oh, where did you go?" and resets. | `SCANNING`, with no extra retry delay. |
| No usable distance for 10 seconds during approach | Stops the greeting and movement, then resets. A fresh distance reading clears this timer. | `SCANNING`; next attempt is delayed by 10 seconds. |
| Greeting worker finishes before setting `compliment_done` | Prints that the compliment did not finish and resets. | `SCANNING`; next attempt is delayed by 10 seconds. |
| Petting interaction finishes without a pet | Resets. This can happen when the interaction fails; simply waiting without a pet does not end it. | `SCANNING`; next attempt is delayed by 10 seconds. |
| Both front bump sensors are pressed | Cancels the greeting, halts movement, waits for the greeting worker when necessary, resets head and eyes, and clears the pending return flag. | `SCANNING`, with no extra retry delay. Works from `PETTED` too. |

`reset_to_scan()` performs the reset immediately and sets `next_attempt_at`. The 10-second delay is **before the next capture attempt**, not before resetting to idle/scanning. Without a face, scanning can continue during this delay. With a visible face, the loop waits for the delay before starting another interaction.

The face-loss check uses `FACE_ACTIVE_WINDOW = 8.0` seconds. It therefore tolerates short gaps in face detection. Once cancellation begins, `returning_to_scan` makes the program finish returning to scanning even if the face reappears meanwhile.

Errors speaking the face-lost line are printed and do not prevent the subsequent reset. Face loss is not checked in `PETTED`; that state remains until a bump reset or program exit.

## Invalid or stale face and distance data

In `approach_face.py`:

- A face event without a bearing is ignored.
- Distance conversion catches `TypeError` and `ValueError`. A supplied distance that is invalid, zero, or negative clears the stored usable distance and its timestamp.
- If the distance field is absent, the old reading remains until it becomes stale.
- A distance older than `DISTANCE_STALE_AFTER = 1.0` second is treated as unknown. Misty can turn toward the face, but its linear velocity is zero when distance is unknown.
- While `step()` runs during approach, a face older than `FACE_LOST_AFTER = 1.0` second causes movement to halt and stored distance to be cleared. This movement cutoff is earlier than the main loop's 8-second interaction cancellation.
- Distance estimates are capped at 5 metres and smoothed to reduce sudden changes. Head pitch and turning commands are limited. Misty backs away below the estimated 1-metre threshold and turns before moving forward when the bearing is far off centre.
- A lock coordinates reads and writes to the shared face dictionary.

In `remote_approach.py`, missing frames and tracker results without a detected target do not refresh the face timestamps. The inherited stale-data checks then apply. Face width is bounded below by 1 pixel in the distance calculation to avoid division by zero, and estimates are capped and smoothed.

`face_utils.get_property()` accepts case differences in event keys and returns a default for missing keys or non-dictionary input. This prevents many missing-field errors, but does not validate every field: for example, invalid numeric bearing or elevation values can still raise an exception.

## Photo capture failures

`Greeting._capture_photo()` in `greeting.py` catches exceptions from the initial speech, photo call, and description-thread startup. It prints `Could not take the picture: ...` and sets `done`. Its `finally` block always sets `photo_capture_done`, including on cancellation.

`photo_captured` is set only after the photo call succeeds, shutdown has been checked, and the description thread has started. The main loop uses both events to distinguish an unfinished attempt from a finished attempt without success. This means an error in this phase can count as failure even if the camera already produced an image.

For Misty's onboard camera, `misty_camera.take_picture()`:

- Uses a 3-second connection timeout and a 15-second read timeout.
- Calls `raise_for_status()` to turn HTTP error responses into exceptions.
- Accepts several image-field spellings, with or without a nested `result` object.
- Raises `RuntimeError` if no Base64 image is found, strips a data-URL prefix if present, and decodes the bytes.
- Attempts to restore the face display in `finally`, even when the capture or decoding fails after entering the `try` block.

For remote photos, `RemoteFaceApproach.take_picture()` raises `RuntimeError` if there is no tracked view, rather than sending the whole scene for a compliment. Once capture enters its `try` block, it also attempts to restore the face display in `finally`.

`person_photo.py` limits the crop to the image boundaries and rejects an empty or very small crop. JPEG encoding failure raises `RuntimeError`; filesystem failures propagate to the capture handler. Each JPEG is written to a `.part` file and then replaced, reducing the risk of leaving a partially written final JPEG. The two photo files are replaced separately, so a failure between writes can leave them from different attempts.

## Ollama failures and fallback compliments

`ollama_client.py` uses a 180-second request timeout and checks HTTP status for both description functions. Network, timeout, HTTP, JSON, and unexpected-response errors propagate to the caller.

For the interaction, `Greeting._describe_photo()` catches exceptions from `describe_person()`, prints `Could not describe the photo: ...`, and uses `None` as the detail. It then signals `description_done` if this is still the current interaction and shutdown has not been requested.

`describe_person()` returns `"clothes"` for empty output, recognized uncertainty responses such as `"unknown"`, output longer than five words, or output containing sentence punctuation/newlines. These checks reduce unsuitable compliments; they do not prove that the returned clothing detail is correct.

When the result is `None` or `"clothes"`, Misty says `"I couldnt think of a compliment, sorry"` and continues to the petting phase. **A failed description does not make a successfully captured photo fail and does not trigger the photo retry delay.**

The separate `describe_image()` helper raises `RuntimeError` for an empty description. It is not used by the shared greeting interaction.

## Speech and greeting workers

In `greeting.py`:

- Speech subscriptions have a 5-second setup deadline. If the subscription remains pending, it is unregistered and `TimeoutError` is raised.
- After sending speech, the worker waits up to 30 seconds for the completion event. Failure to receive it raises `TimeoutError`.
- Speech waits check shutdown repeatedly. Incomplete speech subscriptions are unregistered during cleanup.
- Greeting, speech, and wave-command failures are caught by `_greet_compliment_and_pet()`, printed, and signalled through `done`. The main loop then handles the relevant state transition.
- `_launch()` also catches unexpected worker exceptions and prints them. Its `finally` block decrements the active-worker count under a lock and signals `done` when shutdown is requested and all tracked workers have finished.
- `start_arrival_interaction()` uses a lock and `_compliment_started` to prevent duplicate arrival workers and refuses to start during shutdown.

`Greeting.stop()` sets `shutting_down`. If a tracked worker is active, it attempts to stop speech; failure to stop speech is printed. If no tracked worker is active, it sets `done` immediately. Workers check the shutdown signal between actions and during waits.

Each new interaction clears its events and increments `_interaction_id`. A description from an older interaction is discarded rather than being used for a new person. The description thread is separate from `_active_workers`: stopping a greeting does not cancel an in-progress Ollama request or wait for that request to finish.

There is **no overall timeout for waiting to be petted**. Misty repeats the request until a head pet, cancellation, or an error. There is also no separate deadline on waiting for `description_done`; the network request has its own timeout. Cancellation/reset waits for `greeting.done` have no overall deadline either.

## Remote video startup and reconnection

In `misty_stream.py` and `face_session.py`:

| Failure or missing input | Handling |
| --- | --- |
| Old stream may still be running | Startup tries to stop it; an exception from this preliminary stop is ignored. |
| Requested stream start fails | Prints the failure and retries once at 24 fps. A second failure propagates. |
| Streaming command returns an HTTP error or an explicit non-success JSON status | Raises an exception. If JSON cannot be decoded, `_check()` relies on HTTP status alone. |
| RTSP port is not reachable | Connection probes return `False` on `OSError`. Startup uses a 15-second deadline with repeated probes, then raises an error with port/restart advice. Each probe has its own 3-second timeout. |
| Port opens but no video arrives | Startup uses a 75-second deadline and 1-second frame waits, then raises an error with transport/firewall advice. |
| Video open/read fails with FFmpeg or OS errors | The reader prints the problem and reconnects, alternating TCP/UDP after failed attempts. Open timeout is 20 seconds and read timeout is 5 seconds. |
| Video ends normally while still running | The reader prints a message and reconnects. |
| Repeated reader failures | Reconnect delay grows from 0.5 seconds up to 3 seconds. A successful connection resets the delay. |
| No new frame within a caller's wait | `wait_for_frame()` and `FaceSession.step()` return `None`; this is handled as missing data. |

The reader keeps only the newest frame instead of allowing a backlog to build up. Reconnection continues while the reader is running; there is no overall reconnection deadline after startup. Exceptions other than the reader's caught FFmpeg/OS errors are not automatically retried there.

`FaceSession.__enter__()` catches startup failures, including interruptions, calls `close()`, then re-raises. `RemoteFaceApproach` marks itself started before entering the session so later cleanup also attempts to close a partially started session.

`FaceSession.jpeg()` raises an error if no frame has arrived or JPEG encoding fails. This helper is separate from the tracked-person photo path used by `main_remote.py`.

## Lost targets and uncertain identity in remote tracking

`face_tracker.py` handles temporary tracking problems without immediately switching people:

- Ignores tiny detected faces and requires two nearby candidate frames before locking on.
- Uses position and appearance checks to reduce switches to another person.
- Allows uncertain identity matches briefly, but does not update its appearance template from those uncertain matches.
- Coasts for up to 0.8 seconds after a missed target, then waits for the same person's identity until 3.8 seconds since the last sighting before resetting to searching.
- Does not return a detected target while coasting or reacquiring. Remote approach timestamps are refreshed only when a target is actually detected.
- Avoids unreliable identity extraction for faces smaller than the configured threshold, adds small denominators when normalizing features, and bounds elapsed-time calculations to avoid division by zero.
- If supplied head-pose uncertainty is high, preserves the predicted position rather than applying an unreliable position correction. The current remote session uses the default zero uncertainty.

These tracker states are separate from the six interaction states in `main.py`.

## Model and configuration validation

`face_models.py` verifies existing face models against their expected SHA-256 checksums. Missing or incorrect models are downloaded to `.part` files and verified before replacement. A checksum mismatch deletes the downloaded temporary file and raises `RuntimeError`. Download and filesystem errors propagate; there is no automatic download retry or explicit download timeout here.

`settings.py` rejects an empty `MISTY_IP`, unsupported stream transports, and unsupported frame rotations with `RuntimeError`. Numeric environment settings are converted using `int()` or `float()`, so malformed numeric strings raise `ValueError`. These are startup errors, with no automatic fallback after invalid input. Most numeric ranges are not explicitly validated.

`face_session.py` ignores `AttributeError` when the installed OpenCV version lacks the optional logging-control API, allowing startup to continue.

## Separate head controller and diagnostic

`head_controller.py` catches request failures, invalid JSON, and explicit non-success statuses from head commands. It uses a 1-second HTTP timeout, increments a failure counter, and prints a changed error message rather than flooding the console with identical errors. Failed commands do not update its successful-command position estimate. If following remains active, a later control-loop iteration can try again.

The controller limits head angles, tracking rate, and elapsed time, and ignores small errors to reduce erratic movement. Locks protect shared state and serialize access to its HTTP session. Closing it requests thread shutdown and waits up to 2 seconds.

`main_remote.py` creates a session with `follow=False`, so movement uses `FaceApproach` rather than this controller's following loop.

`head_check.py` is a separate diagnostic. It:

- Ignores failures while attempting to stop previous actions/face detection before its checks.
- Converts HTTP request exceptions into printable `ERROR ...` results, with a 2-second request timeout.
- Treats missing or stale head-position readings as unavailable and asks the operator to observe movement.
- Stops an optional video stream in `finally` after entering that test's protected block.
- Attempts to return the head to neutral and unregister events in its outer test cleanup. These final calls are not individually guarded against failure.

## Program exit and cleanup limits

`main.run()` catches `KeyboardInterrupt` and prints a stopping message. Its `finally` block runs after normal interruption or an exception inside its protected setup/loop. It requests greeting shutdown, attempts to stop movement, stops detection/streaming if startup was attempted, unregisters events, and attempts to restore head position and idle eyes.

Movement stop, detection stop, neutral-head restoration, and idle-eye restoration each have handlers that print failures. `detection_started` is set before `approach.start()` so partial startup failures still trigger a stop attempt.

For remote mode, pressing `q` in the preview raises `StopRequested`. The main loop cleanup runs before `main_remote.py` catches that exception and prints `Stopped from the preview window.`

Remote session cleanup closes the head controller and frame reader, attempts to stop streaming and re-enable the camera service, waits for queued eye commands, restores head and eyes, and closes preview windows. Stream-stop and camera-service failures are caught separately so one does not prevent the other attempt. The frame reader's shutdown join waits at most 2 seconds; it does not guarantee that a blocked reader has finished by then.

Cleanup is best effort. In particular:

- `unregister_all_events()` in `main.py` is not individually guarded. An exception there can prevent later head/eye restoration. Other unguarded cleanup calls can also interrupt the remaining cleanup.
- Construction, imports, configuration parsing, and model loading can fail before the shared main loop's cleanup is active.
- General exceptions in the main loop are not caught for continued operation: cleanup is attempted and the exception propagates.
- Not every SDK call checks HTTP status. Eye-display futures submitted by `FaceSession.set_eyes()` are not inspected for errors.
- Most failures are reported with `print()`; the project does not configure persistent error logs.

## Experiment protocol

The experiment (`src/misty_app/behaviours/experiment.py`, run by `src/misty_app/study/experiment.py`) never tries to recover by itself. Anything it cannot handle moves it to `PAUSED`, where the wheels are stopped, speech is cut, the idle animation ends and both timers are frozen. The researcher then chooses Resume, Mark arrived, Set home here or End experiment.

| Situation | Handling |
| --- | --- |
| STOP is pressed | The panel's stop hook pauses the experiment. STOP leaves Misty's camera services alone while an experiment is live, so face tracking survives the pause. |
| Bump, or a front range reading under 0.30 m, while she drives | The session's safety stop is armed by the experiment's own drive commands and disarmed as soon as she stops. It stops the wheels and pauses the experiment. If it happens while she is approaching and the participant is in view or within 0.5 m of where they were, it counts as arriving instead. |
| No face within `find_timeout_s` on the first approach | `PAUSED`: participant not found. |
| Face lost during an approach | Wheels stop after `FACE_LOST_AFTER`. After 3 s she drives to where the participant was last time; without such a place she keeps searching until the timeout. |
| Way home blocked (pose not changing for 3 s) or odometry silent for 1 s | Wheels stop; `PAUSED`. |
| A robot command fails inside a tick, or any other exception | Logged to the panel log; `PAUSED` with the error as the reason. The panel keeps serving. |
| A spoken line is not confirmed as finished within 30 s | Treated as finished; the protocol continues. |
| A cosmetic command fails (eyes, LED, an idle movement) | Printed and ignored. |
| Camera stream or sensors fail to come up at Start experiment | The experiment stays `READY` and shows the error; Start can be pressed again. |
| The vision model is unreachable or unsure | No compliment is suggested; the researcher types one, or leaves it empty and none is spoken. |
| Panel restart mid-session | Resuming the session rebuilds the experiment from `events.jsonl` in `PAUSED`. Home is unknown, so only Set home here and End experiment are offered. A task that was running is recorded as `aborted`. |
| End experiment, End session, or the panel shutting down | Wheels and speech stop first; then the off-duty posture, best effort. |

Researcher commands that do not fit the current state are refused with HTTP 409 and logged as `exp_cmd` with `accepted: false`.
