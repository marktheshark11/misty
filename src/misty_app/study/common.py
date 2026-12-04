"""Research-session backend: fsynced event log, cue runner, timeline, Misty pubsub, recording glue."""
import base64
import collections
import csv
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

PID = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
DEFAULTS = {"response_codes": [{"key": "1", "label": "Complied"}, {"key": "2", "label": "Answered"},
                               {"key": "3", "label": "Ignored"}, {"key": "4", "label": "Refused"},
                               {"key": "5", "label": "Other"}],
            "milestones": ["Puzzle start", "Progress", "Puzzle done"], "battery_min": 30, "drive_cap": 20}
MOTION = {"arms", "head", "drive"}
FRONT = ("FrontLeft", "FrontCenter", "FrontRight")
SUBS = (("study_tts", "TextToSpeechComplete"), ("study_bump", "BumpSensor"), ("study_tof", "TimeOfFlight"),
        ("study_touch", "TouchSensor"), ("study_face", "FaceRecognition"), ("study_batt", "BatteryCharge"))
ABBR = {"bfl": "front_left", "bfr": "front_right", "bbl": "back_left", "bbr": "back_right"}
FLICKER, FACE_GAP, NEAR, CLEAR = 0.15, 1.5, 0.30, 0.40
SENSOR_COLS = ("sensor part action start_t_puzzle end_t_puzzle duration_s last_cue last_cue_fire_id "
               "since_last_cue_end_s during_cue").split()
EV_COLS = "seq t_wall t_session t_puzzle type name fire_id code label latency_s text detail extra".split()
FILE_TYPES = {".json": "application/json", ".csv": "text/csv; charset=utf-8", ".m4a": "audio/mp4", ".mp4": "video/mp4",
              ".wav": "audio/wav", ".webm": "video/webm"}
SESSION_FILES = re.compile(r"(meta\.json|(events|cues|sensors|tasks)\.csv|audio_levels\.csv|misty_voice\.m4a|misty_clean\.mp4|"
                           r"misty(-\d{6})?\.mp4|misty_onboard_\d+\.wav|laptop(-\d+)?\.webm)\Z")
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"
CUE_COLS = ("fire_id cue source entry_id fired_t_puzzle start_t_puzzle end_t_puzzle duration_s end_status speech_end "
            "mark_label mark_latency_s mark_during_cue marks_count").split()
TASK_COLS = ("participant condition idle_variant order position task triggered_by triggered_t arrived_t arrival_mode ask_end_t "
             "started_t outcome_t outcome completion_source home_t response_latency_s completion_time_s paused_s").split()
TASK_PHASE_COLS = {"triggered": "triggered_t", "arrived": "arrived_t", "ask_end": "ask_end_t", "started": "started_t",
                   "outcome": "outcome_t", "home": "home_t"}



from misty_app.behaviours.lines import format_say
from .errors import HttpError

def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def read_events(d):
    out = []
    try:
        for line in (Path(d) / "events.jsonl").read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass  # torn last line after a crash
    except OSError:
        pass
    return out


def snake(v):
    """'Bump_FrontLeft' / 'FrontLeft' / 'bfl' -> 'front_left'; 'HeadFront' -> 'head_front'."""
    s = re.sub(r"^bump[_ -]?", "", str(v or "").strip(), flags=re.I)
    s = re.sub(r"[^A-Za-z0-9]+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s)).strip("_").lower()
    return ABBR.get(s, s)


def pick(m, *keys):
    low = {k.lower(): v for k, v in m.items()}
    return next((low[k.lower()] for k in keys if k.lower() in low), None)


def write_csv(path, cols, rows):
    """Written to one side and swapped in, so a download in progress never reads a half-written file."""
    tmp = Path(f"{path}.tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


