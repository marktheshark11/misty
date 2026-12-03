"""Asynchronous photo, compliment, and pet interaction."""
import threading
import time
from misty_app.robot.eyes import Expression

PET_REQUEST_DELAY = 2.0

class GreetingWorker:
    def __init__(self, robot, perceptor, vision_llm):
        self.robot, self.perceptor, self.vision_llm = robot, perceptor, vision_llm
        self.petted = threading.Event()
        self.shutting_down = threading.Event()
        self.photo_capture_done = threading.Event()
        self.photo_captured = threading.Event()
        self.description_done = threading.Event()
        self.compliment_done = threading.Event()
        self.waiting_for_pet = threading.Event()
        self.done = threading.Event()
        self._worker_lock = threading.Lock()
        self._active_workers = 0
        self._compliment_started = False
        self._interaction_id = 0
        self._photo = self._detail = None
        self._announce = True

    def register(self):
        self.robot.sensors.on_head_touch(self._on_touch)

    def _on_touch(self):
        if self.waiting_for_pet.is_set():
            self.petted.set()

    def start(self, announce=True):
        self._announce = announce
        for event in (self.petted, self.shutting_down, self.photo_capture_done, self.photo_captured,
                      self.description_done, self.compliment_done, self.waiting_for_pet, self.done):
            event.clear()
        self._compliment_started = False
        self._photo = self._detail = None
        self._interaction_id += 1
        self._launch(self._capture_photo)

    def start_arrival_interaction(self):
        with self._worker_lock:
            if self._compliment_started or self.shutting_down.is_set():
                return
            self._compliment_started = True
        self._launch(self._greet_compliment_and_pet)

    def stop(self):
        self.shutting_down.set()
        with self._worker_lock:
            active = self._active_workers > 0
            if not active:
                self.done.set()
        if active:
            self.robot.voice.stop()

    def _launch(self, target):
        with self._worker_lock:
            self._active_workers += 1
        def run():
            try:
                target()
            except Exception as error:
                print(f"Could not complete the greeting interaction: {error}")
            finally:
                with self._worker_lock:
                    self._active_workers -= 1
                    if self.shutting_down.is_set() and self._active_workers == 0:
                        self.done.set()
        threading.Thread(target=run, daemon=True).start()

    def _capture_photo(self):
        try:
            if self._announce:
                self._speak_and_wait("I see you")
                if self.shutting_down.is_set():
                    return
            self.robot.eyes.set_expression(Expression.CAMERA)
            started = time.monotonic()
            try:
                self._photo = self.perceptor.capture_person_jpeg()
                remaining = 1.0 - (time.monotonic() - started)
                if remaining > 0:
                    self.shutting_down.wait(remaining)
            finally:
                self.robot.eyes.set_expression(Expression.JOY if self.perceptor.face_seen_recently() else Expression.IDLE)
            if self.shutting_down.is_set():
                return
            interaction_id = self._interaction_id
            threading.Thread(target=self._describe_photo, args=(self._photo, interaction_id), daemon=True).start()
            self.photo_captured.set()
        except Exception as error:
            print(f"Could not take the picture: {error}")
            self.done.set()
        finally:
            self.photo_capture_done.set()

    def _describe_photo(self, photo, interaction_id):
        try:
            detail = self.vision_llm.describe_person(photo)
        except Exception as error:
            print(f"Could not describe the photo: {error}")
            detail = None
        if interaction_id == self._interaction_id and not self.shutting_down.is_set():
            self._detail = detail
            self.description_done.set()

    def _speak_and_wait(self, text):
        self.robot.voice.speak_and_wait(text, self.shutting_down)

    def _greet_compliment_and_pet(self):
        try:
            if self._photo is None or self.shutting_down.is_set():
                return
            self.robot.arms.wave(self.shutting_down)
            if self.shutting_down.is_set(): return
            self._speak_and_wait("Hi, I'm Misty!")
            if self.shutting_down.is_set(): return
            if not self.description_done.is_set():
                self._speak_and_wait("Trying to think of a compliment")
            while not self.description_done.wait(0.1):
                if self.shutting_down.is_set(): return
            if self.shutting_down.is_set(): return
            phrase = f"Nice to meet you. I like your {self._detail}." if self._detail and self._detail != "clothes" else "I couldnt think of a compliment, sorry"
            self._speak_and_wait(phrase)
            if self.shutting_down.is_set(): return
            self.compliment_done.set()
            if self.shutting_down.wait(PET_REQUEST_DELAY): return
            self._ask_to_be_petted()
        except Exception as error:
            print(f"Could not give the compliment or ask to be petted: {error}")
            self.done.set()
        finally:
            if self._compliment_started and not self.shutting_down.is_set():
                self.done.set()

    def _ask_to_be_petted(self):
        self.waiting_for_pet.set()
        while not self.petted.is_set() and not self.shutting_down.is_set():
            started = time.monotonic()
            self._speak_and_wait("Would you like to pet my head?")
            self.shutting_down.wait(max(0, 3.0 - (time.monotonic() - started)))
        if self.petted.is_set() and not self.shutting_down.is_set():
            self._speak_and_wait("Thank you!")
