from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class FaceObservation:
    bearing: float
    elevation: float
    distance_m: float | None
    raw_distance: float | None
    seen_at: float
    distance_seen_at: float

class FacePerceptor(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def observation(self) -> FaceObservation | None: ...
    def face_seen_recently(self, window_s: float = 8.0) -> bool: ...
    def capture_person_jpeg(self) -> bytes: ...
