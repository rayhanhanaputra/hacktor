"""Sign the engines in from the dashboard, so a hosted server needs no SSH session.

Claude: paste a long-lived token from `claude setup-token` (run on any machine where you
        are logged in) or an Anthropic API key. It is stored in DATA_DIR/secrets (0600)
        and passed to every `claude` call as CLAUDE_CODE_OAUTH_TOKEN / ANTHROPIC_API_KEY.
        It is never sent back to the browser.
Codex:  `codex login --device-auth` runs on the server; the dashboard shows its URL and
        one-time code, and you approve it in your own browser.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

from .config import DATA_DIR

SECRETS = DATA_DIR / "secrets"
CLAUDE_FILE = SECRETS / "claude.json"
TOKEN_RE = re.compile(r"^sk-ant-[a-z]{2,8}[0-9]{0,4}-[A-Za-z0-9_-]{20,400}$")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
URL_RE = re.compile(r"https://\S+")
CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
STATUS_TTL_S = 30

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def _invalidate() -> None:
    with _lock:
        _cache.clear()


# ------------------------------------------------------------------ claude
def claude_token() -> str | None:
    try:
        return json.loads(CLAUDE_FILE.read_text()).get("token") or None
    except (OSError, ValueError):
        return None


def set_claude_token(token: str) -> None:
    token = token.strip()
    if not TOKEN_RE.match(token):
        raise ValueError("that doesn't look like a Claude token (sk-ant-oat…) or API key (sk-ant-api…)")
    SECRETS.mkdir(parents=True, exist_ok=True)
    os.chmod(SECRETS, 0o700)
    tmp = CLAUDE_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token, "saved_at": time.time()}, f)
    os.replace(tmp, CLAUDE_FILE)
    _invalidate()


def clear_claude_token() -> None:
    CLAUDE_FILE.unlink(missing_ok=True)
    _invalidate()


def claude_env() -> dict[str, str]:
    """Extra environment for `claude` calls when a token was saved from the dashboard."""
    t = claude_token()
    if not t:
        return {}
    return {"ANTHROPIC_API_KEY": t} if t.startswith("sk-ant-api") else {"CLAUDE_CODE_OAUTH_TOKEN": t}


def _claude_status() -> dict[str, Any]:
    exe = shutil.which("claude")
    t = claude_token()
    out: dict[str, Any] = {"installed": bool(exe), "token_saved": bool(t),
                           "token_hint": f"…{t[-4:]}" if t else None, "logged_in": False, "method": None}
    if not exe:
        return out
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=30,
                           env={**os.environ, **claude_env()})
        d = json.loads(r.stdout)
        out.update(logged_in=bool(d.get("loggedIn")), method=d.get("authMethod"))
    except (OSError, subprocess.SubprocessError, ValueError):
        out["logged_in"] = bool(t)  # can't ask the CLI; a saved token is the best signal
    return out


def claude_test() -> tuple[bool, str]:
    """One tiny real call, so a bad or expired token shows up here and not mid-audit."""
    exe = shutil.which("claude")
    if not exe:
        return False, "`claude` CLI not found on the server"
    with tempfile.TemporaryDirectory() as td:
        try:
            r = subprocess.run(
                [exe, "-p", "--output-format", "json", "--max-turns", "1", "--model", "haiku",
                 "--setting-sources", "user", "--strict-mcp-config", "--no-session-persistence",
                 "--disallowedTools", "Bash", "Write", "Edit", "WebFetch", "WebSearch"],
                input="Reply with exactly: OK", capture_output=True, text=True, timeout=120, cwd=td,
                env={**os.environ, **claude_env()})
        except subprocess.TimeoutExpired:
            return False, "claude did not answer within 120 s"
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return False, ((r.stdout or "") + (r.stderr or "")).strip()[-400:] or f"claude exited {r.returncode}"
    if d.get("is_error"):
        return False, str(d.get("result"))[:400]
    _invalidate()
    return True, f"Claude answered ({str(d.get('result')).strip()[:40]})"


# ------------------------------------------------------------------ codex
_login: dict[str, Any] = {"state": "idle", "url": None, "code": None, "output": "", "started": None}
_proc: subprocess.Popen | None = None
LOGIN_TTL_S = 15 * 60


def _codex_status() -> dict[str, Any]:
    exe = shutil.which("codex")
    out: dict[str, Any] = {"installed": bool(exe), "logged_in": False, "detail": None}
    if not exe:
        return out
    try:
        r = subprocess.run([exe, "login", "status"], capture_output=True, text=True, timeout=30)
        text = ANSI.sub("", (r.stdout + r.stderr)).strip()
        out.update(logged_in=r.returncode == 0 and "not logged in" not in text.lower(), detail=text[-200:])
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _reader(p: subprocess.Popen) -> None:
    global _proc
    assert p.stdout is not None
    for line in p.stdout:
        clean = ANSI.sub("", line)
        with _lock:
            _login["output"] = (_login["output"] + clean)[-4000:]
            if not _login["url"] and (m := URL_RE.search(clean)):
                _login["url"] = m.group(0).rstrip(".,)")
            if not _login["code"] and (m := CODE_RE.search(clean)):
                _login["code"] = m.group(0)
    rc = p.wait()
    with _lock:
        if _login["state"] == "waiting":
            _login["state"] = "done" if rc == 0 else "failed"
        _proc = None
        _cache.clear()


def _watchdog(p: subprocess.Popen) -> None:
    try:
        p.wait(LOGIN_TTL_S)
    except subprocess.TimeoutExpired:
        with _lock:
            _login["state"] = "expired"
        p.kill()


def codex_login_start() -> dict[str, Any]:
    global _proc
    exe = shutil.which("codex")
    if not exe:
        raise RuntimeError("`codex` CLI not found on the server")
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return dict(_login)
        _login.update(state="waiting", url=None, code=None, output="", started=time.time())
        _proc = subprocess.Popen([exe, "login", "--device-auth"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, start_new_session=True)
        p = _proc
    threading.Thread(target=_reader, args=(p,), daemon=True).start()
    threading.Thread(target=_watchdog, args=(p,), daemon=True).start()
    for _ in range(100):  # the code normally appears within a second or two
        with _lock:
            if _login["code"] or _login["state"] != "waiting":
                break
        time.sleep(0.1)
    return codex_login_state()


def codex_login_state() -> dict[str, Any]:
    with _lock:
        return {k: _login[k] for k in ("state", "url", "code", "started")} | {
            "output": _login["output"][-1200:] if _login["state"] == "failed" else None}


def codex_login_cancel() -> None:
    with _lock:
        p = _proc
        if _login["state"] == "waiting":
            _login["state"] = "idle"
    if p is not None:
        p.kill()


def codex_logout() -> None:
    exe = shutil.which("codex")
    if exe:
        subprocess.run([exe, "logout"], capture_output=True, timeout=30)
    _invalidate()


# ------------------------------------------------------------------ both
def status(fresh: bool = False) -> dict[str, Any]:
    """Login state of both engines, cached briefly (the health check polls it)."""
    out = {}
    for name, fn in (("claude", _claude_status), ("codex", _codex_status)):
        with _lock:
            hit = _cache.get(name)
        if hit and not fresh and time.time() - hit[0] < STATUS_TTL_S:
            out[name] = hit[1]
            continue
        v = fn()
        with _lock:
            _cache[name] = (time.time(), v)
        out[name] = v
    out["codex"]["login"] = codex_login_state()
    return out
