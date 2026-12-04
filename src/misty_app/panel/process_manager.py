"""Launch, observe and safely stop autonomous behaviour processes."""
import concurrent.futures
import os
import signal
import subprocess
import sys
import threading
import requests
from misty_app.config import MISTY_IP, REPO_ROOT, SCRIPTS_DIR

BEHAVIOUR_SCRIPTS = {"main": SCRIPTS_DIR / "run_onboard.py", "main_remote": SCRIPTS_DIR / "run_remote.py",
                     "approach_face": SCRIPTS_DIR / "run_approach_only.py", "head_check": SCRIPTS_DIR / "check_head.py"}
CLEANUP = ["faces/detection/stop", "avstreaming/stop", "services/avstreaming/disable", "services/camera/enable"]
HEAD_REST = {"pitch": -15, "roll": 0, "yaw": 0, "velocity": 40, "units": "degrees"}

def robot_post(path, body=None):
    try:
        r = requests.post(f"http://{MISTY_IP}/api/{path}", json=body, timeout=1.5)
        return "ok" if r.ok else f"HTTP {r.status_code}"
    except requests.RequestException as error:
        return str(error)

def kill_group(p):
    if os.name == "nt":
        p.terminate()
    else:
        try: os.killpg(p.pid, signal.SIGINT)
        except ProcessLookupError: pass
    try: p.wait(5)
    except subprocess.TimeoutExpired:
        if os.name == "nt": p.kill()
        else:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        p.wait()

class ProcessManager:
    def __init__(self, panel_log, keep_on_stop, on_event):
        """`keep_on_stop(path)` is True for a clean-up call that something in the panel still needs skipped."""
        self.panel_log, self.keep_on_stop, self.on_event = panel_log, keep_on_stop, on_event
        self.lock = threading.Lock()
        self.proc = None
        self.stop_hooks = []

    def running(self):
        return self.proc[0] if self.proc and self.proc[1].poll() is None else None

    def child_pid(self):
        return self.proc[1].pid if self.proc and self.proc[1].poll() is None else None

    def start(self, name, test_script=None):
        with self.lock:
            if self.running():
                return False
            script = test_script if name == "test" else BEHAVIOUR_SCRIPTS[name]
            env = dict(os.environ)
            env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + str(REPO_ROOT / "misty-python-sdk") + os.pathsep + env.get("PYTHONPATH", "")
            p = subprocess.Popen([sys.executable, "-u", str(script)], cwd=REPO_ROOT, env=env, text=True, start_new_session=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.proc = name, p
        threading.Thread(target=self._pump, args=(p,), daemon=True).start()
        threading.Thread(target=self._watch, args=(name, p), daemon=True).start()
        return True

    def _pump(self, p):
        for line in p.stdout:
            self.panel_log(line.rstrip("\n"))

    def _watch(self, name, p):
        code = p.wait()
        with self.lock:
            mine = bool(self.proc) and self.proc[1] is p
        if mine:
            self.on_event("behaviour", name=name, action="exit", code=code)
            self.stop(user=False)
            self.panel_log(f"[panel] {name} exited with code {code}; cleaned up")

    def stop(self, user=True):
        with self.lock:
            cur, self.proc = self.proc, None
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=12)
        jobs = {"drive/stop": ex.submit(robot_post, "drive/stop")}
        for i, hook in enumerate(self.stop_hooks if user else ()):
            jobs[f"hook:{getattr(hook, '__name__', i)}"] = ex.submit(lambda h=hook: h() or "ok")
        if cur: kill_group(cur[1])
        for path in CLEANUP:
            if self.keep_on_stop(path):
                continue
            jobs[path] = ex.submit(robot_post, path)
        if cur: jobs["head"] = ex.submit(robot_post, "head", HEAD_REST)
        results = {}
        for key, job in jobs.items():
            try: results[key] = job.result(timeout=5)
            except concurrent.futures.TimeoutError: results[key] = "timeout"
            except Exception as error: results[key] = str(error) or type(error).__name__
        ex.shutdown(wait=False)
        if cur and user: self.on_event("behaviour", name=cur[0], action="stop")
        return {"ok": results["drive/stop"] == "ok", "stopped": cur[0] if cur else None, "results": results}
