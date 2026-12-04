from .common import *

class Preflight:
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
            import uuid
            td = self.data / ("preflight_" + uuid.uuid4().hex)
            td.mkdir()
            try:
                t = r.test(5, str(td))  # speak during these 5 s
            finally:
                shutil.rmtree(td)
            put("misty_mic", *(self._mic_verdict(t["audio"]) if t["ok"] else (False, "recording test failed")))
            m = re.match(r"([\d.]+) s recorded to (.+)", t["detail"])
            if t["ok"] and m:  # short summary; the temp path only goes in the tooltip
                st_ = t["streams"]
                put("misty_recording", True, f"{m[1]} s · {t['bytes'] // 1024} KB · {'video' if st_.get('video') else 'no video'} + {'audio' if st_.get('audio') else 'no audio'}")
                items["misty_recording"]["path"] = m[2]
            else:
                put("misty_recording", t["ok"], t["detail"])
        put("onboard_audio", *self._onboard_check())
        if (b or {}).get("protocol") == "experiment":
            self.experiment_checks(put)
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

