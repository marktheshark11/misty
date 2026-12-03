"""Stream Misty's camera to this PC over RTSP with minimal latency."""

from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass
from typing import Protocol
import numpy as np
from misty_app.config import StreamConfig, misty_host

import av


RTSP_OPTIONS = {
    "fflags": "nobuffer",
    "flags": "low_delay",
    "max_delay": "0",
    "reorder_queue_size": "0",
    "analyzeduration": "2000000",
    "probesize": "1000000",
}

RTSP_TRANSPORTS = ("tcp", "udp")
OPEN_TIMEOUT = 20.0
READ_TIMEOUT = 5.0


def port_is_open(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((misty_host(host), port), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass(frozen=True)
class FramePacket:
    frame: np.ndarray
    received_at: float
    seq: int

class FrameSource(Protocol):
    def start(self) -> None: ...
    def wait_for_frame(self, after_seq: int, timeout: float) -> FramePacket | None: ...
    def close(self) -> None: ...


class LatestFrameReader:

    def __init__(self, url: str, transport: str = "tcp"):
        self.url = url
        self._transports = (transport,) + tuple(t for t in RTSP_TRANSPORTS if t != transport)
        self._cond = threading.Condition()
        self._frame = None
        self._time = 0.0
        self._seq = 0
        self._running = True
        self.frames_received = 0
        self._thread = threading.Thread(target=self._run, name="rtsp-reader", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        backoff = 0.5
        attempt = 0
        while self._running:
            is_rtsp = self.url.startswith("rtsp://")
            transport = self._transports[attempt % len(self._transports)]
            attempt += 1
            options = dict(RTSP_OPTIONS, rtsp_transport=transport) if is_rtsp else {}
            if is_rtsp:
                print(f"Connecting to {self.url} over {transport.upper()}...")
            try:
                with av.open(self.url, options=options,
                             timeout=(OPEN_TIMEOUT, READ_TIMEOUT)) as container:
                    stream = container.streams.video[0]
                    stream.codec_context.thread_type = "SLICE"
                    backoff = 0.5
                    attempt -= 1
                    if is_rtsp:
                        print(f"Video connected over {transport.upper()}.")
                    for frame in container.decode(stream):
                        if not self._running:
                            return
                        image = frame.to_ndarray(format="bgr24")
                        now = time.monotonic()
                        with self._cond:
                            self._frame, self._time = image, now
                            self._seq += 1
                            self.frames_received += 1
                            self._cond.notify_all()
                if self._running:
                    print("Video stream ended; reconnecting...")
            except (av.error.FFmpegError, OSError) as error:
                if self._running:
                    print(f"Video stream unavailable over {transport.upper()} ({error}); retrying...")
            time.sleep(backoff)
            backoff = min(backoff * 2, 3.0)

    def wait_for_frame(self, after_seq: int, timeout: float = 1.0):
        """Return (frame, receive_time, seq) newer than after_seq, or None on timeout."""
        with self._cond:
            if not self._cond.wait_for(lambda: self._seq > after_seq, timeout=timeout):
                return None
            return self._frame, self._time, self._seq

    def close(self) -> None:
        self._running = False
        self._thread.join(timeout=2.0)

class MistyRtspSource:
    def __init__(self, camera, misty_ip, stream_cfg: StreamConfig | None = None):
        self.camera, self.misty_ip = camera, misty_ip
        self.cfg = stream_cfg or StreamConfig()
        self.reader = None

    def start(self):
        cfg = self.cfg
        self.camera.start_av_stream(cfg.port, cfg.width, cfg.height, cfg.fps, cfg.bitrate)
        try:
            deadline = time.monotonic() + 15
            while not port_is_open(self.misty_ip, cfg.port):
                if time.monotonic() > deadline:
                    raise RuntimeError(f"Misty accepted the stream command, but nothing is listening on {misty_host(self.misty_ip)}:{cfg.port}")
                time.sleep(0.5)
            self.reader = LatestFrameReader(f"rtsp://{misty_host(self.misty_ip)}:{cfg.port}", cfg.transport)
            deadline = time.monotonic() + 75
            while self.reader.wait_for_frame(0, timeout=1) is None:
                if time.monotonic() > deadline:
                    raise RuntimeError("Port is open but no video arrived over TCP or UDP")
        except BaseException:
            self.close()
            raise

    def wait_for_frame(self, after_seq, timeout):
        item = self.reader.wait_for_frame(after_seq, timeout)
        return FramePacket(*item) if item else None

    def close(self):
        if self.reader:
            self.reader.close()
            self.reader = None
        self.camera.stop_av_stream()

class LocalWebcamSource:
    def __init__(self, device_index=0, width=640, height=480, fps=30):
        self.device_index, self.width, self.height, self.fps = device_index, width, height, fps
        self._cond = threading.Condition()
        self._packet = None
        self._running = False

    def start(self):
        import cv2
        self._capture = cv2.VideoCapture(self.device_index)
        if not self._capture.isOpened():
            raise RuntimeError(f"Could not open webcam {self.device_index}")
        self._capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self._capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self._capture.set(cv2.CAP_PROP_FPS, self.fps)
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        seq = 0
        while self._running:
            ok, frame = self._capture.read()
            if not ok:
                time.sleep(0.1)
                continue
            seq += 1
            with self._cond:
                self._packet = FramePacket(frame, time.monotonic(), seq)
                self._cond.notify_all()

    def wait_for_frame(self, after_seq, timeout):
        with self._cond:
            if not self._cond.wait_for(lambda: self._packet is not None and self._packet.seq > after_seq, timeout=timeout):
                return None
            return self._packet

    def close(self):
        self._running = False
        if hasattr(self, "_thread"):
            self._thread.join(timeout=2)
        if hasattr(self, "_capture"):
            self._capture.release()
