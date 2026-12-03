from .common import *

class TimelineState:
    def _load_tl(self, name):
        try:
            tl = json.loads((self.data / "timelines" / f"{name}.json").read_text())
        except (OSError, ValueError):
            raise HttpError(404, f"timeline {name!r} not found")
        names = {m.get("id"): m.get("name") for m in self.macros()}
        return {"name": name, "state": "idle", "shift": 0.0, "pause_t": None, "interrupted": None,
                "entries": [{**e, "status": "pending", "interrupted_count": 0, "due_now": False,
                             "name": names.get(e["cue"], e["cue"])} for e in tl.get("entries", [])]}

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

