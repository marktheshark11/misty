from .common import *
from .event_log import EventLogger
from .timeline import TimelineState
from .cues import CueRunner
from .sensor_monitor import SensorMonitor
from .preflight import Preflight
from .recorder import OnboardAudioRecorder, LaptopChunkWriter, AudioCleaner
from .experiment import ExperimentRunner

class Study(EventLogger, TimelineState, CueRunner, SensorMonitor, Preflight, OnboardAudioRecorder, LaptopChunkWriter, AudioCleaner,
            ExperimentRunner):
    def __init__(self, data, misty_ip, robot_post, load_cfg, running, panel_log):
        self.data, self.ip, self.post, self.load_cfg, self.running, self.plog = Path(data), misty_ip, robot_post, load_cfg, running, panel_log
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.sess = self.dir = self.f = self.tl = self.cur = self.last = None
        self.p0 = self.m0 = None
        self.puzzle_paused = False
        self.puzzle_ended = False
        self.q, self.held, self.waiters = collections.deque(), [], {}
        self.recent = collections.deque(maxlen=40)
        self.seq = self.fire_n = self.lseq = self.lbytes = 0
        self.last_drive = self.last_forward_drive = self.last_sensor = -1e9
        self.volume = self.lfile = self.lrec = None
        self.connected = False
        self.ring = collections.deque(maxlen=200)  # sensor events, kept even outside a session
        self.sstate, self.near, self.face, self.batt = {}, {}, {"seen": False, "last": 0}, {"charging": None, "pct": None}
        self._recorder = self._recmod = None
        self._rec_lock = threading.Lock()
        self.onb = None  # on-robot recording: {"n","cur","parts":{n:{...}},"stop","thread"}
        self.exp = None  # LiveExperiment while the session runs the experiment protocol
        self.clean = {"id": None, "state": "idle", "percent": 0, "file": None, "detail": ""}
        self.resumable = self._find_resumable()
        for fn in (self._worker, self._ticker, self._pubsub):
            threading.Thread(target=fn, daemon=True).start()

    def settings(self):
        s = self.load_cfg().get("study")
        return {**DEFAULTS, **(s if isinstance(s, dict) else {})}

    def macros(self):
        m = self.load_cfg().get("macros")
        return [x for x in m if isinstance(x, dict)] if isinstance(m, list) else []

    def need(self):
        if not self.sess:
            raise HttpError(409, "no active session")

    def _find_resumable(self):
        best = None
        for d in sorted((self.data / "sessions").glob("*/")):
            ev = read_events(d)
            if ev and ev[0]["type"] == "session_start" and not any(e["type"] == "session_end" for e in ev):
                best = {"id": d.name, "participant": ev[0].get("participant")}
        return best

    def _open(self, d, meta, past=()):
        """Attach to a session dir; `past` = its prior events (resume) so clocks and timeline are rebuilt."""
        nw, nm = datetime.now().astimezone(), time.monotonic()
        ago = lambda w: nm - (nw - datetime.fromisoformat(w)).total_seconds()
        self.sess, self.dir, self.f = meta, d, open(d / "events.jsonl", "a")
        self.seq = past[-1]["seq"] if past else 0
        self.m0 = ago(meta["started"])
        first = self.settings()["milestones"][0]
        starts = [e for e in past if (e["type"] == "puzzle" and e.get("action") == "start") or
                   (e["type"] == "milestone" and e.get("label") == first)]
        puzzle_events = [e for e in past if e.get("type") == "puzzle"]
        last_puzzle = puzzle_events[-1] if puzzle_events else None
        paused_at = None
        paused_total = 0
        for event in puzzle_events:
            if event.get("action") == "pause":
                paused_at = ago(event["t_wall"])
            elif event.get("action") == "resume" and paused_at is not None:
                paused_total += max(0, ago(event["t_wall"]) - paused_at)
                paused_at = None
        self.p0 = ((ago(starts[0]["t_wall"]) + paused_total) if starts else
                   nm if not past and meta.get("protocol") != "experiment" else None)
        self.puzzle_paused = bool(last_puzzle and last_puzzle.get("action") == "pause")
        self.puzzle_ended = bool(last_puzzle and last_puzzle.get("action") == "end")
        if self.puzzle_paused:
            self.puzzle_pause_at = paused_at
        if self.puzzle_ended and past:
            ended_at = puzzle_events[-2] if len(puzzle_events) > 1 and puzzle_events[-2].get("action") == "pause" else last_puzzle
            self.puzzle_end_at = ago(ended_at["t_wall"])
        self.q.clear()
        last_end = next((e for e in reversed(past) if e.get("type") == "cue_end"), None)
        last_fire = next((e for e in reversed(past) if last_end and e.get("type") == "cue_fire" and e.get("fire_id") == last_end.get("fire_id")), None)
        restored_last = ({"fire_id": last_fire["fire_id"], "cue_id": last_fire.get("cue_id"),
                          "name": last_fire.get("name"), "end": ago(last_end["t_wall"])} if last_fire else None)
        self.held, self.last, self.lseq, self.lbytes, self.lrec = [], restored_last, 0, 0, None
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
        experiment, exp_config = self._exp_session_fields(b) if b.get("protocol") == "experiment" else ({}, None)
        if experiment:
            record = onboard = False  # face tracking needs Misty's camera stream for itself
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
            pname = str(b.get("participant_name") or "").strip()[:60]
            personal = bool(b.get("personal"))
            meta = {"id": sid, "participant": pid, "participant_name": pname, "personal": personal,
                    "condition": str(b.get("condition") or ""), "timeline": tlname,
                    "notes": str(b.get("notes") or ""), "record_misty": record, "record_onboard": onboard, **experiment,
                    "started": datetime.now().astimezone().isoformat(timespec="milliseconds"), "ended": None}
            (d / "meta.json").write_text(json.dumps(meta, indent=2))
            self._open(d, meta)
            self.ev("session_start", participant=pid, participant_name=pname, personal=personal,
                    condition=meta["condition"], timeline=tlname, notes=meta["notes"], **experiment,
                    preflight=b.get("preflight") if isinstance(b.get("preflight"), dict) else None)
            if not experiment:
                self.p0 = time.monotonic()
                self.ev("puzzle", action="start", automatic=True)
            if self.tl:
                self.ev("timeline", action="load", detail=tlname)
            self._sev("link", "", "online" if self.connected else "offline", detail={"baseline": True})
            self.resumable = None
            if experiment:
                self._exp_prepare(exp_config)
        self._start_recording(record)
        if onboard:
            self._onb_launch(self._onb_new(), 1)
        return {"ok": True, "id": sid}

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
        self._exp_resume(past)
        return {"ok": True, "id": sid}

    def end_session(self):
        if self.sess and self.p0 is not None and not self.puzzle_ended:
            self.puzzle_action("end")
        self._exp_finish()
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

    def milestone(self, label):
        with self.lock:
            self.need()
            ms = self.settings()["milestones"]
            if label not in ms:
                raise HttpError(400, f"unknown milestone {label!r}")
            self.ev("milestone", label=label)
            if label == ms[0] and self.tl and self.tl["state"] == "idle":
                self.tl["state"] = "running"
                self.ev("timeline", action="start")
                self._check_done()
        return {"ok": True}

    def puzzle_action(self, action):
        with self.lock:
            self.need()
            now = time.monotonic()
            if action == "pause" and self.p0 is not None and not self.puzzle_paused and not self.puzzle_ended:
                self.puzzle_paused, self.puzzle_pause_at = True, now
            elif action == "resume" and self.puzzle_paused and not self.puzzle_ended:
                self.p0 += now - self.puzzle_pause_at
                self.puzzle_paused = False
            elif action == "end" and self.p0 is not None and not self.puzzle_ended:
                self.puzzle_end_at = self.puzzle_pause_at if self.puzzle_paused else now
                self.puzzle_ended, self.puzzle_paused = True, False
            else:
                raise HttpError(409, "puzzle timer cannot perform that action")
            self.ev("puzzle", action=action)
        return {"ok": True}

    def start_puzzle(self):
        with self.lock:
            self.need()
            if self.p0 is None:
                self.p0 = time.monotonic()
                self.puzzle_paused = self.puzzle_ended = False
                self.ev("puzzle", action="start", automatic=False)


    def note(self, text):
        with self.lock:
            self.need()
            self.ev("note", text=str(text or ""))
        return {"ok": True}

    def say_text(self, text):
        text = str(text or "").strip()
        if not text:
            raise HttpError(400, "text is required")
        if len(text) > 2000:
            raise HttpError(400, "text must be 2000 characters or fewer")
        with self.lock:
            self.need()
            self.ev("researcher_say", text=text)
        result = self.post("tts/speak", {"Text": text, "Flush": True})
        if result != "ok":
            raise HttpError(502, str(result or "Misty could not speak the text"))
        return {"ok": True}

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
                puzzle_now = self.puzzle_end_at if self.puzzle_ended else self.puzzle_pause_at if self.puzzle_paused else now
                sess = {**self.sess, "t_session": round(now - self.m0, 3),
                        "t_puzzle": None if self.p0 is None else round(puzzle_now - self.p0, 3),
                        "puzzle_paused": self.puzzle_paused, "puzzle_ended": self.puzzle_ended,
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
                    "last_cue": {"fire_id": self.last["fire_id"], "cue_id": self.last.get("cue_id"), "name": self.last["name"],
                                 "ended_ago": round(now - self.last["end"], 2)} if self.last else None,
                    "events": list(self.recent),
                    "sensor_events": list(self.ring)[-50:],  # NB "held" is already the held cues, so pressed parts are "held_sensors"
                    "held_sensors": [{"sensor": k[0], "part": k[1], "since_s": round(now - v["down"], 2)}
                                     for k, v in self.sstate.items() if v["down"] is not None],
                    "recording": {"misty": rec, "onboard": onboard, "laptop": {"state": "recording" if self.lfile else "idle", "chunks": self.lseq, "bytes": self.lbytes}},
                    "events_connected": self.connected, "volume": self.volume, "settings": self.settings(),
                    "experiment": self.experiment_state()}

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
                if f.is_file() and f.name not in ("meta.json", "audio_levels.csv") and not f.name.endswith((".tmp", ".part", ".tmp.mp4"))]

    def _session_dir(self, sid):
        d = self.data / "sessions" / sid
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sid) or not d.is_dir():
            raise HttpError(404, "not found")
        return d

    def session_file(self, sid, fname):
        d = self._session_dir(sid)
        if not SESSION_FILES.match(fname):
            raise HttpError(404, "not found")
        if fname == "experiment.csv":
            with self.lock:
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

