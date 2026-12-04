SCANNING
  └─ face detected and retry delay has passed → CAPTURING_PHOTO
       ├─ photo succeeds → APPROACHING
       └─ photo fails → SCANNING (waits RETRY_DELAY = 10 sec)

APPROACHING
  ├─ reaches person → ARRIVED
  ├─ no usable distance for 10 sec → SCANNING (waits 10 sec)
  └─ face lost → SCANNING after greeting shuts down

ARRIVED
  ├─ compliment finishes → WAITING_FOR_PET
  ├─ interaction ends before compliment finishes → SCANNING (waits 10 sec)
  └─ face lost → SCANNING after greeting shuts down

WAITING_FOR_PET
  ├─ pet detected and interaction finishes → PETTED
  ├─ interaction ends without a pet → SCANNING (waits 10 sec)
  └─ face lost → SCANNING after greeting shuts down

PETTED
  └─ stays here, checking every 0.5 sec, until reset

Any state
  └─ both front bump sensors pressed → SCANNING immediately

Experiment protocol (src/misty_app/behaviours/experiment.py; runs inside the panel, see docs/experiment_protocol.md)

READY
  └─ Start experiment → FINDING (home is set where she stands)

FINDING / APPROACHING
  ├─ reaches the participant (by face, or at the remembered place) → GREETING, or TASK_ASK on a task trip
  ├─ nobody found within find_timeout_s, or blocked → PAUSED
  └─ safety stop with the participant right there → counts as arriving

GREETING
  ├─ condition A: line spoken → RETURNING
  └─ condition B: name question spoken → AWAITING_NAME → (name confirmed) → GREETING → RETURNING

RETURNING
  ├─ back on her spot → IDLE
  └─ blocked, or odometry lost → PAUSED

IDLE (idle animation)
  ├─ after the greeting: waits for Start task timer
  ├─ interval (3 min) elapsed, or Trigger next task now → APPROACHING
  └─ after the last task: stays here until End experiment

TASK_ASK
  └─ ask spoken → TASK_RESPONSE (an outcome pressed meanwhile is applied now)

TASK_RESPONSE (30 s)
  ├─ task completed (sensor or Task successful) → TASK_THANKS
  ├─ Task started → TASK_ACTIVE
  └─ Reject, or the 30 s pass → RETURNING

TASK_ACTIVE (no time limit; in follow-me tasks she first leads the participant home)
  ├─ task completed → TASK_THANKS
  └─ Reject → RETURNING

TASK_THANKS
  └─ thanks spoken → RETURNING, or straight to IDLE if she is already home

Any state except READY and ENDED
  ├─ STOP, safety stop, or an internal error → PAUSED (timers frozen)
  └─ End experiment → ENDED

PAUSED
  ├─ Resume → the interrupted state, started afresh from where she is
  ├─ Mark arrived (paused while approaching) → GREETING or TASK_ASK
  └─ Set home here (paused while returning or idle, or after a panel restart) → IDLE
