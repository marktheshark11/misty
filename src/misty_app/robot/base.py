class Base:
    def __init__(self, client):
        self.client = client
        self.is_driving = False
        self.on_motion = None  # called with True when a drive command is sent and False when the wheels are stopped

    def drive(self, linear: float, angular: float):
        self.client.sdk.drive(linearVelocity=linear, angularVelocity=angular).raise_for_status()
        self._set_driving(True)

    def stop(self, force=False):
        if force or self.is_driving:
            self.client.sdk.stop().raise_for_status()
        self._set_driving(False)

    def _set_driving(self, driving):
        self.is_driving = driving
        if self.on_motion:
            self.on_motion(driving)
