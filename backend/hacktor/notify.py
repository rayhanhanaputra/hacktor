"""Notifications: a generic webhook (Slack / Discord / anything that takes JSON) and Telegram.

Configured in Settings → Notifications. Messages go only to the endpoints configured there,
in a background thread, and a failing endpoint never affects an audit.
"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request

from . import db, settings

TIMEOUT_S = 10


def _link(path: str) -> str:
    base = os.environ.get("HACKTOR_PUBLIC_URL", "").rstrip("/")
    return f"{base}{path}" if base else path


def _post(url: str, payload: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"content-type": "application/json", "user-agent": "hacktor-notify"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310 (URL is set by the admin)
        r.read(1024)


def send_now(text: str, event: str, data: dict | None = None) -> list[str]:
    """Deliver to every configured channel. Returns the errors (empty = all delivered)."""
    n = settings.load().notify
    errors: list[str] = []
    if n.webhook_url:
        try:
            # "text" for Slack/Mattermost, "content" for Discord, the rest for custom receivers
            _post(n.webhook_url, {"text": text, "content": text[:1900], "event": event, "data": data or {}})
        except (urllib.error.URLError, OSError, ValueError) as e:
            errors.append(f"webhook: {e}")
    if n.telegram_bot_token and n.telegram_chat_id:
        try:
            _post(f"https://api.telegram.org/bot{n.telegram_bot_token}/sendMessage",
                  {"chat_id": n.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True})
        except (urllib.error.URLError, OSError, ValueError) as e:
            # never echo the URL: it contains the bot token
            errors.append(f"telegram: {getattr(e, 'code', '') or type(e).__name__}")
    return errors


def _send(text: str, event: str, data: dict) -> None:
    def go() -> None:
        try:
            errs = send_now(text, event, data)
        except Exception as e:  # settings unreadable etc.: never break the caller
            errs = [str(e)]
        if errs and data.get("run_id"):
            db.event(data["run_id"], "notify", "notification failed: " + "; ".join(errs)[:500], "warn")
    threading.Thread(target=go, daemon=True, name="notify").start()


def run_finished(run_id: int) -> None:
    try:
        n = settings.load().notify
        if not n.on_run_finished or not n.enabled():
            return
        r = db.row("SELECT repo_url, status, error FROM runs WHERE id=?", (run_id,))
        if not r:
            return
        c = {x["status"]: x["n"] for x in db.rows("SELECT status, COUNT(*) n FROM findings WHERE run_id=? GROUP BY status", (run_id,))}
        cost = db.run_cost(run_id)
        repo = r["repo_url"].replace("https://github.com/", "")
        lines = [f"hacktor: audit #{run_id} of {repo} {r['status']}",
                 f"reproduced {c.get('reproduced', 0)}, AI-validated {c.get('ai_confirmed', 0)}, needs manual validation {c.get('kept_static', 0) + c.get('kept', 0)}, "
                 f"not reproduced {c.get('not_reproduced', 0)}, cost ${cost:.2f}"]
        if r["error"]:
            lines.append(f"note: {r['error'][:300]}")
        lines.append(_link(f"/runs/{run_id}"))
        _send("\n".join(lines), "run_finished", {"run_id": run_id, "status": r["status"], "repo": repo,
                                                 "counts": c, "cost_usd": cost})
    except Exception:
        pass


def reproduced(finding_id: int, how: str = "reproduced") -> None:
    try:
        n = settings.load().notify
        if not n.on_reproduced or not n.enabled():
            return
        f = db.row("SELECT f.id, f.run_id, f.title, f.file, f.function, f.severity, r.repo_url FROM findings f "
                   "JOIN runs r ON r.id=f.run_id WHERE f.id=?", (finding_id,))
        if not f:
            return
        repo = f["repo_url"].replace("https://github.com/", "")
        text = (f"hacktor: {how} [{f['severity'] or 'unrated'}] {f['title']}\n"
                f"{repo}: {f['file']}{' in ' + f['function'] + '()' if f['function'] else ''}\n"
                + _link(f"/findings/{f['id']}"))
        _send(text, "reproduced", {"run_id": f["run_id"], "finding_id": f["id"], "repo": repo,
                                   "title": f["title"], "severity": f["severity"]})
    except Exception:
        pass
