"""Local control panel backend. Run: python scripts/run_panel.py [--port 8000]."""
import atexit
import collections
import concurrent.futures
import json
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import requests

from misty_app.config import MISTY_IP, REPO_ROOT, UI_DIR, DATA_DIR, knobs_api_payload, save_knobs
from misty_app.study import HttpError, Study
from misty_app.panel.process_manager import ProcessManager, robot_post

ROOT = REPO_ROOT
UI = UI_DIR
DATA = DATA_DIR
DATA.mkdir(parents=True, exist_ok=True)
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
lock = threading.Lock()
cfg_lock = threading.Lock()
log = collections.deque(maxlen=2000)  # (index, line)
counter = 0


def panel_log(line):
    global counter
    with lock:
        log.append((counter, line))
        counter += 1


def running():
    """Name of whatever is driving Misty by itself: a behaviour script or the experiment. Locks manual motion."""
    return pm.running() or study.experiment_busy()


def keep_on_stop(path):
    """STOP must not take the camera away from a session recording or a live experiment."""
    if study.experiment_live():
        return True
    return study.misty_recording() and ("avstreaming" in path or "camera" in path)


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
    return knobs_api_payload(DATA)


pm = ProcessManager(panel_log, keep_on_stop, lambda *a, **kw: study.ev(*a, **kw))
study = Study(DATA, MISTY_IP, robot_post, lambda: load_json("ui_config.json", {}), running, panel_log)
pm.stop_hooks.append(study.stop)
pm.stop_hooks.append(study.pause_experiment)
STREAMED = object()
LAPTOP_CHUNK_MAX = 16_000_000


def shutdown(*_):
    pm.stop()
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
            if n <= LAPTOP_CHUNK_MAX:
                remaining = n
                while remaining:
                    chunk = self.rfile.read(min(remaining, 1 << 20))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            else:
                self.close_connection = True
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
        hand_drive = re.match(r"drive", path) and not pm.running() and study.experiment_drive_ok()
        if re.match(r"(drive|head|arms)", path) and path != "drive/stop" and running() and not hand_drive:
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
            return {"misty_ip": MISTY_IP, "behaviour": running(), "drive_ok": not pm.running() and study.experiment_drive_ok(), "child_pid": pm.child_pid(), "behaviours": BEHAVIOURS,
                    "log": [l for i, l in log if i >= since], "next": counter}

    def api_post_api_behaviour_start(self, q):
        name = self.json_body().get("name")
        if name not in BEHAVIOURS:
            raise HttpError(400, "unknown behaviour")
        if study.blocks_behaviour(name):
            raise HttpError(409, f"{name} uses Misty's camera stream, which the session recording is using; end the session or stop recording first")
        if study.exp:
            raise HttpError(409, "this session runs the experiment protocol; end it before starting a behaviour")
        if not pm.start(name, SCRIPTS.get(name)):
            raise HttpError(409, f"{running()} is already running")
        study.ev("behaviour", name=name, action="start")
        return {"ok": True}

    def api_post_api_behaviour_stop(self, q):
        return pm.stop()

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

    def api_post_api_study_puzzle(self, q):
        return study.puzzle_action(self.json_body().get("action"))

    def api_post_api_study_note(self, q):
        return study.note(self.json_body().get("text"))

    def api_post_api_study_cue(self, q):
        b = self.json_body()
        return study.fire(b.get("id"), b.get("mode") or "queue")

    def api_post_api_study_cue_repeat(self, q):
        return study.repeat_last_cue()

    def api_post_api_study_say(self, q):
        return study.say_text(self.json_body().get("text"))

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

    def api_post_api_experiment_command(self, q):
        return study.experiment_command(self.json_body())

    def api_get_api_experiment_config(self, q):
        return study.experiment_config_report()

    def api_get_api_knobs(self, q):
        return knobs_response()

    def api_put_api_knobs(self, q):
        try:
            return save_knobs(DATA, self.json_body().get("values"))
        except ValueError as error:
            raise HttpError(400, str(error))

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
            from misty_app.robot.camera import Camera
            from misty_app.robot.connection import MistyClient
            from misty_app.perception.vision_llm import describe_image
            return {"text": describe_image(Camera(MistyClient(MISTY_IP, Robot(MISTY_IP))).take_jpeg())}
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


def main():
    global PORT
    PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8000
    print(f"Control panel on http://127.0.0.1:{PORT} (Misty at {MISTY_IP})", flush=True)
    atexit.register(lambda: pm.running() and pm.stop())
    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), shutdown)
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        shutdown()

if __name__ == "__main__":
    main()
