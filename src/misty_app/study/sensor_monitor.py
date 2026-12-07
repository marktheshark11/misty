from .common import *

class SensorMonitor:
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
                    self._exp_post("sensor", sensor, part)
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
            now = time.monotonic()
            last = self.last_forward_drive if reason == "tof" else self.last_drive
            armed = self.sess and now - last < 1.5
            if armed:
                self.last_drive = self.last_forward_drive = -1e9
        if armed:
            self.post("drive/stop")
            self._exp_post("pause", "safety: bump" if reason == "bump" else "safety: front obstacle")
            with self.lock:
                cue = self.cur
                if cue:
                    self._cancel(cue, "interrupted")  # entry returns to pending via _run
                paused = bool(self.tl) and self.tl["state"] == "running"
                if paused:
                    self._pause()  # else the ticker would re-fire the same drive cue at once
                self.ev("safety", reason=reason, detail=detail, cue_cancelled=cue["fire_id"] if cue else None, timeline_paused=paused)

