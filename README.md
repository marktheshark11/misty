# Misty face greeting

Run `scripts/run_onboard.py` to have Misty scan for a face. When she sees one, she says “I see you,” takes a picture, and starts approaching while the picture is analyzed. At the estimated 1–1.5 m range, she stops, waves, and says “Hi, I'm Misty!” If the picture analysis is still running, she says “Trying to think of a compliment,” then gives a brief compliment when a visible clothing detail is available. If she cannot find one, she says “I couldnt think of a compliment, sorry.” She waits two seconds after that step before asking to be petted until a head touch sensor is activated. After a head pet, Misty says “Thank you!”, displays `e_love.jpg`, and stays still in that state until the program is stopped.

After the camera face appears for a photo, Misty shows her face-detection eyes again while the person is still visible. If the person is gone, she returns to idle eyes.

There are two versions of the program. They run the same interaction from the same code and differ only in where faces are detected:

- `scripts/run_onboard.py` uses Misty's on-board face detection.
- `scripts/run_remote.py` detects faces on this PC from Misty's video stream, which is faster and keeps following the same person when others are in view (see [Face detection on this PC](#face-detection-on-this-pc)).

The main loop uses six states: scanning, photo capture, approaching, arrived/greeting/compliment, waiting for a pet, and petted. If no face is found, Misty keeps scanning. Losing the face during an interaction cancels that interaction before scanning resumes. If face distance is unavailable for 10 seconds during approach, Misty stops and returns to scanning. After a failed photo or greeting, Misty waits 10 seconds before trying the visible face again. Press both front leg bump sensors together to cancel the current interaction and reset to idle scanning.

## Setup

1. Install [Ollama for Windows](https://ollama.com/download), start it, and download the vision model:

   ```powershell
   ollama pull qwen2.5vl:3b
   ```

2. Set Misty's IP address in PowerShell. The PC and robot must be on the same network:

   ```powershell
   $env:MISTY_IP = "MISTY_IP_ADDRESS"
   ```

3. Create the virtual environment and install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -e .\misty-python-sdk -e .
   ```

   Install FFmpeg and put `ffmpeg` on `PATH` for study audio cleanup and the recording integration tests.

   If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that window, then activate again.

4. Ensure Ollama is running, then start Misty's behavior:

   ```powershell
   python .\scripts\run_onboard.py           # face detection on Misty
   python .\scripts\run_remote.py    # PC vision; add --preview or --webcam 0
   ```

Press `Ctrl+C` to stop. The program connects to the local Ollama API at `http://127.0.0.1:11434`. Set `OLLAMA_HOST` or `OLLAMA_MODEL` in PowerShell to override the defaults. For example:

```powershell
$env:OLLAMA_HOST = "http://127.0.0.1:11434"
$env:OLLAMA_MODEL = "qwen2.5vl:3b"
```

## Control panel / Dashboard

A local browser panel to start/stop the behaviours, tune the approach settings and drive Misty by hand. With `MISTY_IP` set as in section 2 and the virtual environment active:

```powershell
python .\scripts\run_panel.py
```

Then open <http://127.0.0.1:8000> (the server only listens on this PC). To try it without a robot, run a stub in one window and point the server at it in another:

```powershell
python .\tests\fake_misty.py
$env:MISTY_IP = "127.0.0.1:8001"; python .\scripts\run_panel.py
```

(macOS/Linux: `python tests/fake_misty.py` then `MISTY_IP=127.0.0.1:8001 python scripts/run_panel.py`.) The first run on the real robot should be supervised with the floor clear.

### Running a study session

The header switches between Setup and Session mode. Setup builds what a session uses; Session runs it.

Setup mode:

- Under Cues, press New to build a cue from steps: Say, Eyes, LED, Arms, Head, Drive, Audio and Wait. A cue can have a hotkey for use in Session mode.
- Under Timelines, create one timeline per condition. Add entries with Add entry: each is a time (mm:ss after puzzle start) and a cue. Press Save timeline.
- Under Study settings, set the response codes (2 to 9 codes, keys 1 to 9), the milestones (the first one starts the timeline), the battery minimum for pre-flight and the drive cap, then Save settings.

Session mode:

- Optionally, press Run checks under Pre-flight checks. They cover the robot, battery (at or above the battery minimum), volume (set with the slider after the panel starts), the event stream, sensor readings, disk space (at least 2 GB free), a short Misty recording test, and the laptop camera and microphone if laptop recording is on.
- The checks are not required to start. Results of checks you run are written to the session log.
- Enter the participant ID and condition, pick a timeline, and press Start session. The timeline starts when Puzzle start is pressed.

During the session:

- Cue hotkeys, or clicking a cue, queue it. Shift with the hotkey or click interrupts the running cue.
- Keys 1 to 9 log a response code against the running cue, or the last one. Undo within 5 s removes the mark from the exports; it stays in the log.
- P pauses or resumes the timeline. N fires the next entry now. Push back +10 s or +30 s delays the remaining entries. Jump here skips the pending entries before one.

Override and re-entry:

- STOP, or Space or Esc, stops the robot, cancels the running cue, clears the queue and pauses the timeline. The session, the recordings and the puzzle clock keep going. A bump, or an object within 30 cm in front while driving, does the same.
- Then choose Continue [C], Re-run interrupted [R], Skip it [K] or Re-queue held [Q]. Manual cues cleared by STOP are held until re-queued.
- Time spent paused shifts the later timeline entries.

Data is written to `var/sessions/<participant>_<timestamp>/` (or under `MISTY_UI_DATA_DIR`):

- `events.jsonl` is the event log. It is appended and fsynced line by line, so it survives a crash.
- `meta.json` holds the participant, condition, timeline and start and end times.
- `misty.mp4` and `laptop.webm` are the recordings. `laptop-2.webm` and so on are written if the laptop recording restarts.
- `events.csv` and `cues.csv` are written when you press End session. `cues.csv` has one row per cue: its fired, start and end times on the puzzle clock, `duration_s`, `end_status`, `speech_end`, and the last mark that was not undone (`mark_label`, `mark_latency_s`, `mark_during_cue`), with `marks_count` for how many there were.

Misty events: the panel logs what happens to Misty as `sensor` events in `events.jsonl`: feet (bump sensors) pressed and released, with duration; head and chin touch; faces seen and lost (only while a behaviour has Misty's face detection on; the panel never turns it on); obstacles within 30 cm of the front sensors, clear above 40 cm; battery charging, unplugged or low; and drops of the event link to Misty. In Session mode they show live as a time track and a recent-events list, and in the post-session overview. End session also writes `sensors.csv`, one row per press or episode, with the columns `sensor`, `part`, `action`, `start_t_puzzle`, `end_t_puzzle`, `duration_s`, `last_cue`, `last_cue_fire_id`, `since_last_cue_end_s` and `during_cue`, where the last-cue columns give the nearest preceding cue as context, not an interpretation.

If the server or the laptop crashes mid-session, restart the server, open the panel and choose Resume session. The timeline comes back paused.

```powershell
python .\scripts\run_panel.py
```

Audio:

- The header has a Mic pill with Misty's live level from -60 to 0 dB, a peak tick and the words quiet, ok or loud. "· N drops" appears after dropouts.
- Pre-flight has "Misty mic", which records 5 s while you speak and fails when the peak is below -30 dBFS (too quiet), above -1 dBFS (clipping) or there are dropouts, with advice. "On-robot audio" checks that Misty can record on the robot.
- "Also record audio on Misty (no Wi-Fi dropouts)" is under Record Misty. Misty records in 5-minute parts (`misty_onboard_N.wav`); each part is copied to the session folder and deleted from Misty at End session.
- The Sound lane on the Misty events timeline shows the loudness envelope, dropout badges and on-robot part boundaries. Dropouts are also logged in `events.jsonl` as `recording` events with action `dropout`.
- `misty.mp4` is the raw video and audio as Misty sent them, never changed.
- `misty_voice.m4a` is the live-cleaned audio: rumble filter, levels evened out, limiter.
- `audio_levels.csv` has `t_s`, `rms_db` and `peak_db` at 4 Hz.
- `misty_clean.mp4` is made by "Clean up audio" (progress shown): noise reduction, loudness normalised to -16 LUFS, using the on-robot copy when present.
- The Audio card on the post-session summary and under Recent sessions → Overview lists these files with downloads.

Limits: Misty recording and `scripts/run_remote.py` cannot run at the same time, because both use Misty's camera stream. The panel plays no sounds itself; audio steps and the Play button use Misty's speaker.

### Running the experiment

The between-subjects experiment (condition A: non-personalised, condition B: personalised) runs from the Session tab: tick "Run the experiment protocol", choose the condition, the task order and the idle animation, start the session and press Start experiment. Misty greets the participant, returns to her spot, and from Start task timer on approaches every 3 minutes with one of four tasks. [`docs/experiment_protocol.md`](docs/experiment_protocol.md) is the step-by-step guide, including what to check on the robot before the first participant and what to do when she pauses.

- Wording, timings and idle assets are edited under Setup → Experiment and stored in `var/ui_config.json` under `experiment`. Tasks and the four preset orders are edited in that file directly.
- An experiment session does not record Misty's camera: face tracking uses the stream. Laptop recording works as usual.
- Each session also writes `tasks.csv`, one row per task with outcome and latencies.
- `scripts/check_odometry.py` checks the sensors the way home relies on; `scripts/check_return.py --preview` approaches a face using PC tracking and tests the return route (`--reverse-return` tests backing up); `scripts/run_idle.py working|sleeping` plays an idle animation by itself.
- `MISTY_EXPERIMENT_PERCEPTOR=onboard` makes the experiment use Misty's own face detection instead of the PC face tracker, for rehearsals with `tests/fake_misty.py`.

## Project files

- [`docs/state_machine.md`](docs/state_machine.md), [`docs/error_handling.md`](docs/error_handling.md), and [`docs/PRODUCT.md`](docs/PRODUCT.md) describe the behavior and study requirements. [`docs/experiment_protocol.md`](docs/experiment_protocol.md) is the guide to running the experiment.
- `src/misty_app/config.py` defines environment settings and the 19 approach knobs. The panel saves overrides in `var/knobs.json`.
- `src/misty_app/robot/` owns hardware commands for the base, head, arms, eyes, voice, camera, and sensors.
- `src/misty_app/perception/` converts on-board events or PC camera frames into face observations. `pc_vision/` contains the OpenCV and RTSP stack.
- `src/misty_app/behaviours/` runs scanning, approach, greeting, and the six-state interaction. For the experiment it also holds the state machine (`experiment.py`), its settings (`experiment_config.py`), the way home (`navigator.py`), the approach to the participant (`participant_approach.py`) and the idle animations (`idle.py`).
- `src/misty_app/study/` owns session recovery, logs, cues, timeline, sensor monitoring, recording, and preflight checks. `experiment.py` runs the experiment inside the panel.
- `src/misty_app/panel/` serves the HTTP API and runs behavior scripts. The UI remains in `ui/`.
- `scripts/` contains the command-line entry points. `tests/fake_misty.py` and `tests/test_server.py` exercise the control panel without a robot.

Run the checks with `python -m unittest discover -s tests -p "test_*.py"` and `python tests/test_server.py`.

## Face detection on this PC

With `scripts/run_remote.py`, Misty streams her camera to this PC over RTSP (640x480, 24 fps by default). The PC turns each frame upright, detects faces with OpenCV's YuNet model, and locks onto one person with an SFace face embedding, so other people in view are ignored. The face's position and apparent size replace the bearing, elevation, and distance that Misty's own face events provide; the turning, driving, and stopping logic is the same code as in `scripts/run_onboard.py`.

For the compliment, the tracked person is marked with a green rectangle and the picture is cropped to it, so the vision model only sees the person Misty is following even when others are in view. Two files in `var/recent_images/` are overwritten on every photo: `full.jpg` (the whole picture with the rectangle) and `person.jpg` (the crop that is sent to the model). Only the face is detected, so the rectangle is estimated from the face; its proportions are the three values near the top of `src/misty_app/perception/pc_vision/cropper.py`.

The first run downloads about 40 MB of face models into `var/models/`. On exit, the script stops the stream and turns Misty's camera service back on. If a run crashes, the camera may be left in streaming mode: run the script again and stop it with `Ctrl+C`, or restart Misty.

Every 5 seconds the script prints the frame rate, processing time, tracker state, and how far the face is from the centre of the picture. With `--preview`, a window shows a green box on the person being followed and grey boxes on everyone else; press `q` in it to stop.

Set these environment variables before running if needed. Set `MISTY_UI_DATA_DIR` to change the runtime data directory:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MISTY_STREAM_ROTATE` | `auto` | Degrees to turn each frame clockwise so people are upright: `0`, `90`, `180`, `270`, or `auto`. The script prints the value it found; set it to skip the check. |
| `MISTY_STREAM_TRANSPORT` | `tcp` | `tcp` or `udp`. Try `udp` if the video freezes for a moment now and then; go back to `tcp` if the picture smears. |
| `MISTY_STREAM_FPS` | `24` | Stream frame rate (Misty accepts 2 to 29). |
| `MISTY_STREAM_BITRATE` | `1500000` | Video bitrate. Lower it on a weak Wi-Fi link. |
| `MISTY_CAMERA_FOV` | `70` | Field of view across the longer side of the picture, in degrees. |
| `MISTY_STREAM_PORT` | `1936` | RTSP port Misty publishes on. |

Two values near the top of `src/misty_app/perception/pc_vision/perceptor.py` tune the approach for this version. `FACE_WIDTH_M` sets the distance estimate, which comes from how wide the face appears: compare the printed distance with a measured one, and lower the value if it reads too far. `ANGLE_SCALE` sets how strongly Misty turns and tilts toward the face.

## Troubleshooting

- With `scripts/run_remote.py`, if you see `No video` or nothing listening on the stream port, make sure no other app is streaming from Misty and that this PC can reach Misty on port 1936.

- If Misty turns or tilts away from a face, change `BEARING_SIGN` or `ELEVATION_SIGN` in `src/misty_app/config.py` to `-1`.
- With `scripts/run_onboard.py`, `FACE_DISTANCE_SCALE` in `src/misty_app/config.py` converts the face event's raw distance to metres. It defaults to `0.01` (assuming centimetres). Compare the printed camera estimate with an actual measured distance and adjust the scale if needed: `actual distance / raw distance`.
- If `ollama` is not recognized, reinstall Ollama or open a new PowerShell window.
- If Ollama refuses a connection, start the Ollama app or run `ollama serve` in a separate terminal.
- If the model is missing, run `ollama pull qwen2.5vl:3b`.
- If Misty cannot connect, check `MISTY_IP` and the network connection.
