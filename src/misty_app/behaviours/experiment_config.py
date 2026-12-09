"""What the experiment says and does, as data: timings, lines, tasks and task orders.

The `experiment` section of `ui_config.json` overrides `DEFAULTS` key by key.
`{name}` in a line is the participant's name: spoken in condition B, dropped in A.
"""
import copy
import re
from dataclasses import dataclass

from .idle import IdleConfig
from .navigator import NavConfig

COMPLETIONS = ("bump", "head_touch", "manual")
STANDARD_INTERVAL_S, STANDARD_WINDOW_S = 180, 30

DEFAULTS = {
    "timings": {"task_interval_s": STANDARD_INTERVAL_S, "response_window_s": STANDARD_WINDOW_S, "find_timeout_s": 20},
    "greeting_wave": True,
    "off_duty_eyes": "e_Sleeping.jpg",
    "idle": {
        "sleeping_sounds": ["s_SleepySnore.wav"],
        "sleeping_eyes": "e_Sleeping.jpg",
        "sound_volume": 20,
    },
    # How close she stops, measured camera to face (mostly height for a seated person). Only the experiment uses these.
    "approach": {"stop_distance_m": 0.8, "backup_distance_m": 0.5},
    "nav": {"drive_speed": 28, "turn_speed": 28, "lead_speed_scale": 0.75, "turn_sign": 1, "reverse": True},
    "lines": {
        "greeting_a": "Hi! I'm Misty, nice to meet you. I will be over in the corner doing my own tasks while you work.",
        "greeting_b_open": "Hi! I'm Misty. What's your name?",
        "greeting_b_ack": "Nice to meet you, {name}. I will be over in the corner doing my own tasks while you work.",
        "compliment": "I like your {detail}.",
        "ask_foot_button": "Excuse me, {name}. I need some help. Could you press the button on my foot?",
        "ask_head_pat": "Excuse me, {name}. I need your help. Could you follow me back to my work spot and pat my head there?",
        "repeat_head_pat": "Can you pet my head?",
        "ask_letter": "Excuse me, {name}. Could you tell me the 15th letter of the alphabet?",
        "ask_queen": ("Excuse me, {name}. Could you follow me back to my spot? There is a table with a stack of cards. "
                      "Please find the Queen of hearts for me, because I am the queen of hearts."),
        "repeat_queen": "Can you find the Queen of hearts for me?",
        "follow_me": "Follow me.",
        "thanks": "Thank you for your help, {name}!",
    },
    "tasks": {
        "foot_button": {"label": "Foot button", "ask": "ask_foot_button", "completion": "bump", "follow_home": False},
        "head_pat": {"label": "Head pat", "ask": "ask_head_pat", "completion": "head_touch", "follow_home": True, "repeat": "repeat_head_pat"},
        "letter": {"label": "Letter", "ask": "ask_letter", "completion": "manual", "follow_home": False},
        "queen_of_hearts": {"label": "Queen of hearts", "ask": "ask_queen", "completion": "manual", "follow_home": True, "repeat": "repeat_queen"},
    },
    # A Williams design: every task appears once in each position and follows every other task once.
    "orders": [
        ["foot_button", "head_pat", "queen_of_hearts", "letter"],
        ["head_pat", "letter", "foot_button", "queen_of_hearts"],
        ["letter", "queen_of_hearts", "head_pat", "foot_button"],
        ["queen_of_hearts", "foot_button", "letter", "head_pat"],
    ],
}


@dataclass(frozen=True)
class Task:
    id: str
    label: str
    ask: str            # key of the line she asks with
    completion: str     # "bump", "head_touch" or "manual"
    follow_home: bool   # the participant follows her back to her spot
    repeat: str | None = None  # optional concise line for the Repeat last action


@dataclass(frozen=True)
class ExperimentConfig:
    task_interval_s: float
    response_window_s: float
    find_timeout_s: float
    stop_distance_m: float
    backup_distance_m: float
    greeting_wave: bool
    off_duty_eyes: str
    default_idle_variant: str
    idle: IdleConfig
    nav: NavConfig
    lines: dict
    tasks: dict         # task id -> Task
    orders: tuple
    raw: dict           # the merged settings, as stored with each session

    @property
    def standard_timings(self) -> bool:
        return (self.task_interval_s, self.response_window_s) == (STANDARD_INTERVAL_S, STANDARD_WINDOW_S)


def load_experiment_config(overrides=None) -> tuple[ExperimentConfig, list[str]]:
    """Merge `overrides` over the defaults. Returns the config and a list of problems, empty when it is valid."""
    raw = _merged(DEFAULTS, overrides if isinstance(overrides, dict) else {})
    # Older saved settings exposed a Working mode; idle behavior is now always sleep.
    raw["idle"].pop("default_variant", None)
    raw["idle"].pop("working_eyes", None)
    raw["idle"].pop("working_sounds", None)
    problems = _problems(raw)
    if problems:  # run on the defaults so the caller always gets a usable object
        return load_experiment_config()[0], problems
    idle = dict(raw["idle"])
    config = ExperimentConfig(
        **raw["timings"],
        **raw["approach"],
        greeting_wave=bool(raw["greeting_wave"]),
        off_duty_eyes=raw["off_duty_eyes"],
        default_idle_variant="sleeping",
        idle=IdleConfig(sleeping_sounds=tuple(idle["sleeping_sounds"]), sleeping_eyes=idle["sleeping_eyes"],
                        sound_volume=idle["sound_volume"]),
        nav=NavConfig(**raw["nav"]),
        lines=dict(raw["lines"]),
        tasks={task_id: Task(task_id, **task) for task_id, task in raw["tasks"].items()},
        orders=tuple(tuple(order) for order in raw["orders"]),
        raw=raw,
    )
    return config, []


def order_problem(order, config: ExperimentConfig) -> str | None:
    """Why `order` cannot be used as a session's task order, or None when it can."""
    if not isinstance(order, list) or sorted(map(str, order)) != sorted(config.tasks):
        return f"task order must list each of {', '.join(config.tasks)} exactly once"
    return None


def _merged(defaults, overrides):
    """Defaults with overrides applied; sections are merged one level deep, except `tasks` and `orders`."""
    merged = copy.deepcopy(defaults)
    for key, value in overrides.items():
        if key in ("timings", "idle", "nav", "approach", "lines") and isinstance(value, dict):
            merged[key].update(value)
        elif key in merged:
            merged[key] = copy.deepcopy(value)
    # Keep concise repeat prompts when older task overrides replace the task table.
    if isinstance(merged.get("tasks"), dict):
        for task_id, task in merged["tasks"].items():
            default = defaults["tasks"].get(task_id, {})
            if isinstance(task, dict) and "repeat" not in task and default.get("repeat"):
                task["repeat"] = default["repeat"]
    return merged


def _problems(raw) -> list[str]:
    problems = []
    is_number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
    is_text = lambda value: isinstance(value, str)

    for section in ("timings", "approach", "nav"):
        for key in DEFAULTS[section]:
            value = raw[section].get(key)
            if key == "turn_sign":
                if value not in (1, -1):
                    problems.append("nav.turn_sign must be 1 or -1")
            elif key == "reverse":
                if not isinstance(value, bool):
                    problems.append("nav.reverse must be true or false")
            elif not is_number(value) or value <= 0:
                problems.append(f"{section}.{key} must be a positive number")
        for key in set(raw[section]) - set(DEFAULTS[section]):
            problems.append(f"{section}.{key} is not a known setting")

    approach = raw["approach"]
    if all(map(is_number, (approach.get("stop_distance_m"), approach.get("backup_distance_m")))) \
            and approach["backup_distance_m"] >= approach["stop_distance_m"]:
        problems.append("approach.backup_distance_m must be less than approach.stop_distance_m")

    idle = raw["idle"]
    for key in ("sleeping_sounds",):
        if not isinstance(idle.get(key), list) or not all(map(is_text, idle[key])):
            problems.append(f"idle.{key} must be a list of file names")
    if not is_text(idle.get("sleeping_eyes")) or not is_number(idle.get("sound_volume")):
        problems.append("idle.sleeping_eyes must be a file name and idle.sound_volume a number")
    if not is_text(raw["off_duty_eyes"]):
        problems.append("off_duty_eyes must be a file name")

    lines = raw["lines"]
    for key, text in lines.items():
        allowed = {"{name}", "{detail}"} if key == "compliment" else {"{name}"}
        unknown = set(re.findall(r"\{[^}]*\}", text if is_text(text) else "")) - allowed
        if not is_text(text):
            problems.append(f"lines.{key} must be text")
        elif unknown:
            problems.append(f"lines.{key} uses {', '.join(sorted(unknown))}, which is not filled in")

    tasks = raw["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        return problems + ["tasks must define at least one task"]
    for task_id, task in tasks.items():
        required, allowed = {"label", "ask", "completion", "follow_home"}, {"label", "ask", "completion", "follow_home", "repeat"}
        if not isinstance(task, dict) or not required.issubset(task) or not set(task).issubset(allowed):
            problems.append(f"tasks.{task_id} needs label, ask, completion and follow_home, with optional repeat")
        elif task["ask"] not in lines:
            problems.append(f"tasks.{task_id}.ask names the line {task['ask']!r}, which does not exist")
        elif task.get("repeat") is not None and task["repeat"] not in lines:
            problems.append(f"tasks.{task_id}.repeat names the line {task['repeat']!r}, which does not exist")
        elif task["completion"] not in COMPLETIONS:
            problems.append(f"tasks.{task_id}.completion must be one of {', '.join(COMPLETIONS)}")

    orders = raw["orders"]
    if not isinstance(orders, list) or not orders:
        problems.append("orders must list at least one task order")
    else:
        for number, order in enumerate(orders, 1):
            if not isinstance(order, list) or sorted(map(str, order)) != sorted(tasks):
                problems.append(f"orders: order {number} must list every task exactly once")
    return problems
