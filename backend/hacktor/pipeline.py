"""The funnel: clone -> scout -> analyst -> screen -> validate -> dedup -> triage -> patch.

Each stage narrows the set so the expensive stages only see survivors
("filter false positives early": validating a false positive costs as much as
validating a true one).
"""
from __future__ import annotations

import json
import os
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

from . import db, deps, engines, kernel, notify, procs, repo as repomod, sandbox, schemas
from .config import REPOS_DIR, WORK_DIR, EngineSpec, Routing, RunConfig, cross_of

SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4, None: 5}
CONF_RANK = {"high": 0, "medium": 1, "low": 2, None: 3}

_cancel: dict[int, threading.Event] = {}
RETRY_BASE_S = 30  # first retry after a transient engine error; x3 each time, x2 for rate limits


def _rel(p: str) -> str:
    """Normalise an agent-reported path to repo-relative ('./a/b.c' -> 'a/b.c'). Not lstrip('./'),
    which would also eat the dot of '.github/...' or '../'."""
    p = p.strip()
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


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
    deps_dir: Path | None = None     # /deps for PoC containers, once prepared (install_deps)
    deps_note: str = ""              # what /deps holds, for the PoC prompts
    blocked: dict[str, str] = field(default_factory=dict)   # engine -> reason
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def cancelled(self) -> bool:
        ev = _cancel.get(self.run_id)
        return bool(ev and ev.is_set())

    def check(self) -> None:
        if self.cancelled():
            raise Cancelled()
        if db.run_cost(self.run_id) >= self.cfg.run_budget_usd:
            raise BudgetExceeded(f"run budget ${self.cfg.run_budget_usd:.2f} reached")
        if self.cfg.run_token_budget and db.run_tokens(self.run_id) >= self.cfg.run_token_budget:
            raise BudgetExceeded(f"run token budget {self.cfg.run_token_budget:,} reached")

    def log(self, stage: str, msg: str, level: str = "info") -> None:
        db.event(self.run_id, stage, msg, level)

    def ask(self, stage: str, spec: EngineSpec, prompt_text: str, schema: dict, tag: str,
            fallback: bool = True, context: list[tuple[str, int | None]] | None = None) -> engines.AgentResult:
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
            return self._ask(stage, spec, prompt_text, schema, tag, context)
        except engines.EngineRefused as e:
            # one model's safeguards declined this item: let another engine this audit already uses try it
            alt = next((x for x in self._configured() if x.engine != spec.engine and x.engine not in self.blocked), None)
            if alt is None or not fallback:  # analysts: the other engines already cover the target
                raise
            self.log(stage, f"{spec_label(spec)} declined [{tag}] ({str(e)[:120]}); retrying on {spec_label(alt)}", "warn")
            return self._ask(stage, alt, prompt_text, schema, tag, context)
        except engines.EngineBlocked as e:
            with self._lock:
                first = spec.engine not in self.blocked
                self.blocked[spec.engine] = str(e)
            if first:
                self.log(stage, f"{spec.engine} is BLOCKED for this run ({e}). "
                         f"{'Re-routing its stages to the other engine.' if fallback else ''} "
                         "Fix: re-authenticate that CLI (for Codex Daybreak: log in with your hardware key).", "warn")
                msg = str(e)
                db.update("runs", self.run_id, error=(msg if msg.startswith(spec.engine) else f"{spec.engine} blocked: {msg}")[:300])
            if not fallback:
                raise
            return self._ask(stage, self._fallback(spec), prompt_text, schema, tag, context)

    def _configured(self) -> list[EngineSpec]:
        r = self.routing
        specs = [*r.analyst, r.scout, r.validate, r.patch]
        specs += [x for x in (r.screen, r.patch_review, r.triage, r.ai_validate) if isinstance(x, EngineSpec)]
        return specs

    def _fallback(self, spec: EngineSpec) -> EngineSpec:
        other = next((e for e in ("codex", "claude") if e != spec.engine and e not in self.blocked), None)
        if other is None:
            raise engines.EngineError("all engines blocked: " + "; ".join(self.blocked.values()))
        return EngineSpec(engine=other)  # type: ignore[arg-type]

    def _ask(self, stage, spec, prompt_text, schema, tag, context=None) -> engines.AgentResult:
        """One engine call, retried with backoff on transient errors (network, 5xx, overloaded,
        rate limits). Policy blocks and timeouts are not retried."""
        tries = self.cfg.agent_retries
        for i in range(tries + 1):
            try:
                return engines.ask(
                    spec, run_id=self.run_id, stage=stage, prompt_text=prompt_text, schema=schema,
                    repo_dir=self.repo, workspace=self.work / "agents" / stage / tag, codex=self.cfg.codex,
                    budget_usd=self.cfg.per_call_budget_usd, timeout_s=self.cfg.agent_timeout_s, context=context,
                )
            except (engines.EngineBlocked, engines.EngineTimeout, engines.EngineRefused):
                raise
            except engines.EngineError as e:
                self.check()  # killed by Cancel / budget gone: report that, not the engine error
                if i == tries:
                    raise
                wait = RETRY_BASE_S * 3 ** i * (2 if isinstance(e, engines.EngineRateLimited) else 1)
                self.log(stage, f"{spec_label(spec)} [{tag}] failed ({str(e)[:200]}); retry {i + 1}/{tries} in {wait}s", "warn")
                ev = _cancel.get(self.run_id)
                if ev.wait(wait) if ev else time.sleep(wait):
                    raise Cancelled()
        raise AssertionError("unreachable")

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
                    if not self.cancelled():  # after Cancel, killed calls fail; that's not news
                        self.log(stage, f"item failed: {e}", "error")
        if self.cancelled():
            raise Cancelled()


def spec_label(s: EngineSpec) -> str:
    return s.engine + (f":{s.model}" if s.model else "")


# ============================================================================ entry
def start(run_id: int) -> threading.Thread:
    _cancel[run_id] = threading.Event()
    t = threading.Thread(target=run, args=(run_id,), daemon=True, name=f"run-{run_id}")
    t.start()
    return t


def cancel(run_id: int) -> bool:
    """Stop an audit now: flag it, then kill its agent processes and sandbox containers
    (otherwise an in-flight agent call could keep running, and billing, for up to agent_timeout_s)."""
    ev = _cancel.get(run_id)
    if ev:
        ev.set()
        procs.kill(run_id)
        return True
    return False


def _cleanup(run_id: int, cfg: RunConfig) -> None:
    """Free disk after an audit: the clone (GBs for kernels/browsers), agent workspaces and
    patched-source copies. PoCs, logs and everything in the DB are kept."""
    if not cfg.keep_clone:
        for p in REPOS_DIR.glob(f"{run_id}-*"):
            shutil.rmtree(p, ignore_errors=True)
    work = WORK_DIR / str(run_id)
    shutil.rmtree(work / "agents", ignore_errors=True)
    for t in (work / "patch").glob("f*/tree"):
        shutil.rmtree(t, ignore_errors=True)


def run(run_id: int) -> None:
    r = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    cfg = RunConfig.model_validate_json(r["config"])
    ctx = Ctx(run_id=run_id, cfg=cfg, routing=cfg.resolved_routing())
    ctx.work = WORK_DIR / str(run_id)
    ctx.repo_url = r["repo_url"]
    db.update("runs", run_id, status="running")
    if cfg.uses_codex() and not cfg.codex.priced():
        ctx.log("run", "Codex prices are 0 (Settings → Codex), so Codex spend is NOT counted toward "
                       f"the ${cfg.run_budget_usd:.0f} audit budget; only Claude spend is.", "warn")
    stages: list[tuple[str, Callable[[Ctx], None]]] = [
        ("clone", stage_clone), ("scout", stage_scout), ("analyst", stage_analyst),
        ("screen", stage_screen), ("validate", stage_validate), ("ai_validate", stage_ai_validate), ("dedup", stage_dedup),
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
        procs.forget(run_id)
        try:
            _cleanup(run_id, cfg)
        except Exception as e:
            ctx.log("run", f"cleanup failed: {e}", "warn")
        notify.run_finished(run_id)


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
        raise RuntimeError("no source files in scope: nothing under the include paths matches the file extensions "
                           f"({', '.join(ctx.cfg.include_paths) or 'whole repository'}; {len(ctx.cfg.extensions)} extensions). "
                           "Check Include paths, or add the repository's language under Settings → General → File extensions.")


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
                p = _rel(t["path"])
                if not (ctx.repo / p).is_file():
                    continue
                if p not in picked or t["priority"] > picked[p]["priority"]:
                    picked[p] = {**t, "path": p}

    ctx.pmap("scout", one, enumerate(batches))
    chosen = sorted(picked.values(), key=lambda t: (-t["priority"], -heur.get(t["path"], 0)))[: ctx.cfg.max_targets]
    # Free target slots go to the best-scored files the scout passed over: in small scopes the
    # scout skipping a file is the most common reason a real bug is never looked at.
    room = ctx.cfg.max_targets - len(chosen)
    fill = [{"path": p, "priority": 1, "attack_surface": "", "reason": "heuristic fill-in (scout passed it over)"}
            for p, _, _ in ranked if p not in picked][: max(room, 0)]
    if fill:
        ctx.log("scout", f"{len(fill)} free target slot(s) filled from the heuristic ranking")
    chosen += fill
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
        # an engine benched for this run (logged once when it happened) is skipped quietly
        live = [s for s in specs if s.engine not in ctx.blocked]
        for s in specs:
            if s not in live:
                analysis[spec_label(s)] = {"skipped": f"{s.engine} blocked for this run"}
        if not live:
            raise engines.EngineError("every analyst engine is blocked: " + "; ".join(ctx.blocked.values()))
        with ThreadPoolExecutor(max_workers=len(live)) as ex:
            futs = {ex.submit(ctx.ask, "analyst", s, p, schemas.ANALYST, f"t{t['id']}-{s.engine}", False, [(t["path"], None)]): s
                    for s in live}
            for f in as_completed(futs):
                s = futs[f]
                try:
                    d = f.result().data
                    results.append((s, d.get("candidates", [])))
                    analysis[spec_label(s)] = {"summary": d.get("summary"), "threat_model": d.get("threat_model"),
                                               "candidates": len(d.get("candidates", []))}
                except (Cancelled, BudgetExceeded):
                    raise
                except engines.EngineBlocked as e:  # Ctx.ask already logged the block once
                    analysis[spec_label(s)] = {"skipped": str(e)[:300]}
                except Exception as e:
                    analysis[spec_label(s)] = {"error": str(e)[:500]}
                    ctx.log("analyst", f"{t['path']} [{s.engine}] failed: {str(e)[:600]}", "error")
        n = 0
        with lock:
            for s, cands in results:
                for c in cands:
                    c, problems = engines.conform(c, schemas.ANALYST["properties"]["candidates"]["items"])
                    if problems or not c.get("file"):  # one malformed candidate must not sink the audit
                        ctx.log("analyst", f"{t['path']} [{s.engine}]: skipped a malformed candidate ({'; '.join(problems[:3]) or 'no file'})", "warn")
                        continue
                    n += 1
                    all_cands.append({**c, "file": _rel(c["file"]), "found_by": {s.engine}, "target_id": t["id"]})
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
        res = ctx.ask("screen", spec, p, schemas.SCREEN, f"f{f['id']}", context=_ctx_of(f))
        d = res.data
        if res.engine != spec.engine:
            spec = EngineSpec(engine=res.engine)  # type: ignore[arg-type]
        # two analyst engines finding it independently outweighs one screener dismissing it
        doubt = _doubtful_drop(d) or (d["verdict"] == "drop" and "+" in (f.get("found_by") or ""))
        if d["verdict"] == "drop" and not doubt:
            status = "screened_out"
        else:  # a drop the screener could not back with a concrete guard goes to the AI validator, not the bin
            status = "kept" if d["sanitizer_detectable"] and not doubt else "kept_static"
        db.update("findings", f["id"], status=status, screen_reason=d["reason"], severity=d["severity"], screen_doubt=int(doubt),
                  cvss=d.get("cvss_score"), cvss_vector=d.get("cvss_vector"), privilege=d.get("attacker_privilege"),
                  screened_by=spec_label(spec), file=_rel(d["file"]) if d["file"] else f["file"], line=d["line"],
                  function=d["function"] or f["function"])

    ctx.pmap("screen", one, cands)
    doubts = db.row("SELECT COUNT(*) n FROM findings WHERE run_id=? AND screen_doubt=1", (ctx.run_id,))["n"]
    if doubts:
        ctx.log("screen", f"{doubts} doubtful drop(s) (no concrete guard cited) passed on to the AI validator")
    counts = db.rows("SELECT status, COUNT(*) n FROM findings WHERE run_id=? GROUP BY status", (ctx.run_id,))
    ctx.log("screen", "after screening: " + ", ".join(f"{c['status']}={c['n']}" for c in counts))


def _doubtful_drop(d: dict) -> bool:
    """Benchmarks on real CVEs showed the screener dropping true bugs on a hunch. A drop only
    sticks when it is certain AND names the guard / reason; anything else is a doubt."""
    if d.get("verdict") != "drop":
        return False
    return d.get("drop_certainty") != "certain" or not (d.get("blocking_evidence") or "").strip()


def _ctx_of(f: dict) -> list[tuple[str, int | None]]:
    """Source the gateway engine gets inlined (CLI agents read the repo themselves)."""
    return [(f.get("file") or "", int(f.get("line") or 1))]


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
        ctx.log("validate", f"SKIPPED ({ctx.mode}): sandbox unavailable: {why}. The AI validator judges kept findings instead.", "warn")
        return

    kept = db.rows("SELECT * FROM findings WHERE run_id=? AND status='kept'", (ctx.run_id,))
    if kept:
        ensure_deps(ctx, "validate")
    # OpenAI validated only candidates reachable by a low-privileged attacker without special
    # capabilities. Others still matter, but go to a human instead of the sandbox.
    allowed = set(ctx.cfg.validate_privileges)
    gated = [f for f in kept if f.get("privilege") and f["privilege"] not in allowed]
    for f in gated:
        db.update("findings", f["id"], status="kept_static", validation_log=[{
            "attempt": 0, "verdict": f"not crash-validated: requires a {f['privilege']} attacker "
                                     "(the crash sandbox only takes low-privilege-reachable bugs; the AI validator judges it)"}])
    kept = [f for f in kept if f not in gated]
    kept.sort(key=lambda f: (SEV_RANK.get(f["severity"], 5), CONF_RANK.get(f["confidence"], 3),
                             0 if "+" in (f["found_by"] or "") else 1))
    todo = kept[: ctx.cfg.max_validate]
    ctx.log("validate", f"mode {ctx.mode}: validating {len(todo)} of {len(kept)} kept findings with "
            f"{spec_label(ctx.routing.validate)}" + (f"; {len(gated)} need a privileged attacker → AI validator" if gated else ""))
    ctx.pmap("validate", lambda f: _validate_one(ctx, f, prof), todo)


# ========================================================================= AI validate


def stage_ai_validate(ctx: Ctx) -> None:
    """Every finding the crash sandbox could not decide gets an independent AI verdict (with an
    optional sandbox PoC that shows the effect), so only genuinely unclear ones reach a human
    as "needs manual validation". Humans still review everything at the end."""
    route = ctx.routing.ai_validate
    # also the ones whose crash PoC failed (a non-crash bug framed as a crash, or a weak harness)
    todo = db.rows("SELECT * FROM findings WHERE run_id=? AND status IN ('kept_static','kept','not_reproduced')", (ctx.run_id,))
    if not todo:
        return
    if route is None:
        ctx.log("ai_validate", f"AI validator is off in the routing: {len(todo)} finding(s) stay for manual validation")
        return
    todo.sort(key=lambda f: (f["status"] == "not_reproduced", bool(f.get("screen_doubt")),
                             SEV_RANK.get(f["severity"], 5), CONF_RANK.get(f["confidence"], 3)))
    if len(todo) > ctx.cfg.max_ai_validate:
        ctx.log("ai_validate", f"{len(todo) - ctx.cfg.max_ai_validate} finding(s) over the AI validation limit stay manual", "warn")
    todo = todo[: ctx.cfg.max_ai_validate]
    ok, _ = sandbox.docker_ok()
    can_run = ok and ctx.mode != "kernel-vm" and sandbox.image_ok(ctx.cfg.sandbox_image)
    if can_run:
        ensure_deps(ctx, "ai_validate")
    ctx.log("ai_validate", f"AI-validating {len(todo)} finding(s) the sandbox could not decide"
            + ("" if can_run else " (sandbox unavailable: reasoning only, no PoC runs)"))
    ctx.pmap("ai_validate", lambda f: _ai_validate_one(ctx, f, route, can_run), todo)


def _why_not_sandboxed(f: dict) -> str:
    log = f.get("validation_log")
    try:
        last = (json.loads(log) if isinstance(log, str) else log or [])[-1].get("verdict")
    except (IndexError, AttributeError, TypeError, json.JSONDecodeError):
        last = None
    if f.get("screen_doubt"):
        return ("the screener leaned towards a false positive but could not cite a concrete guard "
                f"(its reason: {(f.get('screen_reason') or '')[:400]}). Check that reason against the code")
    if f["status"] == "not_reproduced":
        return (f"a crash PoC was tried and did not reproduce ({last or 'no crash'}). That is not proof it is "
                "false: the bug may not be a crash at all (e.g. pollution, injection, logic), or the harness was weak")
    if f["status"] == "kept":
        return last or "over the PoC limit, or the sandbox was unavailable"
    return last or "not demonstrable as a crash (screener: not sanitizer/panic/exception detectable)"


def _ai_validate_one(ctx: Ctx, f: dict, route, can_run: bool) -> None:
    spec = cross_of(f["found_by"], ctx.routing.analyst) if route == "cross" else route
    rounds: list[dict] = []
    d: dict = {}
    pushed = False
    for n in range(ctx.cfg.ai_poc_rounds + 1):
        last = n == ctx.cfg.ai_poc_rounds or not can_run
        note = ("PoC rounds left: none. Give a final verdict (confirmed / refuted / inconclusive)." if last
                else f"PoC rounds left: {ctx.cfg.ai_poc_rounds - n}.")
        p = engines.prompt("ai_validate", finding=_finding_brief(f), why=_why_not_sandboxed(f), deps=_deps_prompt(ctx),
                           rounds=(json.dumps(rounds, indent=1) if rounds else "none yet") + "\n\n" + note)
        try:
            res = ctx.ask("ai_validate", spec, p, schemas.AI_VALIDATE, f"f{f['id']}-r{n}", context=_ctx_of(f))
        except (Cancelled, BudgetExceeded):
            raise
        except engines.EngineError as e:
            ctx.log("ai_validate", f"#{f['id']}: validator failed ({str(e)[:200]}); stays for manual validation", "warn")
            db.update("findings", f["id"], status="not_reproduced" if f["status"] == "not_reproduced" else "kept_static",
                      ai_validation={"verdict": "error", "reasoning": str(e)[:500], "by": spec.engine, "rounds": rounds})
            return
        d = res.data
        if d["verdict"] == "confirmed" and not any(r.get("round") for r in rounds) and not last and not pushed:
            # A confirmation from reasoning alone was rubber-stamping in benchmarks (same model finding and
            # judging). Ask for the evidence first.
            pushed = True
            rounds.append({"round": 0, "note": "Confirmation not accepted without a test. Write a PoC that runs the "
                           "real code from /src on the attacker input and prints the effect."})
            continue
        if d["verdict"] == "refuted" and not rounds and not last and not pushed:
            # Benchmarks: validators refuted real CVEs on reasoning alone. Make it test the guard first.
            pushed = True
            rounds.append({"round": 0, "note": "Refutation not accepted without a test. Write a PoC that feeds the "
                           "attacker input through the guard you believe blocks it and prints what happens."})
            continue
        if d["verdict"] != "needs_poc" or last or not d["poc"]["files"]:
            break
        adir = ctx.work / "ai-poc" / f"f{f['id']}" / f"round-{n + 1}"
        try:
            _write_poc(adir, d["poc"]["files"])
            sr = sandbox.run(ctx.cfg, ctx.repo, adir, d["poc"]["build_cmd"], d["poc"]["run_cmd"], run_id=ctx.run_id,
                             deps=ctx.deps_dir)
            out = sr.output[-6000:] + ("\n[[TIMED OUT]]" if sr.timed_out else "")
        except ValueError as e:
            out = f"PoC rejected: {e}"
        rounds.append({"round": n + 1, "build_cmd": d["poc"]["build_cmd"], "run_cmd": d["poc"]["run_cmd"],
                       "expected_evidence": d["poc"]["expected_evidence"], "output_tail": out,
                       "real_code": _uses_real_code(f, d["poc"])})
        ctx.log("ai_validate", f"#{f['id']}: PoC round {n + 1} ran in the sandbox")
    verdict = d.get("verdict", "inconclusive")
    if verdict == "needs_poc":
        verdict = "inconclusive"
    ran = [r for r in rounds if r.get("round")]
    if verdict == "refuted" and not ran and _echo_of_screener(f, res.engine):
        # the same engine that doubted it at screening refuting it again, untested, is not a second opinion
        ctx.log("ai_validate", f"#{f['id']}: untested refutation by the screener's own engine; kept for human review")
        verdict = "inconclusive"
    if verdict == "confirmed" and can_run and not any(r.get("real_code") for r in ran):
        # the orchestrator, not the model, decides what counts as proof: no PoC that drove the real
        # code ran, so this is a lead for a human, not a confirmation
        ctx.log("ai_validate", f"#{f['id']}: confirmed without a PoC that ran the real code; kept for human review")
        verdict = "inconclusive"
    status = {"confirmed": "ai_confirmed", "refuted": "ai_refuted"}.get(
        verdict, "not_reproduced" if f["status"] == "not_reproduced" else "kept_static")
    db.update("findings", f["id"], status=status, ai_validation={
        "verdict": verdict, "confidence": d.get("confidence"), "reasoning": d.get("reasoning"),
        "evidence": d.get("evidence"), "exploit_scenario": d.get("exploit_scenario"), "by": res.engine,
        "proof": "sandbox" if verdict == "confirmed" and ran else ("reasoning" if verdict == "confirmed" else None),
        "rounds": rounds, "poc": d.get("poc") if rounds else None})
    ctx.log("ai_validate", f"#{f['id']}: {verdict} ({d.get('confidence')}) by {spec_label(spec)}"
            + (f" after {len(ran)} sandbox PoC round(s)" if ran else ""))
    if status == "ai_confirmed":
        notify.reproduced(f["id"], "AI-validated")


def _uses_real_code(f: dict, poc: dict) -> bool:
    """Did the PoC load the project's own code (vs. a reimplementation)? It must reference the
    mounted source (/src, or /deps where builds and the full tree live) and the target file's
    module / file name."""
    text = "\n".join([poc.get("build_cmd") or "", poc.get("run_cmd") or "",
                      *[fl.get("content") or "" for fl in poc.get("files") or []]])
    stem = Path(f.get("file") or "").stem
    return ("/src" in text or "/deps" in text) and bool(stem) and stem in text


def _echo_of_screener(f: dict, engine: str) -> bool:
    return bool(f.get("screen_doubt")) and (f.get("screened_by") or "").split(":")[0] == engine


_deps_lock = threading.Lock()


def ensure_deps(ctx: Ctx, stage: str) -> None:
    """Install dependencies / build the project once per audit (opt-in), before the first PoC."""
    if not ctx.cfg.install_deps or ctx.mode == "kernel-vm" or ctx.deps_dir is not None:
        return
    with _deps_lock:
        if ctx.deps_dir is not None:
            return
        note = deps.widen_checkout(ctx.repo, ctx.run_id)
        if note:
            ctx.log(stage, note)
        ctx.log(stage, "installing dependencies / building the project for PoCs (network on for this step only)")
        t0 = time.time()
        d = ctx.work / "deps"
        summary = deps.prepare(ctx.cfg, ctx.repo, d, ctx.run_id)
        ctx.deps_dir, ctx.deps_note = d, summary
        ctx.log(stage, f"dependencies ready in {time.time() - t0:.0f}s: " + "; ".join(summary.splitlines()[:12])[:900])


def _deps_prompt(ctx: Ctx) -> str:
    if ctx.deps_dir is None:
        return ("No dependencies are installed (install_deps is off): stub third-party packages, and the "
                "project's other files may be missing if the clone was scoped to include paths.")
    return deps.USAGE + ctx.deps_note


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
                                  lambda m: ctx.log("validate", f"#{f['id']}: {m}"), patch=patch, work=ctx.work,
                                  run_id=ctx.run_id)
        return kernel.run_poc(ctx.cfg, vol, adir, d["build_cmd"], run_id=ctx.run_id)
    return sandbox.run(ctx.cfg, src_repo or ctx.repo, adir, d["build_cmd"], d["run_cmd"], run_id=ctx.run_id, deps=ctx.deps_dir)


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
    return False, "ran cleanly: no sanitizer/KASAN report, panic or uncaught exception"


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
        p = engines.prompt(prompt_name, finding=_finding_brief(f), profile=prof, attempts=history or "[]",
                           deps=_deps_prompt(ctx))
        try:
            d = ctx.ask("validate", ctx.routing.validate, p, schemas.POC, f"f{f['id']}-a{n}", context=_ctx_of(f)).data
        except engines.EngineRefused as e:
            attempts.append({"attempt": n, "verdict": f"engine declined to write a PoC: {str(e)[:300]}"})
            db.update("findings", f["id"], status="kept_static", validation_log=attempts)
            ctx.log("validate", f"#{f['id']}: the engine declined to write a PoC; handed to the AI validator", "warn")
            return
        except (Cancelled, BudgetExceeded):
            raise
        except engines.EngineError as e:
            attempts.append({"attempt": n, "verdict": f"engine error: {str(e)[:300]}"})
            db.update("findings", f["id"], status="kept_static", validation_log=attempts)
            ctx.log("validate", f"#{f['id']}: PoC agent failed ({str(e)[:200]}); handed to the AI validator", "warn")
            return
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
            notify.reproduced(f["id"])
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
        res = ctx.ask("triage", spec, p, schemas.TRIAGE, f"f{f['id']}", context=_ctx_of(f))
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


MAX_COPY_FILES = 20000


def _copy_dir(src: Path, dst: Path) -> None:
    n = sum(len(fs) for _, _, fs in os.walk(src))
    if n > MAX_COPY_FILES:
        raise ValueError(f"patch adds a file under {src.name or 'the repository root'}, which would mean copying "
                         f"{n} files to test it; verify this patch manually")
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)


def _patch_tree(repo: Path, tree: Path, touched: list[str]) -> tuple[dict[str, Path], bool]:
    """Prepare `tree` so the diff can be applied to it. Returns (overlays, whole_repo).

    Existing files are copied one by one and each mounted over /src/<file>. A file the patch
    creates can't be mounted on its own (the mount point would have to be created inside the
    read-only /src), so its nearest existing directory is copied and mounted instead; if that
    is the repository root, the (small) repository is copied whole and used as /src."""
    dirs: set[str] = set()
    for rel in touched:
        if (repo / rel).is_file():
            continue
        if (repo / rel).exists():
            raise ValueError(f"diff touches {rel}, which is not a regular file")
        parent = Path(rel).parent
        while str(parent) != "." and not (repo / parent).is_dir():
            parent = parent.parent
        dirs.add(str(parent))
    if "." in dirs:
        _copy_dir(repo, tree)
        return {}, True
    dirs = {d for d in dirs if not any(d != o and d.startswith(o + "/") for o in dirs)}
    overlays: dict[str, Path] = {}
    for d in sorted(dirs):
        _copy_dir(repo / d, tree / d)
        overlays[d] = tree / d
    for rel in touched:
        if (repo / rel).is_file() and not any(rel.startswith(d + "/") for d in dirs):
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / rel, tree / rel)
            overlays[rel] = tree / rel
    return overlays, False


def _patch_one(ctx: Ctx, f: dict) -> None:
    poc = json.loads(f["poc"])
    p = engines.prompt("patch", finding=_finding_brief(f), sanitizer=(f["sanitizer_report"] or "")[-6000:])
    d = ctx.ask("patch", ctx.routing.patch, p, schemas.PATCH, f"f{f['id']}", context=_ctx_of(f)).data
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
        # apply to copies of just the touched files (or, for new files, their nearest existing
        # directory) and mount those over the read-only /src
        tree = pdir / "tree"
        tree.mkdir(parents=True)
        try:
            overlays, whole = _patch_tree(ctx.repo, tree, touched)
        except ValueError as e:
            db.update("findings", f["id"], patch_status="failed", patch_review={"error": str(e)})
            ctx.log("patch", f"#{f['id']}: {e}", "warn")
            return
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
        sr = sandbox.run(ctx.cfg, tree if whole else ctx.repo, rerun, poc["build_cmd"], poc["run_cmd"],
                         overlays=overlays, run_id=ctx.run_id)

    fixed = "[[BUILD_FAILED]]" not in sr.output and not sr.sanitizer and not sr.timed_out
    review: dict[str, Any] = {"poc_rerun": "crash gone" if fixed else
                              ("build failed with patch" if "[[BUILD_FAILED]]" in sr.output else f"still crashes: {sr.sanitizer}"),
                              "poc_rerun_tail": sr.output[-3000:]}
    rv_route = ctx.routing.patch_review
    if rv_route is not None and fixed:
        rv_spec = cross_of(ctx.routing.patch.engine, ctx.routing.analyst) if rv_route == "cross" else rv_route
        try:
            rv = ctx.ask("patch_review", rv_spec, engines.prompt("patch_review", finding=_finding_brief(f), diff=diff),
                         schemas.PATCH_REVIEW, f"f{f['id']}", context=_ctx_of(f))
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
                                         if cfg.include_paths else [], "commit": None})
        path, sha = repomod.clone_to(r["repo_url"], work / "repo", sub_cfg)
        out["sha"] = sha
        out["same_commit"] = sha == r["commit_sha"]
        new_file = path / f["file"]
        if not new_file.exists():
            out.update(state="done", result="file_gone", detail=f"{f['file']} no longer exists on the latest commit")
            return
        if r["commit_sha"]:
            changed = False if sha == r["commit_sha"] else repomod.file_changed_since(path, r["commit_sha"], f["file"])
            if changed is not None:
                out["file_changed"] = changed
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
