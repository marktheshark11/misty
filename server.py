"""Local control panel backend for Misty. Run: python server.py [--port 8000]"""
import ast
import atexit
import collections
import concurrent.futures
import json
import os
import re
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

from settings import MISTY_IP
from study import HttpError, Study

ROOT = Path(__file__).resolve().parent
UI = ROOT / "ui"
DATA = Path(os.getenv("MISTY_UI_DATA_DIR") or ROOT)
BEHAVIOURS = ["main", "main_remote", "approach_face", "head_check"]
SCRIPTS = {}  # test-only override: name -> script path
if os.getenv("MISTY_UI_TEST_BEHAVIOUR"):
    BEHAVIOURS.append("test")
    SCRIPTS["test"] = os.environ["MISTY_UI_TEST_BEHAVIOUR"]
MAX_BODY = 1_000_000
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".jpg": "image/jpeg"}
PORT = 8000  # set in main; the Host/Origin guard only accepts this port
STOP_HOOKS = []  # no-arg callables run on every stop (e.g. a study module stopping its cue/timeline/recording)
CLEANUP = ["faces/detection/stop", "avstreaming/stop", "services/avstreaming/disable", "services/camera/enable"]  # give Misty her camera back
HEAD_REST = {"pitch": -15, "roll": 0, "yaw": 0, "velocity": 40, "units": "degrees"}

lock = threading.Lock()
cfg_lock = threading.Lock()
proc = None  # (name, Popen)
log = collections.deque(maxlen=2000)  # (index, line)
counter = 0


def panel_log(line):
    global counter
    with lock:
        log.append((counter, line))
        counter += 1


def read_pump(p):
    for line in p.stdout:
        panel_log(line.rstrip("\n"))


def running():
    """Name of the live behaviour. Only stop_behaviour/watch clear `proc`, so cleanup runs exactly once."""
    return proc[0] if proc and proc[1].poll() is None else None


def knobs_defaults():
    """Parse `NAME = literal  # comment` lines from approach_face.py's knob block."""
    src = (ROOT / "approach_face.py").read_text()
    block = src.split("# --- Calibration", 1)[1].split("\ndef ", 1)[0]
    out = []
    for line in block.splitlines():
        m = re.match(r"([A-Z][A-Z0-9_]*) = (.*?)(?:\s+# (.*))?$", line)
        if m:
            v = ast.literal_eval(m[2])
            out.append((m[1], list(v) if isinstance(v, tuple) else v, m[3] or ""))
    return out


def load_json(name, default):
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return default


def save_json(name, obj):
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2))
    os.replace(tmp, DATA / name)


def knobs_response():
    over = load_json("knobs.json", {})
    return {"knobs": [{"name": n, "default": d, "value": over.get(n, d), "help": h}
                      for n, d, h in knobs_defaults()]}


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def robot_post(path, body=None):
    try:
        r = requests.post(f"http://{MISTY_IP}/api/{path}", json=body, timeout=1.5)
        return "ok" if r.ok else f"HTTP {r.status_code}"
    except requests.RequestException as e:
        return str(e)


def kill_group(p):
    """SIGINT the child's process group, SIGKILL it after 5 s."""
    if os.name == "nt":
        p.terminate()
    else:
        try:
            os.killpg(p.pid, signal.SIGINT)
        except ProcessLookupError:
            pass
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            p.kill()
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        p.wait()


def stop_behaviour(user=True):
    """Make the robot safe. drive/stop goes out first, before we wait on the child.
    user=False is the cleanup after a behaviour exits on its own: robot only, the study session keeps running."""
    global proc
    with lock:
        cur, proc = proc, None  # claim: whoever clears `proc` owns the cleanup
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=12)
    jobs = {"drive/stop": ex.submit(robot_post, "drive/stop")}
    for i, hook in enumerate(STOP_HOOKS if user else ()):
        jobs[f"hook:{getattr(hook, '__name__', i)}"] = ex.submit(lambda h=hook: h() or "ok")
    if cur:
        kill_group(cur[1])
    for path in CLEANUP:
        if study.misty_recording() and ("avstreaming" in path or "camera" in path):
            continue  # would kill the session recording
        jobs[path] = ex.submit(robot_post, path)
    if cur:
        jobs["head"] = ex.submit(robot_post, "head", HEAD_REST)
    results = {}
    for k, f in jobs.items():
        try:
            results[k] = f.result(timeout=5)
        except concurrent.futures.TimeoutError:
            results[k] = "timeout"
        except Exception as e:
            results[k] = str(e) or type(e).__name__
    ex.shutdown(wait=False)
    if cur and user:
        study.ev("behaviour", name=cur[0], action="stop")
    return {"ok": results["drive/stop"] == "ok", "stopped": cur[0] if cur else None, "results": results}


def watch(name, p):
    """Clean up once if the child ends on its own (stop_behaviour has already cleared `proc` otherwise)."""
    code = p.wait()
    with lock:
        mine = bool(proc) and proc[1] is p
    if mine:
        study.ev("behaviour", name=name, action="exit", code=code)
        stop_behaviour(user=False)
        panel_log(f"[panel] {name} exited with code {code}; cleaned up")


study = Study(DATA, MISTY_IP, robot_post, lambda: load_json("ui_config.json", {}), running, panel_log)
STOP_HOOKS.append(study.stop)
STREAMED = object()
LAPTOP_CHUNK_MAX = 16_000_000


def shutdown(*_):
    stop_behaviour()
    sys.exit(0)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body(self, limit=MAX_BODY):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise HttpError(413, "body too large")
        return self.rfile.read(n)

    def json_body(self):
        try:
            return json.loads(self.body() or b"{}")
        except ValueError:
            raise HttpError(400, "invalid JSON")

    def guard(self, path):
        """Block other web pages / DNS rebinding from driving the robot."""
        origin = self.headers.get("Origin")
        ok = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
        if self.headers.get("Host") not in ok or (origin is not None and origin not in {"http://" + h for h in ok}):
            raise HttpError(403, "forbidden")

    def handle_any(self):
        url = urlparse(self.path)
        path = url.path
        try:
            self.guard(path)
            if path.startswith("/misty/"):
                return self.proxy(path[len("/misty/"):], url.query)
            if self.command == "GET" and (path == "/" or path.startswith("/ui/")):
                return self.static("index.html" if path == "/" else path[len("/ui/"):])
            route = getattr(self, "api_" + self.command.lower() + "_" + path.strip("/").replace("/", "_"), None)
            res = route(parse_qs(url.query)) if route else self.dynamic(path)
            if res is not STREAMED:
                self.send(200, *res) if isinstance(res, tuple) else self.send(200, res)
        except (BrokenPipeError, ConnectionResetError):
            pass  # browser gave up on the request
        except HttpError as e:
            self.reply_error(e.status, e.message, e.extra)
        except Exception as e:  # unexpected: report as JSON, keep serving
            self.reply_error(500, str(e))

    def dynamic(self, path):
        """Study routes with a variable path segment."""
        p, get = path.strip("/").split("/"), self.command == "GET"
        if p[:3] == ["api", "study", "timelines"] and len(p) == 4 and self.command in ("GET", "PUT"):
            return study.get_timeline(p[3]) if get else study.put_timeline(p[3], self.json_body())
        if p[:3] == ["api", "study", "sessions"] and len(p) == 5 and p[4] == "clean" and self.command == "POST":
            self.body()
            return study.start_clean(p[3])
        if p[:3] == ["api", "study", "sessions"] and len(p) == 5 and get:
            if p[4] in ("events.json", "audio_levels.json"):
                return study.session_events(p[3]) if p[4] == "events.json" else study.session_levels(p[3])
            fpath, ctype = study.session_file(p[3], p[4])
            with open(fpath, "rb") as f:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
                self.send_header("Content-Disposition", f'attachment; filename="{p[3]}_{p[4]}"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while chunk := f.read(1 << 20):
                    self.wfile.write(chunk)
            return STREAMED
        if path == "/api/study/preview.mjpg" and get and study.misty_recording():
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            for chunk in study._recorder.mjpeg_frames():
                self.wfile.write(chunk)
            return STREAMED
        raise HttpError(404, "not found")

    def reply_error(self, status, message, extra=None):
        try:
            self.send(status, {"error": message, **(extra or {})})
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def static(self, rel):
        f = (UI / rel).resolve()
        if not f.is_relative_to(UI.resolve()) or not f.is_file():
            raise HttpError(404, "not found")
        self.send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))

    def proxy(self, path, query):
        data = self.body()
        if re.match(r"(drive|head|arms)", path) and path != "drive/stop" and running():
            raise HttpError(409, f"locked: {running()} is running (only STOP / drive/stop is allowed)")
        data = study.proxy_filter(path, data)
        headers = {"Content-Type": self.headers["Content-Type"]} if self.headers.get("Content-Type") else {}
        try:
            r = requests.request(self.command, f"http://{MISTY_IP}/api/{path}" + (f"?{query}" if query else ""),
                                 data=data or None, headers=headers, timeout=(2, 5))  # (connect, read)
        except requests.RequestException as e:
            raise HttpError(502, str(e))
        self.send(r.status_code, r.content, r.headers.get("Content-Type", "application/octet-stream"))

    def api_get_api_state(self, q):
        since = int(q.get("since", ["0"])[0] or 0)
        with lock:
            return {"misty_ip": MISTY_IP, "behaviour": running(), "behaviours": BEHAVIOURS,
                    "log": [l for i, l in log if i >= since], "next": counter}

    def api_post_api_behaviour_start(self, q):
        global proc
        name = self.json_body().get("name")
        if name not in BEHAVIOURS:
            raise HttpError(400, "unknown behaviour")
        if study.blocks_behaviour(name):
            raise HttpError(409, f"{name} uses Misty's camera stream, which the session recording is using; end the session or stop recording first")
        with lock:
            if running():
                raise HttpError(409, f"{running()} is already running")
            script = SCRIPTS.get(name, f"{name}.py")
            p = subprocess.Popen([sys.executable, "-u", script], cwd=ROOT, text=True, start_new_session=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            proc = (name, p)
        study.ev("behaviour", name=name, action="start")
        threading.Thread(target=read_pump, args=(p,), daemon=True).start()
        threading.Thread(target=watch, args=(name, p), daemon=True).start()
        return {"ok": True}

    def api_post_api_behaviour_stop(self, q):
        return stop_behaviour()

    def api_get_api_study(self, q):
        try:
            since = float(q["levels_since"][0])
        except (KeyError, ValueError):
            since = None
        return study.state(since)

    def api_post_api_study_session_start(self, q):
        return study.start_session(self.json_body())

    def api_post_api_study_session_resume(self, q):
        return study.resume_session(self.json_body().get("id"))

    def api_post_api_study_session_end(self, q):
        return study.end_session()

    def api_post_api_study_milestone(self, q):
        return study.milestone(self.json_body().get("label"))

    def api_post_api_study_note(self, q):
        return study.note(self.json_body().get("text"))

    def api_post_api_study_cue(self, q):
        b = self.json_body()
        return study.fire(b.get("id"), b.get("mode") or "queue")

    def api_post_api_study_cue_cancel(self, q):
        return study.cancel_cue()

    def api_post_api_study_cue_requeue(self, q):
        return study.requeue(self.json_body())

    def api_post_api_study_timeline(self, q):
        return study.timeline_action(self.json_body())

    def api_post_api_study_mark(self, q):
        return study.mark(self.json_body().get("code"))

    def api_post_api_study_mark_undo(self, q):
        seq = self.json_body().get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            raise HttpError(400, "seq must be an integer")
        return study.mark_undo(seq)

    def api_get_api_study_timelines(self, q):
        return study.timelines()

    def api_get_api_study_sessions(self, q):
        return study.sessions()

    def api_post_api_study_preflight(self, q):
        return study.preflight(self.json_body())

    def api_post_api_study_laptop_chunk(self, q):
        try:
            seq = int(q["seq"][0])
        except (KeyError, ValueError):
            raise HttpError(400, "seq query parameter required")
        return study.chunk(seq, self.body(LAPTOP_CHUNK_MAX), q.get("rec", [""])[0])

    def api_get_api_knobs(self, q):
        return knobs_response()

    def api_put_api_knobs(self, q):
        values = self.json_body().get("values")
        if not isinstance(values, dict):
            raise HttpError(400, "values must be an object")
        defaults = {n: d for n, d, _ in knobs_defaults()}
        for n, v in values.items():
            if n not in defaults:
                raise HttpError(400, f"unknown knob {n}")
            d = defaults[n]
            ok = (isinstance(v, list) and len(v) == len(d) and all(map(is_num, v))) if isinstance(d, list) else is_num(v)
            if not ok:
                raise HttpError(400, f"invalid value for {n}")
        save_json("knobs.json", values)
        return knobs_response()

    def api_get_api_config(self, q):
        return {"version": 0, **load_json("ui_config.json", {})}

    def api_put_api_config(self, q):
        cfg = self.json_body()
        if not isinstance(cfg, dict):
            raise HttpError(400, "config must be an object")
        if not isinstance(cfg.get("version"), int) or isinstance(cfg["version"], bool):
            raise HttpError(400, "config must include the integer version it was based on")
        with cfg_lock:
            cur = self.api_get_api_config(q)
            if cfg["version"] != cur["version"]:
                raise HttpError(409, "config changed elsewhere", config=cur)
            cfg["version"] += 1
            save_json("ui_config.json", cfg)
        return {"ok": True, "version": cfg["version"]}

    def api_post_api_describe(self, q):
        def work():
            from mistyPy.Robot import Robot
            import misty_camera
            import ollama_client
            return {"text": ollama_client.describe_image(misty_camera.take_picture(Robot(MISTY_IP)))}
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            return ex.submit(work).result(timeout=20)
        except concurrent.futures.TimeoutError:
            raise HttpError(504, "describe timed out after 20 s")
        except Exception as e:
            raise HttpError(502, str(e))
        finally:
            ex.shutdown(wait=False)

    def log_message(self, *args):
        pass

    def log_error(self, fmt, *args):
        print("error:", fmt % args, file=sys.stderr)


if __name__ == "__main__":
    PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8000
    print(f"Control panel on http://127.0.0.1:{PORT} (Misty at {MISTY_IP})", flush=True)
    atexit.register(lambda: proc and stop_behaviour())
    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), shutdown)
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        shutdown()
