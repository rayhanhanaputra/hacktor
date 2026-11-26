"""Sign the engines in from the dashboard, so a hosted server needs no SSH session.

Claude: paste a long-lived token from `claude setup-token` (run on any machine where you
        are logged in) or an Anthropic API key. It is stored in DATA_DIR/secrets (0600)
        and passed to every `claude` call as CLAUDE_CODE_OAUTH_TOKEN / ANTHROPIC_API_KEY.
        It is never sent back to the browser.
        Or sign in with the Claude subscription: `claude auth login --claudeai` runs on the
        server, the dashboard shows its claude.ai link, and you paste back the code it gives.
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
# CSI colour/cursor codes and OSC 8 hyperlinks (\x1b]8;;URL\x1b\\)
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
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


# ------------------------------------------------------------------ interactive sign-in flows
LOGIN_TTL_S = 15 * 60
CODE_IN_RE = re.compile(r"^[A-Za-z0-9_#.~=-]{8,1000}$")


class _Flow:
    """One CLI sign-in at a time per engine. The CLI prints a URL (and, for Codex, a one-time
    code); for Claude the browser shows a code that the user pastes back, written to stdin."""

    def __init__(self, cmd: list[str], needs_code: bool):
        self.cmd, self.needs_code = cmd, needs_code
        self.st: dict[str, Any] = {"state": "idle", "url": None, "code": None, "output": "", "started": None}
        self.proc: subprocess.Popen | None = None

    def _reader(self, p: subprocess.Popen) -> None:
        assert p.stdout is not None
        for line in p.stdout:
            clean = ANSI.sub("", line)
            with _lock:
                self.st["output"] = (self.st["output"] + clean)[-4000:]
                if not self.st["url"] and (m := URL_RE.search(clean)):
                    self.st["url"] = m.group(0).rstrip(".,)")
                if not self.needs_code and not self.st["code"] and (m := CODE_RE.search(clean)):
                    self.st["code"] = m.group(0)
        rc = p.wait()
        with _lock:
            if self.st["state"] in ("waiting", "verifying"):
                self.st["state"] = "done" if rc == 0 else "failed"
            if self.proc is p:
                self.proc = None
            _cache.clear()

    def _watchdog(self, p: subprocess.Popen) -> None:
        try:
            p.wait(LOGIN_TTL_S)
        except subprocess.TimeoutExpired:
            with _lock:
                self.st["state"] = "expired"
            p.kill()

    def start(self) -> dict[str, Any]:
        exe = shutil.which(self.cmd[0])
        if not exe:
            raise RuntimeError(f"`{self.cmd[0]}` CLI not found on the server")
        with _lock:
            if self.proc is not None and self.proc.poll() is None:
                return self.state_locked()
            self.st.update(state="waiting", url=None, code=None, output="", started=time.time())
            self.proc = subprocess.Popen(
                [exe, *self.cmd[1:]], stdin=subprocess.PIPE if self.needs_code else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                env={**os.environ, "BROWSER": "true", "NO_COLOR": "1"})  # never try to open a browser on the server
            p = self.proc
        threading.Thread(target=self._reader, args=(p,), daemon=True).start()
        threading.Thread(target=self._watchdog, args=(p,), daemon=True).start()
        for _ in range(150):  # the URL normally appears within a second or two
            with _lock:
                if (self.st["code"] if not self.needs_code else self.st["url"]) or self.st["state"] != "waiting":
                    break
            time.sleep(0.1)
        return self.state()

    def submit(self, code: str) -> dict[str, Any]:
        code = code.strip()
        if not CODE_IN_RE.match(code):
            raise ValueError("that doesn't look like the code from the sign-in page")
        with _lock:
            p = self.proc
            if p is None or p.poll() is not None or self.st["state"] != "waiting":
                raise RuntimeError("no sign-in in progress; start again")
            self.st["state"] = "verifying"
        assert p.stdin is not None
        p.stdin.write(code + "\n")
        p.stdin.flush()
        try:
            p.wait(60)
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.3)  # let the reader record the exit
        return self.state()

    def state_locked(self) -> dict[str, Any]:
        return {k: self.st[k] for k in ("state", "url", "code", "started")} | {
            "needs_code": self.needs_code,
            "output": self.st["output"][-1200:] if self.st["state"] == "failed" else None}

    def state(self) -> dict[str, Any]:
        with _lock:
            return self.state_locked()

    def cancel(self) -> dict[str, Any]:
        with _lock:
            p = self.proc
            if self.st["state"] in ("waiting", "verifying"):
                self.st["state"] = "idle"
        if p is not None:
            p.kill()
        return self.state()


FLOWS = {
    # subscription (Pro/Max) sign-in; stores refreshable credentials in ~/.claude
    "claude": _Flow(["claude", "auth", "login", "--claudeai"], needs_code=True),
    "codex": _Flow(["codex", "login", "--device-auth"], needs_code=False),
}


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


def logout(engine: str) -> None:
    cmd = {"claude": ["claude", "auth", "logout"], "codex": ["codex", "logout"]}[engine]
    exe = shutil.which(cmd[0])
    if exe:
        subprocess.run([exe, *cmd[1:]], capture_output=True, timeout=30)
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
    for name, flow in FLOWS.items():
        out[name]["login"] = flow.state()
    return out
