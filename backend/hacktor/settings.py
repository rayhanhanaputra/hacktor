"""Persistent app settings (stored in the DB, edited from the Settings page).

`defaults` is the RunConfig every new audit starts from; the New-audit form only
sends the fields the user changed for that one run.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from . import db
from .config import RunConfig


class GatewaySettings(BaseModel):
    base_url: str = Field("", pattern=r"^(https?://[^\s/?#]+(?::\d+)?(?:/[^\s?#]*)?)?$", max_length=500)
    model: str = Field("", pattern=r"^([A-Za-z0-9][A-Za-z0-9._:/-]{0,119})?$")


class NotifySettings(BaseModel):
    webhook_url: str = Field("", pattern=r"^(https?://\S{1,500})?$",
                             description="POSTs JSON {text, content, event, data}; works with Slack and Discord webhooks.")
    telegram_bot_token: str = Field("", pattern=r"^([0-9]{5,15}:[A-Za-z0-9_-]{20,80})?$")
    telegram_chat_id: str = Field("", pattern=r"^(-?[0-9]{1,20}|@[A-Za-z0-9_]{4,64})?$")
    on_run_finished: bool = True
    on_reproduced: bool = True

    def enabled(self) -> bool:
        return bool(self.webhook_url or (self.telegram_bot_token and self.telegram_chat_id))


class AppSettings(BaseModel):
    max_parallel_runs: int = Field(1, ge=1, le=8, description="Audits that may run at the same time; the rest queue.")
    defaults: RunConfig = Field(default_factory=RunConfig)
    notify: NotifySettings = Field(default_factory=NotifySettings)
    gateway: GatewaySettings = Field(default_factory=GatewaySettings)


def _ensure_table() -> None:
    db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL)")


def load() -> AppSettings:
    return _migrate(_load())


def _migrate(s: AppSettings) -> AppSettings:
    """The old "use the gateway for validation" switch is now the gateway engine on the PoC stage."""
    d = s.defaults
    if d.validate_gateway:
        s.defaults = d.model_copy(update={"routing": d.resolved_routing(), "validate_gateway": False, "gateway_model": None})
    return s


def _load() -> AppSettings:
    _ensure_table()
    r = db.row("SELECT v FROM settings WHERE k='app'")
    if not r:
        return AppSettings()
    try:
        return AppSettings.model_validate_json(r["v"])
    except Exception:
        pass
    # schema drift (e.g. a stored value now outside a stricter limit): keep every field that
    # still validates instead of silently resetting all settings to defaults
    try:
        stored = json.loads(r["v"])
    except json.JSONDecodeError:
        return AppSettings()
    out = AppSettings()
    for k in ("max_parallel_runs", "notify", "gateway"):
        try:
            out = out.model_copy(update={k: getattr(AppSettings.model_validate({k: stored[k]}), k)})
        except Exception:
            pass
    good = {}
    for k, v in (stored.get("defaults") or {}).items():
        try:
            RunConfig.model_validate({k: v})
            good[k] = v
        except Exception:
            pass
    try:
        out.defaults = RunConfig.model_validate(good)
    except Exception:
        pass
    return out


def save(s: AppSettings) -> AppSettings:
    _ensure_table()
    db.execute("INSERT INTO settings(k, v) VALUES ('app', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (s.model_dump_json(),))
    return s


def gateway_key() -> str:
    _ensure_table()
    r = db.row("SELECT v FROM settings WHERE k='gateway_key'")
    return r["v"] if r else ""


def save_gateway_key(key: str) -> None:
    _ensure_table()
    if key:
        db.execute("INSERT INTO settings(k,v) VALUES ('gateway_key', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key,))
    else:
        db.execute("DELETE FROM settings WHERE k='gateway_key'")


def deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def run_config(overrides: dict[str, Any] | None) -> RunConfig:
    base = json.loads(load().defaults.model_dump_json())
    return RunConfig.model_validate(deep_merge(base, overrides or {}))
