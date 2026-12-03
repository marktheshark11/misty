import threading
from mistyPy.Events import Events
from .connection import get_prop

class Sensors:
    SENSOR_IDS = {"bfl": "left", "bfr": "right"}
    SENSOR_NAMES = {"bump_frontleft": "left", "bump_frontright": "right"}
    HEAD_SENSORS = {"headfront", "headback", "headleft", "headright", "scruff"}

    def __init__(self, events):
        self.events = events
        self.bump_reset_requested = threading.Event()
        self._lock = threading.Lock()
        self._pressed = {"left": False, "right": False}
        self._latched = False
        self._touch_callbacks = []
        self._pet = threading.Event()

    def start(self):
        self.events.subscribe(Events.BumpSensor, "BumpReset", self._on_bump)
        self.events.subscribe(Events.TouchSensor, "GreetingHeadPetting", self._on_touch)

    def _on_bump(self, event):
        message = get_prop(event, "message", default={})
        side = self.SENSOR_IDS.get(str(get_prop(message, "sensorId", default="")).casefold()) or self.SENSOR_NAMES.get(str(get_prop(message, "sensorName", default="")).casefold())
        if side is None:
            return
        pressed = bool(get_prop(message, "isContacted", default=False))
        with self._lock:
            self._pressed[side] = pressed
            both = all(self._pressed.values())
            if both and not self._latched:
                self._latched = True
                self.bump_reset_requested.set()
            elif not both:
                self._latched = False

    def _on_touch(self, event):
        message = get_prop(event, "message", default={})
        position = str(get_prop(message, "sensorPosition", default="")).casefold()
        if position in self.HEAD_SENSORS and get_prop(message, "isContacted", default=False):
            self._pet.set()
            for callback in tuple(self._touch_callbacks):
                callback()

    def on_head_touch(self, callback):
        self._touch_callbacks.append(callback)

    def wait_for_head_pet(self, timeout=None):
        return self._pet.wait(timeout)
