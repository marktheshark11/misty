"""Stub Misty robot for testing the control panel without hardware."""
import array
import ast
import base64
import hashlib
import json
import math
import random
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

JPEG_B64 = "/9j/4AAQSkZJRgABAQAASABIAAD/4QBMRXhpZgAATU0AKgAAAAgAAYdpAAQAAAABAAAAGgAAAAAAA6ABAAMAAAABAAEAAKACAAQAAAABAAAACKADAAQAAAABAAAACAAAAAD/7QA4UGhvdG9zaG9wIDMuMAA4QklNBAQAAAAAAAA4QklNBCUAAAAAABDUHYzZjwCyBOmACZjs+EJ+/8AAEQgACAAIAwEiAAIRAQMRAf/EAB8AAAEFAQEBAQEBAAAAAAAAAAABAgMEBQYHCAkKC//EALUQAAIBAwMCBAMFBQQEAAABfQECAwAEEQUSITFBBhNRYQcicRQygZGhCCNCscEVUtHwJDNicoIJChYXGBkaJSYnKCkqNDU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6g4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2drh4uPk5ebn6Onq8fLz9PX29/j5+v/EAB8BAAMBAQEBAQEBAQEAAAAAAAABAgMEBQYHCAkKC//EALURAAIBAgQEAwQHBQQEAAECdwABAgMRBAUhMQYSQVEHYXETIjKBCBRCkaGxwQkjM1LwFWJy0QoWJDThJfEXGBkaJicoKSo1Njc4OTpDREVGR0hJSlNUVVZXWFlaY2RlZmdoaWpzdHV2d3h5eoKDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uLj5OXm5+jp6vLz9PX29/j5+v/bAEMAAgICAgICAwICAwUDAwMFBgUFBQUGCAYGBgYGCAoICAgICAgKCgoKCgoKCgwMDAwMDA4ODg4ODw8PDw8PDw8PD//bAEMBAgICBAQEBwQEBxALCQsQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEP/dAAQAAf/aAAwDAQACEQMRAD8AKKKKAP/Z"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
requests_seen = []
FAIL = set()  # paths that return 500 (--fail)
state = {"down": False, "head": {"Pitch": 0, "Yaw": 0, "Roll": 0}, "arms": {"ala": 90, "ara": 90},
         "touch": {}, "bump": {}, "tof": {}, "tof_force": (0, 0), "t0": time.time(), "tts": [],
         "face": False, "battery": None}
conns, conns_lock = set(), threading.Lock()
TOF = ["FrontLeft", "FrontCenter", "FrontRight", "Back"]
TOUCH = ["Chin", "HeadFront", "HeadLeft", "HeadRight", "HeadBack", "Scruff"]
BUMP = ["FrontLeft", "FrontRight", "BackLeft", "BackRight"]

# Simulated driving: the pose follows the last drive command, and the IMU, wheel encoders and face events report it.
FULL_SPEED_M_S, FULL_TURN_DEG_S = 2.0, 200.0   # what 100 % linear and angular velocity mean here
WHEEL_OFFSET_MM = 100                           # half the distance between the wheels
PARTICIPANT = (3.0, 0.0)                        # where the face is, in metres from the start pose
CAMERA_HALF_VIEW_DEG = 35
drive = {"x": 0.0, "y": 0.0, "heading": 0.0, "left_mm": 0.0, "right_mm": 0.0,
         "linear": 0.0, "angular": 0.0, "until": math.inf, "at": time.time(), "lock": threading.Lock()}


def advance_pose():
    """Move the simulated robot along its current drive command up to now. Call with drive['lock'] held."""
    now = time.time()
    dt = max(0.0, min(now, drive["until"]) - drive["at"])
    forward = drive["linear"] / 100 * FULL_SPEED_M_S * dt
    turned = drive["angular"] / 100 * FULL_TURN_DEG_S * dt
    mid_heading = math.radians(drive["heading"] + turned / 2)
    arc_mm = math.radians(turned) * WHEEL_OFFSET_MM
    drive["x"] += forward * math.cos(mid_heading)
    drive["y"] += forward * math.sin(mid_heading)
    drive["heading"] += turned
    drive["left_mm"] += forward * 1000 - arc_mm
    drive["right_mm"] += forward * 1000 + arc_mm
    drive["at"] = now
    if now >= drive["until"]:  # a timed drive has run out
        drive.update(linear=0.0, angular=0.0, until=math.inf)


def set_drive(linear, angular, seconds=None):
    with drive["lock"]:
        advance_pose()
        # like the real robot: encoder distances restart at every drive command
        drive.update(linear=linear, angular=angular, until=time.time() + seconds if seconds else math.inf, left_mm=0.0, right_mm=0.0)


def pose():
    with drive["lock"]:
        advance_pose()
        return {k: drive[k] for k in ("x", "y", "heading", "left_mm", "right_mm")}


def face_in_view():
    """The FaceRecognition message for the participant, or nothing when they are outside the camera's view."""
    p = pose()
    dx, dy = PARTICIPANT[0] - p["x"], PARTICIPANT[1] - p["y"]
    off_centre = (math.degrees(math.atan2(dy, dx)) - p["heading"] + 180) % 360 - 180
    if abs(off_centre) > CAMERA_HALF_VIEW_DEG:
        return []
    return [{"personName": "unknown person", "bearing": round(off_centre * 13 / 35, 2), "elevation": 3,
             "distance": round(math.hypot(dx, dy) * 100, 1)}]


def read_ws_frame(rfile):
    """Return (opcode, payload) of one client frame, or None at EOF. shortcut: no fragmentation support."""
    h = rfile.read(2)
    if len(h) < 2:
        return None
    op, n = h[0] & 15, h[1] & 127
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    mask = rfile.read(4) if h[1] & 128 else b"\0\0\0\0"
    data = bytearray(rfile.read(n))
    return op, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def ws_frame(op, payload=b""):
    n = len(payload)
    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"~" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n))
    return head + payload


class WsConn:
    def __init__(self, handler):
        self.h, self.subs, self.lock, self.alive = handler, {}, threading.Lock(), True  # subs: EventName -> [Type, ms, conditions, next_due]

    def send(self, op, payload=b""):
        with self.lock:
            try:
                self.h.wfile.write(ws_frame(op, payload))
                self.h.wfile.flush()
            except OSError:
                self.alive = False

    def emit(self, name, msg, conds=()):
        for c in conds:  # only simple equality conditions, e.g. sensorId == "ahp"
            if c.get("Inequality", "=") in ("=", "==") and c.get("Property") in msg and msg[c["Property"]] != c.get("Value"):
                return
        self.send(1, json.dumps({"eventName": name, "message": msg}).encode())

    def pump(self):
        while self.alive:
            now = time.time()
            for name, sub in list(self.subs.items()):
                if now >= sub[3]:
                    sub[3] = now + max(sub[1], 100) / 1000
                    for msg in sensor_msgs(sub[0]):
                        self.emit(name, msg, sub[2])
            time.sleep(0.02)


def sensor_msgs(typ):
    t = time.time() - state["t0"]
    if typ == "TimeOfFlight":
        out = []
        for i, pos in enumerate(TOF):  # random walk within 0.3-2 m
            d = min(2.0, max(0.3, state["tof"].get(pos, 1.0) + random.uniform(-0.05, 0.05)))
            state["tof"][pos] = d
            if i < 3 and time.time() < state["tof_force"][1]:
                d = state["tof_force"][0]  # /api/debug/tof override
            out.append({"sensorPosition": pos, "distanceInMeters": round(d, 3), "status": 0, "type": "Front" if i < 3 else "Back"})
        return out
    if typ == "TouchSensor":
        return [{"sensorPosition": p, "isContacted": state["touch"].get(p, False)} for p in TOUCH]
    if typ == "BumpSensor":
        return [{"sensorId": p, "sensorPosition": p, "isContacted": state["bump"].get(p, False)} for p in BUMP]
    if typ == "BatteryCharge":
        b = state["battery"] or {"chargePercent": round(max(0.05, 0.78 - t / 36000), 4), "isCharging": False}
        return [{**b, "voltage": 8.1}]
    if typ == "ActuatorPosition":
        h, a = state["head"], state["arms"]
        return [{"sensorId": k, "value": v} for k, v in
                (("ahp", h["Pitch"]), ("ahy", h["Yaw"]), ("ahr", h["Roll"]), ("ala", a["ala"]), ("ara", a["ara"]))]
    if typ == "FaceRecognition" and state["face"]:
        return face_in_view()
    if typ == "IMU":
        return [{"sensorId": "imu", "yaw": round(pose()["heading"] % 360, 2), "pitch": 0.0, "roll": 0.0}]
    if typ == "DriveEncoders":
        p = pose()
        forward = drive["linear"] / 100 * FULL_SPEED_M_S * 1000
        arc = math.radians(drive["angular"] / 100 * FULL_TURN_DEG_S) * WHEEL_OFFSET_MM
        return [{"sensorId": "enc", "leftDistance": round(p["left_mm"], 1), "rightDistance": round(p["right_mm"], 1),
                 "leftVelocity": round(forward - arc, 1), "rightVelocity": round(forward + arc, 1)}]
    return []  # nothing by default


def ws_session(h):
    key = h.headers.get("Sec-WebSocket-Key", "")
    h.send_response(101)
    h.send_header("Upgrade", "websocket")
    h.send_header("Connection", "Upgrade")
    h.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode())
    h.end_headers()
    c = WsConn(h)
    with conns_lock:
        conns.add(c)
    threading.Thread(target=c.pump, daemon=True).start()
    try:
        while (f := read_ws_frame(h.rfile)) is not None:
            op, data = f
            if op == 8:
                c.send(8, data[:2])
                break
            if op == 9:
                c.send(10, data)
            elif op == 1:
                try:
                    m = json.loads(data)
                except ValueError:
                    try:
                        m = ast.literal_eval(data.decode())  # the bundled SDK sends a Python dict literal, as str(dict)
                    except (ValueError, SyntaxError):
                        continue
                name = m.get("EventName") or m.get("Type")
                if m.get("Operation") == "subscribe" and m.get("Type"):
                    c.subs[name] = [m["Type"], m.get("DebounceMs") or 250, m.get("EventConditions") or [], 0]
                    c.send(1, json.dumps({"eventName": name, "message": "Registration Status: API event registered."}).encode())
                elif m.get("Operation") == "unsubscribe":
                    c.subs.pop(name, None)
    except OSError:
        pass
    finally:
        c.alive = False
        with conns_lock:
            conns.discard(c)
        h.close_connection = True


def broadcast(typ, msg):
    with conns_lock:
        targets = list(conns)
    for c in targets:
        for name, sub in list(c.subs.items()):
            if sub[0] == typ:
                c.emit(name, msg, sub[2])


def speak(body):
    body = {k.lower(): v for k, v in body.items()}  # the panel sends "Text", the bundled SDK "text"
    if body.get("flush"):
        for t in state["tts"]:
            t.cancel()
        state["tts"].clear()
    text = str(body.get("text") or "")
    msg = {"isComplete": True}
    if body.get("utteranceid") is not None:
        msg["utteranceId"] = body["utteranceid"]
    t = threading.Timer(max(0.5, 0.06 * len(text)), broadcast, ("TextToSpeechComplete", msg))
    t.daemon = True
    state["tts"].append(t)
    t.start()

RECORDINGS = {}  # on-robot audio: file name -> WAV bytes
REC = {"file": None, "t0": 0.0}


def fake_wav(seconds):
    """16 kHz mono 16-bit WAV: a quiet 200 Hz tone over noise, `seconds` long (built from one repeated second)."""
    one = array.array("h", (int(500 * math.sin(2 * math.pi * 200 * i / 16000) + random.randint(-60, 60)) for i in range(16000)))
    pcm = (one.tobytes() * int(seconds + 1))[: int(seconds * 16000) * 2]
    return b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) \
        + b"data" + struct.pack("<I", len(pcm)) + pcm


ROUTES = {
    "/api/images/list": {"result": [{"name": "e_defaultcontent.jpg"}, {"name": "e_joy.jpg"}, {"name": "e_Sleeping.jpg"},
                                    {"name": "e_ContentLeft.jpg"}, {"name": "e_ContentRight.jpg"}]},
    "/api/audio/list": {"result": [{"name": "s_Joy.wav"}, {"name": "s_Awe.wav"}]},
    "/api/battery": {"result": {"chargePercent": 0.76, "isCharging": False, "voltage": 8.1}},
}


class Handler(BaseHTTPRequestHandler):
    def reply_status(self, code, body):
        self.reply(body, code=code)

    def reply(self, body, ctype="application/json", code=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        url = urlparse(self.path)
        if url.path == "/pubsub" and self.headers.get("Upgrade", "").lower() == "websocket":
            return ws_session(self)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if not url.path.startswith("/api/"):
            return self.reply({"error": "not found"})
        if url.path == "/api/requests":
            return self.reply(requests_seen)
        try:
            data = json.loads(body) if body else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if url.path == "/api/debug/down":
            state["down"] = bool(data.get("down"))
            return self.reply({"result": True})
        if url.path == "/api/debug/tof":
            state["tof_force"] = (float(data.get("distance", 0.2)), time.time() + 3)
            return self.reply({"result": True})
        if url.path == "/api/debug/face":
            state["face"] = bool(data.get("seen"))
            return self.reply({"result": True})
        if url.path == "/api/debug/pose":
            return self.reply({"result": pose()})
        if url.path == "/api/debug/battery":
            pct = float(data.get("percent", 50))
            state["battery"] = {"chargePercent": pct / 100, "isCharging": bool(data.get("charging"))}
            broadcast("BatteryCharge", {**state["battery"], "voltage": 8.1})
            return self.reply({"result": True})
        if state["down"]:
            time.sleep(10)
            return self.reply_status(503, {"error": "service unavailable"})
        if url.path in FAIL:
            return self.reply_status(500, {"error": "forced failure"})
        requests_seen.append({"method": self.command, "path": self.path, "body": body})
        print(self.command, self.path, body, flush=True)
        if url.path == "/api/head":
            state["head"].update({k: data[k] for k in ("Pitch", "Yaw", "Roll") if isinstance(data.get(k), (int, float))})
        elif url.path == "/api/arms/set":
            for k, f in (("ala", "LeftArmPosition"), ("ara", "RightArmPosition")):
                if isinstance(data.get(f), (int, float)):
                    state["arms"][k] = data[f]
        elif url.path == "/api/tts/speak":
            speak(data)
        elif url.path in ("/api/drive", "/api/drive/time"):
            low = {k.lower(): v for k, v in data.items()}
            set_drive(float(low.get("linearvelocity") or 0), float(low.get("angularvelocity") or 0),
                      float(low.get("timems") or 0) / 1000 if url.path.endswith("time") else None)
        elif url.path == "/api/drive/stop":
            set_drive(0.0, 0.0)
        elif url.path in ("/api/debug/touch", "/api/debug/bump"):
            kind = url.path.rsplit("/", 1)[1]
            sensor = str(data.get("sensor"))
            state[kind][sensor] = on = bool(data.get("isContacted"))
            broadcast("TouchSensor" if kind == "touch" else "BumpSensor",
                      {"sensorPosition": sensor, "isContacted": on} | ({"sensorId": sensor} if kind == "bump" else {}))
        if self.command == "GET" and url.path == "/api/cameras/rgb":
            if parse_qs(url.query).get("base64") == ["true"]:
                return self.reply({"result": {"base64": JPEG_B64, "contentType": "image/jpeg"}})
            return self.reply(base64.b64decode(JPEG_B64), "image/jpeg")
        if url.path == "/api/audio/record/start":
            REC.update(file=data.get("FileName"), t0=time.time())
        elif url.path == "/api/audio/record/stop" and REC["file"]:
            RECORDINGS[REC["file"]] = fake_wav(time.time() - REC["t0"])
            REC["file"] = None
        elif url.path == "/api/audio/list":
            return self.reply({"result": ROUTES[url.path]["result"] + [{"name": n} for n in RECORDINGS]})
        elif url.path == "/api/audio" and self.command == "DELETE":
            RECORDINGS.pop(data.get("FileName") or data.get("fileName"), None)
        elif url.path == "/api/audio" and self.command == "GET":
            q = {k.lower(): v[0] for k, v in parse_qs(url.query).items()}
            wav = RECORDINGS.get(q.get("filename"))
            if wav is None:
                return self.reply_status(404, {"error": "no such file"})
            if q.get("base64") == "true":
                return self.reply({"result": {"base64": base64.b64encode(wav).decode(), "contentType": "audio/wav", "name": q["filename"]}})
            return self.reply(wav, "audio/wav")
        if self.command == "GET" and url.path in ROUTES:
            return self.reply(ROUTES[url.path])
        self.reply({"result": True, "status": "Success"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if "--fail" in sys.argv:
        FAIL.update(sys.argv[sys.argv.index("--fail") + 1].split(","))
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8001
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
