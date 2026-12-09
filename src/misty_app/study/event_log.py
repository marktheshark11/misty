from .common import *

class EventLogger:
    def _stamp(self, type_, at, kw):
        now = at or time.monotonic()
        wall = datetime.now().astimezone() - timedelta(seconds=time.monotonic() - now)
        live = bool(self.sess)
        puzzle_now = getattr(self, "puzzle_pause_at", None) if getattr(self, "puzzle_paused", False) else now
        if getattr(self, "puzzle_ended", False): puzzle_now = getattr(self, "puzzle_end_at", now)
        return {"t_wall": wall.isoformat(timespec="milliseconds"), "t_session": round(now - self.m0, 3) if live else None,
                "t_puzzle": None if not live or self.p0 is None else round(puzzle_now - self.p0, 3), "type": type_, **kw}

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

    def export(self, d):
        ev = read_events(d)
        base = set(EV_COLS) | {"preflight"}  # "extra" is an output column only
        det = lambda v: v if isinstance(v, str) else json.dumps(v)
        rows = [{**e, "detail": det(e["detail"]) if e.get("detail") is not None else "",
                 "extra": json.dumps({k: v for k, v in e.items() if k not in base}) if set(e) - base else ""} for e in ev]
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
        # Keep raw events and analysis-ready tables together in one typed CSV.
        rows.extend({"type": "cue_summary", "detail": json.dumps(f)} for f in fires.values() if "cue" in f)
        cue_rows = [f for f in fires.values() if "cue" in f and f.get("start_t_puzzle") is not None]
        rows.extend({"type": "sensor_episode", "detail": json.dumps(r)}
                    for _, r in self._export_sensors(d, ev, cue_rows))
        rows.extend({"type": "task_summary", "detail": json.dumps(r)}
                    for r in self._export_tasks(d, ev))
        write_csv(d / "experiment.csv", EV_COLS, rows)
        for legacy in ("events.csv", "cues.csv", "sensors.csv", "tasks.csv"):
            try: (d / legacy).unlink()
            except FileNotFoundError: pass
        ends =[e["status"] for e in ev if e["type"] == "cue_end"]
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
        return sorted(rows, key=lambda x: x[0])


    @staticmethod
    def _export_tasks(d, ev):
        """tasks.csv for an experiment session: one row for the greeting and one per task, on the session clock.

        Time spent paused (STOP, safety stop) is reported in `paused_s` and left out of the two latencies.
        """
        rows = {}
        for e in ev:
            if e["type"] != "exp_task":
                continue
            row = rows.setdefault(e["position"], {"position": e["position"], "task": e["task"]})
            if e["phase"] in TASK_PHASE_COLS:
                row[TASK_PHASE_COLS[e["phase"]]] = e["t_session"]
            for key, column in (("by", "triggered_by"), ("arrival_mode", "arrival_mode"), ("outcome", "outcome"),
                                ("source", "completion_source")):
                if e.get(key) is not None:
                    row[column] = e[key]
        if not rows:
            return []
        session = next((e for e in ev if e["type"] == "session_start"), {})
        went_paused = [e["t_session"] for e in ev if e["type"] == "exp_state" and e["to"] == "PAUSED"]
        left_paused = [e["t_session"] for e in ev if e["type"] == "exp_state" and e["from"] == "PAUSED"]
        pauses = list(zip(went_paused, left_paused + [ev[-1]["t_session"]]))

        def paused_between(start, end):
            return sum(max(0.0, min(end, until) - max(start, since)) for since, until in pauses)

        def active_seconds(start, end):
            return None if start is None or end is None else round(end - start - paused_between(start, end), 3)

        for row in rows.values():
            asked, outcome_t = row.get("ask_end_t"), row.get("outcome_t")
            answered = row.get("started_t", outcome_t)
            row.update(participant=session.get("participant"), condition=session.get("condition"),
                       name_refused=int(any(e["type"] == "exp_name" and e.get("refused") for e in ev)),
                       idle_variant=session.get("idle_variant"), order="-".join(session.get("task_order") or []),
                       response_latency_s=active_seconds(asked, answered),
                       completion_time_s=active_seconds(asked, outcome_t) if row.get("outcome") == "success" else None,
                       paused_s=round(paused_between(row.get("triggered_t", 0), row.get("home_t", ev[-1]["t_session"])), 3))
        return [{column: ("" if row.get(column) is None else row.get(column, "")) for column in TASK_COLS}
                for position in sorted(rows) for row in (rows[position],)]
