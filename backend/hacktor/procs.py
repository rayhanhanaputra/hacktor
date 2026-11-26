"""Child processes and sandbox containers per audit, so Cancel stops them right away.

Every long-running child (git clone, claude, codex, docker) is started through `run()`
with the audit's id. `kill(run_id)` terminates their whole process groups (so the
agents' own children die too) and removes the audit's labelled containers; killing
the `docker run` CLI alone would leave the container running.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading

_lock = threading.Lock()
_procs: dict[int, set[subprocess.Popen]] = {}
_killed: set[int] = set()

LABEL = "hacktor.run"


def docker_label(run_id: int | None) -> list[str]:
    return ["--label", f"{LABEL}={run_id}"] if run_id is not None else []


def _killpg(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run(cmd: list[str], run_id: int | None = None, *, input: str | None = None, cwd=None, env=None,
        timeout: float | None = None) -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True, text=True), but registered under run_id and
    killed as a whole process group on timeout or cancel. Raises TimeoutExpired on timeout."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd, env=env,
                         start_new_session=True)
    with _lock:
        if run_id is not None:
            _procs.setdefault(run_id, set()).add(p)
            if run_id in _killed:  # cancelled between the caller's check and this start
                _killpg(p)
    try:
        try:
            out, err = p.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            _killpg(p)
            out, err = p.communicate()
            raise subprocess.TimeoutExpired(cmd, timeout or 0, output=out, stderr=err) from None
    finally:
        with _lock:
            if run_id is not None:
                _procs.get(run_id, set()).discard(p)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def kill(run_id: int) -> None:
    with _lock:
        _killed.add(run_id)
        procs = list(_procs.get(run_id, ()))
    for p in procs:
        _killpg(p)
    try:
        ids = subprocess.run(["docker", "ps", "-q", "--filter", f"label={LABEL}={run_id}"],
                             capture_output=True, text=True, timeout=30).stdout.split()
        if ids:
            subprocess.run(["docker", "rm", "-f", *ids], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass


def killed(run_id: int) -> bool:
    with _lock:
        return run_id in _killed


def forget(run_id: int) -> None:
    with _lock:
        _killed.discard(run_id)
        _procs.pop(run_id, None)
