"""Audit queue: new audits are inserted as `queued`; this loop starts them while
fewer than `max_parallel_runs` are running, oldest first."""
from __future__ import annotations

import threading
import time

from . import db, pipeline, settings

_started = False
_lock = threading.Lock()


def claim(run_id: int) -> bool:
    return db.execute_count("UPDATE runs SET status='running' WHERE id=? AND status='queued'", (run_id,)) == 1


def _loop() -> None:
    while True:
        try:
            limit = settings.load().max_parallel_runs
            running = db.row("SELECT COUNT(*) n FROM runs WHERE status='running'")["n"]
            if running < limit:
                nxt = db.row("SELECT id FROM runs WHERE status='queued' ORDER BY id LIMIT 1")
                # compare-and-set: if the audit was cancelled since the SELECT, don't start it
                if nxt and claim(nxt["id"]):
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
