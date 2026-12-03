# EXP-13 · Condition B: name, personalised lines, compliment

**Priority** P0 · **Size** M · **Depends on** EXP-10 (EXP-17 for the input field) · **Unblocks** EXP-20, EXP-21

## Why

Condition B is condition A plus three things: Misty asks for the participant's name
during the greeting, she uses that name in every later ask and thanks, and she ends the
greeting with a compliment. Nothing else may differ.

## What already exists

Commit `ae5763f` added a `personal` flag and a `participant_name` to the session, and
`{name}` substitution in say steps (`format_say` in `study/common.py`, `formatSay` in
`ui/app.js`). Condition B is `personal = true`. What is missing: the name can only be
set when the session starts, and nothing asks for it.

## Greeting in condition B

```
... APPROACHING ─► GREETING (greeting_b_open) ─► AWAITING_NAME ─ confirm_name ─► GREETING (greeting_b_ack, compliment) ─► RETURNING ...
```

1. On arrival: wave as in A, then say `greeting_b_open` ("Hi! I'm Misty. What's your
   name?").
2. `AWAITING_NAME`: Misty keeps looking at the participant with joy eyes. No timeout.
   `allowed` contains `confirm_name`. The dashboard focuses the name field (EXP-17).
3. `confirm_name {"name": "..."}`: trim, limit to 60 characters as `start_session`
   does, store in the session, rewrite `meta.json`, log `exp_name`. The researcher
   types the name the way Misty should pronounce it.
4. Say `greeting_b_ack`, then the compliment, then return home as in A.

Details:

- If a name was typed at session start, Misty still asks; the field is pre-filled and
  still has to be confirmed. The protocol is the same for every B participant.
- An empty name is accepted (the participant declined): the lines are spoken without a
  name, the session stays condition B, and `exp_name` records `declined: true`.
- Add `Study.set_participant_name(name)` for the mid-session update. Cue say steps read
  the session on every step, so manual cues pick the name up as well.
- Correcting a mistyped name later is the same command, allowed in any state while the
  experiment runs, and logged.

## Name in asks and thanks

Nothing to build beyond EXP-08: every ask and `thanks` contains `{name}` and is
rendered with `format_say(text, name, personal)`. This ticket owns the proof: a test
that in B every ask and the thanks contain the name, and in A none of them do.

## Compliment

Config `compliment.mode` (README decision 2):

- **`vision`** (default). Reuse the existing clothing compliment. On arrival for the
  greeting, take the picture with `perceptor.capture_person_jpeg()` and run
  `vision_llm.describe_person` on a worker thread while the name is being exchanged.
  When it is time to speak: if a usable detail has arrived, say `compliment`
  ("I like your {detail}."); if the detail is `clothes`, missing, or not ready within
  `compliment.max_wait_s` (4 s), say `compliment_fixed`. Misty never says the old
  apology line ("I couldnt think of a compliment, sorry") in the experiment.
- **`fixed`**. Say `compliment_fixed` to everyone. No picture, no model. This is the
  more controlled option, and the fallback if Ollama is unreliable on the lab laptop.

Either way the payload shows the detail and which line was used, and `exp_say` logs
it. Condition A takes no picture and never calls the model.

## Things to settle with the researchers

- **Personal data.** The name is written to `meta.json`, to `events.jsonl` (in
  `session_start`, `exp_name` and the rendered text of every line) and to the CSV
  exports. Check this against the consent form (README decision 6). If it is not
  acceptable, log the line key and template instead of the rendered text and keep the
  name in memory only; that is a small change if decided before EXP-19.
- **The picture.** `save_tracked_photo` overwrites `var/recent_images/person.jpg` and
  `full.jpg` on each capture. Either cover that in the consent form or skip the save in
  experiment sessions.

## Acceptance criteria

- B: Misty asks for the name, waits as long as it takes, then says the acknowledgement
  with the name, then a compliment, then returns. Every later ask and thanks contains
  the name.
- A: none of the above happens; no line contains a name; no picture is taken.
- With Ollama stopped, B still completes: the fixed compliment is spoken after at most
  `max_wait_s`.
- A wrong name can be corrected and the next line uses the corrected one.

## Tests

In `tests/test_experiment.py`, with `vision_llm` injected as a fake: B waits in
`AWAITING_NAME` across many ticks; `confirm_name` advances; empty name; vision success,
`clothes`, exception and timeout each pick the right line; name correction; the
A-versus-B proof over all four asks and the thanks. In `tests/test_server.py`: the
`tts/speak` texts of a B run, in the style of the existing personal-mode test.
