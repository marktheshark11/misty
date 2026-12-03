# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
A researcher running a human–robot interaction study, sitting in the same room as the participant, on a laptop. During a session they watch the participant and the robot more than the screen, so they glance at the panel and act fast. Before and after sessions they set up cues and timelines, check the robot, and export data.

## Product Purpose
A local control panel for a Misty II robot. In the study, Misty distracts a participant who is solving a puzzle, with tasks, questions and demands that the researchers write. The panel runs a scripted timeline of these distractions, lets the researcher override it live, records what happened with accurate timestamps, and records audio/video from Misty and the laptop. Success: every session produces complete, trustworthy data, and nothing the robot does is ever out of the researcher's control.

## Positioning
Built for this one study protocol: a timeline with live override and clean re-entry, response coding tied to each distraction, and a session log that survives crashes.

## Operating Context
- Runs as `python scripts/run_panel.py` on the researcher's laptop, opened in a browser at localhost. Works offline in the lab.
- Misty is reached over Wi-Fi. A fake robot (`fake_misty.py`) is used for development and rehearsal.
- The participant is in the room: the panel must never play sounds.
- Sessions: pre-flight check → start session (participant ID, hand-picked condition) → puzzle start → timeline runs → researcher overrides, re-enters cues, marks responses and milestones → end → export CSV.

## Capabilities and Constraints
- Manual control: drive, head, arms, LED, eyes, speech (English TTS), audio clips, custom action sequences (cues).
- Autonomous behaviours (approach-and-greet etc.) can run; while one runs, motion controls are locked.
- Vanilla HTML/CSS/JS, no build step, no CDN, system fonts.
- Distraction content (the actual tasks, questions and demands) is written by the researchers, never by this tool.

## Product Principles
1. Override beats everything: STOP takes over instantly and continuing afterwards is foolproof.
2. No hidden state: running, queued, held, recording, locked and connection state are always visible.
3. Data is sacred: every action is logged before it is acted on, and logs survive crashes.
4. Silent and discreet: nothing on screen or from the laptop draws the participant's attention.

## Accessibility & Inclusion
Every action reachable by keyboard; state never encoded by colour alone; readable at a glance from arm's length.
