"""Benchmark hacktor against real, already-fixed CVEs.

For each case (an advisory with one fix commit) we:
  1. read the fix commit from the GitHub API: its parent is the vulnerable commit, and the
     lines it removes or edits (pre-fix side) are the ground truth;
  2. run an ordinary audit of the vulnerable commit. The audit is not told about the CVE;
     scope is either the directories the fix touched or the whole repository;
  3. once the audit has finished, grade it: did a finding land on the fixed code, did it
     survive screening, and was it proven (sandbox crash or AI-validated)?

Ground truth and advisories come from public GitHub endpoints. Set HACKTOR_GITHUB_TOKEN to
lift the anonymous rate limit (60 requests/hour).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import db
from .config import BACKEND_DIR, DEFAULT_EXTENSIONS

STARTER = BACKEND_DIR / "bench" / "starter.json"
API = "https://api.github.com"
LINE_SLACK = 12          # a finding within this many lines of the fixed code counts
SCREENED_IN = ("kept", "kept_static", "reproduced", "not_reproduced", "duplicate", "ai_confirmed")
PROVEN = ("reproduced", "duplicate")  # + ai_confirmed backed by a sandbox PoC run, see _proven


class BenchError(RuntimeError):
    pass


def _get(path: str) -> Any:
    req = urllib.request.Request(API + path, headers={"Accept": "application/vnd.github+json",
                                                      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "hacktor-bench"})
    tok = os.environ.get("HACKTOR_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise BenchError("GitHub API rate limit reached; set HACKTOR_GITHUB_TOKEN on the server or retry later") from e
        if e.code == 404:
            raise BenchError(f"not found on GitHub: {path}") from e
        raise BenchError(f"GitHub API HTTP {e.code} for {path}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise BenchError(f"GitHub API unreachable: {e}") from e


def starter() -> dict:
    return json.loads(STARTER.read_text())


COMMIT_URL = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/commit/([0-9a-fA-F]{7,40})")


def resolve(ref: str) -> list[dict]:
    """A CVE id, GHSA id or GitHub commit URL -> benchmark case(s) (one per fix commit)."""
    ref = ref.strip()
    m = COMMIT_URL.match(ref)
    if m:
        return [{"id": f"{m[1]}/{m[2]}@{m[3][:10]}", "repo_url": f"https://github.com/{m[1]}/{m[2]}", "fix_commit": m[3],
                 "summary": "", "severity": None, "cwes": [], "ecosystem": None, "published": None}]
    if re.fullmatch(r"GHSA(-[23456789cfghjmpqrvwx]{4}){3}", ref, re.I):
        advs = [_get(f"/advisories/{ref}")]
    elif re.fullmatch(r"CVE-\d{4}-\d{4,}", ref, re.I):
        advs = _get(f"/advisories?cve_id={ref.upper()}")
    else:
        raise BenchError(f"{ref!r}: give a CVE id, a GHSA id or a GitHub commit URL")
    out = []
    for a in advs or []:
        for u in a.get("references") or []:
            mm = COMMIT_URL.match(u)
            if mm:
                out.append({"id": a.get("cve_id") or a["ghsa_id"], "repo_url": f"https://github.com/{mm[1]}/{mm[2]}",
                            "fix_commit": mm[3], "summary": a.get("summary") or "", "severity": a.get("severity"),
                            "cwes": [c["cwe_id"] for c in a.get("cwes") or []],
                            "ecosystem": ((a.get("vulnerabilities") or [{}])[0].get("package") or {}).get("ecosystem"),
                            "published": (a.get("published_at") or "")[:10] or None})
    if not out:
        raise BenchError(f"{ref}: the advisory links no GitHub fix commit; add the commit URL instead")
    return out


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@ ?(.*)$")
TESTY = re.compile(r"(^|/)(tests?|__tests__|spec|testing|testdata|fixtures|examples?|samples?|docs?|benchmarks?)/"
                   r"|_test\.|\.test\.|\.spec\.|Test\.java$|Tests?\.cs$")


def ground_truth(repo_url: str, fix: str) -> tuple[str, list[dict]]:
    """(vulnerable commit, [{file, ranges, functions}]) from the fix commit's diff.
    Ranges are pre-fix line numbers the fix removed or edited around."""
    owner, name = repo_url.rstrip("/").split("/")[-2:]
    c = _get(f"/repos/{owner}/{name}/commits/{fix}")
    parents = c.get("parents") or []
    if len(parents) != 1:
        raise BenchError("the fix commit is a merge or root commit; use the commit that holds the change")
    truth = []
    for f in c.get("files") or []:
        if (f.get("status") not in ("modified", "renamed") or not f.get("patch") or TESTY.search(f["filename"])
                or Path(f["filename"]).suffix not in DEFAULT_EXTENSIONS):  # changelogs, docs, lockfiles are not the bug
            continue
        ranges, funcs = [], set()
        for line in f["patch"].splitlines():
            m = HUNK.match(line)
            if not m:
                continue
            start, count = int(m[1]), int(m[2] or 1)
            ranges.append([start, start + max(count, 1) - 1])
            ctx = m[3].strip()
            fn = re.findall(r"([A-Za-z_][\w$]*)\s*\(", ctx)
            if fn:
                funcs.add(fn[-1])
        truth.append({"file": f.get("previous_filename") or f["filename"], "ranges": ranges, "functions": sorted(funcs)})
    if not truth:
        raise BenchError("the fix commit changes no source files (only tests/docs/new files)")
    return parents[0]["sha"], truth


def _scope(truth: list[dict]) -> list[str]:
    dirs = sorted({str(Path(t["file"]).parent) for t in truth})
    return [] if "." in dirs else dirs


def create(name: str, refs: list[dict], scope: str, overrides: dict[str, Any], enqueue) -> int:
    """refs: [{id, repo_url, fix_commit, ...meta}] already resolved. enqueue(repo_url, overrides) -> run id."""
    bid = db.execute("INSERT INTO bench(name, config, created_at) VALUES (?,?,?)",
                     (name, json.dumps({"scope": scope, "overrides": overrides}), time.time()))
    for ref in refs:
        meta = {k: ref.get(k) for k in ("summary", "severity", "cwes", "ecosystem", "language", "published")}
        cid = db.execute("INSERT INTO bench_cases(bench_id, case_id, meta, repo_url, fix_commit) VALUES (?,?,?,?,?)",
                         (bid, ref["id"], json.dumps(meta), ref["repo_url"], ref["fix_commit"]))
        try:
            vuln, truth = ground_truth(ref["repo_url"], ref["fix_commit"])
            ov = {**overrides, "commit": vuln, "ref": None,
                  "include_paths": _scope(truth) if scope == "fix-dirs" else overrides.get("include_paths", [])}
            rid = enqueue(ref["repo_url"], ov)
            db.update("bench_cases", cid, vuln_commit=vuln, truth=truth, run_id=rid)
        except Exception as e:  # one bad case must not stop the rest
            db.update("bench_cases", cid, error=str(e)[:500])
    return bid


def _near(f: dict, t: dict) -> bool:
    line = f.get("line")
    if line and any(a - LINE_SLACK <= line <= b + LINE_SLACK for a, b in t["ranges"]):
        return True
    fn = (f.get("function") or "").split("::")[-1].split(".")[-1].strip("() ")
    return bool(fn) and fn in t["functions"]


def _proven(f: dict) -> bool:
    """A crash reproduced by the sandbox, or an AI confirmation whose PoC actually ran.
    A confirmation from reasoning alone is a lead, not a proof."""
    if f["status"] in PROVEN:
        return True
    if f["status"] != "ai_confirmed":
        return False
    try:
        return (json.loads(f.get("ai_validation") or "{}") or {}).get("proof") == "sandbox"
    except (TypeError, ValueError):
        return False


def grade(case: dict) -> dict | None:
    """Grade a finished audit against the case's ground truth (None while it is running)."""
    run = db.row("SELECT status, error FROM runs WHERE id=?", (case["run_id"],))
    if not run:
        return {"outcome": "deleted"}
    if run["status"] in ("queued", "running"):
        return None
    if run["status"] == "cancelled":
        return {"outcome": "cancelled", "run_status": "cancelled", "run_error": run["error"], "cost_usd": db.run_cost(case["run_id"])}
    truth = json.loads(case["truth"])
    files = {t["file"]: t for t in truth}
    findings = db.rows("SELECT id, file, line, function, status, title, ai_validation FROM findings WHERE run_id=?", (case["run_id"],))
    hits = [f for f in findings if f["file"] in files and _near(f, files[f["file"]])]
    same_file = [f for f in findings if f["file"] in files and f not in hits]
    scouted = {t["path"] for t in db.rows("SELECT path FROM targets WHERE run_id=?", (case["run_id"],))}
    proven = [f for f in hits if _proven(f)]
    kept = [f for f in hits if f["status"] in SCREENED_IN]
    if proven:
        outcome = "proven"
    elif kept:
        outcome = "found"
    elif any(f["status"] == "ai_refuted" for f in hits):
        outcome = "refuted"               # it got past the screener; the AI validator wrongly refuted it
    elif hits:
        outcome = "screened_out"          # the analyst found it, the screener dropped it
    elif same_file:
        outcome = "wrong_spot"            # findings in the fixed file, but elsewhere in it
    elif not scouted & set(files):
        outcome = "not_scouted"           # the fixed file never became an audit target
    else:
        outcome = "missed"
    best = (proven or kept or hits or [None])[0]
    others = [f for f in findings if f["status"] in SCREENED_IN and f not in hits]
    return {"outcome": outcome, "run_status": run["status"], "run_error": run["error"],
            "finding": best and {"id": best["id"], "title": best["title"], "status": best["status"]},
            "hits": len(hits), "other_findings": len(others),
            "cost_usd": db.run_cost(case["run_id"])}


def refresh(bench_id: int) -> list[dict]:
    """Cases of a benchmark, grading any whose audit has finished since the last look."""
    out = []
    for c in db.rows("SELECT * FROM bench_cases WHERE bench_id=? ORDER BY id", (bench_id,)):
        if c["run_id"]:  # re-graded every look (cheap), so grading fixes apply to finished benchmarks
            res = grade(c)
            if res is not None and not (res["outcome"] == "deleted" and c["result"]):  # keep a deleted audit's grade
                db.update("bench_cases", c["id"], result=res)
                c["result"] = json.dumps(res)
        for k in ("meta", "truth", "result"):
            c[k] = json.loads(c[k]) if c.get(k) else None
        if c["run_id"] and not c["result"]:
            r = db.row("SELECT status, stage FROM runs WHERE id=?", (c["run_id"],))
            c["live"] = r and {"status": r["status"], "stage": r["stage"]}
        out.append(c)
    return out


OUTCOMES = ("proven", "found", "refuted", "screened_out", "wrong_spot", "not_scouted", "missed", "deleted", "cancelled")
UNGRADED = ("deleted", "cancelled")  # no verdict on the tool: left out of recall


def summary(cases: list[dict]) -> dict:
    done = [c for c in cases if c.get("result")]
    by = {o: sum(1 for c in done if c["result"]["outcome"] == o) for o in OUTCOMES}
    n = len([c for c in done if c["result"]["outcome"] not in UNGRADED])
    other = sum(c["result"].get("other_findings", 0) for c in done)
    return {"cases": len(cases), "graded": n, "errors": sum(1 for c in cases if c.get("error")),
            "running": sum(1 for c in cases if c.get("run_id") and not c.get("result")), "by_outcome": by,
            "recall": (by["proven"] + by["found"]) / n if n else None,
            "proven_rate": by["proven"] / n if n else None,
            "cost_usd": sum((c["result"] or {}).get("cost_usd", 0) for c in done),
            "other_findings": other}
