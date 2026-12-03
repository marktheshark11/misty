# Misty Repository Architecture & Migration Plan

This document is an implementation specification for refactoring the repository from a flat 20+ file layout with overlapping responsibilities into a clean, layered Python package (`src/misty_app/`) with strict Single Responsibility Principle (SRP) boundaries.

> **Primary rule for the executing agent:** This is a **structural and architectural refactoring**, not a rewrite of product behavior. Every state-machine transition in `state_machine.md`, recovery rule in `error_handling.md`, HTTP route/status code in `server.py`, and assertion in `test_server.py` MUST continue to work identically.

---

## 1. Architectural Principles & Dependency Rules

1. **Strict Downward Dependencies (No Cycles):**
   ```text
   scripts / panel (HTTP)
         │
         ▼
   behaviours / study (Orchestration & State Machines)
         │
         ▼
   perception (On-board Face Events, PC Vision Subpackage, Vision LLM)
         │
         ▼
   robot (Body Parts: Base, Head, Arms, Eyes, Voice, Camera, Sensors + EventBus)
         │
         ▼
   config (Typed Settings, Paths & Tuning Knobs)
   ```
   Lower layers MUST NEVER import from higher layers.
2. **One Owner per Robot Body Part:**
   - Only `robot/eyes.py` calls `display_image` / LED endpoints. (`Camera` and `pc_vision` MUST NOT change Misty's eyes.)
   - Only `robot/head.py` sends head movement commands and tracks current `(pitch, roll, yaw)`. (`pc_vision` stream startup/shutdown MUST NOT move Misty's head.)
   - Only `robot/base.py` sends wheel `drive` / `stop` commands and tracks `is_driving`.
   - Only `robot/arms.py` sends arm commands and reusable gestures (`wave()`).
   - Only `robot/voice.py` sends TTS `speak` / `stop_speaking` and manages `TextToSpeechComplete` event waits.
   - Only `robot/camera.py` talks to Misty's RGB snapshot and AV-streaming REST endpoints.
   - Only `robot/sensors.py` parses raw Misty WebSocket sensor payloads (`BumpSensor`, `TouchSensor`, `TimeOfFlight`, `BatteryCharge`).
3. **Composition Over Inheritance for Vision:**
   - Remove the `RemoteFaceApproach(FaceApproach)` inheritance hierarchy.
   - Instead, `OnboardFacePerceptor` and `PcFacePerceptor` both implement a shared `FacePerceptor` protocol, and `ApproachController` consumes `FaceObservation` data purely via composition.
4. **Quarantine Heavy PC Vision Dependencies:**
   - Isolate `cv2`, `av`, `numpy`, RTSP frame reading, orientation voting, YuNet/SFace ONNX models, person cropping, and `--preview` rendering inside `src/misty_app/perception/pc_vision/` (and `study/recorder.py` for session recording). Importing `misty_app.robot` or running on-board mode should not require loading ONNX models.

---

## 2. Target Top-Level Directory Layout

```text
misty/
├── pyproject.toml                  # Editable package config (`pip install -e .`)
├── requirements.txt                # Runtime dependencies
├── .gitignore                      # Updated to ignore var/, .venv/, etc.
├── README.md                       # Updated paths & commands
├── MIGRATION_PLAN.md               # This specification
│
├── docs/
│   ├── PRODUCT.md                  # Moved from root
│   ├── state_machine.md            # Moved from root
│   └── error_handling.md           # Moved from root
│
├── ui/                             # Unchanged vanilla HTML/CSS/JS frontend
│   ├── index.html
│   ├── app.js
│   ├── session.js
│   └── style.css
│
├── src/
│   └── misty_app/
│       ├── __init__.py
│       ├── config.py               # Env vars, paths, StreamConfig, ApproachConfig (knobs)
│       │
│       ├── robot/                  # LAYER 1: Hardware & Body-Part Abstractions
│       │   ├── __init__.py         # Exports MistyRobot, Expression
│       │   ├── connection.py       # MistyClient (REST + mistyPy wrapper) & EventBus
│       │   ├── robot.py            # MistyRobot facade composing all parts below
│       │   ├── base.py             # Locomotion: drive(), stop(), speed caps, is_driving
│       │   ├── head.py             # Head: move(), set_pitch(), center(), limits & pose state
│       │   ├── arms.py             # Arms: move_arm(), neutral(), wave()
│       │   ├── eyes.py             # Display & LED: set_expression(), set_led() with state cache
│       │   ├── voice.py            # Speaker/TTS: speak(), speak_and_wait(), stop()
│       │   ├── camera.py           # Media: take_jpeg(), start_av_stream(), stop_av_stream()
│       │   └── sensors.py          # Bump, Touch, ToF, Battery state & callbacks
│       │
│       ├── perception/             # LAYER 2: Sensors/Streams -> Structured Observations
│       │   ├── __init__.py         # Exports FaceObservation, FacePerceptor
│       │   ├── base.py             # FaceObservation dataclass + FacePerceptor Protocol
│       │   ├── onboard_face.py     # OnboardFacePerceptor (Misty FaceRecognition events)
│       │   ├── vision_llm.py       # Ollama client: describe_person() + describe_image()
│       │   │
│       │   └── pc_vision/          # Quarantined PC-side camera / RTSP / OpenCV stack
│       │       ├── __init__.py     # Exports PcFacePerceptor, StopRequested
│       │       ├── sources.py      # FrameSource protocol, MistyRtspSource, LocalWebcamSource
│       │       ├── orientation.py  # Auto-rotation voting (0/90/180/270 deg)
│       │       ├── models.py       # YuNet & SFace ONNX download + SHA-256 check -> var/models/
│       │       ├── tracker.py      # Pure YuNet + SFace tracking/locking state machine
│       │       ├── cropper.py      # Person box estimation & atomic JPEG save -> var/recent_images/
│       │       ├── preview.py      # Optional OpenCV --preview window + 5s FPS telemetry
│       │       └── perceptor.py    # PcFacePerceptor background thread bridging source -> tracker
│       │
│       ├── behaviours/             # LAYER 3A: Autonomous Robot Behaviours
│       │   ├── __init__.py
│       │   ├── scan.py             # HeadScanner: pitch/yaw grid stepping
│       │   ├── approach.py         # ApproachController + distance smoothing & drive_command()
│       │   ├── greeting_worker.py  # Async photo + Ollama + wave + compliment + pet worker
│       │   └── greet_and_pet.py    # Main 6-state interaction loop (SCANNING -> PETTED)
│       │
│       ├── study/                  # LAYER 3B: HRI Research Study Backend (split from study.py)
│       │   ├── __init__.py         # Exports Study, HttpError
│       │   ├── errors.py           # HttpError exception
│       │   ├── event_log.py        # Crash-safe fsync events.jsonl writer/reader + CSV exports
│       │   ├── timeline.py         # Puzzle clock, timeline persistence, ticker, pause/push/jump
│       │   ├── cues.py             # Cue runner worker, queue, interrupt, hold/requeue
│       │   ├── sensor_monitor.py   # WebSocket pubsub tracker, obstacle/bump safety stop, ring buffer
│       │   ├── recorder.py         # MistyRecorder (MP4 remux, audio meter, m4a), onboard WAV, ffmpeg clean
│       │   ├── preflight.py        # Pre-flight robot, battery, mic, disk, onboard audio checks
│       │   └── coordinator.py      # Study facade wiring session lifecycle + subcomponents
│       │
│       └── panel/                  # LAYER 4: Local Control Panel Web Server
│           ├── __init__.py
│           ├── process_manager.py  # Subprocess launcher/stopper for autonomous behaviours + safety cleanup
│           └── server.py           # ThreadingHTTPServer, Host/Origin guard, static UI, /misty/* proxy, /api/*
│
├── scripts/                        # CLI Entrypoints
│   ├── run_onboard.py              # On-board face greeting (`python scripts/run_onboard.py`)
│   ├── run_remote.py               # PC-vision face greeting (`--preview`, `--webcam`)
│   ├── run_approach_only.py        # Standalone face approach tuning behaviour
│   ├── run_panel.py                # Control panel (`python scripts/run_panel.py [--port 8000]`)
│   └── check_head.py               # Head actuator diagnostic (moved from head_check.py)
│
├── tests/
│   ├── fake_misty.py               # Stub Misty HTTP + WebSocket server (moved from root)
│   ├── test_server.py              # End-to-end integration suite (updated paths)
│   ├── test_approach.py            # Unit tests for ApproachController & ApproachConfig knobs
│   ├── test_tracker.py             # Unit tests for FaceTracker geometry & state transitions
│   └── test_greet_state_machine.py # Unit tests for GreetAndPetBehaviour with fake robot/perceptor
│
└── var/                            # Gitignored default runtime data directory
    ├── models/                     # Downloaded ONNX models
    ├── recent_images/              # full.jpg and person.jpg
    ├── sessions/                   # Study session folders (<participant>_<timestamp>/)
    ├── knobs.json                  # Control panel approach tuning overrides
    └── ui_config.json              # Control panel cues, timelines, study settings
```

*(Note on stray folders currently in root: delete untracked/ignored `misty_venv/` and the literal `~/` directory if present, or ensure `.gitignore` excludes them and nothing references them. Keep `misty-python-sdk/` in place so `pip install -e ./misty-python-sdk -e .` works cleanly.)*

---

## 3. Complete File Mapping (Old -> New)

Every existing file must be accounted for so no logic is lost:

| Current Root File | Destination(s) | Key Changes During Move |
| :--- | :--- | :--- |
| `settings.py` | `src/misty_app/config.py` | Consolidate env vars, `VAR_DIR` (`MISTY_UI_DATA_DIR`), `StreamConfig`, and `ApproachConfig` knob definitions. |
| `face_utils.py` | `robot/head.py`, `robot/eyes.py`, `robot/connection.py`, `behaviours/scan.py` | Delete grab-bag file. Move `NEUTRAL_PITCH` to `head.py`, eye image constants to `eyes.py`, `get_property`/`best_effort` to `connection.py`, scan positions to `behaviours/scan.py`. |
| `misty_camera.py` | `robot/camera.py` | Remove `show_camera_face` and `restore_face` side-effects! `Camera.take_jpeg()` only fetches and decodes JPEG bytes. |
| `bump_reset.py` | `robot/sensors.py` | Fold double-front-bump latch logic into `Sensors` (`bump_reset_requested` event / callback). |
| `approach_face.py` | `config.py`, `perception/onboard_face.py`, `behaviours/approach.py`, `scripts/run_approach_only.py` | Split into: (1) `ApproachConfig` knobs in `config.py`, (2) `OnboardFacePerceptor` event listener, and (3) pure `ApproachController` (`drive_command`, distance smoothing, head pitch tracking). |
| `remote_approach.py` | `perception/pc_vision/perceptor.py` | Remove `FaceApproach` subclassing and `time.sleep(PHOTO_FACE_TIME)` hack. Implement `FacePerceptor` protocol directly. |
| `face_session.py` | `perception/pc_vision/perceptor.py`, `orientation.py`, `preview.py` | Remove `center_head` and `display_image` calls! Split orientation voting (`orientation.py`), OpenCV debug window (`preview.py`), and background tracking loop (`perceptor.py`). |
| `misty_stream.py` | `robot/camera.py`, `perception/pc_vision/sources.py` | Move Misty REST calls (`enable_av_streaming_service`, `start_av_streaming`, `stop_av_streaming`) to `robot/camera.py`. Keep `port_is_open` and `LatestFrameReader` in `sources.py` inside `MistyRtspSource`, alongside a new `LocalWebcamSource`. |
| `face_models.py` | `perception/pc_vision/models.py` | Point `MODEL_DIR` to `config.MODELS_DIR` (`var/models/`). |
| `face_tracker.py` | `perception/pc_vision/tracker.py` | Keep YuNet + SFace math & state machine pure and unchanged. |
| `person_photo.py` | `perception/pc_vision/cropper.py` | Point `RECENT_DIR` to `config.RECENT_IMAGES_DIR` (`var/recent_images/`). |
| `ollama_client.py` | `perception/vision_llm.py` | Keep `describe_person()`, and add `describe_image()` so `/api/describe` in `panel/server.py` works instead of raising `AttributeError`. |
| `greeting.py` | `robot/voice.py`, `robot/arms.py`, `behaviours/greeting_worker.py` | Move `_speak_and_wait` to `Voice`, `_wave` to `Arms`, touch sensor parsing to `Sensors`. Keep async photo/LLM/compliment/pet orchestration in `GreetingWorker`. |
| `main.py` | `behaviours/greet_and_pet.py`, `scripts/run_onboard.py` | Extract `GreetAndPetBehaviour` class taking `(robot, perceptor, vision_llm)`. Keep thin CLI script in `scripts/run_onboard.py`. |
| `main_remote.py` | `scripts/run_remote.py` | Thin CLI wiring `MistyRobot` + `PcFacePerceptor` (`MistyRtspSource` or `--webcam` `LocalWebcamSource`) + `GreetAndPetBehaviour`. |
| `head_check.py` | `scripts/check_head.py` | Update imports to `misty_app`. |
| `recorder.py` | `src/misty_app/study/recorder.py` | Update imports (`RTSP_OPTIONS`, stream settings from `config.py`). Preserve `MISTY_RECORD_SOURCE` test hook. |
| `study.py` | `src/misty_app/study/*` | Decompose 1,325-line monolith into `errors.py`, `event_log.py`, `timeline.py`, `cues.py`, `sensor_monitor.py`, `preflight.py`, and `coordinator.py` (`Study` facade). |
| `server.py` | `src/misty_app/panel/server.py`, `process_manager.py`, `scripts/run_panel.py` | Replace AST/regex knob scraping with `ApproachConfig` metadata; map behaviour names `["main", "main_remote", "approach_face", "head_check"]` to `scripts/*.py`. |
| `fake_misty.py` | `tests/fake_misty.py` | Move to `tests/`; keep CLI `--port` and `--fail` arguments identical. |
| `test_server.py` | `tests/test_server.py` | Update paths to `tests/fake_misty.py` and `scripts/run_panel.py` (or root shims); make process lookup cross-platform (Windows + POSIX). |
| `PRODUCT.md`, `state_machine.md`, `error_handling.md` | `docs/` | Move documentation into `docs/` and update links in `README.md`. |

*(Optional convenience shims: If desired, you may leave 4-line wrapper scripts or `pyproject.toml` `[project.scripts]` entries such as `misty-onboard`, `misty-remote`, `misty-panel`, `misty-fake`, and keep `server.py` / `main.py` / `main_remote.py` only if needed—OR remove root clutter completely and point `README.md`, `panel/process_manager.py`, and `tests/test_server.py` directly at `scripts/`. Prefer removing root `.py` clutter so the root stays clean!)*

---

## 4. Detailed Component Specifications

### 4.1 `src/misty_app/config.py`
- **Directories:**
  - `REPO_ROOT`: repository root `Path`.
  - `UI_DIR`: `REPO_ROOT / "ui"`.
  - `DATA_DIR`: `Path(os.getenv("MISTY_UI_DATA_DIR") or (REPO_ROOT / "var"))` (created on demand).
  - `MODELS_DIR`: `Path(os.getenv("MISTY_MODELS_DIR") or (DATA_DIR / "models"))` (also check fallback `REPO_ROOT / "models"` if already downloaded locally, or move existing `models/*.onnx` into `var/models/` during migration!).
  - `RECENT_IMAGES_DIR`: `DATA_DIR / "recent_images"`.
- **Host / Port helper:**
  - `MISTY_IP = os.getenv("MISTY_IP", "192.168.1.237")`. Note: `fake_misty.py` sets `MISTY_IP="127.0.0.1:<port>"`. Provide a helper `misty_host(misty_ip) -> str` that strips `:port` when opening RTSP port 1936 on Misty while preserving `host:port` for HTTP/WebSocket calls!
- **Typed `ApproachConfig` (Replacing AST/Regex Knob Parsing):**
  - Represent all 19 calibration constants from `approach_face.py` (`BACKUP_DISTANCE` through `LOOP_PERIOD`) in an explicit descriptor table + `@dataclass class ApproachConfig` with `(name, default, help_text)`.
  - Provide `load_knobs(data_dir) -> ApproachConfig`, `knobs_api_payload(data_dir) -> dict`, and `save_knobs(data_dir, values: dict) -> dict`.
  - **Contract check (`test_server.py` lines 85–100):**
    - `GET /api/knobs` MUST return `{"knobs": [{"name": ..., "default": ..., "value": ..., "help": ...}, ...]}`.
    - Tuples like `PITCH_LIMITS = (-40, 25)` serialize as JSON lists `[-40, 25]` in API responses and convert back to tuples in `ApproachConfig`.
    - `PUT /api/knobs` MUST reject unknown keys (`400`), booleans (`isinstance(v, bool)` -> `400`), strings (`400`), wrong-length lists (`400`), and reset to defaults when `values == {}`.

### 4.2 `src/misty_app/robot/` (Hardware & Body Parts)
- **`connection.py` (`MistyClient` & `EventBus`):**
  - Wraps `mistyPy.Robot.Robot(misty_ip)` + `requests.Session` for fast REST calls (`get`, `post`).
  - `EventBus` manages named subscriptions on `Robot.register_event` / `unregister_event` so subscribing/unsubscribing one listener never requires calling `unregister_all_events()` mid-run (call `close()` at shutdown).
  - Houses case-insensitive payload helper `get_prop(mapping, *keys, default=None)`.
- **`base.py` (`Base`):**
  - `drive(linear: float, angular: float) -> None`: sends `misty.drive`, sets `self.is_driving = True`.
  - `stop() -> None`: sends `misty.stop()` (always, or `halt()` when `self.is_driving` is True; provide `stop(force=False)` so safety stops always transmit `drive/stop` while loop ticks only halt when `is_driving` is True).
- **`head.py` (`Head`):**
  - Constants: `NEUTRAL_PITCH = -15.0`, `DEFAULT_PITCH_LIMITS = (-40.0, 25.0)`.
  - Tracks `self.pitch`, `self.roll`, `self.yaw`.
  - `move(pitch, roll=0.0, yaw=0.0, duration=0.5) -> None`
  - `center(duration=1.0) -> None`: moves to `(NEUTRAL_PITCH, 0, 0)` and updates tracked pose.
  - `adjust_pitch(delta_deg: float, limits: tuple[float, float] = DEFAULT_PITCH_LIMITS, min_step_deg: float = 1.0) -> None`: clamps to `limits` and only sends `move_head` if `abs(new_pitch - self.pitch) >= min_step_deg`.
- **`arms.py` (`Arms`):**
  - `move(arm: Literal["left", "right"], position: float, velocity: float = 35) -> None`
  - `both(left: float, right: float, velocity: float = 35) -> None`
  - `wave(cancel_event: threading.Event | None = None) -> None`: performs the `(55, 35, 55, 35, 55, 0)` right-arm wave, checking `cancel_event` between steps.
- **`eyes.py` (`Eyes` & `Expression`):**
  - `class Expression(StrEnum)`: `IDLE = "e_defaultcontent.jpg"`, `JOY = "e_joy.jpg"`, `LOVE = "e_love.jpg"`, `CAMERA = "e_SystemCamera.jpg"`.
  - `set_expression(expr: Expression | str, force: bool = False) -> None`: skips network call if `self._current == expr` and `not force`.
  - `set_led(r: int, g: int, b: int) -> None`.
- **`voice.py` (`Voice`):**
  - `speak(text: str, flush: bool = True, language: str = "en-US") -> None` (fire-and-forget).
  - `speak_and_wait(text: str, cancel_event: threading.Event | None = None, sub_timeout: float = 5.0, speak_timeout: float = 30.0) -> bool`: encapsulates the exact `TextToSpeechComplete` subscription + `initial_flag` wait + `utteranceId` matching from `greeting.py` lines 172–210. Returns `False` if cancelled via `cancel_event`.
  - `stop() -> None`: calls `stop_speaking()` best-effort.
- **`camera.py` (`Camera`):**
  - `take_jpeg(width: int = 640, height: int = 480) -> bytes`: fetches `cameras/rgb` with `base64=True`, timeout `(3, 15)`, handles nested/cased `base64`/`image` fields and `data:` prefix. **Does NOT touch `Eyes`!**
  - `start_av_stream(port: int, width: int, height: int, fps: int, bitrate: int) -> None`: enables AV service, stops stale stream, starts `rtspd:{port}` with automatic 24 fps fallback on error (from `misty_stream.py`).
  - `stop_av_stream() -> None`: best-effort `stop_av_streaming()` + `enable_camera_service()`.
  - `start_face_detection() -> None` / `stop_face_detection() -> None`.
- **`sensors.py` (`Sensors`):**
  - Subscribes on demand to `BumpSensor` and `TouchSensor`.
  - Tracks simultaneous front bump latch (`bump_reset_requested: threading.Event`, identical to `BumpReset` in `bump_reset.py`).
  - Tracks head touch sensors (`{"headfront", "headback", "headleft", "headright", "scruff"}`) via `on_head_touch(callback)` or `wait_for_head_pet()`.
- **`robot.py` (`MistyRobot`):**
  - Composes `.client`, `.events`, `.base`, `.head`, `.arms`, `.eyes`, `.voice`, `.camera`, `.sensors`.
  - Provides `reset_posture()` and `shutdown()` (best-effort stop base, stop voice, close events, center head, set `Expression.IDLE`).

### 4.3 `src/misty_app/perception/` & `pc_vision/`
- **`base.py`:**
  ```python
  @dataclass(frozen=True)
  class FaceObservation:
      bearing: float                  # In approach controller units
      elevation: float
      distance_m: float | None        # Smoothed or raw metres; None if unavailable
      raw_distance: float | None
      seen_at: float                  # time.monotonic()
      distance_seen_at: float         # time.monotonic() or 0.0

  class FacePerceptor(Protocol):
      def start(self) -> None: ...
      def stop(self) -> None: ...
      def observation(self) -> FaceObservation | None: ...
      def face_seen_recently(self, window_s: float = 8.0) -> bool: ...
      def capture_person_jpeg(self) -> bytes: ...
  ```
- **`onboard_face.py` (`OnboardFacePerceptor`):**
  - Subscribes to `Events.FaceRecognition` via `EventBus` and calls `robot.camera.start_face_detection()`.
  - Preserves exact distance smoothing & invalid/missing reading semantics from `approach_face.py` lines 109–152:
    - Missing bearing -> ignore event.
    - Missing `distance` key -> update `bearing`, `elevation`, `seen_at`, keep previous `distance_m` and `distance_seen_at`.
    - Invalid / `<= 0` `distance` -> clear `distance_m = None` and `distance_seen_at = 0.0`.
    - Positive `distance` -> multiply by `FACE_DISTANCE_SCALE` and blend with `smooth_distance`.
  - `capture_person_jpeg()` delegates to `robot.camera.take_jpeg()`.
- **`pc_vision/` Subpackage (All Local PC Vision Logic):**
  - `sources.py`:
    - `FramePacket(frame: np.ndarray, received_at: float, seq: int)`.
    - `FrameSource` protocol: `start()`, `wait_for_frame(after_seq, timeout) -> FramePacket | None`, `close()`.
    - `MistyRtspSource(camera: Camera, misty_ip: str, stream_cfg: StreamConfig)`: calls `camera.start_av_stream(...)`, probes TCP port openness (15s deadline), launches `LatestFrameReader` (75s initial frame deadline, TCP/UDP fallback, exponential backoff 0.5s -> 3.0s). `close()` stops reader and calls `camera.stop_av_stream()`.
    - `LocalWebcamSource(device_index: int = 0, width: int = 640, height: int = 480, fps: int = 30)`: background thread reading `cv2.VideoCapture(device_index)` into the same latest-frame condition variable so local PC webcams work as a drop-in source (`--webcam`).
  - `orientation.py`:
    - `OrientationResolver(initial_setting: str)`: if `"0"|"90"|"180"|"270"`, rotates immediately; if `"auto"`, accumulates YuNet detection votes across 4 rotations until 5 votes (`_ORIENTATION_VOTES = 5`) lock in the rotation ( skipped for `LocalWebcamSource` which defaults to `0`).
  - `models.py`: YuNet + SFace downloader & SHA-256 verifier storing into `config.MODELS_DIR`.
  - `tracker.py`: Exact `FaceTracker`, `TrackerConfig`, `Face`, `TrackResult` from `face_tracker.py`.
  - `cropper.py`: Exact `person_box` and atomic `.part` JPEG writer from `person_photo.py`, writing to `config.RECENT_IMAGES_DIR`.
  - `preview.py`: `PreviewWindow` + 5-second `[fps, ms/frame, state]` console logger. Raises `StopRequested` if user presses `q`.
  - `perceptor.py` (`PcFacePerceptor`):
    - Runs a daemon worker loop pulling frames from `FrameSource` -> `OrientationResolver` -> `FaceTracker` (Note: if `preview=True` on Windows/macOS, OpenCV `imshow`/`waitKey` can be pumped via a `poll_ui()` hook called from the main loop's sleep helper or run on the main tick so OS GUI thread rules are respected!).
    - Scales `yaw * ANGLE_SCALE`, `pitch * ANGLE_SCALE`, and `FACE_WIDTH_M * focal_px / max(1.0, width_px)` into `FaceObservation` with smoothing.
    - `capture_person_jpeg()` grabs latest tracked `(frame, face_box)` (raising `RuntimeError` if nobody is tracked) and calls `cropper.save_tracked_photo`.
- **`vision_llm.py`:**
  - `describe_person(image_bytes: bytes) -> str`: exact prompt & 5-word/fallback guard from `ollama_client.py`.
  - `describe_image(image_bytes: bytes) -> str`: general 1–2 sentence scene description used by `POST /api/describe` in `panel/server.py` (raises `RuntimeError` if empty).

### 4.4 `src/misty_app/behaviours/`
- **`scan.py` (`HeadScanner`):**
  - Encapsulates `PITCH_POSITIONS = (-22, -8)`, `YAW_POSITIONS = (-18, 18)`, `MOVE_DURATION = 2.5`.
  - `current_pitch` property, `step_pose() -> tuple[float, float]`, `advance()`.
- **`approach.py` (`ApproachController`):**
  - Initialized with `(base: Base, head: Head, config: ApproachConfig)`.
  - `face_forward(pitch: float)`: calls `head.move(pitch=pitch, roll=0, yaw=0, duration=0.5)`.
  - `step(obs: FaceObservation | None) -> tuple[bool, bool]`: returns `(arrived, has_fresh_distance)` (or `ApproachStepResult` enum/dataclass).
  - Preserves exact rules:
    - If `obs is None` or `now - obs.seen_at > config.FACE_LOST_AFTER`: calls `base.stop()`, clears usable distance, returns not-arrived.
    - Updates head pitch via `head.adjust_pitch(ELEVATION_SIGN * PITCH_GAIN * obs.elevation, PITCH_LIMITS)`.
    - Computes `(linear, angular) = drive_command(obs.bearing, fresh_distance, config)`.
    - Logs distance estimate every `DISTANCE_LOG_EVERY` seconds.
    - Halts if `linear == 0 and abs(angular) < 3`, else drives.
    - Arrived is `True` when `fresh_distance is not None and BACKUP_DISTANCE <= fresh_distance <= STOP_DISTANCE`.
- **`greeting_worker.py` (`GreetingWorker`):**
  - Uses `robot.voice`, `robot.arms`, `robot.eyes`, `robot.sensors`, `perceptor.capture_person_jpeg`, and `vision_llm.describe_person`.
  - **Eye ownership fix:** When capturing the photo, `GreetingWorker` explicitly sets `robot.eyes.set_expression(Expression.CAMERA)` before `perceptor.capture_person_jpeg()` (holding for 1.0s if capture was instantaneous so on-board and PC stream look identical) and restores `Expression.JOY` or `Expression.IDLE` in `finally` based on `perceptor.face_seen_recently()`.
  - Preserves `_interaction_id` guard against stale Ollama responses, `PET_REQUEST_DELAY = 2.0`, and all threading `Event` flags (`photo_capture_done`, `photo_captured`, `compliment_done`, `petted`, `done`).
- **`greet_and_pet.py` (`GreetAndPetBehaviour`):**
  - Implements the exact 6-state machine (`SCANNING`, `CAPTURING_PHOTO`, `APPROACHING`, `ARRIVED`, `WAITING_FOR_PET`, `PETTED`) from `main.py` and `docs/state_machine.md`.
  - Preserves `RETRY_DELAY = 10.0`, `MISSING_DISTANCE_TIMEOUT = 10.0`, `FACE_ACTIVE_WINDOW = 8.0`, `returning_to_scan` latch, `"Oh, where did you go?"` via `robot.voice.speak()`, and front-bump reset from any state (including `PETTED`).

### 4.5 `src/misty_app/study/` & `src/misty_app/panel/`
Split `study.py` cleanly without changing a single JSON field or CSV column:
1. **`study/errors.py`**: `HttpError(status, message, **extra)`.
2. **`study/event_log.py`**: `EventLogger` handling `seq`, `_stamp` (`t_wall`, `t_session`, `t_puzzle`), line-by-line `flush() + os.fsync()` to `events.jsonl`, crash-tolerant `read_events()`, and end-of-session CSV writers (`events.csv`, `cues.csv`, `sensors.csv` with exact `EV_COLS`, `CUE_COLS`, `SENSOR_COLS`).
3. **`study/timeline.py`**: `TimelineState` managing `timelines/*.json` CRUD, puzzle start `p0`, `pause`, `resume`, `next`, `push` (+10s/+30s), `jump`, and the 50ms ticker thread.
4. **`study/cues.py`**: `CueRunner` managing the cue queue `q`, `cur`, `last`, `held` list, `fire` (`queue` vs `interrupt`), `cancel_cue`, `requeue`, step execution (`say`, `eyes`, `led`, `arms`, `head`, `drive`, `audio`, `wait`), and response-code `mark` / 5-second `mark_undo`.
5. **`study/sensor_monitor.py`**: WebSocket pubsub connection to `ws://{misty_ip}/pubsub` subscribing to `SUBS`, flicker debouncing (`FLICKER = 0.15`), ToF obstacle hysteresis (`NEAR = 0.30`, `CLEAR = 0.40`), battery state, 200-event `ring` buffer, and triggering safety stop on bump or front obstacle while driving.
6. **`study/recorder.py`**: `MistyRecorder` (moved from root `recorder.py`), `OnboardAudioRecorder` (`_onb_*` 5-minute WAV segments on Misty), `LaptopChunkWriter` (`laptop.webm` / `laptop-N.webm`), and `AudioCleaner` (`_clean*` ffmpeg loudnorm + noise reduction).
7. **`study/preflight.py`**: `run_preflight()` checking robot reachability, battery vs `battery_min`, volume, pubsub stream, sensor readings, 2 GB disk space, 5s Misty mic test (`_mic_verdict`), and onboard audio check.
8. **`study/coordinator.py`**: `Study` class keeping the exact public method surface called by `panel/server.py`.
9. **`panel/process_manager.py` & `panel/server.py`**:
   - Maps legacy UI behaviour names to scripts so `ui/` requires zero changes:
     ```python
     BEHAVIOUR_SCRIPTS = {
         "main": SCRIPTS_DIR / "run_onboard.py",
         "main_remote": SCRIPTS_DIR / "run_remote.py",
         "approach_face": SCRIPTS_DIR / "run_approach_only.py",
         "head_check": SCRIPTS_DIR / "check_head.py",
     }
     ```
   - Preserves `MISTY_UI_TEST_BEHAVIOUR` override adding `"test"` to `BEHAVIOURS`.
   - Preserves `Host`/`Origin` CSRF/DNS-rebinding guard, `/misty/*` motion lock (`409`) when a behaviour is running, `ui_config.json` optimistic concurrency (`version` check returning `409`), and parallel `stop_behaviour()` cleanup.

---

## 5. Critical Invariants Checklist (Do Not Break)

Before considering the migration complete, verify every item below:

- [ ] **UI Behaviour Names:** `GET /api/state` still lists `["main", "main_remote", "approach_face", "head_check"]` (plus `"test"` when `MISTY_UI_TEST_BEHAVIOUR` is set) because `ui/app.js` binds to those names.
- [ ] **Stream vs. Recording Lockout:** Starting `"main_remote"` while Misty session recording is active still returns `HTTP 409`. Stopping another behaviour while Misty is recording still skips `avstreaming/stop` and `services/camera/enable` so the session recording is not killed.
- [ ] **Knobs API Contract:** `GET /api/knobs` and `PUT /api/knobs` preserve all 19 uppercase knob names, types, defaults, and `400` validation errors tested in `tests/test_server.py`.
- [ ] **Test Environment Variables:** `MISTY_IP` (including `host:port`), `MISTY_UI_DATA_DIR`, `MISTY_UI_TEST_BEHAVIOUR`, `MISTY_RECORD_SOURCE`, and `MISTY_ONBOARD_ROTATE_S` all work identically.
- [ ] **Eye & Head Isolation:** `Camera.take_jpeg()` and `MistyRtspSource` never mutate Misty's eyes or head pose.
- [ ] **Cross-Platform Process Handling:** Fix `pid_of_test()` in `tests/test_server.py` (or expose child PID / handle Windows where `pgrep` is unavailable) while keeping POSIX `pgrep` / process-group behavior intact.
- [ ] **Existing Models Preserved:** Move any existing `models/*.onnx` files into `var/models/` (instead of deleting them) so developers don't have to re-download 40 MB of weights.

---

## 6. Step-by-Step Execution Phases

Execute in the following order, committing or verifying at the end of each phase:

### Phase 1: Package Scaffolding & Config
1. Create `pyproject.toml` (configuring `setuptools` with `package-dir = {"" = "src"}`), `src/misty_app/__init__.py`, and `docs/`.
2. Move `PRODUCT.md`, `state_machine.md`, and `error_handling.md` into `docs/`.
3. Move existing `models/` (if present) into `var/models/`, update `.gitignore` to ignore `var/`, and remove stray untracked `misty_venv/` or `~/` folders only after confirming they are untracked virtualenvs.
4. Implement `src/misty_app/config.py` including `ApproachConfig` and knob validation tests.
5. Install editable package in the active venv (`python -m pip install -e . --no-build-isolation` or `PYTHONPATH=src`).

### Phase 2: `robot/` Hardware & Body-Part Layer
1. Implement `connection.py`, `base.py`, `head.py`, `arms.py`, `eyes.py`, `voice.py`, `camera.py`, `sensors.py`, and `robot.py` (`MistyRobot`).
2. Verify that no module in `misty_app.robot` imports from `perception`, `behaviours`, `study`, or `panel`.

### Phase 3: `perception/` & `perception/pc_vision/`
1. Implement `perception/base.py` (`FaceObservation`, `FacePerceptor`), `perception/onboard_face.py`, and `perception/vision_llm.py` (with both `describe_person` and `describe_image`).
2. Implement `perception/pc_vision/` (`models.py`, `tracker.py`, `orientation.py`, `cropper.py`, `sources.py` with `MistyRtspSource` + `LocalWebcamSource`, `preview.py`, and `perceptor.py`).
3. Add `tests/test_tracker.py` to unit-test `FaceTracker` geometry and state transitions without hardware.

### Phase 4: `behaviours/` & CLI Scripts
1. Implement `behaviours/scan.py`, `behaviours/approach.py`, `behaviours/greeting_worker.py`, and `behaviours/greet_and_pet.py`.
2. Create `scripts/run_onboard.py`, `scripts/run_remote.py` (supporting `--preview` and `--webcam`), `scripts/run_approach_only.py`, and `scripts/check_head.py`.
3. Add `tests/test_approach.py` and `tests/test_greet_state_machine.py` using mocked/fake `MistyRobot` and `FacePerceptor`.

### Phase 5: `study/` & `panel/` Decomposition
1. Split `study.py` and `recorder.py` into `src/misty_app/study/` (`errors.py`, `event_log.py`, `timeline.py`, `cues.py`, `sensor_monitor.py`, `recorder.py`, `preflight.py`, `coordinator.py`).
2. Implement `src/misty_app/panel/process_manager.py`, `src/misty_app/panel/server.py`, and `scripts/run_panel.py`.

### Phase 6: Root Cleanup, End-to-End Tests & Documentation
1. Move `fake_misty.py` and `test_server.py` into `tests/`.
2. Remove the superseded root `.py` files (`approach_face.py`, `bump_reset.py`, `face_models.py`, `face_session.py`, `face_tracker.py`, `face_utils.py`, `greeting.py`, `head_check.py`, `main.py`, `main_remote.py`, `misty_camera.py`, `misty_stream.py`, `ollama_client.py`, `person_photo.py`, `recorder.py`, `remote_approach.py`, `server.py`, `settings.py`, `study.py`).
3. Run unit tests (`python -m unittest discover -s tests -p "test_*.py"`) and the full integration test (`python tests/test_server.py`) and ensure 100% pass.
4. Update `README.md` to reflect the new layout, `pip install -e .` setup, `scripts/` commands, `--webcam` option, and `docs/` links.
