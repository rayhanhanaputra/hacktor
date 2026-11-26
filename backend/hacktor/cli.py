"""Run the pipeline without the dashboard.

    python -m hacktor.cli https://github.com/owner/repo --preset cross --include src/parser
"""
from __future__ import annotations

import argparse
import json
import time

from . import db, pipeline
from .config import PRESETS, RunConfig
from .repo import parse_github_url


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo_url")
    ap.add_argument("--preset", default="cross", choices=sorted(PRESETS))
    ap.add_argument("--include", action="append", default=[], help="sub-path to audit (repeatable)")
    ap.add_argument("--ref")
    ap.add_argument("--max-targets", type=int)
    ap.add_argument("--budget", type=float, help="run budget in USD")
    ap.add_argument("--config", help="JSON file with RunConfig overrides")
    a = ap.parse_args()
    parse_github_url(a.repo_url)

    cfg = json.load(open(a.config)) if a.config else {}
    cfg.update({"preset": a.preset, "include_paths": a.include or cfg.get("include_paths", []), "ref": a.ref})
    if a.max_targets:
        cfg["max_targets"] = a.max_targets
    if a.budget:
        cfg["run_budget_usd"] = a.budget
    rc = RunConfig.model_validate(cfg)

    db.init()
    rid = db.execute("INSERT INTO runs(repo_url, status, config, created_at) VALUES (?,?,?,?)",
                     (a.repo_url, "queued", rc.model_dump_json(), time.time()))
    print(f"run {rid} started")
    t = pipeline.start(rid)
    last = 0
    while t.is_alive() or last < (db.row("SELECT MAX(id) m FROM events WHERE run_id=?", (rid,))["m"] or 0):
        for e in db.rows("SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id", (rid, last)):
            print(f"[{e['stage']:>9}] {e['level']:<5} {e['message']}")
            last = e["id"]
        time.sleep(1)
    r = db.row("SELECT status, error FROM runs WHERE id=?", (rid,))
    print(f"run {rid}: {r['status']} {r['error'] or ''}  cost ${db.run_cost(rid):.2f}")


if __name__ == "__main__":
    main()
