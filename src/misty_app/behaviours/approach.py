"""Face approach controls, independent of how faces are observed."""
import time
from misty_app.config import ApproachConfig

def smooth_distance(metres, previous=None, config: ApproachConfig | None = None):
    cfg = config or ApproachConfig()
    metres = min(cfg.MAX_ESTIMATE, metres)
    return metres if previous is None else previous + cfg.DISTANCE_SMOOTHING * (metres - previous)

def drive_command(bearing, distance, config: ApproachConfig | None = None):
    cfg = config or ApproachConfig()
    angular = max(-cfg.MAX_TURN, min(cfg.MAX_TURN, cfg.BEARING_SIGN * cfg.TURN_GAIN * bearing))
    if distance is None:
        return 0, angular
    if distance < cfg.BACKUP_DISTANCE:
        return -cfg.BACKUP_SPEED, angular
    if distance <= cfg.STOP_DISTANCE:
        return 0, angular
    if abs(bearing) > 8:
        return 0, angular
    if distance >= cfg.SLOW_DISTANCE:
        return cfg.MAX_SPEED, angular
    fraction = (distance - cfg.STOP_DISTANCE) / (cfg.SLOW_DISTANCE - cfg.STOP_DISTANCE)
    return max(cfg.MIN_SPEED, cfg.MAX_SPEED * fraction), angular

class ApproachController:
    def __init__(self, base, head, config: ApproachConfig | None = None, clock=time.monotonic):
        self.base, self.head, self.config, self.clock = base, head, config or ApproachConfig(), clock
        self.last_distance_log = 0.0
        self._fresh = False

    def face_forward(self, pitch):
        self.head.move(pitch=pitch, roll=0, yaw=0, duration=0.5)

    def halt(self):
        self.base.stop()

    def has_fresh_distance(self):
        return self._fresh

    def step(self, obs):
        now = self.clock()
        cfg = self.config
        if obs is None or now - obs.seen_at > cfg.FACE_LOST_AFTER:
            self.base.stop()
            self._fresh = False
            return False, False
        self.head.adjust_pitch(cfg.ELEVATION_SIGN * cfg.PITCH_GAIN * obs.elevation, cfg.PITCH_LIMITS)
        self._fresh = obs.distance_m is not None and now - obs.distance_seen_at <= cfg.DISTANCE_STALE_AFTER
        distance = obs.distance_m if self._fresh else None
        linear, angular = drive_command(obs.bearing, distance, cfg)
        if now - self.last_distance_log >= cfg.DISTANCE_LOG_EVERY:
            self.last_distance_log = now
            shown = "unknown" if distance is None else f"{distance:.2f} m"
            print(f"Camera distance estimate: {shown} (raw {obs.raw_distance}), bearing {obs.bearing:.0f}°, drive linear {linear:.0f} angular {angular:.0f}")
        if linear == 0 and abs(angular) < 3:
            self.base.stop()
        else:
            self.base.drive(linear, angular)
        return distance is not None and cfg.BACKUP_DISTANCE <= distance <= cfg.STOP_DISTANCE, self._fresh
