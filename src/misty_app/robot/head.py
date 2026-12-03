NEUTRAL_PITCH = -15.0
DEFAULT_PITCH_LIMITS = (-40.0, 25.0)

class Head:
    def __init__(self, client):
        self.client = client
        self.pitch, self.roll, self.yaw = NEUTRAL_PITCH, 0.0, 0.0

    def move(self, pitch, roll=0.0, yaw=0.0, duration=0.5):
        self.client.sdk.move_head(pitch=pitch, roll=roll, yaw=yaw, duration=duration, units="degrees").raise_for_status()
        self.pitch, self.roll, self.yaw = pitch, roll, yaw

    def center(self, duration=1.0):
        self.move(NEUTRAL_PITCH, 0, 0, duration)

    def adjust_pitch(self, delta_deg, limits=DEFAULT_PITCH_LIMITS, min_step_deg=1.0):
        pitch = max(limits[0], min(limits[1], self.pitch + delta_deg))
        if abs(pitch - self.pitch) >= min_step_deg:
            self.move(pitch, 0, 0, 0.3)
