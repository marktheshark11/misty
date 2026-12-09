from .common import *

class CueRunner:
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

    def repeat_last_cue(self):
        with self.lock:
            self.need()
            if not self.last or not self.last.get("cue_id"):
                raise HttpError(409, "no cue has finished in this session")
            cue_id = self.last["cue_id"]
        return self.fire(cue_id, "queue", source="repeat_last")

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
            ok, err, se, spoken = self._step(job, i, s)
            ok_n, bad_n = ok_n + ok, bad_n + (not ok)
            ends += [se] if se else []
            self.ev("cue_step", fire_id=fid, i=i, step_type=s.get("type"), ok=ok,
                    **({"text": spoken} if spoken is not None else {}),
                    **({"error": err} if err else {}))
        if cancel.is_set():
            status = job.get("reason", "stopped")
            self.post("tts/stop")
            self.post("drive/stop")
        else:
            status = "error" if bad_n and not ok_n else "done"
        with self.lock:
            self.ev("cue_end", fire_id=fid, status=status,
                    speech_end="timeout" if "timeout" in ends else "event" if ends else None)
            self.last = {"fire_id": fid, "cue_id": job["cue_id"], "name": job["name"], "end": time.monotonic()}
            en = job["entry"]
            if en and status in ("interrupted", "stopped") and en["status"] == "fired":
                en.update(status="pending", due_now=True, interrupted_count=en["interrupted_count"] + 1)
                self.tl["interrupted"] = en["id"]
                self.ev("timeline", action="interrupted", entry_id=en["id"])

    def _step(self, job, i, s):
        t, cancel = s.get("type"), job["cancel"]
        if t in MOTION and self.running():
            return False, "locked", None, None
        try:
            if t == "wait":
                cancel.wait(max(0.0, float(s.get("seconds") or 0)))
                return True, None, None, None
            if t == "say":
                ses = self.sess or {}
                text = format_say(s.get("text"), ses.get("participant_name", ""), bool(ses.get("personal")))
                ok, err, se = self._say(job, i, text)
                return ok, err, se, text
            if t == "drive":
                ms = max(0, int(s.get("ms") or 0))
                path, body = "drive/time", self.cap_drive({"LinearVelocity": s.get("linear") or 0,
                                                           "AngularVelocity": s.get("angular") or 0, "TimeMs": ms})
                now = time.monotonic()
                self.last_drive = now
                if (body.get("LinearVelocity") or 0) > 0:
                    self.last_forward_drive = now
                r = self.post(path, body)
                cancel.wait(ms / 1000)
                return r == "ok", None if r == "ok" else r, None, None
            path, body = self._body(t, s)
            r = self.post(path, body)
            return r == "ok", None if r == "ok" else r, None, None
        except Exception as e:
            return False, str(e) or type(e).__name__, None, None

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
        if not text:
            return True, None, None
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
        if path == "drive/stop":
            self.experiment_manual_drive(0, 0)
        try:
            d = json.loads(data) if data else None
        except ValueError:
            return data
        if not isinstance(d, dict):
            return data
        if path == "audio/volume" and is_num(d.get("Volume")):
            self.volume = d["Volume"]
        if self.sess and path in ("drive", "drive/time"):
            capped = self.cap_drive(d)
            self.experiment_manual_drive(pick(capped, "LinearVelocity"), pick(capped, "AngularVelocity"))
            now = time.monotonic()
            self.last_drive = now
            linear = pick(capped, "LinearVelocity")
            # The front-distance stop is off while the researcher nudges her up to the participant; bumpers stay armed.
            if (not is_num(linear) or linear > 0) and not self.experiment_drive_ok():
                self.last_forward_drive = now
            return json.dumps(capped).encode()
        return data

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

