import base64
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "misty-python-sdk")]
from misty_app.robot.connection import EventBus
from misty_app.robot.camera import Camera

class TestRobotBoundaries(unittest.TestCase):
    def test_scoped_events_accept_bound_callbacks(self):
        class SDK:
            def __init__(self): self.callbacks, self.removed = {}, []
            def register_event(self, event_type, name, **kwargs):
                callback = kwargs["callback_function"]
                self.assert_count(callback)
                self.callbacks[name] = callback
                return SimpleNamespace(initial_flag=False)
            def unregister_event(self, name): self.removed.append(name)
            def assert_count(self, callback):
                assert callback.__code__.co_argcount == 1
        sdk = SDK()
        bus = EventBus(SimpleNamespace(sdk=sdk))
        received = []
        class Receiver:
            def on_event(self, event): received.append(event)
        bus.subscribe("BumpSensor", "a", Receiver().on_event)
        bus.subscribe("TouchSensor", "b", Receiver().on_event)
        sdk.callbacks["a"]({"ok": True})
        bus.unsubscribe("a")
        self.assertEqual(received, [{"ok": True}])
        self.assertEqual(sdk.removed, ["a"])
        bus.close()
        self.assertEqual(sdk.removed, ["a", "b"])

    def test_camera_capture_does_not_change_eyes_or_head(self):
        jpeg = b"jpeg bytes"
        class Response:
            def raise_for_status(self): pass
            def json(self): return {"Result": {"Image": base64.b64encode(jpeg).decode()}}
        calls = []
        sdk = SimpleNamespace(get_request=lambda *a, **kw: calls.append((a, kw)) or Response())
        self.assertEqual(Camera(SimpleNamespace(sdk=sdk)).take_jpeg(), jpeg)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], ("cameras/rgb",))

if __name__ == "__main__": unittest.main()
