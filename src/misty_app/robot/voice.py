import threading
import time
from mistyPy.Events import Events
from .connection import best_effort

class Voice:
    def __init__(self, client, events):
        self.client, self.events = client, events
        self._speech_event_index = 0

    def speak(self, text, flush=True, language="en-US"):
        self.client.sdk.speak(text, flush=flush, language=language).raise_for_status()

    def speak_and_wait(self, text, cancel_event: threading.Event | None = None, sub_timeout=5.0, speak_timeout=30.0) -> bool:
        self._speech_event_index += 1
        name = f"GreetingSpeechComplete{self._speech_event_index}"
        completed = threading.Event()
        sub = self.events.subscribe(Events.TextToSpeechComplete, name, lambda event: completed.set(), keep_alive=False)
        try:
            deadline = time.monotonic() + sub_timeout
            while getattr(sub, "initial_flag", False) and time.monotonic() < deadline:
                if cancel_event and cancel_event.is_set():
                    return False
                time.sleep(0.05)
            if getattr(sub, "initial_flag", False):
                raise TimeoutError("Timed out waiting for Misty's speech event subscription")
            self.client.sdk.speak(text, flush=True, utteranceId=name, language="en-US").raise_for_status()
            deadline = time.monotonic() + speak_timeout
            while not completed.wait(0.1):
                if cancel_event and cancel_event.is_set():
                    return False
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for Misty to finish saying: {text}")
            return True
        finally:
            if not completed.is_set():
                best_effort("unsubscribe speech", lambda: self.events.unsubscribe(name))

    def play_clip(self, name, volume=None):
        self.client.sdk.play_audio(fileName=name, volume=volume).raise_for_status()

    def stop(self):
        best_effort("stop speech", lambda: self.client.sdk.stop_speaking().raise_for_status())
