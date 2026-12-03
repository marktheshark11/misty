import threading

class Arms:
    def __init__(self, client):
        self.client = client

    def move(self, arm: str, position: float, velocity: float = 35):
        self.client.sdk.move_arm(arm, position, velocity, units="degrees").raise_for_status()

    def both(self, left, right, velocity=35):
        self.move("left", left, velocity)
        self.move("right", right, velocity)

    def neutral(self):
        self.both(0, 0)

    def wave(self, cancel_event: threading.Event | None = None):
        for position in (55, 35, 55, 35, 55, 0):
            if cancel_event and cancel_event.is_set():
                return
            self.move("right", position, 35)
