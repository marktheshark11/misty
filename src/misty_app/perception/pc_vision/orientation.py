"""Resolve RTSP image rotation using face detections."""
import cv2
from .tracker import SEARCHING, TrackResult

_ROTATIONS = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
_ORIENTATION_VOTES = 5

class OrientationResolver:
    def __init__(self, initial_setting="auto"):
        self.rotation = None if initial_setting == "auto" else int(initial_setting)
        self.votes = dict.fromkeys(_ROTATIONS, 0)

    def resolve(self, frame, tracker, received_at):
        if self.rotation is None:
            best_score, best_rotation = 0.0, None
            for rotation, code in _ROTATIONS.items():
                turned = frame if code is None else cv2.rotate(frame, code)
                for face in tracker.detect(turned, 0.0, 0.0):
                    if face.row[14] > best_score:
                        best_score, best_rotation = float(face.row[14]), rotation
            if best_rotation is not None:
                self.votes[best_rotation] += 1
                if self.votes[best_rotation] >= _ORIENTATION_VOTES:
                    self.rotation = best_rotation
            return frame, TrackResult(SEARCHING)
        code = _ROTATIONS[self.rotation]
        frame = frame if code is None else cv2.rotate(frame, code)
        return frame, tracker.update(frame, 0.0, 0.0, t=received_at)
