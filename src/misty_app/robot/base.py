import time

KEEPALIVE_S = 0.5
MIN_CHANGE = 0.5


class Base:
    def __init__(self, client):
        self.client = client
        self.is_driving = False
        self.linear = 0.0
        self.angular = 0.0
        self._sent_at = -1e9
        self.on_motion = None  # called with True when a drive command is sent and False when the wheels are stopped
        self.on_drive = None   # called with (linear, angular) on every drive or stop command

    def drive(self, linear: float, angular: float):
        linear, angular = float(linear), float(angular)
        now = time.monotonic()
        changed = not self.is_driving or abs(linear - self.linear) >= MIN_CHANGE or abs(angular - self.angular) >= MIN_CHANGE
        if changed or now - self._sent_at >= KEEPALIVE_S:
            self.client.sdk.drive(linearVelocity=linear, angularVelocity=angular).raise_for_status()
            self._sent_at = now
        self._set_driving(True, linear, angular)

    def stop(self, force=False):
        if force or self.is_driving:
            self.client.sdk.stop().raise_for_status()
        self._sent_at = -1e9
        self._set_driving(False, 0.0, 0.0)

    def _set_driving(self, driving, linear, angular):
        self.is_driving, self.linear, self.angular = driving, linear, angular
        if self.on_drive:
            self.on_drive(linear, angular)
        if self.on_motion:
            self.on_motion(driving)
