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

from misty_app.perception.pc_vision.sources import RTSP_OPTIONS
from misty_app.config import StreamConfig, misty_host
_STREAM = StreamConfig()
STREAM_BITRATE, STREAM_FPS, STREAM_HEIGHT, STREAM_PORT = _STREAM.bitrate, _STREAM.fps, _STREAM.height, _STREAM.port
STREAM_ROTATE, STREAM_TRANSPORT, STREAM_WIDTH = _STREAM.rotate, _STREAM.transport, _STREAM.width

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
        self.url = f"rtsp://{misty_host(misty_ip)}:{STREAM_PORT}"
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


from .common import *

class OnboardAudioRecorder:
    def _rec_log(self, p):
        p = dict(p)
        e = self.ev(p.pop("type", "recording"), **p)
        if e and e.get("source") == "misty" and e.get("action") == "start" and "misty_start" not in self.sess:
            # where the recording sits on the session / puzzle clocks, so audio levels can be placed on them
            self.sess["misty_start"] = {"t_session": e["t_session"], "t_puzzle": e["t_puzzle"]}
            (self.dir / "meta.json").write_text(json.dumps(self.sess, indent=2))

    def _rec(self):
        with self._rec_lock:
            if self._recorder is None:
                try:
                    from . import recorder
                    self._recmod, self._recorder = recorder, recorder.MistyRecorder(self.ip, self._rec_log)
                except Exception as e:
                    self._recorder, self.rec_err = False, str(e)
            return self._recorder or None

    def misty_recording(self):
        r = self._recorder
        return bool(r) and r.status()["state"] in ("starting", "recording")

    def blocks_behaviour(self, name):
        busy = self._recmod.BUSY_WITH if self._recmod else {"main_remote"}
        return name in busy and self.misty_recording()

    def _start_recording(self, record):
        if not record:
            return
        r = self._rec()
        if not r:
            return self.ev("recording", source="misty", action="error", detail=f"recorder unavailable: {self.rec_err}")
        p = self.dir / "misty.mp4"
        if p.exists():
            p = self.dir / f"misty-{time.strftime('%H%M%S')}.mp4"
        r.start(str(p))

    def _robot(self, method, path, body=None, timeout=5):
        try:
            r = requests.request(method, f"http://{self.ip}/api/{path}", json=body, timeout=timeout)
            return r.ok, "ok" if r.ok else f"HTTP {r.status_code}", r
        except requests.RequestException as e:
            return False, str(e), None

    def _onb_new(self):
        return {"n": 0, "cur": None, "parts": {}, "stop": threading.Event(), "thread": None}

    def _onb_launch(self, o, n):
        self.onb = o
        self._onb_start(n)
        o["thread"] = threading.Thread(target=self._onb_loop, args=(o,), daemon=True)
        o["thread"].start()

    def _onb_loop(self, o):
        rotate = float(os.getenv("MISTY_ONBOARD_ROTATE_S") or 300)  # short parts limit what a crash can lose
        while not o["stop"].wait(rotate):
            self._onb_stop()
            self._onb_start(o["n"] + 1)

    def _onb_start(self, n):
        o, name = self.onb, f"session_{self.sess['id']}_{n}.wav"
        ok, detail, _ = self._robot("POST", "audio/record/start", {"FileName": name})
        with self.lock:
            e = self.ev("recording", source="onboard", action="start" if ok else "error", file=name, part=n,
                        detail=None if ok else detail)
            o["n"], o["cur"] = n, n if ok else None
            o["parts"][n] = {"part": n, "file": name, "t_session": e and e["t_session"], "state": "recording" if ok else "failed",
                             "detail": detail, "bytes": None}

    def _onb_stop(self):
        o = self.onb
        n = o["cur"] if o else None
        if n is None:
            return
        ok, detail, _ = self._robot("POST", "audio/record/stop")
        with self.lock:
            p, o["cur"] = o["parts"][n], None
            p["state"], p["detail"] = "stopped" if ok else "stop_failed", detail
            self.ev("recording", source="onboard", action="stop" if ok else "error", file=p["file"], part=n,
                    detail=None if ok else detail)

    def _onb_fetch(self, n):
        """Download part n, verify it is a WAV, save it next to misty.mp4, then delete it from Misty."""
        p, dest = self.onb["parts"][n], self.dir / f"misty_onboard_{n}.wav"
        size = None
        try:
            r = requests.get(f"http://{self.ip}/api/audio", params={"FileName": p["file"], "Base64": "false"}, timeout=60)
            data = r.content
            if not r.ok:
                ok, detail = False, f"HTTP {r.status_code}"
            else:
                if data[:4] != b"RIFF":  # some firmware answers {"result": {"base64": ...}} anyway
                    try:
                        data = base64.b64decode(r.json()["result"]["base64"])
                    except (ValueError, KeyError, TypeError):
                        data = b""
                ok = data[:4] == b"RIFF" and data[8:12] == b"WAVE" and len(data) > 44
                detail = "saved" if ok else f"not a usable WAV ({len(data)} bytes)"
            if ok:
                tmp = dest.with_name(dest.name + ".part")
                tmp.write_bytes(data)
                os.replace(tmp, dest)
                size = len(data)
                dok, ddetail, _ = self._robot("DELETE", "audio", {"FileName": p["file"]})
                detail = "saved, deleted on Misty" if dok else f"saved, but deleting on Misty failed: {ddetail}"
        except (requests.RequestException, OSError) as e:
            ok, detail = False, str(e) or type(e).__name__
        with self.lock:
            p.update(state="ok" if ok else "download_failed", detail=detail, bytes=size)
            self.ev("recording", source="onboard", action="download", file=p["file"], part=n, ok=ok, detail=detail, size=size)

    def _onb_finish(self):
        o = self.onb
        if not o:
            return
        o["stop"].set()
        if o["thread"]:
            o["thread"].join(15)
        self._onb_stop()
        for n in sorted(o["parts"]):
            if o["parts"][n]["state"] != "failed":
                self._onb_fetch(n)
        self.sess["onboard"] = list(o["parts"].values())

    def _onb_resume(self, past):
        """After a crash: stop whatever may still be recording, fetch parts not yet saved, carry on with a new part."""
        o = self._onb_new()
        self.onb = o
        self._robot("POST", "audio/record/stop")
        for e in past:
            if e["type"] == "recording" and e.get("source") == "onboard" and e.get("action") == "start":
                n = e["part"]
                o["parts"][n] = {"part": n, "file": e["file"], "t_session": e["t_session"], "state": "stopped", "detail": "", "bytes": None}
                o["n"] = max(o["n"], n)
        for n in sorted(o["parts"]):
            dest = self.dir / f"misty_onboard_{n}.wav"
            if dest.exists():
                o["parts"][n].update(state="ok", bytes=dest.stat().st_size)
            else:
                self._onb_fetch(n)
        self._onb_launch(o, o["n"] + 1)

class LaptopChunkWriter:
    def chunk(self, seq, data, rec=""):
        with self.lock:
            self.need()
            if rec != self.lrec:  # a new MediaRecorder stream: new file, seq restarts
                self.lrec, self.lseq = rec, 0
            if self.lseq and seq == self.lseq - 1:
                return {"ok": True, "duplicate": True}
            if seq != self.lseq:
                raise HttpError(409, "out-of-order chunk", expected=self.lseq)
            if seq == 0:
                n = 1
                while (self.dir / ("laptop.webm" if n == 1 else f"laptop-{n}.webm")).exists():
                    n += 1
                self.lfile = self.dir / ("laptop.webm" if n == 1 else f"laptop-{n}.webm")
                self.lbytes = 0
                self.ev("recording", source="laptop", action="start", file=self.lfile.name)
            with open(self.lfile, "ab") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            self.lseq += 1
            self.lbytes += len(data)
        return {"ok": True, "seq": seq}

class AudioCleaner:
    def start_clean(self, sid):
        d = self._session_dir(sid)
        if not (d / "misty.mp4").exists():
            raise HttpError(409, "this session has no misty.mp4")
        with self.lock:
            if self.sess and self.sess["id"] == sid:
                raise HttpError(409, "end the session before cleaning its audio")
            if self.clean["state"] == "running":
                raise HttpError(409, f"already cleaning {self.clean['id']}")
            self.clean = {"id": sid, "state": "running", "percent": 0, "file": None, "detail": "starting"}
        threading.Thread(target=self._clean, args=(d, sid), daemon=True).start()
        return {"ok": True, "id": sid}

    def _set_clean(self, **kw):
        with self.lock:
            self.clean.update(kw)

    def _clean(self, d, sid):
        try:
            self._clean_run(d)
            self._set_clean(state="done", percent=100, file="misty_clean.mp4", detail="done")
        except Exception as e:
            self._set_clean(state="error", detail=str(e) or type(e).__name__)

    def _ffmpeg(self, args, lo, hi, total):
        """Run ffmpeg, mapping its progress onto [lo, hi] percent; returns stderr text."""
        with tempfile.TemporaryFile("w+") as err:
            try:
                p = subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args],
                                     stdout=subprocess.PIPE, stderr=err, text=True)
            except FileNotFoundError:
                raise RuntimeError("ffmpeg is not installed")
            for line in p.stdout:
                if line.startswith("out_time_us=") and total:
                    try:
                        self._set_clean(percent=int(lo + (hi - lo) * min(1, int(line[12:]) / 1e6 / total)))
                    except ValueError:
                        pass  # "N/A" before the first frame
            code = p.wait()
            err.seek(0)
            text = err.read()
        if code:
            raise RuntimeError("ffmpeg failed: " + text[-1500:])
        return text

    def _clean_run(self, d):
        src = d / "misty.mp4"
        ev = read_events(d)
        start = next((e["t_session"] for e in ev if e["type"] == "recording" and e.get("source") == "misty" and e.get("action") == "start"), None)
        parts = [(e["part"], e["t_session"]) for e in ev if e["type"] == "recording" and e.get("source") == "onboard" and e.get("action") == "start"]
        parts = [(d / f"misty_onboard_{n}.wav", t - (start or 0)) for n, t in sorted(set(parts)) if (d / f"misty_onboard_{n}.wav").exists()]
        with av.open(str(src)) as media:
            total = float(media.duration / av.time_base) if media.duration else 0.0
            has_audio = any(stream.type == "audio" for stream in media.streams)
        if not parts and not has_audio:
            raise RuntimeError("no audio to clean: misty.mp4 has none and there is no on-robot copy")
        # source audio: on-robot parts placed on the recording's timeline (silence between), else the stream's audio
        ins, chains = ["-i", str(src)], []
        for i, (f, off) in enumerate(parts, 1):
            ins += ["-i", str(f)]
            fix = f"adelay={int(off * 1000)}:all=1" if off > 0.005 else f"atrim=start={-off:.3f},asetpts=PTS-STARTPTS" if off < -0.005 else "anull"
            chains.append(f"[{i}:a]{fix}[p{i}]")
        if parts:
            join = "".join(f"[p{i}]" for i in range(1, len(parts) + 1))
            chains.append(f"{join}amix=inputs={len(parts)}:normalize=0:duration=longest[src]" if len(parts) > 1 else "[p1]anull[src]")
        else:
            chains.append("[0:a:0]anull[src]")
        base = ";".join(chains) + ";[src]highpass=f=80,afftdn=nf=-25,"
        self._set_clean(detail="measuring loudness")
        text = self._ffmpeg([*ins, "-vn", "-filter_complex", base + LOUDNORM + ":print_format=json[a]", "-map", "[a]", "-f", "null", "-"], 0, 40, total)
        m = json.loads(text[text.rindex("{"):text.rindex("}") + 1])
        if not all(math.isfinite(float(m[k])) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
            raise RuntimeError("the audio is silent: nothing to normalise")
        norm = (f"{LOUDNORM}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
                f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true:print_format=summary")
        tmp = d / "misty_clean.tmp.mp4"
        self._set_clean(detail="processing audio")
        try:
            fit = [f",apad=whole_dur={total}", "-t", str(total)] if total else ["", "-shortest"]  # audio exactly as long as the video
            self._ffmpeg([*ins, "-filter_complex", base + norm + f",aresample=48000,aformat=channel_layouts=mono{fit[0]}[a]", "-map", "0:v:0", "-map", "[a]",
                          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", fit[1], *fit[2:], "-movflags", "+faststart", str(tmp)], 40, 99, total)
            os.replace(tmp, d / "misty_clean.mp4")
        finally:
            tmp.unlink(missing_ok=True)

