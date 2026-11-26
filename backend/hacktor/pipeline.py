"""The funnel: clone -> scout -> analyst -> screen -> validate -> dedup -> triage -> patch.

Each stage narrows the set so the expensive stages only see survivors
("filter false positives early": validating a false positive costs as much as
validating a true one).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from . import db, engines, kernel, repo as repomod, sandbox, schemas
from .config import WORK_DIR, EngineSpec, Routing, RunConfig, cross_of

SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4, None: 5}
CONF_RANK = {"high": 0, "medium": 1, "low": 2, None: 3}

_cancel: dict[int, threading.Event] = {}


class Cancelled(Exception):
    pass


class BudgetExceeded(Exception):
    pass


@dataclass
class Ctx:
    run_id: int
    cfg: RunConfig
    routing: Routing
    repo: Path = field(default=Path())
    work: Path = field(default=Path())
    repo_url: str = ""
    commit: str = ""
    mode: str = "harness"            # harness | kernel-vm (decided at the validate stage)
    blocked: dict[str, str] = field(default_factory=dict)   # engine -> reason
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self) -> None:
        if _cancel.get(self.run_id, threading.Event()).is_set():
            raise Cancelled()
        if db.run_cost(self.run_id) >= self.cfg.run_budget_usd:
            raise BudgetExceeded(f"run budget ${self.cfg.run_budget_usd:.2f} reached")

    def log(self, stage: str, msg: str, level: str = "info") -> None:
        db.event(self.run_id, stage, msg, level)

    def ask(self, stage: str, spec: EngineSpec, prompt_text: str, schema: dict, tag: str,
            fallback: bool = True) -> engines.AgentResult:
        """Run one agent call. If the engine is blocked for account/policy reasons
        (e.g. Codex Daybreak needs hardware-key auth), re-route to the other engine
        for the rest of the run instead of failing every call, unless fallback=False
        (the analyst stage, where the other engine already runs in parallel)."""
        self.check()
        if spec.engine in self.blocked:
            if not fallback:
                raise engines.EngineBlocked(self.blocked[spec.engine])
            spec = self._fallback(spec)
        try:
            return self._ask(stage, spec, prompt_text, schema, tag)
        except engines.EngineBlocked as e:
            with self._lock:
                first = spec.engine not in self.blocked
                self.blocked[spec.engine] = str(e)
            if first:
                self.log(stage, f"{spec.engine} is BLOCKED for this run ({e}). "
                         f"{'Re-routing its stages to the other engine.' if fallback else ''} "
                         "Fix: re-authenticate that CLI (for Codex Daybreak: log in with your hardware key).", "warn")
                db.update("runs", self.run_id, error=f"{spec.engine} blocked: {str(e)[:300]}")
            if not fallback:
                raise
            return self._ask(stage, self._fallback(spec), prompt_text, schema, tag)

    def _fallback(self, spec: EngineSpec) -> EngineSpec:
        other = "claude" if spec.engine == "codex" else "codex"
        if other in self.blocked:
            raise engines.EngineError("all engines blocked: " + "; ".join(self.blocked.values()))
        return EngineSpec(engine=other)  # type: ignore[arg-type]

    def _ask(self, stage, spec, prompt_text, schema, tag) -> engines.AgentResult:
        return engines.ask(
            spec, run_id=self.run_id, stage=stage, prompt_text=prompt_text, schema=schema,
            repo_dir=self.repo, workspace=self.work / "agents" / stage / tag, codex=self.cfg.codex,
            budget_usd=self.cfg.per_call_budget_usd, timeout_s=self.cfg.agent_timeout_s,
        )

    def pmap(self, stage: str, fn: Callable[[Any], None], items: Iterable[Any], workers: int | None = None) -> None:
        items = list(items)
        with ThreadPoolExecutor(max_workers=workers or self.cfg.concurrency) as ex:
            futs = {ex.submit(fn, it): it for it in items}
            for f in as_completed(futs):
                try:
                    f.result()
                except (Cancelled, BudgetExceeded):
                    for other in futs:
                        other.cancel()
                    raise
                except Exception as e:  # one bad item must not kill the stage
                    self.log(stage, f"item failed: {e}", "error")


def spec_label(s: EngineSpec) -> str:
    return s.engine + (f":{s.model}" if s.model else "")


# ============================================================================ entry
def start(run_id: int) -> threading.Thread:
    _cancel[run_id] = threading.Event()
    t = threading.Thread(target=run, args=(run_id,), daemon=True, name=f"run-{run_id}")
    t.start()
    return t


def cancel(run_id: int) -> bool:
    ev = _cancel.get(run_id)
    if ev:
        ev.set()
        return True
    return False


def run(run_id: int) -> None:
    r = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    cfg = RunConfig.model_validate_json(r["config"])
    ctx = Ctx(run_id=run_id, cfg=cfg, routing=cfg.resolved_routing())
    ctx.work = WORK_DIR / str(run_id)
    ctx.repo_url = r["repo_url"]
    db.update("runs", run_id, status="running")
    stages: list[tuple[str, Callable[[Ctx], None]]] = [
        ("clone", stage_clone), ("scout", stage_scout), ("analyst", stage_analyst),
        ("screen", stage_screen), ("validate", stage_validate), ("dedup", stage_dedup),
        ("triage", stage_triage), ("patch", stage_patch),
    ]
    try:
        for name, fn in stages:
            ctx.check()
            db.update("runs", run_id, stage=name)
            ctx.log(name, "stage started")
            t0 = time.time()
            fn(ctx)
            ctx.log(name, f"stage finished in {time.time() - t0:.0f}s")
        db.update("runs", run_id, status="done", stage="done", finished_at=time.time())
    except Cancelled:
        ctx.log("run", "cancelled by user", "warn")
        db.update("runs", run_id, status="cancelled", finished_at=time.time())
    except BudgetExceeded as e:
        ctx.log("run", str(e), "warn")
        db.update("runs", run_id, status="done", error=str(e), finished_at=time.time())
    except Exception as e:
        ctx.log("run", traceback.format_exc()[-2000:], "error")
        db.update("runs", run_id, status="failed", error=str(e)[:1000], finished_at=time.time())
    finally:
        _cancel.pop(run_id, None)


# ============================================================================ clone
def stage_clone(ctx: Ctx) -> None:
    r = db.row("SELECT repo_url FROM runs WHERE id=?", (ctx.run_id,))
    ctx.log("clone", f"cloning {r['repo_url']} (shallow{', sparse' if ctx.cfg.include_paths else ''})")
    path, sha = repomod.clone(r["repo_url"], ctx.run_id, ctx.cfg)
    ctx.repo = path
    files = repomod.source_files(path, ctx.cfg)
    prof = repomod.profile(path, files)
    prof["engines"] = engines.available()
    ok, info = sandbox.docker_ok()
    prof["sandbox"] = {"available": ok and sandbox.image_ok(ctx.cfg.sandbox_image), "info": info}
    ctx.commit = sha
    prof["kernel_tree"] = kernel.is_kernel_tree(path)
    db.update("runs", ctx.run_id, commit_sha=sha, profile=prof)
    ctx.log("clone", f"HEAD {sha[:12]}: {prof['files']} source files in scope")
    if not prof["files"]:
        raise RuntimeError("no source files in scope; check include_paths / extensions")


# ============================================================================ scout
def stage_scout(ctx: Ctx) -> None:
    files = repomod.source_files(ctx.repo, ctx.cfg)
    ranked = repomod.prerank(ctx.repo, files, ctx.cfg.max_scout_files)
    ctx.log("scout", f"heuristic pre-rank kept {len(ranked)} of {len(files)} files")
    heur = {p: s for p, s, _ in ranked}
    bs = ctx.cfg.scout_batch_size
    batches = [ranked[i:i + bs] for i in range(0, len(ranked), bs)]
    spec = ctx.routing.scout
    picked: dict[str, dict] = {}
    lock = threading.Lock()

    def one(ib: tuple[int, list]) -> None:
        i, batch = ib
        listing = "\n".join(f"- {p}  ({loc} lines, heuristic {s})" for p, s, loc in batch)
        res = ctx.ask("scout", spec, engines.prompt("scout", files=listing), schemas.SCOUT, f"b{i}")
        with lock:
            for t in res.data.get("targets", []):
                p = t["path"].lstrip("./")
                if not (ctx.repo / p).is_file():
                    continue
                if p not in picked or t["priority"] > picked[p]["priority"]:
                    picked[p] = {**t, "path": p}

    ctx.pmap("scout", one, enumerate(batches))
    chosen = sorted(picked.values(), key=lambda t: (-t["priority"], -heur.get(t["path"], 0)))[: ctx.cfg.max_targets]
    for t in chosen:
        db.execute(
            "INSERT INTO targets(run_id, path, priority, attack_surface, reason) VALUES (?,?,?,?,?)",
            (ctx.run_id, t["path"], t["priority"], t["attack_surface"], t["reason"]),
        )
    ctx.log("scout", f"{len(picked)} files flagged, {len(chosen)} targets selected")


# ============================================================================ analyst
EVIDENCE_KEYS = ("cwe", "violated_invariant", "source", "control", "sink", "impact", "counterevidence", "proof_gaps")


def _same_bug(a: dict, b: dict) -> bool:
    """Same root cause: same file and same function (or lines within a few rows), and a
    compatible bug class. A shared CWE alone is not a reason to merge (Codex Security)."""
    if a["file"] != b["file"]:
        return False
    same_place = (a.get("function") and a.get("function") == b.get("function")) or (
        a.get("line") is not None and b.get("line") is not None and abs(a["line"] - b["line"]) <= 8)
    if not same_place:
        return False
    ca, cb = (a.get("bug_class") or "").lower(), (b.get("bug_class") or "").lower()
    return not ca or not cb or ca == cb or ca in cb or cb in ca or a.get("line") == b.get("line")


def _merge_into(m: dict, c: dict) -> None:
    m["found_by"] |= c["found_by"]
    if CONF_RANK[c["confidence"]] < CONF_RANK[m["confidence"]]:
        m.update({k: v for k, v in c.items() if k != "found_by"})


def stage_analyst(ctx: Ctx) -> None:
    targets = db.rows("SELECT * FROM targets WHERE run_id=?", (ctx.run_id,))
    specs = ctx.routing.analyst
    ctx.log("analyst", f"{len(targets)} targets x {len(specs)} analyst engine(s): "
            + ", ".join(spec_label(s) for s in specs))
    all_cands: list[dict] = []
    lock = threading.Lock()

    def one(t: dict) -> None:
        p = engines.prompt("analyst", target=t["path"], attack_surface=t["attack_surface"] or "", reason=t["reason"] or "")
        results: list[tuple[EngineSpec, list[dict]]] = []
        analysis: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=len(specs)) as ex:
            futs = {ex.submit(ctx.ask, "analyst", s, p, schemas.ANALYST, f"t{t['id']}-{s.engine}", False): s
                    for s in specs}
            for f in as_completed(futs):
                s = futs[f]
                try:
                    d = f.result().data
                    results.append((s, d.get("candidates", [])))
                    analysis[spec_label(s)] = {"summary": d.get("summary"), "threat_model": d.get("threat_model"),
                                               "candidates": len(d.get("candidates", []))}
                except (Cancelled, BudgetExceeded):
                    raise
                except Exception as e:
                    analysis[spec_label(s)] = {"error": str(e)[:500]}
                    ctx.log("analyst", f"{t['path']} [{s.engine}] failed: {str(e)[:600]}", "error")
        n = 0
        with lock:
            for s, cands in results:
                for c in cands:
                    n += 1
                    all_cands.append({**c, "file": c["file"].lstrip("./"), "found_by": {s.engine}, "target_id": t["id"]})
        db.update("targets", t["id"], status="analyzed" if results else "failed", analysis=analysis)
        ctx.log("analyst", f"{t['path']}: {n} raw candidates")

    ctx.pmap("analyst", one, targets)

    # Dedup across the whole run before anything expensive (the OpenAI run counted 2,308
    # candidates *after* dedup). Catches both engines reporting the same bug and the same
    # bug reached from two different target files.
    merged: list[dict] = []
    for c in sorted(all_cands, key=lambda c: CONF_RANK[c["confidence"]]):
        for m in merged:
            if _same_bug(m, c):
                _merge_into(m, c)
                break
        else:
            merged.append(c)
    for c in merged:
        db.execute(
            "INSERT INTO findings(run_id, target_id, title, found_by, file, line, function, bug_class, "
            "description, attacker_input, preconditions, confidence, evidence, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ctx.run_id, c["target_id"], c["title"], "+".join(sorted(c["found_by"])), c["file"], c.get("line"),
             c.get("function"), c["bug_class"], c["description"], c["attacker_input"], c["preconditions"],
             c["confidence"], json.dumps({k: c.get(k) for k in EVIDENCE_KEYS}), time.time()),
        )
    both = sum(1 for c in merged if len(c["found_by"]) > 1)
    ctx.log("analyst", f"{len(all_cands)} raw candidates -> {len(merged)} after dedup ({both} found by both engines)")


# ============================================================================ screen
def _fp_feedback(ctx: Ctx) -> list[dict]:
    """Human 'false positive' verdicts on earlier audits of the same repository.
    Passed to the screener as evidence, applied only if the reason still holds (Codex Security)."""
    return db.rows(
        "SELECT f.title, f.file, f.function, f.bug_class, f.review_notes FROM findings f JOIN runs r ON r.id=f.run_id "
        "WHERE r.repo_url=? AND f.run_id<>? AND f.review_status='rejected'", (ctx.repo_url, ctx.run_id))


def stage_screen(ctx: Ctx) -> None:
    cands = db.rows("SELECT * FROM findings WHERE run_id=? AND status='candidate'", (ctx.run_id,))
    route = ctx.routing.screen
    feedback = _fp_feedback(ctx)
    if feedback:
        ctx.log("screen", f"{len(feedback)} human false-positive verdict(s) from earlier audits are available as evidence")

    def one(f: dict) -> None:
        spec = cross_of(f["found_by"], ctx.routing.analyst) if route == "cross" else route
        fb = [x for x in feedback if x["file"] == f["file"]][:10]
        p = engines.prompt("screen", finding=_finding_brief(f),
                           feedback=json.dumps(fb, indent=1) if fb else "none for this file")
        res = ctx.ask("screen", spec, p, schemas.SCREEN, f"f{f['id']}")
        d = res.data
        if res.engine != spec.engine:
            spec = EngineSpec(engine=res.engine)  # type: ignore[arg-type]
        status = "screened_out" if d["verdict"] == "drop" else ("kept" if d["sanitizer_detectable"] else "kept_static")
        db.update("findings", f["id"], status=status, screen_reason=d["reason"], severity=d["severity"],
                  cvss=d.get("cvss_score"), cvss_vector=d.get("cvss_vector"), privilege=d.get("attacker_privilege"),
                  screened_by=spec_label(spec), file=d["file"] or f["file"], line=d["line"],
                  function=d["function"] or f["function"])

    ctx.pmap("screen", one, cands)
    counts = db.rows("SELECT status, COUNT(*) n FROM findings WHERE run_id=? GROUP BY status", (ctx.run_id,))
    ctx.log("screen", "after screening: " + ", ".join(f"{c['status']}={c['n']}" for c in counts))


def _finding_brief(f: dict) -> dict:
    keys = ["title", "file", "line", "function", "bug_class", "description", "attacker_input",
            "preconditions", "confidence", "severity", "found_by", "privilege"]
    out = {k: f.get(k) for k in keys}
    if f.get("evidence"):
        try:
            out.update({k: v for k, v in json.loads(f["evidence"]).items() if v})
        except (TypeError, json.JSONDecodeError):
            pass
    return out


# ============================================================================ validate
SAFE_REL = re.compile(r"^(?!/)(?!.*\.\.)[\w./+-]{1,200}$")


def _pick_mode(ctx: Ctx) -> str:
    if ctx.cfg.validate_mode != "auto":
        return ctx.cfg.validate_mode
    return "kernel-vm" if kernel.is_kernel_tree(ctx.repo) else "harness"


def stage_validate(ctx: Ctx) -> None:
    prof = json.loads(db.row("SELECT profile FROM runs WHERE id=?", (ctx.run_id,))["profile"] or "{}")
    ctx.mode = _pick_mode(ctx)
    ok, info = sandbox.docker_ok()
    image_ready = ok and (kernel.image_ok(ctx.cfg) if ctx.mode == "kernel-vm" else sandbox.image_ok(ctx.cfg.sandbox_image))
    if not image_ready:
        img = ctx.cfg.kernel_image if ctx.mode == "kernel-vm" else ctx.cfg.sandbox_image
        why = info if not ok else f"image {img} not built (Settings → Sandbox, or the Dashboard checklist)"
        ctx.log("validate", f"SKIPPED ({ctx.mode}): sandbox unavailable: {why}. Kept findings stay unvalidated.", "warn")
        return

    kept = db.rows("SELECT * FROM findings WHERE run_id=? AND status='kept'", (ctx.run_id,))
    # OpenAI validated only candidates reachable by a low-privileged attacker without special
    # capabilities. Others still matter, but go to a human instead of the sandbox.
    allowed = set(ctx.cfg.validate_privileges)
    gated = [f for f in kept if f.get("privilege") and f["privilege"] not in allowed]
    for f in gated:
        db.update("findings", f["id"], status="kept_static", validation_log=[{
            "attempt": 0, "verdict": f"not auto-validated: requires a {f['privilege']} attacker "
                                     "(only low-privilege-reachable bugs are validated automatically)"}])
    kept = [f for f in kept if f not in gated]
    kept.sort(key=lambda f: (SEV_RANK.get(f["severity"], 5), CONF_RANK.get(f["confidence"], 3),
                             0 if "+" in (f["found_by"] or "") else 1))
    todo = kept[: ctx.cfg.max_validate]
    ctx.log("validate", f"mode {ctx.mode}: validating {len(todo)} of {len(kept)} kept findings with "
            f"{spec_label(ctx.routing.validate)}" + (f"; {len(gated)} need a privileged attacker → manual" if gated else ""))
    ctx.pmap("validate", lambda f: _validate_one(ctx, f, prof), todo)


def _write_poc(dirp: Path, files: list[dict]) -> None:
    dirp.mkdir(parents=True, exist_ok=True)
    for fl in files:
        rel = fl["path"].lstrip("/")
        if not SAFE_REL.match(rel):
            raise ValueError(f"unsafe PoC path {fl['path']!r}")
        out = dirp / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(fl["content"])


def _run_attempt(ctx: Ctx, f: dict, adir: Path, d: dict, src_repo: Path | None = None, commit: str | None = None,
                 patch: str | None = None) -> sandbox.SandboxResult:
    """Execute one PoC attempt in the right sandbox. Shared by validation, patch
    verification and revalidation so all three judge the same way."""
    if ctx.mode == "kernel-vm":
        vol = kernel.ensure_build(ctx.cfg, ctx.repo_url, commit or ctx.commit, d.get("kernel_config") or [],
                                  lambda m: ctx.log("validate", f"#{f['id']}: {m}"), patch=patch, work=ctx.work)
        return kernel.run_poc(ctx.cfg, vol, adir, d["build_cmd"])
    return sandbox.run(ctx.cfg, src_repo or ctx.repo, adir, d["build_cmd"], d["run_cmd"])


def _verdict(sr: sandbox.SandboxResult, f: dict, expected: list[str]) -> tuple[bool, str]:
    hit = bool(sr.sanitizer) and sandbox.matches(sr.frames, expected, f["file"], f["function"])
    if "[[BUILD_FAILED]]" in sr.output:
        return False, "build failed"
    if hit:
        return True, "REPRODUCED"
    if sr.sanitizer:
        return False, (f"{sr.sanitizer[:120]} fired but NOT in the claimed location "
                       f"(top frames: {[x.split(' ')[0] for x in sr.frames[:4]]}); this does not count")
    if sr.timed_out:
        return False, "timed out"
    return False, "ran cleanly, no sanitizer/KASAN report"


def _validate_one(ctx: Ctx, f: dict, prof: dict) -> None:
    deadline = time.time() + ctx.cfg.validate_timeout_s
    attempts: list[dict] = []
    base = ctx.work / "poc" / f"f{f['id']}"
    prompt_name = "validate_kernel" if ctx.mode == "kernel-vm" else "validate"
    for n in range(1, ctx.cfg.validate_attempts + 1):
        if time.time() > deadline:
            attempts.append({"attempt": n, "verdict": "gave up: time budget exhausted"})
            break
        history = json.dumps([{k: a.get(k) for k in ("attempt", "build_cmd", "run_cmd", "kernel_config", "verdict", "output_tail")}
                              for a in attempts], indent=1)
        p = engines.prompt(prompt_name, finding=_finding_brief(f), profile=prof, attempts=history or "[]")
        d = ctx.ask("validate", ctx.routing.validate, p, schemas.POC, f"f{f['id']}-a{n}").data
        if d["give_up"]:
            attempts.append({"attempt": n, "verdict": "agent gave up", "notes": d["notes"]})
            break
        adir = base / f"attempt-{n}"
        try:
            _write_poc(adir, d["files"])
        except ValueError as e:
            attempts.append({"attempt": n, "verdict": str(e)})
            continue
        try:
            sr = _run_attempt(ctx, f, adir, d)
        except RuntimeError as e:  # kernel fetch/build failure: infrastructure, not the PoC
            attempts.append({"attempt": n, "verdict": f"sandbox error: {str(e)[:300]}", "kernel_config": d.get("kernel_config")})
            ctx.log("validate", f"#{f['id']}: {str(e)[:300]}", "error")
            break
        hit, verdict = _verdict(sr, f, d["expected_frames"])
        attempts.append({"attempt": n, "build_cmd": d["build_cmd"], "run_cmd": d["run_cmd"],
                         "kernel_config": d.get("kernel_config"), "expected_frames": d["expected_frames"],
                         "notes": d["notes"], "verdict": verdict, "output_tail": sr.output[-6000:]})
        ctx.log("validate", f"#{f['id']} attempt {n}: {verdict.split(';')[0][:160]}")
        if hit:
            sig = kernel.signature(sr.sanitizer, sr.frames) if ctx.mode == "kernel-vm" else sandbox.signature(sr.sanitizer, sr.frames)
            db.update("findings", f["id"], status="reproduced", validation_log=attempts, validation_mode=ctx.mode,
                      sanitizer_report=sr.output[-20000:], dedup_key=sig,
                      poc={"files": d["files"], "build_cmd": d["build_cmd"], "run_cmd": d["run_cmd"],
                           "expected_frames": d["expected_frames"], "kernel_config": d.get("kernel_config") or [],
                           "mode": ctx.mode, "dir": str(adir)})
            return
    db.update("findings", f["id"], status="not_reproduced", validation_log=attempts, validation_mode=ctx.mode)


# ============================================================================ dedup
def stage_dedup(ctx: Ctx) -> None:
    rep = db.rows("SELECT * FROM findings WHERE run_id=? AND status='reproduced' ORDER BY id", (ctx.run_id,))
    seen: dict[str, int] = {}
    dups = 0
    for f in rep:
        k = f["dedup_key"]
        if k and k in seen:
            db.update("findings", f["id"], status="duplicate", duplicate_of=seen[k])
            dups += 1
        elif k:
            seen[k] = f["id"]
    ctx.log("dedup", f"{len(rep)} reproduced -> {len(rep) - dups} unique ({dups} duplicates by crash signature)")


# ============================================================================ triage
EXPLOIT_RANK = {"likely": 0, "plausible": 1, "unlikely": 2, "not-exploitable": 3, None: 4}


def stage_triage(ctx: Ctx) -> None:
    """Post-reproduction exploitability assessment (the OpenAI 'screening' step that sorts
    leaks from memory corruption and drops paths with no plausible exploitation). We assess
    and prioritise; we do not build weaponised exploits."""
    route = ctx.routing.triage
    if route is None:
        ctx.log("triage", "disabled for this routing preset")
        return
    rep = db.rows("SELECT * FROM findings WHERE run_id=? AND status='reproduced'", (ctx.run_id,))
    spec = cross_of(ctx.routing.validate.engine, ctx.routing.analyst) if route == "cross" else route
    ctx.log("triage", f"assessing {len(rep)} unique reproduced finding(s) with {spec_label(spec)}")

    def one(f: dict) -> None:
        poc = json.loads(f["poc"]) if f["poc"] else {}
        p = engines.prompt("triage", finding=_finding_brief(f), mode=f.get("validation_mode") or ctx.mode,
                           report=(f["sanitizer_report"] or "")[-8000:],
                           poc=json.dumps({k: poc.get(k) for k in ("build_cmd", "run_cmd", "kernel_config", "files")})[:12000])
        res = ctx.ask("triage", spec, p, schemas.TRIAGE, f"f{f['id']}")
        d = {**res.data, "by": res.engine}
        db.update("findings", f["id"], triage=d, severity=d["severity"], cvss=d["cvss_score"], cvss_vector=d["cvss_vector"])

    ctx.pmap("triage", one, rep)
    rows = db.rows("SELECT triage FROM findings WHERE run_id=? AND triage IS NOT NULL", (ctx.run_id,))
    dist: dict[str, int] = {}
    for r in rows:
        e = json.loads(r["triage"]).get("exploitability")
        dist[e] = dist.get(e, 0) + 1
    ctx.log("triage", "exploitability: " + (", ".join(f"{k}={v}" for k, v in dist.items()) or "none"))


# ============================================================================ patch
DIFF_FILE_RE = re.compile(r"^\+\+\+ (?:b/)?(\S+)", re.M)


def _triage_rank(f: dict) -> tuple:
    t = json.loads(f["triage"]) if f.get("triage") else {}
    return (EXPLOIT_RANK.get(t.get("exploitability"), 4), SEV_RANK.get(f["severity"], 5))


def stage_patch(ctx: Ctx) -> None:
    rep = db.rows("SELECT * FROM findings WHERE run_id=? AND status='reproduced'", (ctx.run_id,))
    rep.sort(key=_triage_rank)  # most exploitable first, like the OpenAI disclosure order
    todo = rep[: ctx.cfg.max_patch]
    ctx.log("patch", f"patching {len(todo)} unique reproduced findings with {spec_label(ctx.routing.patch)}")
    ctx.pmap("patch", lambda f: _patch_one(ctx, f), todo)
    _distinct_patches(ctx)


def _normalized_fix(diff: str) -> frozenset:
    files = tuple(sorted(set(DIFF_FILE_RE.findall(diff))))
    added = frozenset(l[1:].strip() for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++") and l[1:].strip())
    return frozenset({files}) | added


def _distinct_patches(ctx: Ctx) -> None:
    """Variant analysis: findings fixed by the same patch are one vulnerability
    (OpenAI counted 948 *distinct patches*, not 1,169 exploits)."""
    rows = db.rows("SELECT id, patch_diff FROM findings WHERE run_id=? AND status='reproduced' AND patch_status='verified' "
                   "ORDER BY id", (ctx.run_id,))
    seen: dict[frozenset, int] = {}
    merged = 0
    for r in rows:
        k = _normalized_fix(r["patch_diff"] or "")
        if k in seen:
            db.update("findings", r["id"], status="duplicate", duplicate_of=seen[k])
            merged += 1
        else:
            seen[k] = r["id"]
    if merged:
        ctx.log("patch", f"{merged} finding(s) share a fix with another finding → merged ({len(seen)} distinct patches)")


def _patch_one(ctx: Ctx, f: dict) -> None:
    poc = json.loads(f["poc"])
    p = engines.prompt("patch", finding=_finding_brief(f), sanitizer=(f["sanitizer_report"] or "")[-6000:])
    d = ctx.ask("patch", ctx.routing.patch, p, schemas.PATCH, f"f{f['id']}").data
    diff = d["diff"]
    db.update("findings", f["id"], patch_diff=diff, patch_explanation=d["explanation"])
    mode = poc.get("mode") or "harness"
    pdir = ctx.work / "patch" / f"f{f['id']}"
    shutil.rmtree(pdir, ignore_errors=True)
    touched = [t for t in DIFF_FILE_RE.findall(diff) if t != "/dev/null"]
    if not touched or any(not SAFE_REL.match(t) for t in touched):
        db.update("findings", f["id"], patch_status="failed", patch_review={"error": f"bad paths in diff: {touched}"})
        return

    rerun = pdir / "poc"
    _write_poc(rerun, poc["files"])
    if mode == "kernel-vm":
        # rebuild the kernel with the patch applied and boot the same PoC against it
        sub = Ctx(run_id=ctx.run_id, cfg=ctx.cfg, routing=ctx.routing, repo=ctx.repo, work=ctx.work,
                  repo_url=ctx.repo_url, commit=ctx.commit, mode="kernel-vm")
        try:
            sr = _run_attempt(sub, f, rerun, poc, patch=diff)
        except RuntimeError as e:
            db.update("findings", f["id"], patch_status="failed", patch_review={"error": str(e)[:1500]})
            ctx.log("patch", f"#{f['id']}: {str(e)[:200]}", "warn")
            return
    else:
        # apply to copies of just the touched files, mount them over /src
        tree = pdir / "tree"
        tree.mkdir(parents=True)
        for rel in touched:
            if not (ctx.repo / rel).is_file():
                db.update("findings", f["id"], patch_status="failed", patch_review={"error": f"diff touches a missing file: {rel}"})
                return
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ctx.repo / rel, tree / rel)
        (pdir / "fix.diff").write_text(diff if diff.endswith("\n") else diff + "\n")
        ap = None
        for strip in ("-p1", "-p0"):
            ap = subprocess.run(["patch", strip, "--forward", "--batch", "-d", str(tree), "-i", str(pdir / "fix.diff")],
                                capture_output=True, text=True)
            if ap.returncode == 0:
                break
        if ap is None or ap.returncode != 0:
            db.update("findings", f["id"], patch_status="failed",
                      patch_review={"error": "diff does not apply", "output": ((ap.stdout + ap.stderr) if ap else "")[-2000:]})
            ctx.log("patch", f"#{f['id']}: diff does not apply", "warn")
            return
        sr = sandbox.run(ctx.cfg, ctx.repo, rerun, poc["build_cmd"], poc["run_cmd"], overlays={rel: tree / rel for rel in touched})

    fixed = "[[BUILD_FAILED]]" not in sr.output and not sr.sanitizer and not sr.timed_out
    review: dict[str, Any] = {"poc_rerun": "crash gone" if fixed else
                              ("build failed with patch" if "[[BUILD_FAILED]]" in sr.output else f"still crashes: {sr.sanitizer}"),
                              "poc_rerun_tail": sr.output[-3000:]}
    rv_route = ctx.routing.patch_review
    if rv_route is not None and fixed:
        rv_spec = cross_of(ctx.routing.patch.engine, ctx.routing.analyst) if rv_route == "cross" else rv_route
        try:
            rv = ctx.ask("patch_review", rv_spec, engines.prompt("patch_review", finding=_finding_brief(f), diff=diff),
                         schemas.PATCH_REVIEW, f"f{f['id']}")
            review["review"] = {**rv.data, "by": rv.engine}
        except (Cancelled, BudgetExceeded):
            raise
        except Exception as e:
            review["review"] = {"error": str(e)}
    status = "verified" if fixed and review.get("review", {}).get("verdict", "approve") == "approve" else "failed"
    db.update("findings", f["id"], patch_status=status, patch_review=review)
    ctx.log("patch", f"#{f['id']}: patch {status} ({review['poc_rerun']})")


# ============================================================================ revalidate (on demand)
def revalidate(fid: int) -> None:
    """Before disclosure: fetch the repository's latest commit and replay the stored PoC
    against it (OpenAI: 'revalidate against current code; patches land quickly')."""
    f = db.row("SELECT * FROM findings WHERE id=?", (fid,))
    r = db.row("SELECT * FROM runs WHERE id=?", (f["run_id"],))
    cfg = RunConfig.model_validate_json(r["config"])
    poc = json.loads(f["poc"]) if f["poc"] else None
    out: dict[str, Any] = {"at": time.time(), "state": "running"}
    db.update("findings", fid, revalidation=out)
    work = WORK_DIR / str(r["id"]) / "reval" / f"f{fid}-{int(time.time())}"
    try:
        sub_cfg = cfg.model_copy(update={"include_paths": sorted(set(cfg.include_paths) | {str(Path(f["file"]).parent) or "."})
                                         if cfg.include_paths else []})
        path, sha = repomod.clone_to(r["repo_url"], work / "repo", sub_cfg)
        out["sha"] = sha
        out["same_commit"] = sha == r["commit_sha"]
        old = (repomod.REPOS_DIR.glob(f"{r['id']}-*"))
        old_repo = next(old, None)
        new_file = path / f["file"]
        if not new_file.exists():
            out.update(state="done", result="file_gone", detail=f"{f['file']} no longer exists on the latest commit")
            return
        if old_repo and (old_repo / f["file"]).exists():
            out["file_changed"] = (old_repo / f["file"]).read_bytes() != new_file.read_bytes()
        if not poc:
            out.update(state="done", result="no_poc",
                       detail="no stored PoC (finding was not reproduced); compare the source manually")
            return
        ok, info = sandbox.docker_ok()
        mode = poc.get("mode") or "harness"
        if not ok or not (kernel.image_ok(cfg) if mode == "kernel-vm" else sandbox.image_ok(cfg.sandbox_image)):
            out.update(state="done", result="no_sandbox", detail=f"sandbox unavailable: {info}")
            return
        ctx = Ctx(run_id=r["id"], cfg=cfg, routing=cfg.resolved_routing(), repo=path, work=work,
                  repo_url=r["repo_url"], commit=sha, mode=mode)
        pdir = work / "poc"
        _write_poc(pdir, poc["files"])
        sr = _run_attempt(ctx, f, pdir, poc, src_repo=path, commit=sha)
        hit, verdict = _verdict(sr, f, poc.get("expected_frames", []))
        if hit:
            out.update(result="still_reproduces", detail="the stored PoC still triggers the bug on the latest commit")
        elif "build failed" in verdict:
            out.update(result="poc_broken", detail="the PoC no longer builds against the latest code; check manually")
        else:
            out.update(result="not_reproduced", detail=f"no longer reproduces ({verdict}); likely fixed upstream")
        out.update(state="done", output_tail=sr.output[-4000:])
    except Exception as e:
        out.update(state="done", result="error", detail=str(e)[:800])
    finally:
        db.update("findings", fid, revalidation=out)
        shutil.rmtree(work / "repo", ignore_errors=True)
