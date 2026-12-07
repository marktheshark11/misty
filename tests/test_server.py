"""End-to-end check of server.py against fake_misty.py. Run: python test_server.py"""
import csv
import math
import os
import signal
import socket
import subprocess
import sys
import json
import shutil
import uuid
from types import SimpleNamespace
import time

import requests

def main():
    HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


    def free_port():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


    def pid_of_test():
        return requests.get(base + "/api/state").json()["child_pid"]


    def wait_up(url):
        for _ in range(50):
            try:
                return requests.get(url, timeout=1)
            except requests.RequestException:
                time.sleep(0.1)
        raise RuntimeError(f"{url} did not start")


    os.makedirs(os.path.join(HERE, "var"), exist_ok=True)
    test_dir = os.path.join(HERE, "var", "test_" + uuid.uuid4().hex)
    os.mkdir(test_dir)
    tmp = SimpleNamespace(name=test_dir, cleanup=lambda: shutil.rmtree(test_dir, ignore_errors=True))
    script = os.path.join(tmp.name, "ticker.py")
    with open(script, "w") as f:
        f.write("import time\nn = 0\nwhile True:\n    print('tick', n, flush=True)\n    n += 1\n    time.sleep(0.1)\n")

    fp, sp = free_port(), free_port()
    env = dict(os.environ, MISTY_IP=f"127.0.0.1:{fp}", MISTY_UI_DATA_DIR=tmp.name, MISTY_UI_TEST_BEHAVIOUR=script,
               MISTY_EXPERIMENT_PERCEPTOR="onboard", OLLAMA_HOST="http://127.0.0.1:1")  # no camera stream or vision model here
    HAVE_REC = os.path.exists(os.path.join(HERE, "src", "misty_app", "study", "recorder.py")) and bool(shutil.which("ffmpeg"))
    if HAVE_REC:  # short generated clip for the recorder to "record" instead of Misty's camera
        import av
        import numpy as np
        clip, vclip = os.path.join(tmp.name, "clip.mp4"), os.path.join(tmp.name, "clip_v.mp4")
        with av.open(vclip, "w") as c:
            st = c.add_stream("mpeg4", rate=10)
            st.width, st.height, st.pix_fmt = 64, 64, "yuv420p"
            for i in range(30):
                for pkt in st.encode(av.VideoFrame.from_ndarray(np.full((64, 64, 3), i * 8, np.uint8), format="rgb24")):
                    c.mux(pkt)
            for pkt in st.encode():
                c.mux(pkt)
        # quiet (peak about -34 dBFS) 16 kHz mono tone as the "microphone"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", vclip, "-f", "lavfi", "-i", "sine=f=300:r=16000:d=3,volume=0.02", "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-shortest", clip], check=True)
        env["MISTY_RECORD_SOURCE"] = clip
        env["MISTY_ONBOARD_ROTATE_S"] = "2"
    else:
        print("note: recorder.py missing, skipping recording tests")


    def start_server():
        return subprocess.Popen([sys.executable, os.path.join(HERE, "scripts", "run_panel.py"), "--port", str(sp)], env=env, cwd=HERE,
                                stdout=subprocess.DEVNULL)


    procs = [subprocess.Popen([sys.executable, os.path.join(HERE, "tests", "fake_misty.py"), "--port", str(fp)], stdout=subprocess.DEVNULL),
             start_server()]
    base, fake = f"http://127.0.0.1:{sp}", f"http://127.0.0.1:{fp}"
    try:
        wait_up(base + "/api/state")
        wait_up(fake + "/api/battery")

        # proxy
        r = requests.post(base + "/misty/led?x=1", json={"red": 1})
        assert r.status_code == 200 and r.json()["result"] is True, (r.status_code, r.text)
        seen = requests.get(fake + "/api/requests").json()
        assert {"method": "POST", "path": "/api/led?x=1", "body": '{"red": 1}'} in seen, seen
        assert requests.get(base + "/misty/battery").json()["result"]["chargePercent"] == 0.76

        # knobs
        k = requests.get(base + "/api/knobs").json()["knobs"]
        stop = next(x for x in k if x["name"] == "STOP_DISTANCE")
        assert isinstance(stop["default"], float) and stop["value"] == stop["default"], stop
        assert next(x for x in k if x["name"] == "PITCH_LIMITS")["default"] == [-40, 25]
        r = requests.put(base + "/api/knobs", json={"values": {"STOP_DISTANCE": 1.25, "PITCH_LIMITS": [-30, 20]}})
        assert r.status_code == 200
        k = {x["name"]: x for x in r.json()["knobs"]}
        assert k["STOP_DISTANCE"]["value"] == 1.25 and k["STOP_DISTANCE"]["default"] == stop["default"]
        assert k["PITCH_LIMITS"]["value"] == [-30, 20]
        assert requests.put(base + "/api/knobs", json={"values": {"NOPE": 1}}).status_code == 400
        assert requests.put(base + "/api/knobs", json={"values": {"STOP_DISTANCE": "2"}}).status_code == 400
        assert requests.put(base + "/api/knobs", json={"values": {"STOP_DISTANCE": True}}).status_code == 400
        assert requests.put(base + "/api/knobs", json={"values": {"PITCH_LIMITS": [1]}}).status_code == 400
        r = requests.put(base + "/api/knobs", json={"values": {}})
        assert next(x for x in r.json()["knobs"] if x["name"] == "STOP_DISTANCE")["value"] == stop["default"]

        # security
        r = requests.post(base + "/api/behaviour/stop", headers={"Origin": "http://evil.example"})
        assert r.status_code == 403 and "error" in r.json()
        other = free_port()  # a different localhost port must be rejected too
        assert requests.post(base + "/api/behaviour/stop", headers={"Origin": f"http://127.0.0.1:{other}"}).status_code == 403
        assert requests.post(base + "/api/behaviour/stop", headers={"Origin": f"http://localhost:{sp}"}).status_code == 200
        assert requests.get(base + "/misty/battery", headers={"Host": "evil.example"}).status_code == 403
        assert requests.get(base + "/ui/../server.py").status_code in (403, 404)

        # config
        assert requests.get(base + "/api/config").json() == {"version": 0}
        assert requests.put(base + "/api/config", json={"a": [1, 2]}).status_code == 400  # no version
        assert requests.put(base + "/api/config", json={"a": [1, 2], "version": 0}).json() == {"ok": True, "version": 1}
        assert requests.get(base + "/api/config").json() == {"a": [1, 2], "version": 1}
        r = requests.put(base + "/api/config", json={"a": [3], "version": 0})  # stale
        assert r.status_code == 409 and r.json()["config"] == {"a": [1, 2], "version": 1}, r.text
        assert requests.get(base + "/api/config").json()["a"] == [1, 2]
        assert requests.put(base + "/api/config", json=[1]).status_code == 400

        # behaviours
        assert requests.post(base + "/api/behaviour/start", json={"name": "rm -rf"}).status_code == 400
        assert requests.post(base + "/api/behaviour/start", json={"name": "test"}).json() == {"ok": True}
        assert requests.post(base + "/api/behaviour/start", json={"name": "test"}).status_code == 409
        for _ in range(50):
            s = requests.get(base + "/api/state").json()
            if len(s["log"]) >= 2:
                break
            time.sleep(0.1)
        assert s["behaviour"] == "test" and s["log"][0] == "tick 0", s
        # proxy locked while a behaviour runs
        r = requests.post(base + "/misty/drive/time", json={})
        assert r.status_code == 409 and "locked" in r.json()["error"], r.text
        assert requests.post(base + "/misty/head", json={}).status_code == 409
        assert requests.post(base + "/misty/arms/set", json={}).status_code == 409
        assert requests.post(base + "/misty/led", json={}).status_code == 200
        assert requests.post(base + "/misty/drive/stop", json={}).status_code == 200
        r = requests.post(base + "/api/behaviour/stop").json()
        assert r["ok"] and r["stopped"] == "test" and set(r["results"].values()) == {"ok"}, r
        assert {"drive/stop", "head", "faces/detection/stop", "avstreaming/stop"} <= set(r["results"]), r
        s = requests.get(base + "/api/state").json()
        assert s["behaviour"] is None and s["next"] >= 2
        paths = [x["path"] for x in requests.get(fake + "/api/requests").json()]
        assert "/api/drive/stop" in paths and "/api/head" in paths and "/api/faces/detection/stop" in paths, paths
        assert requests.post(base + "/misty/drive/time", json={}).status_code == 200  # unlocked again

        # stop with nothing running: ok, nothing stopped, head not moved
        n_head = [x["path"] for x in requests.get(fake + "/api/requests").json()].count("/api/head")
        r = requests.post(base + "/api/behaviour/stop").json()
        assert r["ok"] and r["stopped"] is None and "head" not in r["results"] and "drive/stop" in r["results"], r
        assert [x["path"] for x in requests.get(fake + "/api/requests").json()].count("/api/head") == n_head

        # behaviour that exits by itself is cleaned up once and logged
        assert requests.post(base + "/api/behaviour/start", json={"name": "test"}).json() == {"ok": True}
        time.sleep(0.5)
        os.kill(pid_of_test(), signal.SIGTERM)
        for _ in range(50):
            s = requests.get(base + "/api/state").json()
            if any("exited with code" in l and "cleaned up" in l for l in s["log"]):
                break
            time.sleep(0.1)
        assert any("[panel] test exited with code" in l for l in s["log"]), s
        assert s["behaviour"] is None
        time.sleep(0.3)
        reqs = [x["path"] for x in requests.get(fake + "/api/requests").json()]
        assert reqs.count("/api/head") == n_head + 1, reqs

        # ---- study sessions ----
        sessions_dir = os.path.join(tmp.name, "sessions")
        def post(path, **body):
            return requests.post(base + path, json=body)
        def ok(path, **body):
            r = post(path, **body)
            assert r.status_code == 200, (path, r.status_code, r.text)
            return r.json()
        def study():
            return requests.get(base + "/api/study").json()
        def events(sid):
            out = []
            with open(os.path.join(sessions_dir, sid, "events.jsonl")) as f:
                for line in f:
                    out.append(json.loads(line))
            return out
        def wait_for(pred, timeout=5, what=""):
            end = time.time() + timeout
            while time.time() < end:
                v = pred()
                if v:
                    return v
                time.sleep(0.05)
            raise AssertionError("timed out: " + what)
        def of(sid, typ, **kw):
            return [e for e in events(sid) if e["type"] == typ and all(e.get(k) == v for k, v in kw.items())]
        def entry(st, eid):
            return next(e for e in st["timeline"]["entries"] if e["id"] == eid)
        def fake_reqs():
            return requests.get(fake + "/api/requests").json()
        def fake_names():
            return [x["name"] for x in requests.get(fake + "/api/audio/list").json()["result"]]

        cfg = requests.get(base + "/api/config").json()
        macros = [{"id": "say1", "name": "Say hi", "steps": [{"type": "say", "text": "Hi"}]},
                  {"id": "help1", "name": "Ask for help", "steps": [{"type": "say", "text": "{name}, can you help me?"}]},
                  {"id": "long", "name": "Long", "steps": [{"type": "led", "color": "#ff0000"}, {"type": "wait", "seconds": 5}]},
                  {"id": "quick", "name": "Quick", "steps": [{"type": "led", "color": "#00ff00"}]}]
        assert requests.put(base + "/api/config", json={**cfg, "macros": macros}).status_code == 200
        put = lambda name, ents: requests.put(base + f"/api/study/timelines/{name}", json={"entries": ents})
        assert put("t1", [{"at": 0.8, "cue": "quick"}, {"at": 0.3, "cue": "say1"}]).status_code == 200
        assert put("t2", [{"id": "a", "at": 5, "cue": "quick"}, {"id": "b", "at": 10, "cue": "quick"}, {"id": "c", "at": 15, "cue": "quick"}]).status_code == 200
        assert put("t3", [{"id": "e1", "at": 0.2, "cue": "long"}, {"id": "e2", "at": 0.4, "cue": "quick"}, {"id": "e3", "at": 0.5, "cue": "quick"}]).status_code == 200
        assert put("bad", [{"at": 1, "cue": "nope"}]).status_code == 400 and put("bad", [{"at": -1, "cue": "quick"}]).status_code == 400
        assert requests.put(base + "/api/study/timelines/..%2Fx", json={"entries": []}).status_code in (400, 404)
        assert [t["entries"] for t in requests.get(base + "/api/study/timelines").json() if t["name"] == "t1"] == [2]
        assert [e["cue"] for e in requests.get(base + "/api/study/timelines/t1").json()["entries"]] == ["say1", "quick"]
        assert post("/api/study/session/start", participant="../x").status_code == 400
        assert post("/api/study/session/start", participant="a/b").status_code == 400
        assert post("/api/study/milestone", label="Puzzle start").status_code == 409  # no session
        s0 = study()
        assert s0["session"] is None and s0["resumable"] is None and s0["settings"]["drive_cap"] == 20

        # preflight
        requests.post(base + "/misty/audio/volume", json={"Volume": 40})
        wait_for(lambda: study()["events_connected"], what="pubsub connect")
        time.sleep(0.4)
        pf = ok("/api/study/preflight")["items"]
        for k in ("robot", "battery", "volume", "events", "sensors", "disk"):
            assert pf[k]["ok"], pf
        if HAVE_REC:
            assert pf["misty_recording"]["ok"], pf
            assert not pf["misty_mic"]["ok"] and "too quiet" in pf["misty_mic"]["detail"] and "dBFS" in pf["misty_mic"]["detail"], pf["misty_mic"]
        assert pf["onboard_audio"]["ok"], pf["onboard_audio"]
        assert not any(n.startswith("preflight") for n in fake_names()), "preflight test file left on Misty"

        # session 1: timeline cues, speech event, interrupt, marks, laptop chunks
        sid = ok("/api/study/session/start", participant="P01", condition="A", timeline="t1", record_misty=HAVE_REC)["id"]
        assert post("/api/study/session/start", participant="P02").status_code == 409
        assert study()["timeline"]["state"] == "idle"
        ok("/api/study/milestone", label="Puzzle start")
        wait_for(lambda: len(of(sid, "cue_end")) >= 2, 6, "both timeline cues")
        fires = of(sid, "cue_fire")
        assert [f["entry_id"] for f in fires] == ["e2", "e1"] and all(f["source"] == "timeline" for f in fires), fires
        assert abs(fires[0]["t_puzzle"] - 0.3) < 0.2 and 0.8 - 0.2 < fires[1]["t_puzzle"] < 1.3, [f["t_puzzle"] for f in fires]
        assert of(sid, "cue_end", fire_id=fires[0]["fire_id"])[0]["speech_end"] == "event"
        speaks = [json.loads(r["body"]) for r in fake_reqs() if r["path"] == "/api/tts/speak"]
        assert speaks and speaks[-1]["UtteranceId"] == f"{fires[0]['fire_id']}-0" and speaks[-1]["Text"] == "Hi", speaks
        wait_for(lambda: study()["timeline"]["state"] == "done", 2, "timeline done")
        # interrupt
        ok("/api/study/cue", id="long")
        wait_for(lambda: study()["cue"]["running"], what="long running")
        time.sleep(0.2)
        dm = ok("/api/study/mark", code="1")
        long_fid = study()["cue"]["running"]["fire_id"]
        ok("/api/study/cue", id="quick", mode="interrupt")
        wait_for(lambda: len(of(sid, "cue_end")) >= 4, 3, "interrupt done")
        ends = {e["fire_id"]: e["status"] for e in of(sid, "cue_end")}
        assert sorted(ends.values()).count("interrupted") == 1 and list(ends.values())[-1] == "done", ends
        # mark latency
        ok("/api/study/cue", id="quick")
        wait_for(lambda: study()["last_cue"] and study()["last_cue"]["fire_id"] == "f5" and not study()["cue"]["running"], 3, "quick done")
        time.sleep(0.5)
        m = ok("/api/study/mark", code="1")
        assert 0.45 < m["latency_s"] < 0.9 and m["label"] == "Complied", m
        assert post("/api/study/mark", code="9").status_code == 400
        ok("/api/study/note", text="hello")
        # laptop chunks
        assert requests.post(base + "/api/study/laptop/chunk?seq=1", data=b"zz").status_code == 409
        assert requests.post(base + "/api/study/laptop/chunk?seq=0", data=b"abc").status_code == 200
        assert requests.post(base + "/api/study/laptop/chunk?seq=1", data=b"de").status_code == 200
        assert open(os.path.join(sessions_dir, sid, "laptop.webm"), "rb").read() == b"abcde"
        assert requests.post(base + "/api/study/laptop/chunk?seq=2", data=b"x" * 1_500_000).status_code == 200  # > MAX_BODY, < 16 MB
        cp = lambda rec, seq, b: requests.post(base + f"/api/study/laptop/chunk?rec={rec}&seq={seq}", data=b).status_code
        mg = b"\x1a\x45\xdf\xa3"
        assert cp("r1", 0, mg + b"A") == 200 and cp("r1", 0, mg + b"A") == 200 and cp("r1", 1, b"B") == 200 and cp("r1", 3, b"x") == 409  # repeat of last is a no-op
        assert cp("r2", 0, mg + b"C") == 200 and cp("r2", 1, b"D") == 200
        assert open(os.path.join(sessions_dir, sid, "laptop-2.webm"), "rb").read() == mg + b"AB"
        assert open(os.path.join(sessions_dir, sid, "laptop-3.webm"), "rb").read() == mg + b"CD"
        assert [e["file"] for e in of(sid, "recording", source="laptop", action="start")] == ["laptop.webm", "laptop-2.webm", "laptop-3.webm"]
        assert requests.post(base + "/misty/led", data=b"x" * 1_500_000).status_code == 413  # proxy keeps the 1 MB cap
        if HAVE_REC:
            wait_for(lambda: study()["recording"]["misty"]["state"] in ("recording", "reconnecting") and study()["recording"]["misty"]["bytes"] > 0, 8, "recording")
        ok("/api/study/session/end")
        assert study()["session"] is None
        if HAVE_REC:
            assert os.path.getsize(os.path.join(sessions_dir, sid, "misty.mp4")) > 0
            assert [e["action"] for e in of(sid, "recording", source="misty")][:1] == ["start"]
            assert of(sid, "recording", source="misty", action="stop")
        ev1 = events(sid)
        assert ev1[-1]["type"] == "session_end" and [e["seq"] for e in ev1] == list(range(1, len(ev1) + 1))
        for name, minrows in (("events.csv", 10), ("cues.csv", 4)):
            rows = open(os.path.join(sessions_dir, sid, name)).read().splitlines()
            assert len(rows) > minrows and rows[0].startswith("seq,t_wall" if name == "events.csv" else "fire_id,cue,source"), rows[:2]
        import csv
        with open(os.path.join(sessions_dir, sid, "cues.csv"), newline="") as f:
            cr = {r["fire_id"]: r for r in csv.DictReader(f)}
        assert all(float(r["start_t_puzzle"]) >= float(r["fired_t_puzzle"]) for r in cr.values() if r["start_t_puzzle"] and r["fired_t_puzzle"]), cr
        lr = cr[long_fid]
        assert lr["mark_label"] == "Complied" and lr["mark_during_cue"] == "True" and lr["mark_latency_s"] == "" and lr["marks_count"] == "1", lr
        with open(os.path.join(sessions_dir, sid, "events.csv"), newline="") as f:
            crow = [r for r in csv.DictReader(f) if r["type"] == "recording" and r["detail"].endswith("bytes")]
        assert crow and "extra" in crow[0] and "laptop-3.webm" in crow[0]["extra"], crow
        assert requests.get(base + f"/api/study/sessions/{sid}/cues.csv").text.count("\n") >= 5
        assert requests.get(base + f"/api/study/sessions/{sid}/../../x").status_code == 404
        assert [x["id"] for x in requests.get(base + "/api/study/sessions").json()] == [sid]

        # session 2: STOP / override / re-entry on timeline t3
        sid = ok("/api/study/session/start", participant="P02", timeline="t3", record_misty=False)["id"]
        ok("/api/study/milestone", label="Puzzle start")
        wait_for(lambda: study()["cue"]["running"], what="e1 running")
        time.sleep(0.5)
        st = study()  # e2/e3 are due but the runner is busy: never two at once
        assert entry(st, "e1")["status"] == "fired" and entry(st, "e2")["status"] == "pending", st["timeline"]
        ok("/api/study/cue", id="quick")  # manual cue stuck behind the long one
        assert requests.post(base + "/api/behaviour/stop").status_code == 200
        st = study()
        assert st["session"] and st["cue"]["running"] is None and st["timeline"]["state"] == "paused", st
        assert entry(st, "e1")["status"] == "pending" and entry(st, "e1")["interrupted_count"] == 1
        assert [h["cue_id"] for h in st["held"]] == ["quick"] and st["cue"]["queue"] == []
        assert [e["status"] for e in of(sid, "cue_end")] == ["stopped", "stopped"]
        time.sleep(0.4)
        ok("/api/study/timeline", action="resume", mode="continue")
        wait_for(lambda: len(of(sid, "cue_fire", entry_id="e1")) == 2, 3, "e1 rerun")
        assert entry(study(), "e2")["status"] == "pending"
        wait_for(lambda: study()["cue"]["running"], 2, "e1 rerun running")
        requests.post(base + "/api/behaviour/stop")
        assert entry(study(), "e1")["interrupted_count"] == 2
        ok("/api/study/timeline", action="resume", mode="skip")
        st = study()
        assert entry(st, "e1")["status"] == "skipped"
        wait_for(lambda: study()["timeline"]["state"] == "done", 4, "e2+e3 done")
        f2, f3 = of(sid, "cue_fire", entry_id="e2")[0], of(sid, "cue_fire", entry_id="e3")[0]
        end2 = of(sid, "cue_end", fire_id=f2["fire_id"])[0]
        assert f3["seq"] > end2["seq"], "overdue entries must run one after another"
        assert post("/api/study/cue/requeue", held_index=5).status_code == 400
        assert len(ok("/api/study/cue/requeue", all=True)["fire_ids"]) == 1 and study()["held"] == []
        wait_for(lambda: not study()["cue"]["running"] and not study()["cue"]["queue"], 3, "requeued done")
        ok("/api/study/session/end")

        # session 3: pause/resume/delay/skip/jump, drive cap, safety, crash + resume
        sid = ok("/api/study/session/start", participant="P03", timeline="t2", condition="B", record_misty=False)["id"]
        ok("/api/study/milestone", label="Puzzle start")
        near = lambda a, b: abs(a - b) <= 0.2
        time.sleep(0.5)
        st = study()
        assert near(entry(st, "a")["due_in"], 4.5), entry(st, "a")
        ok("/api/study/timeline", action="pause")
        time.sleep(0.6)
        assert near(entry(study(), "a")["due_in"], 4.5)  # frozen while paused
        ok("/api/study/timeline", action="resume")
        assert near(entry(study(), "a")["due_in"], 4.5)
        ok("/api/study/timeline", action="delay", seconds=3)
        assert near(entry(study(), "a")["due_in"], 7.5) and near(entry(study(), "b")["due_in"], 12.5)
        ok("/api/study/timeline", action="skip")
        assert entry(study(), "a")["status"] == "skipped"
        ok("/api/study/timeline", action="jump", entry_id="c")
        st = study()
        assert entry(st, "b")["status"] == "skipped" and entry(st, "c")["status"] == "pending"
        assert post("/api/study/timeline", action="jump", entry_id="a").status_code == 404
        assert [e["entry_id"] for e in of(sid, "timeline", action="skip")] == ["a", "b"]
        # drive cap + safety
        requests.post(base + "/misty/drive/time", json={"LinearVelocity": 80, "AngularVelocity": -90, "TimeMs": 500})
        d = [json.loads(r["body"]) for r in fake_reqs() if r["path"] == "/api/drive/time"][-1]
        assert d["LinearVelocity"] == 20 and d["AngularVelocity"] == -20 and d["TimeMs"] == 500, d
        n_stop = [r["path"] for r in fake_reqs()].count("/api/drive/stop")
        requests.post(fake + "/api/debug/bump", json={"sensor": "FrontLeft", "isContacted": True})
        wait_for(lambda: of(sid, "safety"), 3, "safety event")
        assert of(sid, "safety")[0]["reason"] == "bump"
        assert of(sid, "sensor", sensor="bump", part="front_left", action="press")  # safety path also logs the press
        assert [r["path"] for r in fake_reqs()].count("/api/drive/stop") > n_stop
        requests.post(fake + "/api/debug/bump", json={"sensor": "FrontLeft", "isContacted": False})
        # cue drive step is capped too
        ok("/api/study/cue", id="quick")
        wait_for(lambda: len(of(sid, "cue_end")) >= 1, 3, "quick")
        # crash and resume
        before = study()["session"]["t_puzzle"]
        t_before = time.time()
        if os.name == "nt":
            procs[1].kill()
        else:
            procs[1].send_signal(signal.SIGKILL)
        procs[1].wait()
        procs[1] = start_server()
        wait_up(base + "/api/state")
        st = study()
        assert st["session"] is None and st["resumable"]["id"] == sid and st["resumable"]["participant"] == "P03", st["resumable"]
        assert post("/api/study/session/resume", id="nope").status_code in (400, 404)
        ok("/api/study/session/resume", id=sid)
        st = study()
        assert abs(st["session"]["t_puzzle"] - (before + time.time() - t_before)) < 0.5, (st["session"]["t_puzzle"], before)
        assert st["timeline"]["state"] == "paused" and [e["status"] for e in st["timeline"]["entries"]] == ["skipped", "skipped", "pending"]
        ok("/api/study/session/end")
        ev3 = events(sid)
        assert [e["seq"] for e in ev3] == list(range(1, len(ev3) + 1)) and of(sid, "session_resume") and ev3[-1]["type"] == "session_end"
        assert study()["resumable"] is None
        assert len(requests.get(base + "/api/study/sessions").json()) == 3

        # ---- sensor events: ring outside a session, press/release, flicker, obstacle, face, battery, sensors.csv ----
        dbg = lambda what, **b: requests.post(fake + "/api/debug/" + what, json=b)
        ring = lambda **kw: [e for e in study()["sensor_events"] if all(e.get(k) == v for k, v in kw.items())]
        assert ring(sensor="link", action="online"), "link online missing from ring"
        dbg("bump", sensor="FrontRight", isContacted=True)
        wait_for(lambda: ring(sensor="bump", part="front_right", action="press"), 3, "press in ring")
        assert any(h["part"] == "front_right" for h in study()["held_sensors"])
        dbg("bump", sensor="FrontRight", isContacted=False)
        wait_for(lambda: ring(sensor="bump", part="front_right", action="release"), 3, "release in ring")
        assert not study()["held_sensors"] and len(os.listdir(sessions_dir)) == 3  # nothing on disk outside a session
        sid = ok("/api/study/session/start", participant="P04", record_misty=False)["id"]
        ok("/api/study/milestone", label="Puzzle start")
        first = of(sid, "sensor")  # only the link-state baseline logged at session start
        assert [(e["sensor"], e["action"]) for e in first] == [("link", "online")] and first[0]["detail"] == {"baseline": True}, first
        assert [e["sensor"] for e in study()["sensor_events"]] == ["link"]  # live view: this session only
        sv = lambda **kw: of(sid, "sensor", **kw)
        dbg("touch", sensor="HeadFront", isContacted=True)
        wait_for(lambda: sv(sensor="touch", part="head_front", action="press"), 3, "touch press")
        time.sleep(0.4)
        dbg("touch", sensor="HeadFront", isContacted=False)
        rel = wait_for(lambda: sv(sensor="touch", part="head_front", action="release"), 3, "touch release")[0]
        assert 0.3 < rel["duration_s"] < 0.8, rel
        dbg("bump", sensor="BackLeft", isContacted=True)  # 100 ms flicker = one press
        time.sleep(0.3)
        dbg("bump", sensor="BackLeft", isContacted=False)
        time.sleep(0.1)
        dbg("bump", sensor="BackLeft", isContacted=True)
        time.sleep(0.3)
        dbg("bump", sensor="BackLeft", isContacted=False)
        wait_for(lambda: sv(part="back_left", action="release"), 3, "flicker release")
        assert len(sv(part="back_left", action="press")) == 1 and sv(part="back_left", action="release")[0]["duration_s"] > 0.6
        dbg("tof", distance=0.2)  # obstacle hysteresis: 0.35 m is neither near nor clear
        wait_for(lambda: sv(sensor="obstacle", part="front_center", action="near"), 3, "near")
        dbg("tof", distance=0.35)
        time.sleep(0.5)
        assert not sv(sensor="obstacle", part="front_center", action="clear")
        wait_for(lambda: sv(sensor="obstacle", part="front_center", action="clear"), 10, "clear")
        dbg("face", seen=True)
        seen = wait_for(lambda: sv(sensor="face", action="seen"), 3, "face seen")[0]
        assert "bearing" in seen["detail"] and "name" not in seen["detail"], seen
        time.sleep(1)
        assert not sv(sensor="face", action="lost")
        dbg("face", seen=False)
        wait_for(lambda: sv(sensor="face", action="lost"), 4, "face lost")
        dbg("battery", percent=20, charging=False)
        wait_for(lambda: sv(sensor="battery", action="low"), 3, "battery low")
        dbg("battery", percent=20, charging=True)
        wait_for(lambda: sv(sensor="battery", action="charging"), 3, "charging")
        dbg("battery", percent=80, charging=False)
        wait_for(lambda: sv(sensor="battery", action="unplugged"), 3, "unplugged")
        ok("/api/study/cue", id="quick")
        wait_for(lambda: of(sid, "cue_end"), 3, "cue end")
        time.sleep(0.3)
        dbg("bump", sensor="FrontRight", isContacted=True)
        wait_for(lambda: sv(part="front_right", action="press"), 3, "press after cue")
        dbg("touch", sensor="Scruff", isContacted=True)  # still held at session end: unclosed row
        wait_for(lambda: sv(part="scruff", action="press"), 3, "scruff press")
        # a behaviour ending on its own is logged but does not STOP the session
        n_stop = len(of(sid, "stop"))
        ok("/api/behaviour/start", name="test")
        time.sleep(0.5)
        os.kill(pid_of_test(), signal.SIGTERM)
        wait_for(lambda: of(sid, "behaviour", name="test", action="exit"), 5, "behaviour exit")
        time.sleep(0.3)
        assert of(sid, "behaviour", name="test", action="start") and not of(sid, "behaviour", action="stop")
        assert len(of(sid, "stop")) == n_stop, of(sid, "stop")
        ok("/api/study/session/end")
        dbg("bump", sensor="FrontRight", isContacted=False)
        dbg("touch", sensor="Scruff", isContacted=False)
        assert len(sv(part="front_right", action="press")) == 1 and not sv(part="front_right", action="release")
        import csv
        with open(os.path.join(sessions_dir, sid, "sensors.csv"), newline="") as f:
            sr = list(csv.DictReader(f))
        assert list(sr[0]) == "sensor part action start_t_puzzle end_t_puzzle duration_s last_cue last_cue_fire_id since_last_cue_end_s during_cue".split()
        fr = next(r for r in sr if r["sensor"] == "bump" and r["part"] == "front_right")
        assert fr["last_cue"] == "Quick" and fr["during_cue"] == "False" and 0.2 < float(fr["since_last_cue_end_s"]) < 3 and fr["end_t_puzzle"] == "", fr
        assert next(r for r in sr if r["part"] == "head_front")["duration_s"] and next(r for r in sr if r["sensor"] == "face")["duration_s"]
        assert next(r for r in sr if r["action"] == "low")["duration_s"] in ("0", "0.0")
        assert requests.get(base + f"/api/study/sessions/{sid}/events.json").json() == events(sid)
        assert requests.get(base + "/api/study/sessions/nope/events.json").status_code == 404
        assert requests.get(base + "/api/study/sessions/..%2f..%2fx/events.json").status_code == 404
        assert len(requests.get(base + "/api/study/sessions").json()) == 4

        # personal vs not personal mode + participant_name substitution
        sid = ok("/api/study/session/start", participant="P07", participant_name="Alex", personal=True, record_misty=False, record_onboard=False)["id"]
        st_p = study()
        assert st_p["session"]["participant_name"] == "Alex" and st_p["session"]["personal"] is True, st_p["session"]
        ok("/api/study/cue", id="help1")
        wait_for(lambda: len(of(sid, "cue_end")) >= 1, 3, "personal help done")
        speaks_p = [json.loads(r["body"])["Text"] for r in fake_reqs() if r["path"] == "/api/tts/speak"]
        assert speaks_p[-1] == "Alex, can you help me?", speaks_p
        ok("/api/study/session/end")

        sid = ok("/api/study/session/start", participant="P08", participant_name="Alex", personal=False, record_misty=False, record_onboard=False)["id"]
        st_np = study()
        assert st_np["session"]["participant_name"] == "Alex" and st_np["session"]["personal"] is False, st_np["session"]
        ok("/api/study/cue", id="help1")
        wait_for(lambda: len(of(sid, "cue_end")) >= 1, 3, "not personal help done")
        speaks_np = [json.loads(r["body"])["Text"] for r in fake_reqs() if r["path"] == "/api/tts/speak"]
        assert speaks_np[-1] == "Can you help me?", speaks_np
        ok("/api/study/session/end")

        # experiment protocol, condition B: greeting with name and compliment, one task completed on a bumper,
        # STOP and resume on the way home, End experiment
        cfg = requests.get(base + "/api/config").json()
        experiment = {"timings": {"task_interval_s": 1, "response_window_s": 1}, "nav": {"drive_speed": 60, "turn_speed": 80},
                      "lines": {"greeting_b_open": "Name?", "greeting_b_ack": "Hi {name}.", "ask_foot_button": "{name}, press.",
                                "thanks": "Thanks, {name}!"}}
        assert requests.put(base + "/api/config", json={**cfg, "experiment": experiment}).status_code == 200
        order = ["foot_button", "head_pat", "letter", "queen_of_hearts"]
        start = dict(participant="P09", personal=True, condition="B", protocol="experiment", idle_variant="sleeping")
        assert post("/api/study/session/start", **start, task_order=order[:3]).status_code == 400  # not all four tasks
        requests.post(fake + "/api/debug/face", json={"seen": True})
        sid = ok("/api/study/session/start", **start, task_order=order)["id"]
        exp = lambda: study()["experiment"]
        in_state = lambda state: lambda: exp()["state"] == state
        cmd = lambda command, **kw: post("/api/experiment/command", command=command, **kw)
        manual_drive = lambda: requests.post(base + "/misty/drive/time", json={"LinearVelocity": 0, "AngularVelocity": 0, "TimeMs": 50})
        home = lambda: requests.get(fake + "/api/debug/pose").json()["result"]
        assert exp()["state"] == "READY" and study()["session"]["record_misty"] is False  # the camera stream is for face tracking
        assert cmd("task_success").status_code == 409
        assert cmd("start").status_code == 200
        wait_for(in_state("AWAITING_NAME"), 30, "Misty asked for the name")
        assert manual_drive().status_code == 409  # locked while she acts
        requests.post(fake + "/api/debug/tof", json={"distance": 0.2})  # participant right in front as she turns 180 deg to leave
        assert cmd("confirm_name", name="Alex", compliment="blue shirt").status_code == 200
        wait_for(in_state("RETURNING"), 10, "turning around to go home")
        time.sleep(0.35)  # still turning in place while front ToF reports 0.2 m
        assert exp()["state"] == "RETURNING", exp()
        requests.post(fake + "/api/debug/tof", json={"distance": 1.0})  # clear floor once she faces away
        wait_for(in_state("IDLE"), 30, "home after the greeting")
        assert math.hypot(home()["x"], home()["y"]) < 0.15, home()
        assert exp()["timer"] is None and study()["session"]["participant_name"] == "Alex"
        assert cmd("start_task_timer").status_code == 200
        wait_for(in_state("TASK_RESPONSE"), 30, "task 1 asked")
        for pressed in (True, False):
            requests.post(fake + "/api/debug/bump", json={"sensor": "FrontLeft", "isContacted": pressed})
            time.sleep(0.2)
        wait_for(in_state("RETURNING"), 10, "going home after task 1")
        assert requests.post(base + "/api/behaviour/stop").status_code == 200  # STOP
        assert exp()["state"] == "PAUSED" and exp()["paused"] == "STOP pressed", exp()
        assert manual_drive().status_code == 200  # the researcher can drive her while paused
        assert cmd("resume").status_code == 200
        wait_for(in_state("IDLE"), 30, "home after task 1")
        assert math.hypot(home()["x"], home()["y"]) < 0.15, home()
        assert exp()["timer"]["kind"] == "interval" and [t["outcome"] for t in exp()["tasks"]] == ["success", None, None, None]
        assert cmd("end").json()["id"] == sid and study()["session"] is None  # End experiment also ends the session
        said = [json.loads(r["body"]).get("text") for r in fake_reqs() if r["path"] == "/api/tts/speak"]
        assert said[-5:] == ["Name?", "Hi Alex.", "I like your blue shirt.", "Alex, press.", "Thanks, Alex!"], said
        rows = list(csv.DictReader(requests.get(base + f"/api/study/sessions/{sid}/tasks.csv").text.splitlines()))
        assert [(r["task"], r["outcome"], r["completion_source"]) for r in rows] == \
            [("greeting", "", ""), ("foot_button", "success", "sensor:bump:front_left")], rows
        assert float(rows[1]["paused_s"]) > 0 and float(rows[1]["response_latency_s"]) < 2, rows[1]

        if HAVE_REC:
            import hashlib, wave
            sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
            def lufs(p):  # integrated loudness via ffmpeg's loudnorm analysis
                t = subprocess.run(["ffmpeg", "-hide_banner", "-i", p, "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                                   capture_output=True, text=True).stderr
                return float(json.loads(t[t.rindex("{"):t.rindex("}") + 1])["input_i"])
            def streams(p):
                with av.open(p) as media:
                    return [stream.type for stream in media.streams]
            def clean(sid):
                assert post(f"/api/study/sessions/{sid}/clean").status_code == 200
                assert post(f"/api/study/sessions/{sid}/clean").status_code == 409  # one at a time
                st = wait_for(lambda: study()["clean"]["state"] in ("done", "error") and study()["clean"], 30, "clean job")
                assert st["state"] == "done" and st["id"] == sid and st["file"] == "misty_clean.mp4" and st["percent"] == 100, st
            # dropouts need a restart: the recorder reads MISTY_RECORD_DROP when it connects
            procs[1].terminate()
            procs[1].wait()
            env["MISTY_RECORD_DROP"] = "0.6"
            procs[1] = start_server()
            wait_up(base + "/api/state")
            # session A: on-robot copy rotating every 2 s, STOP in the middle, meter + dropouts
            sid = ok("/api/study/session/start", participant="P05", record_misty=True)["id"]
            wait_for(lambda: study()["recording"]["onboard"] and study()["recording"]["onboard"]["state"] == "recording", 3, "onboard start")
            n_stop = lambda: [x["path"] for x in fake_reqs()].count("/api/audio/record/stop")
            before = n_stop()
            assert requests.post(base + "/api/behaviour/stop").status_code == 200
            assert study()["recording"]["onboard"]["state"] == "recording" and n_stop() == before, "STOP must not stop the on-robot recording"
            st = wait_for(lambda: study()["audio"] and study()["audio"]["dropouts"] > 0 and study()["audio_levels"] and study(), 10, "audio state")
            assert {"level_db", "peak_db", "dropouts", "rate", "channels"} <= set(st["audio"]) and len(st["audio_levels"][0]) == 3, st["audio"]
            last = st["audio_levels"][-1][0]
            time.sleep(1)
            newer = requests.get(base + f"/api/study?levels_since={last}").json()["audio_levels"]
            assert newer and all(r[0] > last for r in newer), newer
            assert st["session"]["p0_session"] is None and st["session"]["misty_start"]["t_session"] >= 0, st["session"]
            wait_for(lambda: len(study()["recording"]["onboard"]["parts"]) >= 3, 8, "rotation to a third part")
            ok("/api/study/session/end")
            d = os.path.join(sessions_dir, sid)
            assert of(sid, "recording", source="misty", action="dropout"), "dropouts not logged"
            parts = of(sid, "recording", source="onboard", action="start")
            assert len(parts) >= 3 and len(of(sid, "recording", source="onboard", action="stop")) == len(parts)
            downs = of(sid, "recording", source="onboard", action="download")
            assert len(downs) == len(parts) and all(e["ok"] for e in downs), downs
            names = [e["file"] for e in parts]
            deleted = [json.loads(x["body"])["FileName"] for x in fake_reqs() if x["method"] == "DELETE" and x["path"] == "/api/audio"]
            assert set(names) <= set(deleted) and not any(n.startswith("session_") for n in fake_names()), (names, deleted)
            for e in parts:
                w = os.path.join(d, f"misty_onboard_{e['part']}.wav")
                raw = open(w, "rb").read()
                assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE" and len(raw) > 44, w
                with wave.open(w) as wf:
                    assert wf.getframerate() == 16000 and wf.getnchannels() == 1
            assert wave.open(os.path.join(d, "misty_onboard_1.wav")).getnframes() / 16000 > 1.5  # about one rotation long
            files = {f["name"]: f["size"] for f in next(x for x in requests.get(base + "/api/study/sessions").json() if x["id"] == sid)["files"]}
            for n in ("misty.mp4", "misty_voice.m4a", "audio_levels.csv", "misty_onboard_1.wav"):
                assert files[n] == os.path.getsize(os.path.join(d, n)) > 0, (n, files)
            lv = requests.get(base + f"/api/study/sessions/{sid}/audio_levels.json").json()
            assert len(lv) > 4 and all(len(r) == 3 for r in lv) and lv[0][0] < lv[-1][0], lv[:3]
            assert requests.get(base + "/api/study/sessions/nope/audio_levels.json").status_code == 404
            assert requests.get(base + f"/api/study/sessions/{sid}/misty_voice.m4a").status_code == 200
            assert requests.get(base + f"/api/study/sessions/{sid}/misty_clean.mp4").status_code == 404
            # clean A (from the on-robot copy); the original must not change
            h0 = sha(os.path.join(d, "misty.mp4"))
            # raw video downloads intact (streamed in chunks)
            dl = requests.get(base + f"/api/study/sessions/{sid}/misty.mp4")
            assert dl.status_code == 200 and hashlib.sha256(dl.content).hexdigest() == h0
            assert requests.get(base + f"/api/study/sessions/{sid}/other.mp4").status_code == 404
            clean(sid)
            assert sha(os.path.join(d, "misty.mp4")) == h0, "misty.mp4 was modified"
            cf = os.path.join(d, "misty_clean.mp4")
            assert sorted(streams(cf)) == ["audio", "video"], streams(cf)
            la = lufs(cf)
            assert abs(la + 16) <= 2, la
            assert any(f["name"] == "misty_clean.mp4" for f in next(x for x in requests.get(base + "/api/study/sessions").json() if x["id"] == sid)["files"])
            # session B without the on-robot copy: cleans the stream audio
            sid = ok("/api/study/session/start", participant="P06", record_misty=True, record_onboard=False)["id"]
            assert study()["recording"]["onboard"] is None
            wait_for(lambda: study()["audio_levels"], 8, "levels")
            time.sleep(3)
            ok("/api/study/session/end")
            d = os.path.join(sessions_dir, sid)
            assert not any(f.startswith("misty_onboard") for f in os.listdir(d))
            h0 = sha(os.path.join(d, "misty.mp4"))
            clean(sid)
            lb = lufs(os.path.join(d, "misty_clean.mp4"))
            assert sha(os.path.join(d, "misty.mp4")) == h0 and abs(lb + 16) <= 2 and sorted(streams(os.path.join(d, "misty_clean.mp4"))) == ["audio", "video"], lb
            print(f"clean LUFS: onboard source {la:.1f}, stream source {lb:.1f}")
        print("ok")
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            p.wait()
        tmp.cleanup()

if __name__ == "__main__":
    main()
