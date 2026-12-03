# EXP-08 · Experiment configuration and script

**Priority** P0 · **Size** M · **Depends on** nothing · **Unblocks** EXP-09, EXP-16, EXP-18

## Why

Timings, wording, task definitions and task orders must be data, not code: the
researchers will adjust wording up to the pilot, rehearsals need short timers, and
`docs/PRODUCT.md` says the content is written by the researchers, never by the tool.

## Scope

An `experiment` section in `ui_config.json` (already served by `GET/PUT /api/config`
with version checking), with defaults in code, in a new module
`src/misty_app/behaviours/experiment_config.py`:

- frozen dataclasses for the resolved config;
- `load_experiment_config(raw: dict) -> tuple[ExperimentConfig, list[str]]` that merges
  the defaults, validates, and returns problems as readable strings instead of raising,
  so a typo shows up in pre-flight (EXP-16) rather than crashing a session.

### Shape and defaults

```json
{
  "timings": { "task_interval_s": 180, "response_window_s": 30, "find_timeout_s": 20,
               "lead_delay_s": 2 },
  "idle":    { "default_variant": "working", "volume": 20,
               "working": { "eyes": [], "sounds": [] }, "sleeping": { "eyes": [], "sounds": [] } },
  "approach": { "stop_distance": 1.5, "backup_distance": 1.0 },
  "nav":     { "max_speed": 20, "turn_speed": 20, "lead_speed_scale": 0.6 },
  "greeting": { "wave": true },
  "compliment": { "mode": "vision", "max_wait_s": 4 },
  "shutdown": { "eyes": "e_Sleeping.jpg" },
  "lead_trigger": "on_started",
  "lines": { "...": "see the table below" },
  "tasks": {
    "foot_button":     { "label": "Foot button",     "ask": "ask_foot_button", "completion": "bump",       "follow_home": false },
    "head_pat":        { "label": "Head pat",        "ask": "ask_head_pat",    "completion": "head_touch", "follow_home": true  },
    "letter":          { "label": "Letter",          "ask": "ask_letter",      "completion": "manual",     "follow_home": false },
    "queen_of_hearts": { "label": "Queen of hearts", "ask": "ask_queen",       "completion": "manual",     "follow_home": true  }
  },
  "orders": [
    ["foot_button", "head_pat", "queen_of_hearts", "letter"],
    ["head_pat", "letter", "foot_button", "queen_of_hearts"],
    ["letter", "queen_of_hearts", "head_pat", "foot_button"],
    ["queen_of_hearts", "foot_button", "letter", "head_pat"]
  ]
}
```

The four default orders are a Williams design: each task appears once in each position,
and each task follows each other task exactly once, which balances first-order
carry-over across every four participants per condition.

### Lines

One wording per line. `{name}` is filled in condition B and removed cleanly in
condition A by the existing `format_say(text, name, personal)` in
`src/misty_app/study/common.py`, so the two conditions cannot drift apart. Only the
greeting differs in structure.

| Key | Used | Draft wording |
| --- | --- | --- |
| `greeting_a` | A, on arrival | Hi! I'm Misty, nice to meet you. I will be over in the corner doing my own tasks while you work. |
| `greeting_b_open` | B, on arrival | Hi! I'm Misty. What's your name? |
| `greeting_b_ack` | B, after the name is confirmed | Nice to meet you, {name}. I will be over in the corner doing my own tasks while you work. |
| `compliment` | B, vision mode | I like your {detail}. |
| `compliment_fixed` | B, fixed mode or fallback | *to be written by the researchers* |
| `ask_foot_button` | Task 1 | Excuse me, {name}. I need some help. Could you press the button on my foot? |
| `ask_head_pat` | Task 2 | Excuse me, {name}. I need your help. Could you follow me back to my work spot and pat my head there? |
| `ask_letter` | Task 3 | Excuse me, {name}. Could you tell me the 15th letter of the alphabet? |
| `ask_queen` | Task 4 | Excuse me, {name}. Could you follow me back to my spot? There is a table with a stack of cards. Please find the Queen of hearts for me, because I am the queen of hearts. |
| `follow_me` | Tasks 2 and 4, when she starts leading | Follow me. |
| `thanks` | After a completed task | Thank you for your help, {name}! |
| `on_reject`, `on_timeout`, `goodbye` | Optional | *empty: she says nothing* |

`greeting_a` is verbatim from the brief. Everything else is a draft for the researchers
to replace (README decision 7).

### Validation

- every `orders` row and every session order is a permutation of the task ids;
- every task's `ask` names an existing line; `completion` is `bump`, `head_touch` or
  `manual`; `lead_trigger` is `on_started` or `after_ask`; `compliment.mode` is `vision`
  or `fixed`;
- timings are positive numbers; speeds do not exceed the session `drive_cap`;
- `{detail}` appears only in `compliment`; no placeholder other than `{name}` and
  `{detail}` appears anywhere;
- `compliment_fixed` is not empty when it can be needed.

### Snapshot

At experiment start the resolved config, the session's task order, condition and idle
variant are written to the session's `meta.json` under `experiment` and logged in the
`exp_start` event. A session always runs, and is later analysed, against its own
snapshot, whatever is edited afterwards. A resumed session reloads the snapshot.

## Acceptance criteria

- With no `experiment` section in `ui_config.json`, the defaults load with no problems
  reported except the empty `compliment_fixed`.
- Each validation rule above produces a specific message naming the offending key.
- Changing a line in the config changes what Misty says in the next session and not in
  a session that is already running.

## Tests

`tests/test_experiment_config.py`: defaults valid; each rule violated in turn; every
default line rendered with `format_say` for `personal=True, name="Alex"` contains
"Alex" where `{name}` was, and for `personal=False` contains no `{name}`, no doubled
spaces, no dangling comma and starts with a capital; the four default orders form a
Latin square and each ordered pair of tasks is adjacent exactly once.
