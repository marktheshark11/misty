"""Translate on-board face events into stable observations."""
import threading
import time
from mistyPy.Events import Events
from misty_app.config import ApproachConfig
from misty_app.robot.connection import get_prop
from .base import FaceObservation

class OnboardFacePerceptor:
    def __init__(self, robot, config: ApproachConfig | None = None):
        self.robot = robot
        self.config = config or ApproachConfig()
        self._lock = threading.Lock()
        self._obs = None

    def start(self):
        self.robot.events.subscribe(Events.FaceRecognition, "ApproachFace", self._on_face)
        time.sleep(0.5)
        self.robot.camera.start_face_detection()

    def stop(self):
        self.robot.camera.stop_face_detection()
        self.robot.events.unsubscribe("ApproachFace")

    def _on_face(self, event):
        msg = get_prop(event, "message", default={})
        bearing = get_prop(msg, "bearing")
        if bearing is None:
            return
        elevation = float(get_prop(msg, "elevation", default=0) or 0)
        raw = get_prop(msg, "distance")
        now = time.monotonic()
        with self._lock:
            previous = self._obs
            distance = previous.distance_m if previous else None
            distance_seen = previous.distance_seen_at if previous else 0.0
            raw_stored = previous.raw_distance if previous else None
            if raw is not None:
                try:
                    raw = float(raw)
                except (TypeError, ValueError):
                    raw = None
                raw_stored = raw
                if raw is None or raw <= 0:
                    distance, distance_seen = None, 0.0
                else:
                    metres = min(self.config.MAX_ESTIMATE, raw * self.config.FACE_DISTANCE_SCALE)
                    distance = metres if distance is None else distance + self.config.DISTANCE_SMOOTHING * (metres - distance)
                    distance_seen = now
            self._obs = FaceObservation(float(bearing), elevation, distance, raw_stored, now, distance_seen)

    def observation(self):
        with self._lock:
            return self._obs

    def face_seen_recently(self, window_s=8.0):
        obs = self.observation()
        return obs is not None and time.monotonic() - obs.seen_at <= window_s

    def capture_person_jpeg(self):
        return self.robot.camera.take_jpeg()
