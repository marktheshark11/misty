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