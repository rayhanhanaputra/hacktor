"""Audit queue: new audits are inserted as `queued`; this loop starts them while
fewer than `max_parallel_runs` are running, oldest first."""
from __future__ import annotations

import threading
import time

from . import db, pipeline, settings

_started = False
_lock = threading.Lock()


def _loop() -> None:
    while True:
        try:
            limit = settings.load().max_parallel_runs
            running = db.row("SELECT COUNT(*) n FROM runs WHERE status='running'")["n"]
            if running < limit:
                nxt = db.row("SELECT id FROM runs WHERE status='queued' ORDER BY id LIMIT 1")
                if nxt:
                    db.update("runs", nxt["id"], status="running")
                    pipeline.start(nxt["id"])
                    continue
        except Exception as e:  # never let the scheduler die
            print(f"[scheduler] {e}")
        time.sleep(2)


def start() -> None:
    global _started
    with _lock:
        if not _started:
            threading.Thread(target=_loop, daemon=True, name="scheduler").start()
            _started = True
