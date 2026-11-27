"""SQLite persistence. One file, WAL mode, a short-lived connection per call so
worker threads and the API can share it safely."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Iterator

from .config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_url TEXT NOT NULL,
    commit_sha TEXT,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued|running|done|failed|cancelled
    stage TEXT,
    config TEXT NOT NULL,
    profile TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    path TEXT NOT NULL,
    priority INTEGER NOT NULL,
    attack_surface TEXT,
    reason TEXT,
    analysis TEXT,            -- JSON {engine: {summary, threat_model, n}}
    status TEXT NOT NULL DEFAULT 'selected'   -- selected|analyzed|failed
);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    target_id INTEGER REFERENCES targets(id),
    title TEXT NOT NULL,
    found_by TEXT,            -- engine(s) that produced the candidate, e.g. 'claude', 'codex', 'claude+codex'
    screened_by TEXT,
    file TEXT, line INTEGER, function TEXT,
    bug_class TEXT, description TEXT, attacker_input TEXT, preconditions TEXT,
    confidence TEXT, severity TEXT,
    cvss REAL, cvss_vector TEXT, privilege TEXT,
    -- candidate|screened_out|kept_static|kept|reproduced|not_reproduced|duplicate|ai_confirmed|ai_refuted
    status TEXT NOT NULL DEFAULT 'candidate',
    screen_reason TEXT,
    poc TEXT,                 -- JSON: files, build, run
    validation_log TEXT,      -- JSON list of attempts
    sanitizer_report TEXT,
    dedup_key TEXT,
    duplicate_of INTEGER,
    patch_diff TEXT, patch_explanation TEXT,
    patch_status TEXT,        -- null|verified|failed|not_applicable
    patch_review TEXT,        -- JSON verdict from the cross-engine reviewer
    review_status TEXT NOT NULL DEFAULT 'unreviewed', -- unreviewed|confirmed|rejected|reported
    review_notes TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    stage TEXT, level TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS costs (
    run_id INTEGER NOT NULL,
    stage TEXT NOT NULL,
    engine TEXT NOT NULL,
    usd REAL NOT NULL DEFAULT 0,
    usd_estimated INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0,
    seconds REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, stage, engine)
);
CREATE TABLE IF NOT EXISTS bench (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    config TEXT NOT NULL,      -- JSON: scope mode + run overrides
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bench_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bench_id INTEGER NOT NULL REFERENCES bench(id),
    case_id TEXT NOT NULL,     -- CVE / GHSA id
    meta TEXT NOT NULL,        -- JSON: summary, severity, cwes, ecosystem, published
    repo_url TEXT NOT NULL,
    fix_commit TEXT NOT NULL,
    vuln_commit TEXT,
    truth TEXT,                -- JSON: [{file, ranges: [[a,b]], functions: [...]}] (pre-fix side)
    run_id INTEGER,
    result TEXT,               -- JSON grading, set once the audit is finished
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_findings_run ON findings(run_id, status);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
"""


MIGRATIONS = {  # table -> {column: type}; added if an older DB lacks them
    "findings": {"cvss": "REAL", "cvss_vector": "TEXT", "privilege": "TEXT", "found_by": "TEXT",
                 "screened_by": "TEXT", "patch_review": "TEXT", "evidence": "TEXT", "triage": "TEXT",
                 "revalidation": "TEXT", "validation_mode": "TEXT", "ai_validation": "TEXT",
                 "screen_doubt": "INTEGER"},
    "targets": {"analysis": "TEXT"},
}


def init(server_start: bool = False) -> None:
    """Create / migrate the schema. Only the API server passes server_start=True: other
    processes (create-user, CLI, maintenance scripts) must not touch runs in flight."""
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    DATA_DIR.chmod(0o700)  # settings contain API keys and notification credentials
    with conn() as c:
        c.executescript(SCHEMA)
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
            for col, typ in cols.items():
                if col not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        # Runs that were mid-flight when the server stopped can't resume (use Re-run);
        # queued runs stay queued and the scheduler picks them up again.
        if server_start:
            c.execute(
                "UPDATE runs SET status='failed', error='interrupted: the server stopped while this audit was running' "
                "WHERE status='running'"
            )
    DB_PATH.chmod(0o600)


@contextmanager
def conn() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    try:
        yield c
    finally:
        c.close()


def rows(sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def row(sql: str, args: tuple = ()) -> dict[str, Any] | None:
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args: tuple = ()) -> int:
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def execute_count(sql: str, args: tuple = ()) -> int:
    """Run a write and return how many rows it changed (for compare-and-set updates)."""
    with conn() as c:
        return c.execute(sql, args).rowcount


def update(table: str, id_: int, **fields: Any) -> None:
    if not fields:
        return
    vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols} WHERE id=?", (*vals, id_))


def event(run_id: int, stage: str, message: str, level: str = "info") -> None:
    execute(
        "INSERT INTO events(run_id, ts, stage, level, message) VALUES (?,?,?,?,?)",
        (run_id, time.time(), stage, level, message),
    )


def add_cost(run_id: int, stage: str, engine: str, usd: float, seconds: float,
             input_tokens: int = 0, output_tokens: int = 0, estimated: bool = False) -> None:
    execute(
        "INSERT INTO costs(run_id, stage, engine, usd, usd_estimated, input_tokens, output_tokens, calls, seconds) "
        "VALUES (?,?,?,?,?,?,?,1,?) "
        "ON CONFLICT(run_id, stage, engine) DO UPDATE SET usd=usd+excluded.usd, "
        "usd_estimated=MAX(usd_estimated, excluded.usd_estimated), "
        "input_tokens=input_tokens+excluded.input_tokens, output_tokens=output_tokens+excluded.output_tokens, "
        "calls=calls+1, seconds=seconds+excluded.seconds",
        (run_id, stage, engine, usd, int(estimated), input_tokens, output_tokens, seconds),
    )


def run_tokens(run_id: int) -> int:
    r = row("SELECT COALESCE(SUM(input_tokens + output_tokens),0) AS t FROM costs WHERE run_id=?", (run_id,))
    return int(r["t"]) if r else 0


def run_cost(run_id: int) -> float:
    r = row("SELECT COALESCE(SUM(usd),0) AS t FROM costs WHERE run_id=?", (run_id,))
    return float(r["t"]) if r else 0.0
