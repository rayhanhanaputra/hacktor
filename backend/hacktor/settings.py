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


class AppSettings(BaseModel):
    max_parallel_runs: int = Field(1, ge=1, le=8, description="Audits that may run at the same time; the rest queue.")
    defaults: RunConfig = Field(default_factory=RunConfig)


def _ensure_table() -> None:
    db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL)")


def load() -> AppSettings:
    _ensure_table()
    r = db.row("SELECT v FROM settings WHERE k='app'")
    if not r:
        return AppSettings()
    try:
        return AppSettings.model_validate_json(r["v"])
    except Exception:
        return AppSettings()  # schema drift: fall back to defaults rather than break the UI


def save(s: AppSettings) -> AppSettings:
    _ensure_table()
    db.execute("INSERT INTO settings(k, v) VALUES ('app', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (s.model_dump_json(),))
    return s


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
