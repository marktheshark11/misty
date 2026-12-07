from .connection import MistyClient, EventBus, best_effort
from .base import Base
from .head import Head
from .arms import Arms
from .eyes import Eyes, Expression
from .voice import Voice
from .camera import Camera
from .sensors import Sensors
from .odometry import Odometry

class MistyRobot:
    def __init__(self, misty_ip, sdk=None):
        self.client = MistyClient(misty_ip, sdk)
        self.events = EventBus(self.client)
        self.base = Base(self.client)
        self.head = Head(self.client)
        self.arms = Arms(self.client)
        self.eyes = Eyes(self.client)
        self.voice = Voice(self.client, self.events)
        self.camera = Camera(self.client)
        self.sensors = Sensors(self.events)
        self.odometry = Odometry(self.events)
        self.base.on_drive = self.odometry.note_drive

    def reset_posture(self):
        best_effort("center head", self.head.center)
        best_effort("restore eyes", lambda: self.eyes.set_expression(Expression.IDLE))

    def shutdown(self):
        best_effort("stop base", lambda: self.base.stop(force=True))
        self.voice.stop()
        self.events.close()
        self.reset_posture()
