"""PC frame tracking as a FacePerceptor, without moving robot body parts."""
import threading
import time
from misty_app.config import ApproachConfig, StreamConfig
from misty_app.perception.base import FaceObservation
from .models import model_path
from .tracker import FaceTracker, TrackerConfig, SEARCHING
from .orientation import OrientationResolver
from .cropper import save_tracked_photo
from .preview import PreviewWindow

ANGLE_SCALE = 13.0 / 35.0
FACE_WIDTH_M = 0.15  # checked Dec 2026: read 2.05 m for a person at about 2 m

class PcFacePerceptor:
    def __init__(self, source, stream_cfg: StreamConfig | None = None, approach_cfg: ApproachConfig | None = None, preview=False, tracker=None):
        self.source = source
        self.stream_cfg = stream_cfg or StreamConfig()
        self.config = approach_cfg or ApproachConfig()
        self.tracker = tracker
        self.orientation = OrientationResolver("0" if type(source).__name__ == "LocalWebcamSource" else self.stream_cfg.rotate)
        self.preview = PreviewWindow(preview)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._obs = None
        self._tracked_view = None

    def start(self):
        if self.tracker is None:
            self.tracker = FaceTracker(model_path("detector"), model_path("recognizer"), TrackerConfig(hfov_deg=self.stream_cfg.camera_fov))
        self.source.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if hasattr(self, "_thread"):
            self._thread.join(timeout=3)
        self.source.close()
        self.preview.close()

    def _run(self):
        seq = 0
        while not self._stop.is_set():
            packet = self.source.wait_for_frame(seq, 1.0)
            if packet is None:
                continue
            seq = packet.seq
            started = time.monotonic()
            frame, result = self.orientation.resolve(packet.frame, self.tracker, packet.received_at)
            with self._lock:
                if result.target is not None:
                    metres = min(self.config.MAX_ESTIMATE, FACE_WIDTH_M * self.tracker.focal_px(frame.shape) / max(1.0, result.target.width_px))
                    old = self._obs
                    smoothed = metres if old is None or old.distance_m is None else old.distance_m + self.config.DISTANCE_SMOOTHING * (metres - old.distance_m)
                    self._obs = FaceObservation(result.yaw * ANGLE_SCALE, result.pitch * ANGLE_SCALE, smoothed, round(metres, 2), packet.received_at, packet.received_at)
                    self._tracked_view = (frame.copy(), result.target.box)
                elif result.state == SEARCHING:
                    self._tracked_view = None
            self.preview.update(frame, result, time.monotonic() - started)

    def observation(self):
        with self._lock:
            return self._obs

    def face_seen_recently(self, window_s=8.0):
        obs = self.observation()
        return obs is not None and time.monotonic() - obs.seen_at <= window_s

    def capture_person_jpeg(self):
        with self._lock:
            view = self._tracked_view
        if view is None:
            raise RuntimeError("nobody is being tracked, so no photo was taken")
        return save_tracked_photo(*view)

    def poll_ui(self):
        self.preview.poll_ui()
