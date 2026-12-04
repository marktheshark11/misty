"""Misty SDK connection and scoped event subscriptions."""
from __future__ import annotations

import threading
import requests
from mistyPy.Robot import Robot

def get_prop(mapping, *keys, default=None):
    if not isinstance(mapping, dict):
        return default
    found = {str(k).casefold(): v for k, v in mapping.items()}
    return next((found[k.casefold()] for k in keys if k.casefold() in found), default)

def best_effort(what, call):
    try:
        return call()
    except Exception as error:
        print(f"Could not {what}: {error}")

class MistyClient:
    def __init__(self, misty_ip, sdk=None):
        self.ip = misty_ip
        self.sdk = sdk or Robot(misty_ip)
        self.session = requests.Session()

    def get(self, path, **kwargs):
        return self.session.get(f"http://{self.ip}/api/{path}", **kwargs)

    def post(self, path, **kwargs):
        return self.session.post(f"http://{self.ip}/api/{path}", **kwargs)

class EventBus:
    def __init__(self, client):
        self.client = client
        self._names = set()
        self._lock = threading.Lock()

    def subscribe(self, event_type, name, callback, keep_alive=True, debounce=0):
        with self._lock:
            if name in self._names:
                self.client.sdk.unregister_event(name)
            # The bundled SDK checks __code__.co_argcount and rejects bound methods.
            result = self.client.sdk.register_event(event_type, name, debounce=debounce, keep_alive=keep_alive,
                                                    callback_function=lambda event: callback(event))
            self._names.add(name)
            return result

    def unsubscribe(self, name):
        with self._lock:
            if name in self._names:
                self._names.remove(name)
                self.client.sdk.unregister_event(name)

    def close(self):
        with self._lock:
            names = tuple(self._names)
        for name in names:
            best_effort(f"unsubscribe {name}", lambda n=name: self.unsubscribe(n))
