PITCH_POSITIONS = (-22, -8)
YAW_POSITIONS = (-18, 18)
MOVE_DURATION = 2.5

class HeadScanner:
    def __init__(self):
        self.pitch_index = self.yaw_index = 0

    @property
    def current_pitch(self):
        return PITCH_POSITIONS[self.pitch_index]

    def step_pose(self):
        return self.current_pitch, YAW_POSITIONS[self.yaw_index]

    def advance(self):
        self.pitch_index = (self.pitch_index + 1) % len(PITCH_POSITIONS)
        if self.pitch_index == 0:
            self.yaw_index = (self.yaw_index + 1) % len(YAW_POSITIONS)
