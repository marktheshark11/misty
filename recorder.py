"""Record Misty's RTSP camera (+ mic if sent) to MP4 by remuxing, with a ~5 fps JPEG preview.

Recording and main_remote.py cannot run together: both use Misty's single AV stream.
"""

from __future__ import annotations

import csv
import math
import os
import random
import threading
import time
from collections import deque
from fractions import Fraction

import av
import cv2
import numpy as np
import requests

from misty_stream import RTSP_OPTIONS
from settings import (STREAM_BITRATE, STREAM_FPS, STREAM_HEIGHT, STREAM_PORT, STREAM_ROTATE,
                      STREAM_TRANSPORT, STREAM_WIDTH)

BUSY_WITH = {"main_remote"}
BOUNDARY = "frame"  # Content-Type: multipart/x-mixed-replace; boundary=frame
PREVIEW_FPS = 5
OPEN_TIMEOUT, READ_TIMEOUT = 10.0, 5.0
CONNECT_WINDOW = 30.0  # seconds to wait for the first connection
ROTATIONS = {"90": cv2.ROTATE_90_CLOCKWISE, "180": cv2.ROTATE_180, "270": cv2.ROTATE_90_COUNTERCLOCKWISE}
# Fragmented + flushed per packet so a crash leaves a playable file up to the last keyframe.
MP4_OPTIONS = {"movflags": "frag_keyframe+empty_moov+default_base_moof", "flush_packets": "1"}
# Every AAC packet is a keyframe, so fragment by time instead for the audio-only file.
M4A_OPTIONS = {"movflags": "empty_moov+default_base_moof", "frag_duration": "1000000", "flush_packets": "1"}
AUDIO_REQUESTS = [(128000, 48000), (64000, 44100), (32000, 16000), None]  # bitrate, rate; None = no audio params
FLOOR_DB = -90.0
DROPOUT_GAP, STALL_GAP, DROP_RUN = 0.120, 0.250, 5  # seconds beyond a packet / without packets; test-hook run length
VOICE_FILTERS = [("highpass", "f=80"), ("dynaudnorm", "f=150:g=15:m=20:p=0.9"), ("alimiter", "limit=0.95")]


def _db(x: float) -> float:
    return max(FLOOR_DB, 20 * math.log10(x)) if x > 0 else FLOOR_DB


class _Window:
    """Collects samples until `seconds` are in, then returns (rms_db, peak_db) and starts over."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.sq = self.n = self.peak = 0

    def add(self, x, rate):
        self.sq += float(np.sum(x * x))
        self.n += x.size
        self.peak = max(self.peak, float(np.abs(x).max()))
        if self.n < self.seconds * rate * x.shape[0]:
            return None
        result = self.result()
        self.sq = self.n = self.peak = 0
        return result

    def result(self):
        return (_db(math.sqrt(self.sq / self.n)) if self.n else FLOOR_DB, _db(self.peak))


class _AudioTrack:
    """Decodes Misty's audio next to the untouched remux: level meter, dropout counter, cleaned m4a.

    Positions are seconds on the recording timeline (same clock as the video in misty.mp4).
    """

    def __init__(self, mp4_path, event):
        self.event = event
        self.lock = threading.Lock()
        self.dropouts, self.last_dropout = 0, None
        self.level = self.peak = FLOOR_DB
        self.peaks = deque(maxlen=10)  # last second of 100 ms peaks
        self.history = deque(maxlen=240)  # last 60 s of (t_s, rms_db, peak_db) at 4 Hz
        self.fast, self.slow, self.total = _Window(0.1), _Window(0.25), _Window(math.inf)
        self.rate = self.channels = self.graph = self.out = self.stream = self.csv = None
        self.samples = self.encoded = 0
        self.broken = False
        if mp4_path:
            stem = os.path.splitext(mp4_path)[0]
            session = os.path.basename(mp4_path) == "misty.mp4"
            self.voice_path = os.path.join(os.path.dirname(mp4_path), "misty_voice.m4a") if session else stem + "_voice.m4a"
            self.csv_path = os.path.join(os.path.dirname(mp4_path), "audio_levels.csv") if session else stem + "_levels.csv"
        self.connect()

    def connect(self):
        self.prev_end = self.last_wall = None
        self.stalled = False

    def _dropout(self, gap, at):
        with self.lock:
            self.dropouts += 1
            self.last_dropout = at
        self.event("dropout", gap_s=round(gap, 2), t_s=round(at, 2))

    def on_video(self):
        if self.last_wall is None or self.stalled:
            return
        gap = time.monotonic() - self.last_wall
        if gap > STALL_GAP:
            self.stalled = True  # the late packet's pts gap is this same dropout
            self._dropout(gap, self.prev_end)

    def on_packet(self, packet, t):
        if self.broken:
            return
        try:
            self._on_packet(packet, t)
        except Exception as error:  # metering must never endanger the raw recording
            self.broken = True
            self.event("error", detail=f"audio analysis stopped: {error}")

    def _on_packet(self, packet, t):
        frames = packet.stream.codec_context.decode(packet)
        duration = float(packet.duration * packet.time_base) if packet.duration else \
            sum(f.samples / f.sample_rate for f in frames)
        if self.prev_end is not None and not self.stalled and t - self.prev_end > DROPOUT_GAP:
            self._dropout(t - self.prev_end, self.prev_end)
        self.stalled = False
        self.prev_end, self.last_wall = t + duration, time.monotonic()
        for i, frame in enumerate(frames):
            if self.graph is None:
                self._open(frame)
            for frame in self.convert.resample(frame):
                if i == 0:  # keep video alignment: fill whatever the stream skipped with silence
                    missing = round(t * self.rate) - self.samples
                    while missing > self.rate * 0.005:
                        self._silence(min(missing, self.rate))
                        missing = round(t * self.rate) - self.samples
                self._push(frame)

    def _open(self, frame):
        self.rate, layout = frame.sample_rate, frame.layout
        self.channels = len(layout.channels)
        self.convert = av.AudioResampler(format="fltp", layout=layout.name, rate=self.rate)
        self.layout = layout.name
        graph = av.filter.Graph()
        chain = [graph.add_abuffer(sample_rate=self.rate, format="fltp", layout=self.layout,
                                   time_base=Fraction(1, self.rate))]
        chain += [graph.add(name, args) for name, args in VOICE_FILTERS] + [graph.add("abuffersink")]
        for a, b in zip(chain, chain[1:]):
            a.link_to(b)
        graph.configure()
        self.out = av.open(self.voice_path, "w", format="mp4", options=M4A_OPTIONS)
        self.stream = self.out.add_stream("aac", rate=self.rate, layout=self.layout)
        self.stream.bit_rate = 128000
        self.csv = open(self.csv_path, "w", newline="")
        self.writer = csv.writer(self.csv)
        self.writer.writerow(["t_s", "rms_db", "peak_db"])
        self.csv.flush()
        self.graph = graph

    def _silence(self, n):
        frame = av.AudioFrame.from_ndarray(np.zeros((self.channels, n), np.float32), format="fltp", layout=self.layout)
        frame.sample_rate = self.rate
        self._push(frame, meter=False)

    def _push(self, frame, meter=True):
        if meter:
            self._meter(frame.to_ndarray())
        frame.pts, frame.time_base = self.samples, Fraction(1, self.rate)
        self.samples += frame.samples
        self.graph.push(frame)
        self._drain()

    def _meter(self, x):
        self.total.add(x, self.rate)
        if (window := self.fast.add(x, self.rate)) is not None:
            with self.lock:
                self.level = window[0]
                self.peaks.append(window[1])
                self.peak = max(self.peaks)
        if (window := self.slow.add(x, self.rate)) is not None:
            row = (round(self.samples / self.rate, 2), round(window[0], 1), round(window[1], 1))
            with self.lock:
                self.history.append(row)
            self.writer.writerow(row)
            self.csv.flush()

    def _drain(self):
        while True:
            try:
                frame = self.graph.pull()
            except (av.error.BlockingIOError, av.error.EOFError):
                return
            frame.pts, frame.time_base = self.encoded, Fraction(1, self.rate)
            self.encoded += frame.samples
            for packet in self.stream.encode(frame):
                self.out.mux(packet)

    def close(self):
        if self.out is None:
            return
        try:
            if not self.broken:
                self.graph.push(None)
                self._drain()
                for packet in self.stream.encode(None):
                    self.out.mux(packet)
        finally:
            self.out.close()
            self.csv.close()
            self.out = None
            with self.lock:
                self.level = self.peak = FLOOR_DB

    def status(self):
        with self.lock:
            return {"level_db": round(self.level, 1), "peak_db": round(self.peak, 1), "dropouts": self.dropouts,
                    "last_dropout_s": None if self.last_dropout is None else round(self.last_dropout, 2),
                    "rate": self.rate, "channels": self.channels}

    def levels(self, since_s=None):
        with self.lock:
            return [row for row in self.history if since_s is None or row[0] > since_s]

    def summary(self):
        rms, peak = self.total.result()
        return {"peak_db": round(peak, 1), "rms_db": round(rms, 1), "dropouts": self.dropouts}


class MistyRecorder:
    def __init__(self, misty_ip: str, log=lambda event: None):
        self.api = f"http://{misty_ip}/api/"
        self.url = f"rtsp://{misty_ip}:{STREAM_PORT}"
        self.log = log
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._thread = self._stopping = None
        self._stop = threading.Event()
        self._jpeg, self._jpeg_seq = None, 0
        self._reset(None, None)

    def _reset(self, path, source):
        self.state, self.file, self.source, self.detail = "idle", path, source, None
        self.streams = {"video": False, "audio": False}
        self.audio_settings = None
        self._audio = _AudioTrack(path, self._event)
        self._end, self._out = {}, {}  # out stream -> end of last written packet, seconds

    def _event(self, action, **extra):
        self.log({"type": "recording", "source": "misty", "action": action, **extra})

    def _post(self, endpoint, timeout=5.0, **kwargs):
        response = requests.post(self.api + endpoint, timeout=timeout, **kwargs)
        response.raise_for_status()
        try:
            ok = str(response.json().get("status", "success")).lower() == "success"
        except ValueError:
            ok = True
        if not ok:
            raise RuntimeError(f"{endpoint}: {response.text[:200]}")

    def start(self, path_mp4: str, source: str | None = None) -> dict:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self.status()
            if self._stopping and self._stopping.is_alive():
                return dict(self.status(), detail="previous recording still shutting down")
            self._stop.clear()
            self._reset(path_mp4, source or os.getenv("MISTY_RECORD_SOURCE") or None)
            self.state = "starting"
            self._thread = threading.Thread(target=self._run, name="misty-recorder", daemon=True)
            self._thread.start()
            return self.status()

    def _start_misty(self):
        self._post("services/avstreaming/enable")
        try:
            self._post("avstreaming/stop")
        except Exception:
            pass
        video = dict(url=f"rtspd:{STREAM_PORT}", width=STREAM_WIDTH, height=STREAM_HEIGHT,
                     frameRate=STREAM_FPS, videoBitRate=STREAM_BITRATE)
        for request in AUDIO_REQUESTS:
            settings = {"audioBitRate": request[0], "audioSampleRateHz": request[1]} if request else None
            try:
                self._post("avstreaming/start", timeout=10.0, json=dict(video, **(settings or {})))
                self.audio_settings = settings or "none"
                return
            except Exception as error:
                if request is None:
                    raise
                self._event("error", detail=f"start with audio {settings} failed ({error}); trying a lower setting")

    def _run(self):
        out = None
        try:
            if not self.source:
                self._start_misty()
                if self._stop.is_set():  # stop() ran while the start request was in flight
                    self._stop_misty()
            backoff, drops, give_up = 0.5, 0, time.monotonic() + CONNECT_WINDOW
            while not self._stop.is_set():
                try:
                    out = self._record_once(out, drops)
                    detail = "stream ended"
                except (av.error.FFmpegError, OSError) as error:
                    detail = str(error)
                if self._stop.is_set():
                    break
                if out is None:  # never connected: Misty's RTSP server can take a while to come up
                    if time.monotonic() > give_up:
                        raise RuntimeError(f"could not open {self.source or self.url}: {detail}")
                else:
                    drops += 1
                    with self._lock:
                        self.state, self.detail = "reconnecting", detail
                    self._event("error", detail=detail)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 3.0)
        except Exception as error:
            with self._lock:
                self.state, self.detail = "error", str(error)
            self._event("error", detail=str(error))
        finally:
            if out is not None:
                try:
                    out.close()
                except Exception as error:
                    self.detail = f"closing file: {error}"
            try:
                self._audio.close()
            except Exception as error:
                self._event("error", detail=f"closing voice file: {error}")
            with self._cond:
                if self.state != "error":
                    self.state = "idle"
                self._cond.notify_all()

    def _record_once(self, out, drops):
        url = self.source or self.url
        is_rtsp = url.startswith("rtsp://")
        options = dict(RTSP_OPTIONS, rtsp_transport=STREAM_TRANSPORT) if is_rtsp else {}
        paced = os.path.exists(url)  # shortcut: real-time pacing only for local files, fake robot use
        with av.open(url, options=options, timeout=(OPEN_TIMEOUT, READ_TIMEOUT)) as inp:
            if self._stop.is_set():
                return out
            video = inp.streams.video[0]
            audio = inp.streams.audio[0] if inp.streams.audio else None
            if out is None:
                out = av.open(self.file, "w", format="mp4", options=MP4_OPTIONS)
                out_streams = {"video": out.add_stream_from_template(video)}
                if audio is not None:
                    try:
                        out_streams["audio"] = out.add_stream_from_template(audio)
                    except Exception as error:  # e.g. a codec MP4 cannot hold
                        self._event("error", detail=f"audio not recorded: {error}")
                self._out = out_streams
                with self._lock:
                    self.streams = {k: k in out_streams for k in ("video", "audio")}
                    self._end = {s: 0.0 for s in out_streams.values()}
                self._event("start", file=self.file, streams=dict(self.streams), audio_settings=self.audio_settings)
            mapping = {video: self._out["video"]}
            if audio is not None and "audio" in self._out:
                mapping[audio] = self._out["audio"]
            with self._lock:
                self.state, self.detail = "recording", None
            if drops:
                self._event("resume")
            base = max(self._end.values())  # continue after the last written packet on reconnect
            t0 = wall0 = None
            every = max(1, round(float(video.average_rate or 24) / PREVIEW_FPS))
            last_dts, n, skipping = {}, 0, 0
            drop_p = float(os.getenv("MISTY_RECORD_DROP") or 0)  # test-only: drop this fraction of audio packets in bursts
            self._audio.connect()
            for packet in inp.demux(list(mapping)):
                if self._stop.is_set():
                    break
                if packet.dts is None:
                    continue
                in_stream, tb = packet.stream, packet.time_base
                t = float(packet.dts * tb)
                if t0 is None:
                    t0, wall0 = t, time.monotonic()
                if paced:
                    self._stop.wait(max(0.0, wall0 + (t - t0) - time.monotonic()))
                if in_stream is audio and drop_p:
                    if not skipping and random.random() < drop_p / DROP_RUN:
                        skipping = DROP_RUN
                    if skipping:
                        skipping -= 1
                        continue
                if in_stream is video:
                    n += 1
                    self._preview(video, packet, n % every == 0)
                    self._audio.on_video()
                elif in_stream is audio:
                    self._audio.on_packet(packet, base + t - t0)  # decode before the packet is re-stamped below
                target = mapping[in_stream]
                offset = round((base - t0) / tb)
                dts = max(packet.dts + offset, last_dts.get(target, -1) + 1)  # keep monotonic, >= 0
                pts = dts if packet.pts is None else max(packet.pts + offset, dts)
                packet.dts, packet.pts, last_dts[target] = dts, pts, dts
                packet.stream = target
                out.mux(packet)
                with self._lock:
                    self._end[target] = float((dts + (packet.duration or 0)) * tb)
        return out

    def _preview(self, stream, packet, wanted):
        # Every packet goes to the decoder (P-frames need their references); only every Nth
        # frame pays for colour conversion + JPEG. The MP4 itself is never decoded.
        try:
            frames = stream.codec_context.decode(packet)
        except av.error.FFmpegError:
            return
        for frame in frames[-1:] if wanted else ():
            image = frame.to_ndarray(format="bgr24")
            if STREAM_ROTATE in ROTATIONS:
                image = cv2.rotate(image, ROTATIONS[STREAM_ROTATE])
            ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                with self._cond:
                    self._jpeg, self._jpeg_seq = jpeg.tobytes(), self._jpeg_seq + 1
                    self._cond.notify_all()

    def latest_jpeg(self):
        with self._lock:
            return self._jpeg

    def mjpeg_frames(self):
        """Yield multipart chunks while recording (boundary BOUNDARY)."""
        seq = 0
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._jpeg_seq > seq or self.state in ("idle", "error"), 2.0)
                if self.state in ("idle", "error"):
                    return
                if self._jpeg_seq == seq:
                    continue
                jpeg, seq = self._jpeg, self._jpeg_seq
            yield (f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n"
                   .encode() + jpeg + b"\r\n")

    def _stop_misty(self):
        for endpoint in ("avstreaming/stop", "services/camera/enable"):
            try:
                self._post(endpoint, timeout=2.0)
            except Exception as error:
                print(f"Could not POST {endpoint}: {error}")

    def stop(self) -> dict:
        with self._lock:
            thread, self._thread = self._thread, None
            if thread is None:
                return self.status()
            self._stopping, writing = thread, bool(self._out)
        self._stop.set()
        # av.open can't be interrupted; if no file is open yet, don't block on it.
        thread.join(timeout=OPEN_TIMEOUT + 2 if writing else 1.0)
        if thread.is_alive() and not writing:
            with self._lock:
                self.state = "idle"
        if not self.source:
            self._stop_misty()
        status = self.status()
        self._event("stop", file=self.file, streams=status["streams"], detail=status["detail"])
        return status

    def status(self) -> dict:
        with self._lock:
            size = os.path.getsize(self.file) if self.file and os.path.exists(self.file) else 0
            video_end = self._end.get(self._out.get("video"), 0.0)
            return {"state": self.state, "file": self.file, "seconds": round(video_end, 1),
                    "bytes": size, "streams": dict(self.streams), "detail": self.detail,
                    "audio": self._audio.status()}

    def levels(self, since_s=None) -> list:
        """[(t_s, rms_db, peak_db)] at 4 Hz for the last ~60 s, newer than since_s."""
        return self._audio.levels(since_s)

    def test(self, seconds: float = 3, dir: str | None = None) -> dict:
        import tempfile
        if self._thread and self._thread.is_alive():
            return {"ok": False, "bytes": 0, "streams": dict(self.streams), "detail": "already recording",
                    "audio": {"peak_db": FLOOR_DB, "rms_db": FLOOR_DB, "dropouts": 0}}
        fd, path = tempfile.mkstemp(suffix=".mp4", prefix="rec-test-", dir=dir)
        os.close(fd)
        self.start(path)
        deadline = time.monotonic() + OPEN_TIMEOUT + 15
        while self.state == "starting" and time.monotonic() < deadline:
            time.sleep(0.1)
        if self.state == "recording":
            time.sleep(seconds)
        status = self.stop()
        ok = status["bytes"] > 0 and status["streams"]["video"] and status["seconds"] > 0
        return {"ok": ok, "bytes": status["bytes"], "streams": status["streams"],
                "detail": status["detail"] or f"{status['seconds']} s recorded to {path}",
                "audio": self._audio.summary()}
