"""Research-session backend: fsynced event log, cue runner, timeline, Misty pubsub, recording glue."""
import base64
import collections
import csv
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

PID = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
DEFAULTS = {"response_codes": [{"key": "1", "label": "Complied"}, {"key": "2", "label": "Answered"},
                               {"key": "3", "label": "Ignored"}, {"key": "4", "label": "Refused"},
                               {"key": "5", "label": "Other"}],
            "milestones": ["Puzzle start", "Progress", "Puzzle done"], "battery_min": 30, "drive_cap": 20}
MOTION = {"arms", "head", "drive"}
FRONT = ("FrontLeft", "FrontCenter", "FrontRight")
SUBS = (("study_tts", "TextToSpeechComplete"), ("study_bump", "BumpSensor"), ("study_tof", "TimeOfFlight"),
        ("study_touch", "TouchSensor"), ("study_face", "FaceRecognition"), ("study_batt", "BatteryCharge"))
ABBR = {"bfl": "front_left", "bfr": "front_right", "bbl": "back_left", "bbr": "back_right"}
FLICKER, FACE_GAP, NEAR, CLEAR = 0.15, 1.5, 0.30, 0.40
SENSOR_COLS = ("sensor part action start_t_puzzle end_t_puzzle duration_s last_cue last_cue_fire_id "
               "since_last_cue_end_s during_cue").split()
EV_COLS = "seq t_wall t_session t_puzzle type name fire_id code label latency_s text detail extra".split()
FILE_TYPES = {".json": "application/json", ".csv": "text/csv; charset=utf-8", ".m4a": "audio/mp4", ".mp4": "video/mp4",
              ".wav": "audio/wav", ".webm": "video/webm"}
SESSION_FILES = re.compile(r"(meta\.json|(events|cues|sensors)\.csv|audio_levels\.csv|misty_voice\.m4a|misty_clean\.mp4|"
                           r"misty(-\d{6})?\.mp4|misty_onboard_\d+\.wav|laptop(-\d+)?\.webm)\Z")
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"
CUE_COLS = ("fire_id cue source entry_id fired_t_puzzle start_t_puzzle end_t_puzzle duration_s end_status speech_end "
            "mark_label mark_latency_s mark_during_cue marks_count").split()


class HttpError(Exception):
    def __init__(self, status, message, **extra):
        self.status, self.message, self.extra = status, message, extra


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def read_events(d):
    out = []
    try:
        for line in (Path(d) / "events.jsonl").read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass  # torn last line after a crash
    except OSError:
        pass
    return out


def snake(v):
    """'Bump_FrontLeft' / 'FrontLeft' / 'bfl' -> 'front_left'; 'HeadFront' -> 'head_front'."""
    s = re.sub(r"^bump[_ -]?", "", str(v or "").strip(), flags=re.I)
    s = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s)).strip("_").lower()
    return ABBR.get(s, s)


def pick(m, *keys):
    low = {k.lower(): v for k, v in m.items()}
    return next((low[k.lower()] for k in keys if k.lower() in low), None)


def write_csv(path, cols, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


class Study:
    def __init__(self, data, misty_ip, robot_post, load_cfg, running, panel_log):
        self.data, self.ip, self.post, self.load_cfg, self.running, self.plog = Path(data), misty_ip, robot_post, load_cfg, running, panel_log
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.sess = self.dir = self.f = self.tl = self.cur = self.last = None
        self.p0 = self.m0 = None
        self.q, self.held, self.waiters = collections.deque(), [], {}
        self.recent = collections.deque(maxlen=40)
        self.seq = self.fire_n = self.lseq = self.lbytes = 0
        self.last_drive = self.last_sensor = -1e9
        self.volume = self.lfile = self.lrec = None
        self.connected = False
        self.ring = collections.deque(maxlen=200)  # sensor events, kept even outside a session
        self.sstate, self.near, self.face, self.batt = {}, {}, {"seen": False, "last": 0}, {"charging": None, "pct": None}
        self._recorder = self._recmod = None
        self._rec_lock = threading.Lock()
        self.onb = None  # on-robot recording: {"n","cur","parts":{n:{...}},"stop","thread"}
        self.clean = {"id": None, "state": "idle", "percent": 0, "file": None, "detail": ""}
        self.resumable = self._find_resumable()
        for fn in (self._worker, self._ticker, self._pubsub):
            threading.Thread(target=fn, daemon=True).start()

    # ---- helpers ----
    def settings(self):
        s = self.load_cfg().get("study")
        return {**DEFAULTS, **(s if isinstance(s, dict) else {})}

    def macros(self):
        m = self.load_cfg().get("macros")
        return [x for x in m if isinstance(x, dict)] if isinstance(m, list) else []

    def need(self):
        if not self.sess:
            raise HttpError(409, "no active session")

    def _stamp(self, type_, at, kw):
        now = at or time.monotonic()
        wall = datetime.now().astimezone() - timedelta(seconds=time.monotonic() - now)
        live = bool(self.sess)
        return {"t_wall": wall.isoformat(timespec="milliseconds"), "t_session": round(now - self.m0, 3) if live else None,
                "t_puzzle": None if not live or self.p0 is None else round(now - self.p0, 3), "type": type_, **kw}

    def ev(self, type_, _at=None, **kw):
        with self.lock:
            if not self.f:
                return None
            self.seq += 1
            e = {"seq": self.seq, **self._stamp(type_, _at, kw)}
            self.f.write(json.dumps(e) + "\n")
            self.f.flush()
            os.fsync(self.f.fileno())
            if type_ != "sensor":
                self.recent.append(e)  # sensor events live in self.ring instead
            return e

    def _sev(self, sensor, part, action, at=None, **kw):
        with self.lock:
            kw = {k: v for k, v in kw.items() if v is not None}
            e = self.ev("sensor", _at=at, sensor=sensor, part=part, action=action, **kw) \
                or self._stamp("sensor", at, {"sensor": sensor, "part": part, "action": action, **kw})
            self.ring.append(e)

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
                    import recorder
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

    # ---- sessions ----
    def _find_resumable(self):
        best = None
        for d in sorted((self.data / "sessions").glob("*/")):
            ev = read_events(d)
            if ev and ev[0]["type"] == "session_start" and not any(e["type"] == "session_end" for e in ev):
                best = {"id": d.name, "participant": ev[0].get("participant")}
        return best

    def _load_tl(self, name):
        try:
            tl = json.loads((self.data / "timelines" / f"{name}.json").read_text())
        except (OSError, ValueError):
            raise HttpError(404, f"timeline {name!r} not found")
        names = {m.get("id"): m.get("name") for m in self.macros()}
        return {"name": name, "state": "idle", "shift": 0.0, "pause_t": None, "interrupted": None,
                "entries": [{**e, "status": "pending", "interrupted_count": 0, "due_now": False,
                             "name": names.get(e["cue"], e["cue"])} for e in tl.get("entries", [])]}

    def _open(self, d, meta, past=()):
        """Attach to a session dir; `past` = its prior events (resume) so clocks and timeline are rebuilt."""
        nw, nm = datetime.now().astimezone(), time.monotonic()
        ago = lambda w: nm - (nw - datetime.fromisoformat(w)).total_seconds()
        self.sess, self.dir, self.f = meta, d, open(d / "events.jsonl", "a")
        self.seq = past[-1]["seq"] if past else 0
        self.m0 = ago(meta["started"])
        first = self.settings()["milestones"][0]
        self.p0 = next((ago(e["t_wall"]) for e in past if e["type"] == "milestone" and e["label"] == first), None)
        self.q.clear()
        self.held, self.last, self.lseq, self.lbytes, self.lrec = [], None, 0, 0, None
        self.fire_n = sum(e["type"] == "cue_fire" for e in past)
        self.recent = collections.deque([e for e in past if e["type"] != "sensor"][-40:], maxlen=40)
        # live view shows this session only; on resume refill from the log
        self.ring = collections.deque([e for e in past if e["type"] == "sensor"][-200:], maxlen=200)
        self.tl = self._load_tl(meta["timeline"]) if meta.get("timeline") else None
        if self.tl and past:
            tl, by_fire = self.tl, {}
            ents = {e["id"]: e for e in tl["entries"]}
            for e in past:
                en = ents.get(e.get("entry_id"))
                if e["type"] == "cue_fire" and en:
                    en["status"], by_fire[e["fire_id"]] = "fired", en
                elif e["type"] == "cue_end" and e["fire_id"] in by_fire and e["status"] in ("interrupted", "stopped"):
                    by_fire[e["fire_id"]].update(status="pending", due_now=True)
                elif e["type"] == "timeline":
                    a = e.get("action")
                    if a == "skip" and en:
                        en["status"] = "skipped"
                    elif a == "interrupted" and en:
                        en["interrupted_count"] += 1
                    elif a in ("delay", "resume"):
                        tl["shift"] += e.get("seconds") or 0
            pending = [x for x in tl["entries"] if x["status"] == "pending"]
            if self.p0 is not None:
                tl["state"] = "paused" if pending else "done"
                # pause point = last pause with no later resume, else the last event (crash time)
                pw = past[-1]["t_wall"]
                for e in past:
                    if e["type"] == "timeline" and e.get("action") == "pause":
                        pw = e["t_wall"]
                    elif e["type"] == "timeline" and e.get("action") == "resume":
                        pw = past[-1]["t_wall"]
                tl["pause_t"] = ago(pw)

    def start_session(self, b):
        pid = b.get("participant")
        if not isinstance(pid, str) or not PID.match(pid):
            raise HttpError(400, "participant must be 1-32 letters, digits, - or _")
        record = b.get("record_misty", True) is not False
        onboard = b.get("record_onboard", record) is not False
        with self.lock:
            if self.sess:
                raise HttpError(409, "a session is already active")
            if record and self.running() in (self._recmod.BUSY_WITH if self._recmod else {"main_remote"}):
                raise HttpError(409, f"{self.running()} is running and uses Misty's camera stream; stop it or turn off Misty recording")
            tlname = b.get("timeline") or None
            if tlname is not None and (not isinstance(tlname, str) or not NAME.match(tlname)):
                raise HttpError(400, "bad timeline name")
            if tlname:
                self._load_tl(tlname)
            sid = f"{pid}_{time.strftime('%Y%m%d-%H%M%S')}"
            d = self.data / "sessions" / sid
            try:
                d.mkdir(parents=True)
            except FileExistsError:
                raise HttpError(409, "a session with that id started this second; retry")
            meta = {"id": sid, "participant": pid, "condition": str(b.get("condition") or ""), "timeline": tlname,
                    "notes": str(b.get("notes") or ""), "record_misty": record, "record_onboard": onboard,
                    "started": datetime.now().astimezone().isoformat(timespec="milliseconds"), "ended": None}
            (d / "meta.json").write_text(json.dumps(meta, indent=2))
            self._open(d, meta)
            self.ev("session_start", participant=pid, condition=meta["condition"], timeline=tlname, notes=meta["notes"],
                    preflight=b.get("preflight") if isinstance(b.get("preflight"), dict) else None)
            if self.tl:
                self.ev("timeline", action="load", detail=tlname)
            self._sev("link", "", "online" if self.connected else "offline", detail={"baseline": True})
            self.resumable = None
        self._start_recording(record)
        if onboard:
            self._onb_launch(self._onb_new(), 1)
        return {"ok": True, "id": sid}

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

    def resume_session(self, sid):
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
            raise HttpError(400, "bad session id")
        d = self.data / "sessions" / sid
        past = read_events(d)
        if not past or any(e["type"] == "session_end" for e in past):
            raise HttpError(404, "no resumable session with that id")
        try:
            meta = json.loads((d / "meta.json").read_text())
        except (OSError, ValueError):
            raise HttpError(404, "session meta missing")
        with self.lock:
            if self.sess:
                raise HttpError(409, "a session is already active")
            self._open(d, meta, past)
            self.ev("session_resume")
            self._sev("link", "", "online" if self.connected else "offline", detail={"baseline": True})
            if self.tl and self.tl["state"] == "paused":
                self.ev("timeline", action="pause", detail="resumed after restart")
            self.resumable = None
        self._start_recording(meta.get("record_misty"))
        if meta.get("record_onboard"):
            self._onb_resume(past)
        return {"ok": True, "id": sid}

    def end_session(self):
        with self.lock:
            self.need()
            if self.tl:
                self.tl["state"] = "ended"
            self._clear_queue("stopped", hold=False)
            if self.cur:
                self._cancel(self.cur, "stopped")
        self._drain()
        if self._recorder:
            self._recorder.stop()
        self._onb_finish()
        with self.lock:
            self._sflush(force=True)
            if self.lfile:
                self.ev("recording", source="laptop", action="stop", file=self.lfile.name, detail=f"{self.lbytes} bytes")
            self.ev("session_end")
            sid, d = self.sess["id"], self.dir
            self.sess["ended"] = datetime.now().astimezone().isoformat(timespec="milliseconds")
            self.sess["counts"] = self.export(d)
            self.sess["files"] = self.file_list(d)  # after export, so sizes are what is on disk
            (d / "meta.json").write_text(json.dumps(self.sess, indent=2))
            self.f.close()
            self.sess = self.f = self.tl = self.lfile = self.lrec = self.onb = None
            self.held = []
            self.resumable = self._find_resumable()
        return {"ok": True, "id": sid}

    # ---- on-robot audio copy (never crosses Wi-Fi, so it cannot drop out) ----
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

    def milestone(self, label):
        with self.lock:
            self.need()
            ms = self.settings()["milestones"]
            if label not in ms:
                raise HttpError(400, f"unknown milestone {label!r}")
            first = label == ms[0] and self.p0 is None
            if first:
                self.p0 = time.monotonic()
            self.ev("milestone", label=label)
            if first and self.tl and self.tl["state"] == "idle":
                self.tl["state"] = "running"
                self.ev("timeline", action="start")
                self._check_done()
        return {"ok": True}

    def note(self, text):
        with self.lock:
            self.need()
            self.ev("note", text=str(text or ""))
        return {"ok": True}

    # ---- cues ----
    def fire(self, cue_id, mode="queue", source="manual", entry=None):
        if mode not in ("queue", "interrupt"):
            raise HttpError(400, "mode must be queue or interrupt")
        with self.lock:
            self.need()
            m = next((m for m in self.macros() if m.get("id") == cue_id), None)
            if not m:
                raise HttpError(404, f"cue {cue_id!r} not found")
            self.fire_n += 1
            fid = f"f{self.fire_n}"
            job = {"fire_id": fid, "cue_id": cue_id, "name": m.get("name") or cue_id, "steps": list(m.get("steps") or []),
                   "source": source, "entry": entry, "cancel": threading.Event(), "i": None}
            extra = {"entry_id": entry["id"]} if entry else {}
            self.ev("cue_fire", fire_id=fid, cue_id=cue_id, name=job["name"], source=source, mode=mode, **extra)
            if mode == "interrupt":
                if self.cur:
                    self._cancel(self.cur, "interrupted")
                self.q.appendleft(job)
            else:
                self.q.append(job)
            self.cv.notify()
        return {"ok": True, "fire_id": fid}

    def _cancel(self, job, reason):
        job["reason"] = reason
        job["cancel"].set()

    def _clear_queue(self, status, hold=True):
        """Drop queued cues: timeline ones go back to pending (due at once on resume), manual ones are held."""
        for j in self.q:
            self.ev("cue_end", fire_id=j["fire_id"], status=status, speech_end=None)
            if j["entry"]:
                j["entry"].update(status="pending", due_now=True)
            elif hold:
                self.held.append({"cue_id": j["cue_id"], "name": j["name"], "source": j["source"]})
        self.q.clear()

    def cancel_cue(self):
        with self.lock:
            self.need()
            had = bool(self.cur)
            if self.cur:
                self._cancel(self.cur, "stopped")
        return {"ok": True, "cancelled": had}

    def requeue(self, b):
        with self.lock:
            self.need()
            idx = range(len(self.held)) if b.get("all") else [b.get("held_index")]
            if not all(isinstance(i, int) and 0 <= i < len(self.held) for i in idx):
                raise HttpError(400, "bad held_index")
            ids = [self.held[i] for i in idx]
            self.held = [h for i, h in enumerate(self.held) if i not in set(idx)]
            return {"ok": True, "fire_ids": [self.fire(h["cue_id"], "queue", h["source"])["fire_id"] for h in ids]}

    def stop(self):
        """STOP hook: take over instantly. Session, recording and puzzle clock keep going."""
        with self.lock:
            if not self.sess:
                return
            n, had = len(self.q), bool(self.cur)
            self._clear_queue("stopped")
            if self.cur:
                self._cancel(self.cur, "stopped")
            paused = bool(self.tl) and self.tl["state"] == "running"
            if paused:
                self._pause()
            self.ev("stop", results={"cue_cancelled": had, "queued_cleared": n, "held": len(self.held), "timeline_paused": paused})
        self.post("tts/stop")
        self._drain()

    def _drain(self):
        """Wait (briefly) until the cancelled cue has logged its end, so callers see a settled state."""
        for _ in range(60):
            if not self.cur:
                return
            time.sleep(0.03)

    def _worker(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                job = self.cur = self.q.popleft()
            try:
                self._run(job)
            except Exception as e:
                self.plog(f"[study] cue runner error: {e}")
            finally:
                with self.lock:
                    self.cur = None

    def _run(self, job):
        cancel, fid = job["cancel"], job["fire_id"]
        self.ev("cue_start", fire_id=fid)
        ok_n = bad_n = 0
        ends = []
        for i, s in enumerate(job["steps"]):
            if cancel.is_set():
                break
            job["i"] = i
            ok, err, se = self._step(job, i, s)
            ok_n, bad_n = ok_n + ok, bad_n + (not ok)
            ends += [se] if se else []
            self.ev("cue_step", fire_id=fid, i=i, step_type=s.get("type"), ok=ok, **({"error": err} if err else {}))
        if cancel.is_set():
            status = job.get("reason", "stopped")
            self.post("tts/stop")
            self.post("drive/stop")
        else:
            status = "error" if bad_n and not ok_n else "done"
        with self.lock:
            self.ev("cue_end", fire_id=fid, status=status,
                    speech_end="timeout" if "timeout" in ends else "event" if ends else None)
            self.last = {"fire_id": fid, "name": job["name"], "end": time.monotonic()}
            en = job["entry"]
            if en and status in ("interrupted", "stopped") and en["status"] == "fired":
                en.update(status="pending", due_now=True, interrupted_count=en["interrupted_count"] + 1)
                self.tl["interrupted"] = en["id"]
                self.ev("timeline", action="interrupted", entry_id=en["id"])

    def _step(self, job, i, s):
        t, cancel = s.get("type"), job["cancel"]
        if t in MOTION and self.running():
            return False, "locked", None
        try:
            if t == "wait":
                cancel.wait(max(0.0, float(s.get("seconds") or 0)))
                return True, None, None
            if t == "say":
                return self._say(job, i, str(s.get("text") or ""))
            if t == "drive":
                ms = max(0, int(s.get("ms") or 0))
                path, body = "drive/time", self.cap_drive({"LinearVelocity": s.get("linear") or 0,
                                                           "AngularVelocity": s.get("angular") or 0, "TimeMs": ms})
                self.last_drive = time.monotonic()
                r = self.post(path, body)
                cancel.wait(ms / 1000)
                return r == "ok", None if r == "ok" else r, None
            path, body = self._body(t, s)
            r = self.post(path, body)
            return r == "ok", None if r == "ok" else r, None
        except Exception as e:
            return False, str(e) or type(e).__name__, None

    @staticmethod
    def _body(t, s):
        if t == "eyes":
            return "images/display", {"FileName": s["name"], "Alpha": 1}
        if t == "audio":
            return "audio/play", {"FileName": s["name"]}
        if t == "led":
            c = s["color"]
            return "led", {"Red": int(c[1:3], 16), "Green": int(c[3:5], 16), "Blue": int(c[5:7], 16)}
        if t == "head":
            return "head", {"Pitch": s["pitch"], "Yaw": s["yaw"], "Roll": s["roll"], "Duration": 0.5, "Units": "degrees"}
        if t == "arms":
            return "arms/set", {"LeftArmPosition": s["left"], "RightArmPosition": s["right"],
                                "LeftArmVelocity": 60, "RightArmVelocity": 60, "Units": "degrees"}
        raise ValueError(f"unknown step type {t!r}")

    def _say(self, job, i, text):
        uid, w = f"{job['fire_id']}-{i}", threading.Event()
        self.waiters[uid] = w
        try:
            r = self.post("tts/speak", {"Text": text, "Flush": False, "UtteranceId": uid})
            if r != "ok":
                return False, r, None
            end = time.monotonic() + 2 + 0.12 * len(text)
            while not w.is_set():
                if job["cancel"].wait(0.03):
                    return True, None, None
                if time.monotonic() > end:
                    return True, None, "timeout"
            return True, None, "event"
        finally:
            self.waiters.pop(uid, None)

    def cap_drive(self, d):
        cap = self.settings()["drive_cap"]
        for k in ("LinearVelocity", "AngularVelocity"):
            if is_num(d.get(k)):
                d[k] = max(-cap, min(cap, d[k]))
        return d

    def proxy_filter(self, path, data):
        """Called by the /misty/ proxy: remembers volume; caps + timestamps drive commands during a session."""
        try:
            d = json.loads(data) if data else None
        except ValueError:
            return data
        if not isinstance(d, dict):
            return data
        if path == "audio/volume" and is_num(d.get("Volume")):
            self.volume = d["Volume"]
        if self.sess and path in ("drive", "drive/time"):
            self.last_drive = time.monotonic()
            return json.dumps(self.cap_drive(d)).encode()
        return data

    # ---- timeline ----
    def _pause(self):
        self.tl.update(state="paused", pause_t=time.monotonic())
        self.ev("timeline", action="pause")

    def _next(self):
        return next((e for e in self.tl["entries"] if e["status"] == "pending"), None)

    def _check_done(self):
        if self.tl["state"] in ("running", "paused") and not self._next() and not self.cur and not self.q:
            self.tl["state"] = "done"
            self.ev("timeline", action="done")

    def _fire_entry(self, en):
        en.update(status="fired", due_now=False)
        try:
            self.fire(en["cue"], "queue", "timeline", en)
        except HttpError as e:
            en["status"] = "skipped"
            self.ev("timeline", action="skip", entry_id=en["id"], detail=e.message)

    def _ticker(self):
        while True:
            time.sleep(0.05)
            try:
                self._sensor_tick()
            except Exception as e:
                self.plog(f"[study] sensor tick error: {e}")
            try:
                with self.lock:
                    tl = self.tl
                    if not (self.sess and tl and tl["state"] == "running" and not self.cur and not self.q):
                        continue  # one entry at a time: wait for the runner to be idle
                    now = time.monotonic()
                    en = next((e for e in tl["entries"] if e["status"] == "pending"), None)
                    if en and (en["due_now"] or now >= self.p0 + en["at"] + tl["shift"]):
                        self._fire_entry(en)
                    else:
                        self._check_done()
            except Exception as e:
                self.plog(f"[study] timeline error: {e}")

    def timeline_action(self, b):
        a, secs = b.get("action"), b.get("seconds")
        with self.lock:
            self.need()
            tl = self.tl
            if not tl:
                raise HttpError(409, "this session has no timeline")
            if a == "pause":
                if tl["state"] != "running":
                    raise HttpError(409, "timeline is not running")
                self._pause()
            elif a == "resume":
                mode = b.get("mode") or "continue"
                if mode not in ("continue", "rerun", "skip"):
                    raise HttpError(400, "mode must be continue, rerun or skip")
                if tl["state"] != "paused":
                    raise HttpError(409, "timeline is not paused")
                d = time.monotonic() - tl["pause_t"]
                tl["shift"] += d
                tl["state"] = "running"
                self.ev("timeline", action="resume", seconds=round(d, 3), detail=mode)
                en = next((e for e in tl["entries"] if e["id"] == tl["interrupted"]), None)
                if mode == "skip" and en and en["status"] == "pending":
                    en["status"] = "skipped"
                    self.ev("timeline", action="skip", entry_id=en["id"], detail="skip on resume")
                tl["interrupted"] = None
                self._check_done()
            elif a == "delay":
                if not is_num(secs):
                    raise HttpError(400, "seconds must be a number")
                tl["shift"] += secs
                self.ev("timeline", action="delay", seconds=secs)
            elif a == "skip":
                en = self._next()
                if not en:
                    raise HttpError(409, "nothing pending")
                en["status"] = "skipped"
                self.ev("timeline", action="skip", entry_id=en["id"])
                self._check_done()
            elif a == "fire_next":
                en = self._next()
                if not en:
                    raise HttpError(409, "nothing pending")
                self.ev("timeline", action="fire_next", entry_id=en["id"])
                self._fire_entry(en)
            elif a == "jump":
                target = next((e for e in tl["entries"] if e["id"] == b.get("entry_id")), None)
                if not target or target["status"] != "pending":
                    raise HttpError(404, "no pending entry with that id")
                for e in tl["entries"]:
                    if e is target:
                        break
                    if e["status"] == "pending":
                        e["status"] = "skipped"
                        self.ev("timeline", action="skip", entry_id=e["id"], detail="jump")
                self.ev("timeline", action="jump", entry_id=target["id"])
            else:
                raise HttpError(400, "unknown action")
        return {"ok": True}

    def mark(self, code):
        with self.lock:
            self.need()
            lab = next((c["label"] for c in self.settings()["response_codes"] if c["key"] == str(code)), None)
            if lab is None:
                raise HttpError(400, f"unknown response code {code!r}")
            if self.cur:
                fid, lat, during = self.cur["fire_id"], None, True
            elif self.last:
                fid, lat, during = self.last["fire_id"], round(time.monotonic() - self.last["end"], 3), False
            else:
                fid, lat, during = None, None, False
            e = self.ev("mark", code=str(code), label=lab, fire_id=fid, latency_s=lat, during_cue=during)
        return {"ok": True, "label": lab, "latency_s": lat, "seq": e["seq"]}

    def mark_undo(self, seq):
        """Log that a mark was a mistake. The mark line stays in the log; exports skip it."""
        with self.lock:
            self.need()
            ev = read_events(self.dir)
            if not any(e["seq"] == seq and e["type"] == "mark" for e in ev) or any(e["type"] == "mark_undo" and e["mark_seq"] == seq for e in ev):
                raise HttpError(409, "no such mark, or it was already undone")
            self.ev("mark_undo", mark_seq=seq)  # not "seq": that key is the event's own
        return {"ok": True}

    # ---- state ----
    def state(self, levels_since=None):
        with self.lock:
            now, tl = time.monotonic(), self.tl
            ref = tl["pause_t"] if tl and tl["state"] == "paused" else now
            tlo = None
            if tl:
                tlo = {"name": tl["name"], "state": tl["state"], "shift": round(tl["shift"], 3), "interrupted": tl["interrupted"],
                       "entries": [{"id": e["id"], "at": e["at"], "cue": e["cue"], "name": e["name"], "note": e.get("note", ""),
                                    "status": e["status"], "interrupted_count": e["interrupted_count"],
                                    "due_in": None if e["status"] != "pending" or self.p0 is None
                                    else 0 if e["due_now"] else round(self.p0 + e["at"] + tl["shift"] - ref, 2)}
                                   for e in tl["entries"]]}
            c = self.cur
            sess = None
            if self.sess:
                sess = {**self.sess, "t_session": round(now - self.m0, 3),
                        "t_puzzle": None if self.p0 is None else round(now - self.p0, 3),
                        "p0_session": None if self.p0 is None else round(self.p0 - self.m0, 3)}  # puzzle clock = session clock - this
            rec = self._recorder.status() if self._recorder else {"state": "unavailable" if self._recorder is False else "idle"}
            o = self.onb
            onboard = None if not o else {"state": "recording" if o["cur"] is not None else "idle", "part": o["n"],
                                          "parts": [dict(p) for p in o["parts"].values()]}
            return {"session": sess, "resumable": self.resumable, "timeline": tlo,
                    "audio": rec.get("audio") if self._recorder else None,
                    "audio_levels": self._recorder.levels(levels_since) if self._recorder else [],
                    "clean": dict(self.clean),
                    "cue": {"running": {"fire_id": c["fire_id"], "name": c["name"], "step_i": c["i"], "steps": len(c["steps"])} if c else None,
                            "queue": [{"fire_id": j["fire_id"], "name": j["name"]} for j in self.q]},
                    "held": list(self.held),
                    "last_cue": {"fire_id": self.last["fire_id"], "name": self.last["name"],
                                 "ended_ago": round(now - self.last["end"], 2)} if self.last else None,
                    "events": list(self.recent),
                    "sensor_events": list(self.ring)[-50:],  # NB "held" is already the held cues, so pressed parts are "held_sensors"
                    "held_sensors": [{"sensor": k[0], "part": k[1], "since_s": round(now - v["down"], 2)}
                                     for k, v in self.sstate.items() if v["down"] is not None],
                    "recording": {"misty": rec, "onboard": onboard, "laptop": {"state": "recording" if self.lfile else "idle", "chunks": self.lseq, "bytes": self.lbytes}},
                    "events_connected": self.connected, "volume": self.volume, "settings": self.settings()}

    # ---- laptop recording ----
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

    # ---- misty pubsub ----
    def _pubsub(self):
        try:
            import websocket
        except ImportError:
            return
        delay = 1
        while True:
            try:
                ws = websocket.create_connection(f"ws://{self.ip}/pubsub", timeout=5)
                for name, typ in SUBS:
                    ws.send(json.dumps({"Operation": "subscribe", "Type": typ, "DebounceMs": 0, "EventName": name, "Message": ""}))
                self.connected, delay = True, 1
                self._sev("link", "", "online")
                while True:
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        raise ConnectionError("closed")
                    try:
                        self._on_msg(json.loads(raw))
                    except ValueError:
                        pass
            except Exception:
                pass
            if self.connected:
                self.connected = False
                self._sev("link", "", "offline")
            time.sleep(delay)
            delay = min(delay * 2, 10)

    def _on_msg(self, m):
        msg = m.get("message") if isinstance(m, dict) else None
        if not isinstance(msg, dict):
            return
        name = m.get("eventName")
        if name == "study_tts":
            uid = next((v for k, v in msg.items() if k.lower() == "utteranceid"), None)
            with self.lock:
                ws = list(self.waiters.values()) if uid is None else [self.waiters[uid]] if uid in self.waiters else []
            for w in ws:
                w.set()
        elif name == "study_bump":
            self.last_sensor = time.monotonic()
            self._contact("bump", pick(msg, "sensorPosition", "sensorId"), pick(msg, "isContacted"))
            if msg.get("isContacted"):
                self._safety("bump", msg)
        elif name == "study_tof":
            self.last_sensor = time.monotonic()
            d = msg.get("distanceInMeters")
            self._obstacle(msg.get("sensorPosition"), d)
            if msg.get("sensorPosition") in FRONT and is_num(d) and d < 0.30:
                self._safety("tof", msg)
        elif name == "study_touch":
            self._contact("touch", pick(msg, "sensorPosition", "sensorId"), pick(msg, "isContacted"))
        elif name == "study_face":
            self._face(msg)
        elif name == "study_batt":
            self._battery(msg)

    # ---- sensor events (state changes only; presses debounced, obstacles use hysteresis) ----
    def _contact(self, sensor, raw, on):
        part = snake(raw)
        if not part:
            return
        with self.lock:
            now = time.monotonic()
            self._sflush()
            st = self.sstate.setdefault((sensor, part), {"down": None, "rel": None, "raw": None})
            if on:
                st["rel"] = None  # a release followed by a press within FLICKER is one press
                if st["down"] is None:
                    st["down"], st["raw"] = now, raw
                    self._sev(sensor, part, "press", detail={"raw": raw})
            elif st["down"] is not None and st["rel"] is None:
                st["rel"] = now

    def _sflush(self, force=False):
        now = time.monotonic()
        for (sensor, part), st in self.sstate.items():
            if st["rel"] is not None and (force or now - st["rel"] >= FLICKER):
                self._sev(sensor, part, "release", at=st["rel"], duration_s=round(st["rel"] - st["down"], 3), detail={"raw": st["raw"]})
                st["down"] = st["rel"] = None

    def _obstacle(self, raw, d):
        part = snake(raw)
        if raw not in FRONT or not is_num(d):
            return
        with self.lock:
            near = self.near.get(part, False)
            if not near and d < NEAR:
                self.near[part] = True
                self._sev("obstacle", part, "near", detail={"distance_m": round(d, 3), "raw": raw})
            elif near and d > CLEAR:
                self.near[part] = False
                self._sev("obstacle", part, "clear", detail={"distance_m": round(d, 3), "raw": raw})

    def _face(self, msg):
        with self.lock:
            now = time.monotonic()
            f, self.face["last"] = self.face, now
            if not f["seen"]:
                f["seen"] = True
                name = pick(msg, "personName", "name")
                detail = {k: v for k, v in (("bearing", pick(msg, "bearing")), ("elevation", pick(msg, "elevation")),
                                            ("distance", pick(msg, "distance")),
                                            ("name", name if isinstance(name, str) and name.lower() != "unknown person" else None))
                          if v is not None}
                self._sev("face", "", "seen", detail=detail or None)

    def _battery(self, msg):
        p, ch = pick(msg, "chargePercent"), pick(msg, "isCharging")
        with self.lock:
            b = self.batt
            if isinstance(ch, bool):
                if b["charging"] is not None and ch != b["charging"]:
                    self._sev("battery", "", "charging" if ch else "unplugged", detail={"percent": b["pct"]})
                b["charging"] = ch
            if is_num(p):
                pct = round(p * 100 if p <= 1 else p, 1)
                lo = self.settings()["battery_min"]
                if b["pct"] is not None and b["pct"] >= lo > pct:
                    self._sev("battery", "", "low", detail={"percent": pct, "min": lo})
                b["pct"] = pct

    def _sensor_tick(self):
        with self.lock:
            self._sflush()
            if self.face["seen"] and time.monotonic() - self.face["last"] >= FACE_GAP:
                self.face["seen"] = False
                self._sev("face", "", "lost")

    def _safety(self, reason, detail):
        with self.lock:
            armed = self.sess and time.monotonic() - self.last_drive < 1.5
            self.last_drive = -1e9
        if armed:
            self.post("drive/stop")
            with self.lock:
                cue = self.cur
                if cue:
                    self._cancel(cue, "interrupted")  # entry returns to pending via _run
                paused = bool(self.tl) and self.tl["state"] == "running"
                if paused:
                    self._pause()  # else the ticker would re-fire the same drive cue at once
                self.ev("safety", reason=reason, detail=detail, cue_cancelled=cue["fire_id"] if cue else None, timeline_paused=paused)

    # ---- preflight ----
    def preflight(self, b=None):
        if is_num((b or {}).get("volume")):
            self.volume = b["volume"]
        items = {}
        put = lambda k, ok, detail: items.__setitem__(k, {"ok": bool(ok), "detail": detail})
        base, cfg = f"http://{self.ip}/api/", self.settings()
        try:
            r = requests.get(base + "device", timeout=2)
            put("robot", r.ok, f"HTTP {r.status_code}")
            v = requests.get(base + "battery", timeout=2).json()["result"]["chargePercent"]
            pct = v * 100 if v <= 1 else v
            put("battery", pct >= cfg["battery_min"], f"{pct:.0f}% (min {cfg['battery_min']}%)")
        except Exception as e:
            put("robot", False, str(e))
            put("battery", False, "robot unreachable")
        put("volume", self.volume is not None, f"{self.volume}" if self.volume is not None else "not set since the panel started; move the volume slider")
        put("events", self.connected, "pubsub connected" if self.connected else "pubsub not connected")
        age = time.monotonic() - self.last_sensor
        put("sensors", age < 5, f"last reading {age:.1f} s ago" if age < 1e6 else "no sensor readings yet")
        free = shutil.disk_usage(self.data).free
        put("disk", free >= 2e9, f"{free / 1e9:.1f} GB free")
        r = self._rec()
        busy = self._recmod.BUSY_WITH if self._recmod else set()
        if not r:
            put("misty_recording", False, f"recorder unavailable: {self.rec_err}")
            put("misty_mic", False, "recorder unavailable")
        elif self.misty_recording():
            put("misty_recording", True, "already recording")
            a = r.status()["audio"]
            put("misty_mic", *self._mic_verdict({**a, "rms_db": a["level_db"]}))
        elif self.running() in busy:
            put("misty_recording", False, f"{self.running()} is running and uses the camera stream")
            put("misty_mic", False, "not tested: the camera stream is in use")
        else:
            with tempfile.TemporaryDirectory() as td:
                t = r.test(5, td)  # speak during these 5 s
            put("misty_mic", *(self._mic_verdict(t["audio"]) if t["ok"] else (False, "recording test failed")))
            m = re.match(r"([\d.]+) s recorded to (.+)", t["detail"])
            if t["ok"] and m:  # short summary; the temp path only goes in the tooltip
                st_ = t["streams"]
                put("misty_recording", True, f"{m[1]} s · {t['bytes'] // 1024} KB · {'video' if st_.get('video') else 'no video'} + {'audio' if st_.get('audio') else 'no audio'}")
                items["misty_recording"]["path"] = m[2]
            else:
                put("misty_recording", t["ok"], t["detail"])
        put("onboard_audio", *self._onboard_check())
        return {"items": items}

    @staticmethod
    def _mic_verdict(a):
        peak, rms, drops = a["peak_db"], a["rms_db"], a["dropouts"]
        bad = []
        if peak < -30:
            bad.append("too quiet — move Misty closer or speak up")
        if peak > -1:
            bad.append("clipping — lower the speaker's volume or move back")
        if drops:
            bad.append("dropouts — check Wi-Fi; the on-robot copy avoids this")
        nums = f"peak {peak:.0f} dBFS, level {rms:.0f} dBFS, {drops} dropouts"
        return not bad, f"{'; '.join(bad)} ({nums})" if bad else nums

    def _onboard_check(self):
        """Does Misty accept an on-robot recording? Start, stop, look for the file in the list, delete it."""
        if self.onb:
            return True, "recording in progress"
        name = "preflight_test.wav"
        ok, detail, _ = self._robot("POST", "audio/record/start", {"FileName": name})
        if ok:
            time.sleep(0.5)
            ok, detail, _ = self._robot("POST", "audio/record/stop")
        if ok:
            ok, detail, r = self._robot("GET", "audio/list")
            try:
                ok = ok and name in json.dumps(r.json())
            except (ValueError, AttributeError):
                ok = False
            detail = "Misty can record on the robot" if ok else detail if detail != "ok" else "recording not found in Misty's audio list"
            self._robot("DELETE", "audio", {"FileName": name})
        return ok, detail

    # ---- timelines + sessions on disk ----
    def timelines(self):
        out = []
        for p in sorted((self.data / "timelines").glob("*.json")):
            try:
                out.append({"name": p.stem, "entries": len(json.loads(p.read_text()).get("entries", []))})
            except (OSError, ValueError):
                pass
        return out

    def get_timeline(self, name):
        if not NAME.match(name):
            raise HttpError(400, "bad timeline name")
        try:
            return json.loads((self.data / "timelines" / f"{name}.json").read_text())
        except (OSError, ValueError):
            raise HttpError(404, "timeline not found")

    def put_timeline(self, name, b):
        if not NAME.match(name):
            raise HttpError(400, "bad timeline name")
        ents = b.get("entries") if isinstance(b, dict) else None
        if not isinstance(ents, list):
            raise HttpError(400, "entries must be a list")
        ids, out = {m.get("id") for m in self.macros()}, []
        for i, e in enumerate(ents):
            if not isinstance(e, dict) or not is_num(e.get("at")) or e["at"] < 0:
                raise HttpError(400, f"entry {i + 1}: at must be a number >= 0")
            if e.get("cue") not in ids:
                raise HttpError(400, f"entry {i + 1}: unknown cue {e.get('cue')!r}")
            out.append({"id": str(e.get("id") or f"e{i + 1}"), "at": e["at"], "cue": e["cue"], "note": str(e.get("note") or "")})
        if len({e["id"] for e in out}) != len(out):
            raise HttpError(400, "entry ids must be unique")
        out.sort(key=lambda e: e["at"])
        tdir = self.data / "timelines"
        tdir.mkdir(exist_ok=True)
        tmp = tdir / f"{name}.json.tmp"
        tmp.write_text(json.dumps({"name": str(b.get("name") or name), "entries": out}, indent=2))
        os.replace(tmp, tdir / f"{name}.json")
        return {"ok": True, "entries": len(out)}

    def sessions(self):
        out = []
        for d in sorted((self.data / "sessions").glob("*/"), reverse=True):
            try:
                m = json.loads((d / "meta.json").read_text())
            except (OSError, ValueError):
                continue
            ev = read_events(d)
            ended = next((e["t_wall"] for e in ev if e["type"] == "session_end"), None)
            out.append({"id": d.name, "participant": m.get("participant"), "condition": m.get("condition"),
                        "started": m.get("started"), "ended": ended, "events": len(ev), "files": self.file_list(d)})
        return out

    @staticmethod
    def file_list(d):
        """[{name, size}] of what is on disk now (meta.json left out: it is rewritten after this is taken)."""
        return [{"name": f.name, "size": f.stat().st_size} for f in sorted(Path(d).iterdir())
                if f.is_file() and f.name != "meta.json" and not f.name.endswith((".tmp", ".part", ".tmp.mp4"))]

    def _session_dir(self, sid):
        d = self.data / "sessions" / sid
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sid) or not d.is_dir():
            raise HttpError(404, "not found")
        return d

    def session_file(self, sid, fname):
        d = self._session_dir(sid)
        if not SESSION_FILES.match(fname):
            raise HttpError(404, "not found")
        if fname in ("events.csv", "cues.csv", "sensors.csv"):
            self.export(d)
        if not (d / fname).is_file():
            raise HttpError(404, "not found")
        return d / fname, FILE_TYPES[Path(fname).suffix]  # server streams it; videos can be GBs

    def session_levels(self, sid):
        """audio_levels.csv as [[t_s, rms_db, peak_db], ...]"""
        try:
            with open(self._session_dir(sid) / "audio_levels.csv", newline="") as f:
                return [[float(x) for x in row] for row in list(csv.reader(f))[1:] if len(row) == 3]
        except (OSError, ValueError):
            return []

    def session_events(self, sid):
        return read_events(self._session_dir(sid))

    # ---- clean-up job: misty.mp4 video + processed audio -> misty_clean.mp4 ----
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
            raise RuntimeError("ffmpeg failed: " + (text.strip().splitlines() or ["?"])[-1])
        return text

    def _clean_run(self, d):
        src = d / "misty.mp4"
        ev = read_events(d)
        start = next((e["t_session"] for e in ev if e["type"] == "recording" and e.get("source") == "misty" and e.get("action") == "start"), None)
        parts = [(e["part"], e["t_session"]) for e in ev if e["type"] == "recording" and e.get("source") == "onboard" and e.get("action") == "start"]
        parts = [(d / f"misty_onboard_{n}.wav", t - (start or 0)) for n, t in sorted(set(parts)) if (d / f"misty_onboard_{n}.wav").exists()]
        probe = lambda *a: subprocess.run(["ffprobe", "-v", "error", *a, str(src)], capture_output=True, text=True).stdout.strip()
        total = float(probe("-show_entries", "format=duration", "-of", "csv=p=0") or 0)
        if not parts and "audio" not in probe("-show_entries", "stream=codec_type", "-of", "csv=p=0"):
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
            self._ffmpeg([*ins, "-filter_complex", base + norm + f",aresample=48000{fit[0]}[a]", "-map", "0:v:0", "-map", "[a]",
                          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", fit[1], *fit[2:], "-movflags", "+faststart", str(tmp)], 40, 99, total)
            os.replace(tmp, d / "misty_clean.mp4")
        finally:
            tmp.unlink(missing_ok=True)

    def export(self, d):
        ev = read_events(d)
        base = set(EV_COLS) | {"preflight"}  # "extra" is an output column only
        det = lambda v: v if isinstance(v, str) else json.dumps(v)
        rows = [{**e, "detail": det(e["detail"]) if e.get("detail") is not None else "",
                 "extra": json.dumps({k: v for k, v in e.items() if k not in base}) if set(e) - base else ""} for e in ev]
        write_csv(d / "events.csv", EV_COLS, rows)
        fires, undone = {}, {e["mark_seq"] for e in ev if e["type"] == "mark_undo"}
        for e in ev:
            f = fires.setdefault(e.get("fire_id"), {}) if e.get("fire_id") else None
            if f is None:
                continue
            if e["type"] == "cue_fire":
                f.update(fire_id=e["fire_id"], cue=e["name"], source=e["source"], entry_id=e.get("entry_id"), fired_t_puzzle=e["t_puzzle"])
            elif e["type"] == "cue_start":
                f["start_t_puzzle"] = e["t_puzzle"]
            elif e["type"] == "cue_end":
                f.update(end_t_puzzle=e["t_puzzle"], end_status=e["status"], speech_end=e["speech_end"])
                if f.get("start_t_puzzle") is not None and e["t_puzzle"] is not None:
                    f["duration_s"] = round(e["t_puzzle"] - f["start_t_puzzle"], 3)
            elif e["type"] == "mark" and e["seq"] not in undone:  # last non-undone mark wins
                f.update(mark_label=e["label"], mark_latency_s=e["latency_s"], mark_during_cue=bool(e.get("during_cue")),
                         marks_count=f.get("marks_count", 0) + 1)
        write_csv(d / "cues.csv", CUE_COLS, [f for f in fires.values() if "cue" in f])
        self._export_sensors(d, ev, [f for f in fires.values() if "cue" in f and f.get("start_t_puzzle") is not None])
        ends = [e["status"] for e in ev if e["type"] == "cue_end"]
        return {"fired": sum(e["type"] == "cue_fire" for e in ev), "done": ends.count("done"),
                "interrupted": ends.count("interrupted") + ends.count("stopped"),
                "skipped": sum(e["type"] == "timeline" and e.get("action") == "skip" for e in ev)}

    @staticmethod
    def _export_sensors(d, ev, cues):
        """One row per episode (press->release, near->clear, seen->lost); instants get start=end."""
        rows, opened = [], {}
        tp = lambda e: None if e is None else e.get("t_puzzle")
        def row(a, b):
            t0, t1 = tp(a), tp(b)
            if b is None:
                dur = ""
            else:
                dur = b.get("duration_s")
                if dur is None:
                    dur = round(b["t_session"] - a["t_session"], 3) if a.get("t_session") is not None and b.get("t_session") is not None else ""
            r = {"sensor": a["sensor"], "part": a["part"], "action": a["action"], "start_t_puzzle": "" if t0 is None else t0,
                 "end_t_puzzle": "" if t1 is None else t1, "duration_s": dur}
            prev = max((c for c in cues if t0 is not None and c["start_t_puzzle"] <= t0), key=lambda c: c["start_t_puzzle"], default=None)
            if prev:
                end = prev.get("end_t_puzzle")
                during = end is None or t0 <= end
                r.update(last_cue=prev["cue"], last_cue_fire_id=prev["fire_id"], during_cue=during,
                         since_last_cue_end_s="" if during else round(t0 - end, 3))
            rows.append((a["seq"], r))
        for e in ev:
            if e["type"] != "sensor":
                continue
            key, a = (e["sensor"], e["part"]), e["action"]
            if a in ("press", "near", "seen"):
                opened[key] = e
            elif a in ("release", "clear", "lost"):
                if key in opened:
                    row(opened.pop(key), e)
            else:
                row(e, e)
        for a in opened.values():
            row(a, None)
        write_csv(d / "sensors.csv", SENSOR_COLS, [r for _, r in sorted(rows, key=lambda x: x[0])])
