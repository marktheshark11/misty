"""Environment settings, data paths, and validated approach calibration."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = REPO_ROOT / "ui"
SCRIPTS_DIR = REPO_ROOT / "scripts"
DATA_DIR = Path(os.getenv("MISTY_UI_DATA_DIR") or REPO_ROOT / "var")
MODELS_DIR = Path(os.getenv("MISTY_MODELS_DIR") or DATA_DIR / "models")
RECENT_IMAGES_DIR = DATA_DIR / "recent_images"
MISTY_IP = os.getenv("MISTY_IP", "192.168.1.237")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5vl:3b")

def misty_host(misty_ip: str) -> str:
    return misty_ip.rsplit(":", 1)[0] if ":" in misty_ip and not misty_ip.startswith("[") else misty_ip

@dataclass(frozen=True)
class StreamConfig:
    port: int = int(os.getenv("MISTY_STREAM_PORT", "1936"))
    width: int = int(os.getenv("MISTY_STREAM_WIDTH", "640"))
    height: int = int(os.getenv("MISTY_STREAM_HEIGHT", "480"))
    fps: int = int(os.getenv("MISTY_STREAM_FPS", "24"))
    bitrate: int = int(os.getenv("MISTY_STREAM_BITRATE", "1500000"))
    transport: str = os.getenv("MISTY_STREAM_TRANSPORT", "tcp").lower()
    rotate: str = os.getenv("MISTY_STREAM_ROTATE", "auto").lower()
    camera_fov: float = float(os.getenv("MISTY_CAMERA_FOV", "70"))

    def __post_init__(self):
        if self.transport not in ("tcp", "udp"):
            raise ValueError("MISTY_STREAM_TRANSPORT must be tcp or udp")
        if self.rotate not in ("auto", "0", "90", "180", "270"):
            raise ValueError("MISTY_STREAM_ROTATE must be auto, 0, 90, 180 or 270")

# Name, default, operator help. Keep order and value types stable for /api/knobs.
KNOB_DEFINITIONS = (
    ("BACKUP_DISTANCE", 1.0, ""), ("STOP_DISTANCE", 1.5, ""),
    ("SLOW_DISTANCE", 2.0, ""), ("MAX_ESTIMATE", 5.0, ""),
    ("FACE_DISTANCE_SCALE", 0.01, ""), ("DISTANCE_SMOOTHING", 0.3, ""),
    ("DISTANCE_STALE_AFTER", 1.0, ""), ("MAX_SPEED", 25, ""),
    ("MIN_SPEED", 15, ""), ("BACKUP_SPEED", 10, ""),
    ("TURN_GAIN", 2.5, ""), ("MAX_TURN", 30, ""),
    ("BEARING_SIGN", 1, "flip to -1 if Misty turns away from the face"),
    ("PITCH_GAIN", 0.4, ""),
    ("ELEVATION_SIGN", 1, "flip to -1 if the head tilts away from the face"),
    ("PITCH_LIMITS", (-40, 25), ""),
    ("FACE_LOST_AFTER", 1.0, "stop the wheels after this long without a face event"),
    ("DISTANCE_LOG_EVERY", 2.0, ""), ("LOOP_PERIOD", 0.15, ""),
)

@dataclass(frozen=True)
class ApproachConfig:
    BACKUP_DISTANCE: float = 1.0
    STOP_DISTANCE: float = 1.5
    SLOW_DISTANCE: float = 2.0
    MAX_ESTIMATE: float = 5.0
    FACE_DISTANCE_SCALE: float = 0.01
    DISTANCE_SMOOTHING: float = 0.3
    DISTANCE_STALE_AFTER: float = 1.0
    MAX_SPEED: float = 25
    MIN_SPEED: float = 15
    BACKUP_SPEED: float = 10
    TURN_GAIN: float = 2.5
    MAX_TURN: float = 30
    BEARING_SIGN: float = 1
    PITCH_GAIN: float = 0.4
    ELEVATION_SIGN: float = 1
    PITCH_LIMITS: tuple[float, float] = (-40, 25)
    FACE_LOST_AFTER: float = 1.0
    DISTANCE_LOG_EVERY: float = 2.0
    LOOP_PERIOD: float = 0.15

def _read_overrides(data_dir: Path) -> dict:
    try:
        value = json.loads((Path(data_dir) / "knobs.json").read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}

def _valid(name: str, value) -> bool:
    defaults = {n: d for n, d, _ in KNOB_DEFINITIONS}
    if name not in defaults:
        return False
    default = defaults[name]
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    return (isinstance(value, list) and len(value) == len(default) and all(map(number, value))) if isinstance(default, tuple) else number(value)

def load_knobs(data_dir: Path = DATA_DIR) -> ApproachConfig:
    values = {n: d for n, d, _ in KNOB_DEFINITIONS}
    values.update({n: tuple(v) if n == "PITCH_LIMITS" else v for n, v in _read_overrides(data_dir).items() if _valid(n, v)})
    return ApproachConfig(**values)

def knobs_api_payload(data_dir: Path = DATA_DIR) -> dict:
    cfg = load_knobs(data_dir)
    return {"knobs": [{"name": n, "default": list(d) if isinstance(d, tuple) else d,
                        "value": list(getattr(cfg, n)) if isinstance(d, tuple) else getattr(cfg, n),
                        "help": help_text} for n, d, help_text in KNOB_DEFINITIONS]}

def save_knobs(data_dir: Path, values: dict) -> dict:
    if not isinstance(values, dict):
        raise ValueError("values must be an object")
    for name, value in values.items():
        if name not in {n for n, _, _ in KNOB_DEFINITIONS}:
            raise ValueError(f"unknown knob {name}")
        if not _valid(name, value):
            raise ValueError(f"invalid value for {name}")
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_dir / "knobs.json.tmp"
    tmp.write_text(json.dumps(values, indent=2))
    os.replace(tmp, data_dir / "knobs.json")
    return knobs_api_payload(data_dir)
