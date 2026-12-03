# EXP-18 · Dashboard: experiment settings editor

**Priority** P2 · **Size** M · **Depends on** EXP-08 · **Unblocks** nothing

## Why

Until this exists, the experiment config (EXP-08) is edited by hand in
`var/ui_config.json`. That is workable for the team but error-prone, and wording will
be revised several times before the pilot. An editor in Setup mode puts it next to the
cue and timeline editors, where the researchers already look.

## Scope

A new "Experiment" panel in the Setup view (`ui/index.html`, with code beside
`bindSettings()` in `ui/session.js`), saving the `experiment` section through
`PUT /api/config` with the existing version check.

- **Lines.** One text field per line key from EXP-08, with a hint that `{name}` is the
  participant's name. Under each field, a live preview of how it will be spoken in A
  and in B (with a sample name), using `formatSay` from `ui/app.js`.
- **Tasks.** For each task: label, which line is the ask, completion (`bump`,
  `head_touch`, `manual`), follow-home on or off.
- **Timings.** Interval and response window in seconds, with a "Rehearsal" button that
  fills in short values and a "Standard" button that restores 180 and 30.
- **Orders.** The four preset rows, each editable by reordering.
- **Idle.** Default variant, volume, the image and clip lists (with the robot's lists
  offered as suggestions through the existing `dl-images` and `dl-audio` datalists).
- **Compliment.** Mode and the fixed line.
- **Follow-home.** `lead_trigger`.
- Problems from `load_experiment_config` are shown inline next to the field they name;
  Save is disabled while there are any.
- Locked while a session is active, like Study settings (`lockSettings()`).
- A "Test" button per line that says it on Misty, disabled while a session is active.

## Acceptance criteria

- Every value in the EXP-08 shape can be changed here, and a change is used by the next
  session.
- An invalid config cannot be saved.
- Two browser tabs editing at once: the second save is refused with the existing
  "config changed elsewhere" handling, not silently overwritten.

## Tests

`tests/test_server.py`: a config with an `experiment` section round-trips through
`/api/config`; the version conflict returns 409.
