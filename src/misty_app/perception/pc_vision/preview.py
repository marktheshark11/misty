import time
import cv2
from .tracker import COASTING, TRACKING

class StopRequested(Exception):
    pass

class PreviewWindow:
    COLORS = {TRACKING: (0, 200, 0), COASTING: (0, 200, 255)}
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.stats = [time.monotonic(), 0, 0.0]
        self.fps = self.ms = 0.0
        self.pending = None

    def update(self, frame, result, processing):
        self.stats[1] += 1
        self.stats[2] += processing
        now = time.monotonic()
        if now - self.stats[0] >= 5:
            self.fps = self.stats[1] / (now - self.stats[0])
            self.ms = 1000 * self.stats[2] / self.stats[1]
            face = (f"face off-centre by yaw {result.yaw:+.0f} pitch {result.pitch:+.0f}"
                    if result.yaw is not None else "no face")
            print(f"[{self.fps:.1f} fps, {self.ms:.1f} ms/frame, {result.state}, {face}]")
            self.stats = [now, 0, 0.0]
        if self.enabled:
            self.pending = (frame.copy(), result)

    def poll_ui(self):
        if not self.enabled or self.pending is None:
            return
        frame, result = self.pending
        for face in result.faces:
            x, y, w, h = face.box
            target = face is result.target
            color = self.COLORS.get(result.state, (0, 0, 255)) if target else (160, 160, 160)
            cv2.rectangle(frame, (x, y), (x+w, y+h), color, 3 if target else 1)
            if face.similarity is not None:
                cv2.putText(frame, f"{face.similarity:.2f}", (x, y - 6),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
        h, w = frame.shape[:2]
        cv2.drawMarker(frame, (w // 2, h // 2), (255, 255, 255), cv2.MARKER_CROSS, 16, 1)
        cv2.putText(frame, f"{result.state}  {self.fps:.0f} fps  {self.ms:.0f} ms", (8, 22),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.imshow("Misty face tracking", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            raise StopRequested()

    def close(self):
        if self.enabled:
            cv2.destroyAllWindows()
