"""FastAPI backend for the dashboard.  Run:  uvicorn hacktor.api:app --port 8000"""
from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import auth, bench, db, engine_auth, engines, kernel, notify, pipeline, report, sandbox, scheduler, settings
from .config import BACKEND_DIR, DB_PATH, PRESETS, REPOS_DIR, WORK_DIR, EngineSpec
from .repo import parse_github_url


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init(server_start=True)
    auth.init()
    settings.load()
    scheduler.start()
    yield


app = FastAPI(title="hacktor", lifespan=lifespan)

PUBLIC = {"/api/auth/login", "/api/auth/status"}


@app.middleware("http")
async def require_login(request: Request, call_next):
    """Every /api route needs a valid session, and state-changing requests need the
    CSRF header. This is the real access control; the dashboard redirect is only UX."""
    path = request.url.path
    if path.startswith("/api/"):
        if request.method not in ("GET", "HEAD", "OPTIONS") and \
                request.headers.get(auth.CSRF_HEADER) != auth.CSRF_VALUE:
            return JSONResponse({"detail": "missing CSRF header"}, status_code=403)
        if path not in PUBLIC:
            user = auth.session_user(request.cookies.get(auth.COOKIE))
            if not user:
                return JSONResponse({"detail": "not logged in"}, status_code=401)
            request.state.user = user
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    return response


# ====================================================================== auth
class Credentials(BaseModel):
    username: str
    password: str


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    return xff.split(",")[0].strip() if xff else (request.client.host if request.client else "?")


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict:
    """Public: lets the login page say whether an account exists yet."""
    return {"has_users": auth.user_count() > 0,
            "logged_in": auth.session_user(request.cookies.get(auth.COOKIE)) is not None}


@app.post("/api/auth/login")
def auth_login(body: Credentials, request: Request, response: Response) -> dict:
    ip = _client_ip(request)
    keys = (f"user:{body.username.lower()}", f"ip:{ip}")
    wait = auth.throttled(*keys)
    if wait:
        raise HTTPException(429, f"too many failed attempts; try again in {wait // 60 + 1} min")
    res = auth.login(body.username.strip(), body.password, ip, request.headers.get("user-agent"))
    if not res:
        auth.record_failure(*keys)
        raise HTTPException(401, "wrong username or password")
    auth.clear_failures(*keys)
    token, user = res
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_TTL_S, httponly=True,
                        secure=auth.secure_cookies(), samesite="lax", path="/")
    return {"user": user}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict:
    auth.logout(request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict:
    return {"user": request.state.user}


class PasswordChange(BaseModel):
    current: str
    new: str


@app.post("/api/auth/password")
def auth_password(body: PasswordChange, request: Request, response: Response) -> dict:
    user = request.state.user
    row = db.row("SELECT pw_hash FROM users WHERE id=?", (user["id"],))
    if not row or not auth.verify_password(body.current, row["pw_hash"]):
        raise HTTPException(400, "current password is wrong")
    try:
        auth.set_password(user["username"], body.new, create=False)  # also logs out all sessions
    except ValueError as e:
        raise HTTPException(400, str(e))
    res = auth.login(user["username"], body.new, _client_ip(request), request.headers.get("user-agent"))
    if res:
        response.set_cookie(auth.COOKIE, res[0], max_age=auth.SESSION_TTL_S, httponly=True,
                            secure=auth.secure_cookies(), samesite="lax", path="/")
    return {"ok": True}


JSON_COLS = ("config", "profile", "poc", "validation_log", "patch_review", "evidence", "triage", "revalidation",
             "ai_validation")
ROW_COLS = ("f.id, f.run_id, f.title, f.file, f.line, f.function, f.bug_class, f.severity, f.confidence, f.status, "
            "f.found_by, f.screened_by, f.patch_status, f.review_status, f.duplicate_of, f.cvss, f.privilege, "
            "f.created_at, substr(f.description, 1, 220) AS summary, r.repo_url, r.commit_sha, "
            "json_extract(f.triage, '$.exploitability') AS exploitability, f.validation_mode")


def _decode(r: dict[str, Any]) -> dict[str, Any]:
    for k in JSON_COLS:
        if k in r and isinstance(r[k], str):
            try:
                r[k] = json.loads(r[k])
            except json.JSONDecodeError:
                pass
    return r


# ====================================================================== system
_build: dict[str, dict[str, Any]] = {k: {"running": False, "ok": None, "log": "", "started": None}
                                      for k in ("harness", "kernel")}


@app.get("/api/health")
def health() -> dict:
    ok, info = sandbox.docker_ok()
    d = settings.load().defaults
    runtimes = ""
    if ok:
        runtimes = subprocess.run(["docker", "info", "--format", "{{json .Runtimes}}"], capture_output=True, text=True).stdout
    return {"engines": engines.available(),
            "engine_login": {k: v.get("logged_in", False) for k, v in engine_auth.status().items() if k in ("claude", "codex")},
            "docker": {"ok": ok, "info": info, "image": d.sandbox_image, "image_built": ok and sandbox.image_ok(d.sandbox_image),
                       "kernel_image": d.kernel_image, "kernel_image_built": ok and kernel.image_ok(d),
                       "runtime": d.sandbox_runtime or "runc",
                       "runtime_ok": not d.sandbox_runtime or (ok and f'"{d.sandbox_runtime}"' in runtimes)},
            "sandbox_build": {k: {kk: vv for kk, vv in v.items() if kk != "log"} for k, v in _build.items()},
            "presets": {k: v.model_dump() for k, v in PRESETS.items()}}


@app.post("/api/sandbox/build")
def build_sandbox(kind: Literal["harness", "kernel"] = "harness") -> dict:
    ok, info = sandbox.docker_ok()
    if not ok:
        raise HTTPException(400, info)
    st = _build[kind]
    if st["running"]:
        return {"started": False}
    d = settings.load().defaults
    img, ctxdir = (d.sandbox_image, BACKEND_DIR / "sandbox") if kind == "harness" else (d.kernel_image, BACKEND_DIR / "sandbox" / "kernel")

    def go() -> None:
        st.update(running=True, ok=None, log="", started=time.time())
        p = subprocess.Popen(["docker", "build", "-t", img, str(ctxdir)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:  # type: ignore[union-attr]
            st["log"] = (st["log"] + line)[-20000:]
        st.update(running=False, ok=p.wait() == 0)

    threading.Thread(target=go, daemon=True).start()
    return {"started": True}


@app.get("/api/sandbox/build")
def build_status(kind: Literal["harness", "kernel"] = "harness") -> dict:
    return _build[kind]


# ====================================================================== engine sign-in
@app.get("/api/engines")
def engines_status() -> dict:
    return engine_auth.status(fresh=True)


class ClaudeToken(BaseModel):
    token: str


@app.put("/api/engines/claude/token")
def claude_token(body: ClaudeToken) -> dict:
    try:
        engine_auth.set_claude_token(body.token)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return engine_auth.status(fresh=True)


@app.delete("/api/engines/claude/token")
def claude_token_clear() -> dict:
    engine_auth.clear_claude_token()
    return engine_auth.status(fresh=True)


@app.post("/api/engines/claude/test")
def claude_test() -> dict:
    ok, msg = engine_auth.claude_test()
    return {"ok": ok, "message": msg}


Engine = Literal["claude", "codex"]


@app.post("/api/engines/{engine}/login")
def engine_login(engine: Engine) -> dict:
    try:
        return engine_auth.FLOWS[engine].start()
    except RuntimeError as e:
        raise HTTPException(400, str(e))


class LoginCode(BaseModel):
    code: str


@app.post("/api/engines/{engine}/login/code")
def engine_login_code(engine: Engine, body: LoginCode) -> dict:
    try:
        st = engine_auth.FLOWS[engine].submit(body.code)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    if st["state"] == "done":
        st["status"] = engine_auth.status(fresh=True)[engine]
    return st


@app.get("/api/engines/{engine}/login")
def engine_login_state(engine: Engine) -> dict:
    st = engine_auth.FLOWS[engine].state()
    if st["state"] == "done":
        st["status"] = engine_auth.status(fresh=True)[engine]
    return st


@app.delete("/api/engines/{engine}/login")
def engine_login_cancel(engine: Engine) -> dict:
    return engine_auth.FLOWS[engine].cancel()


@app.post("/api/engines/{engine}/logout")
def engine_logout(engine: Engine) -> dict:
    engine_auth.logout(engine)
    return engine_auth.status(fresh=True)


# ====================================================================== settings
@app.get("/api/settings")
def get_settings() -> dict:
    return settings.load().model_dump()


@app.put("/api/settings")
def put_settings(body: settings.AppSettings) -> dict:
    try:
        body.defaults.resolved_routing()
    except ValueError as e:
        raise HTTPException(400, str(e))
    return settings.save(body).model_dump()


class GatewayKey(BaseModel):
    key: str


@app.get("/api/engines/gateway")
def gateway_status() -> dict:
    return {"key_saved": bool(settings.gateway_key())}


@app.put("/api/engines/gateway/key")
def put_gateway_key(body: GatewayKey) -> dict:
    if not body.key.strip():
        raise HTTPException(400, "API key is empty")
    settings.save_gateway_key(body.key.strip())
    return {"key_saved": True}


@app.delete("/api/engines/gateway/key")
def delete_gateway_key() -> dict:
    settings.save_gateway_key("")
    return {"key_saved": False}


@app.get("/api/engines/gateway/models")
def get_gateway_models() -> dict:
    try:
        return {"models": engines.gateway_models(settings.load().gateway, settings.gateway_key())}
    except engines.EngineError as e:
        raise HTTPException(400, str(e)) from e


# ====================================================================== runs
class NewRun(BaseModel):
    repo_url: str
    overrides: dict[str, Any] = {}


def _enqueue(repo_url: str, overrides: dict[str, Any]) -> int:
    try:
        parse_github_url(repo_url.strip())
        cfg = settings.run_config(overrides)
        cfg.resolved_routing()
        if cfg.uses_gateway():
            gateway = settings.load().gateway
            if not gateway.base_url or not settings.gateway_key():
                raise ValueError("a stage uses the gateway engine: set its URL and API key in Settings → Engines")
            r = cfg.resolved_routing()
            specs = [r.scout, *r.analyst, r.validate, r.patch, r.screen, r.patch_review, r.triage, r.ai_validate]
            if not gateway.model and any(isinstance(s, EngineSpec) and s.engine == "gateway" and not s.model for s in specs):
                raise ValueError("a gateway stage has no model: pick one for that stage or a default model in Settings → Engines")
            if cfg.validate_gateway:
                cfg.gateway_model = cfg.gateway_model or gateway.model
    except ValueError as e:
        raise HTTPException(400, str(e))
    return db.execute("INSERT INTO runs(repo_url, status, config, created_at) VALUES (?,?,?,?)",
                      (repo_url.strip().rstrip("/"), "queued", cfg.model_dump_json(), time.time()))


@app.post("/api/runs")
def create_run(body: NewRun) -> dict:
    return {"id": _enqueue(body.repo_url, body.overrides)}


RUN_STATUS = {"active": ("queued", "running"), "done": ("done",), "failed": ("failed",), "cancelled": ("cancelled",)}


def _like(q: str) -> str:
    return "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _run_summary(r: dict) -> dict:
    r["preset"] = json.loads(r.pop("config")).get("preset")
    r["cost_usd"] = db.run_cost(r["id"])
    r["reproduced"] = db.row("SELECT COUNT(*) n FROM findings WHERE run_id=? AND status='reproduced'", (r["id"],))["n"]
    r["findings"] = db.row("SELECT COUNT(*) n FROM findings WHERE run_id=? AND status NOT IN ('candidate','screened_out')",
                           (r["id"],))["n"]
    return r


@app.get("/api/runs")
def list_runs(q: str = "", status: str = "all", page: Annotated[int | None, Query(ge=1)] = None,
              page_size: Annotated[int, Query(ge=1, le=200)] = 25) -> Any:
    """Without `page`: the latest 500 audits (dashboard). With `page`: one page of the
    filtered list plus totals, for the Audits page."""
    cols = "SELECT id, repo_url, commit_sha, status, stage, error, created_at, finished_at, config FROM runs"
    if page is None:
        return [_run_summary(r) for r in db.rows(cols + " ORDER BY id DESC LIMIT 500")]
    where, args = ["1=1"], []
    if q.strip():
        where.append("(repo_url LIKE ? ESCAPE '\\' OR commit_sha LIKE ? ESCAPE '\\' OR CAST(id AS TEXT)=?)")
        args += [_like(q), _like(q), q.strip().lstrip("#")]
    if status in RUN_STATUS:
        where.append(f"status IN ({','.join('?' * len(RUN_STATUS[status]))})")
        args += RUN_STATUS[status]
    w = " WHERE " + " AND ".join(where)
    total = db.row("SELECT COUNT(*) n FROM runs" + w, tuple(args))["n"]
    items = db.rows(cols + w + " ORDER BY id DESC LIMIT ? OFFSET ?", (*args, page_size, (page - 1) * page_size))
    counts = {k: db.row(f"SELECT COUNT(*) n FROM runs WHERE status IN ({','.join('?' * len(v))})", v)["n"]
              for k, v in RUN_STATUS.items()}
    counts["all"] = db.row("SELECT COUNT(*) n FROM runs")["n"]
    return {"items": [_run_summary(r) for r in items], "total": total, "page": page, "page_size": page_size,
            "counts": counts}


@app.get("/api/runs/{rid}")
def get_run(rid: int) -> dict:
    r = db.row("SELECT * FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, "audit not found")
    _decode(r)
    by_status = {x["status"]: x["n"] for x in
                 db.rows("SELECT status, COUNT(*) n FROM findings WHERE run_id=? GROUP BY status", (rid,))}
    total = sum(by_status.values())
    screened_in = sum(by_status.get(s, 0) for s in ("kept_static", "kept", "not_reproduced", "reproduced", "duplicate",
                                                     "ai_confirmed", "ai_refuted"))
    validated = sum(by_status.get(s, 0) for s in ("not_reproduced", "reproduced", "duplicate"))
    repro = by_status.get("reproduced", 0) + by_status.get("duplicate", 0)
    targets = db.row("SELECT COUNT(*) n FROM targets WHERE run_id=?", (rid,))["n"]
    patched = db.row("SELECT COUNT(*) n FROM findings WHERE run_id=? AND status='reproduced' AND patch_status='verified'",
                     (rid,))["n"]  # distinct patches: findings merged by shared fix count once
    r["mode"] = (r.get("profile") or {}).get("kernel_tree") and "kernel-vm" or "harness"
    r["funnel"] = [
        {"stage": "scout", "label": "Targets", "n": targets},
        {"stage": "analyst", "label": "Candidates", "n": total},
        {"stage": "screen", "label": "Survived screen", "n": screened_in},
        {"stage": "validate", "label": "Validated", "n": validated},
        {"stage": "validate", "label": "Reproduced", "n": repro},
        {"stage": "ai_validate", "label": "AI-validated", "n": by_status.get("ai_confirmed", 0)},
        {"stage": "dedup", "label": "Unique", "n": by_status.get("reproduced", 0)},
        {"stage": "triage", "label": "Exploitable", "n": db.row(
            "SELECT COUNT(*) n FROM findings WHERE run_id=? AND status='reproduced' AND "
            "json_extract(triage, '$.exploitability') IN ('likely','plausible')", (rid,))["n"]},
        {"stage": "patch", "label": "Patch verified", "n": patched},
    ]
    r["by_status"] = by_status
    r["found_by"] = db.rows("SELECT found_by, COUNT(*) n FROM findings WHERE run_id=? GROUP BY found_by", (rid,))
    r["costs"] = db.rows("SELECT * FROM costs WHERE run_id=? ORDER BY stage, engine", (rid,))
    r["cost_usd"] = db.run_cost(rid)
    r["queue_position"] = (db.row("SELECT COUNT(*) n FROM runs WHERE status='queued' AND id<=?", (rid,))["n"]
                           if r["status"] == "queued" else None)
    r["targets"] = []
    for t in db.rows("SELECT * FROM targets WHERE run_id=? ORDER BY priority DESC, id", (rid,)):
        if t.get("analysis"):
            t["analysis"] = json.loads(t["analysis"])
        r["targets"].append(t)
    return r


@app.post("/api/runs/{rid}/cancel")
def cancel_run(rid: int) -> dict:
    r = db.row("SELECT status FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    # compare-and-set so a queued audit the scheduler is starting right now isn't left running
    if r["status"] == "queued" and db.execute_count(
            "UPDATE runs SET status='cancelled', finished_at=? WHERE id=? AND status='queued'", (time.time(), rid)):
        return {"cancelled": True}
    return {"cancelled": pipeline.cancel(rid)}


@app.post("/api/runs/{rid}/rerun")
def rerun(rid: int) -> dict:
    """Same repo, scope and limits, on the current HEAD (fresh clone)."""
    r = db.row("SELECT repo_url, config FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    return {"id": _enqueue(r["repo_url"], json.loads(r["config"]))}


def _delete_run(rid: int) -> None:
    for t in ("findings", "targets", "events", "costs"):
        db.execute(f"DELETE FROM {t} WHERE run_id=?", (rid,))
    db.execute("DELETE FROM runs WHERE id=?", (rid,))
    shutil.rmtree(WORK_DIR / str(rid), ignore_errors=True)
    for p in REPOS_DIR.glob(f"{rid}-*"):
        shutil.rmtree(p, ignore_errors=True)


@app.delete("/api/runs/{rid}")
def delete_run(rid: int) -> dict:
    r = db.row("SELECT status FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    if r["status"] in ("running", "queued"):
        raise HTTPException(409, "cancel the audit before deleting it")
    _delete_run(rid)
    return {"deleted": True}


class DeleteRuns(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)


@app.post("/api/runs/delete")
def delete_runs(body: DeleteRuns) -> dict:
    """Bulk delete. Running or queued audits are skipped, not cancelled."""
    deleted, skipped = [], []
    for rid in dict.fromkeys(body.ids):
        r = db.row("SELECT status FROM runs WHERE id=?", (rid,))
        if not r:
            continue
        if r["status"] in ("running", "queued"):
            skipped.append(rid)
            continue
        _delete_run(rid)
        deleted.append(rid)
    return {"deleted": deleted, "skipped": skipped}


@app.get("/api/runs/{rid}/events")
def events(rid: int, after: int = 0, limit: int = 500) -> list[dict]:
    return db.rows("SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id LIMIT ?", (rid, after, limit))


@app.get("/api/runs/{rid}/findings")
def run_findings(rid: int) -> list[dict]:
    return db.rows(f"SELECT {ROW_COLS} FROM findings f JOIN runs r ON r.id=f.run_id WHERE f.run_id=? ORDER BY f.id", (rid,))


# ====================================================================== benchmarks
class BenchCase(BaseModel):
    id: str = Field(max_length=120)
    repo_url: str = Field(max_length=300)
    fix_commit: str = Field(pattern=r"^[0-9a-fA-F]{7,40}$")
    summary: str | None = Field(None, max_length=2000)
    severity: str | None = Field(None, max_length=20)
    cwes: list[str] = Field(default_factory=list, max_length=20)
    ecosystem: str | None = Field(None, max_length=40)
    language: str | None = Field(None, max_length=40)
    published: str | None = Field(None, max_length=20)


BENCH_OVERRIDES = {"preset", "routing", "max_targets", "max_validate", "max_ai_validate", "max_patch",
                   "run_budget_usd", "include_paths", "install_deps", "sandbox_run_timeout_s", "deps_timeout_s"}


class NewBench(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    cases: list[BenchCase] = Field(min_length=1, max_length=200)
    scope: Literal["fix-dirs", "repo"] = "fix-dirs"
    overrides: dict[str, Any] = Field(default_factory=dict)


class BenchRef(BaseModel):
    ref: str = Field(min_length=3, max_length=300)


@app.get("/api/bench/starter")
def bench_starter() -> dict:
    return bench.starter()


@app.post("/api/bench/resolve")
def bench_resolve(body: BenchRef) -> list[dict]:
    try:
        return bench.resolve(body.ref)
    except bench.BenchError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/bench")
def bench_create(body: NewBench) -> dict:
    bad = set(body.overrides) - BENCH_OVERRIDES
    if bad:
        raise HTTPException(400, f"not allowed in a benchmark: {sorted(bad)}")
    for c in body.cases:
        try:
            parse_github_url(c.repo_url)
        except ValueError as e:
            raise HTTPException(400, f"{c.id}: {e}") from e
    try:
        settings.run_config(body.overrides).resolved_routing()  # fail fast on a bad preset/routing
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    bid = bench.create(body.name, [c.model_dump() for c in body.cases], body.scope, body.overrides, _enqueue)
    return {"id": bid}


@app.get("/api/bench")
def bench_list() -> list[dict]:
    out = []
    for b in db.rows("SELECT * FROM bench ORDER BY id DESC LIMIT 200"):
        b["config"] = json.loads(b["config"])
        b["summary"] = bench.summary(bench.refresh(b["id"]))
        out.append(b)
    return out


@app.get("/api/bench/{bid}")
def bench_get(bid: int) -> dict:
    b = db.row("SELECT * FROM bench WHERE id=?", (bid,))
    if not b:
        raise HTTPException(404, "benchmark not found")
    b["config"] = json.loads(b["config"])
    b["cases"] = bench.refresh(bid)
    b["summary"] = bench.summary(b["cases"])
    return b


@app.delete("/api/bench/{bid}")
def bench_delete(bid: int, with_audits: bool = False) -> dict:
    if not db.row("SELECT id FROM bench WHERE id=?", (bid,)):
        raise HTTPException(404)
    skipped = []
    if with_audits:
        for c in db.rows("SELECT run_id FROM bench_cases WHERE bench_id=? AND run_id IS NOT NULL", (bid,)):
            r = db.row("SELECT status FROM runs WHERE id=?", (c["run_id"],))
            if r and r["status"] in ("running", "queued"):
                skipped.append(c["run_id"])
            elif r:
                _delete_run(c["run_id"])
    db.execute("DELETE FROM bench_cases WHERE bench_id=?", (bid,))
    db.execute("DELETE FROM bench WHERE id=?", (bid,))
    return {"deleted": True, "skipped_running_audits": skipped}


# ====================================================================== findings
FINDING_VIEWS = {
    "open": "f.status NOT IN ('duplicate','not_reproduced','ai_refuted')",
    "reproduced": "f.status='reproduced'",
    "review": "f.status IN ('reproduced','ai_confirmed','kept','kept_static') AND f.review_status='unreviewed'",
    "all": "1=1",
}
# same order as sevOf() in the dashboard: CVSS band first, else the model's severity
SEV_RANK_SQL = ("CASE WHEN f.cvss>0 THEN (CASE WHEN f.cvss>=9 THEN 0 WHEN f.cvss>=7 THEN 1 WHEN f.cvss>=4 THEN 2 ELSE 3 END) "
                "WHEN f.severity='critical' THEN 0 WHEN f.severity='high' THEN 1 WHEN f.severity='medium' THEN 2 "
                "WHEN f.severity='low' THEN 3 WHEN f.severity='info' THEN 4 ELSE 5 END")
FINDINGS_BASE = " FROM findings f JOIN runs r ON r.id=f.run_id WHERE f.status NOT IN ('candidate','screened_out')"


@app.get("/api/findings")
def all_findings(limit: Annotated[int, Query(ge=1, le=5000)] = 1000, page: Annotated[int | None, Query(ge=1)] = None,
                 page_size: Annotated[int, Query(ge=1, le=200)] = 25, q: str = "", view: str = "open",
                 min_cvss: float = 0, patched: bool = False, both: bool = False, sort: str = "risk",
                 run_id: int | None = None) -> Any:
    """Cross-audit vulnerability list (screened-out candidates excluded). Without `page`: the
    latest `limit` rows. With `page`: one filtered, sorted page plus view counts and stats."""
    if page is None:
        return db.rows(f"SELECT {ROW_COLS}{FINDINGS_BASE} ORDER BY f.created_at DESC LIMIT ?", (limit,))
    base, bargs = FINDINGS_BASE, []
    if run_id is not None:
        base += " AND f.run_id=?"
        bargs.append(run_id)
    where, args = [], []
    if q.strip():
        where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in
                                       ("f.title", "f.file", "f.function", "f.bug_class", "r.repo_url")) + ")")
        args += [_like(q)] * 5
    if min_cvss > 0:
        where.append("COALESCE(f.cvss,0) >= ?")
        args.append(min_cvss)
    if patched:
        where.append("f.patch_status='verified'")
    if both:
        where.append("f.found_by LIKE '%+%'")
    filt = "".join(f" AND {w}" for w in where)
    v = FINDING_VIEWS.get(view, FINDING_VIEWS["open"])
    order = "f.created_at DESC" if sort == "recent" else f"{SEV_RANK_SQL}, COALESCE(f.cvss,0) DESC, f.id DESC"
    sql = f"{base}{filt} AND {v}"
    total = db.row("SELECT COUNT(*) n" + sql, (*bargs, *args))["n"]
    items = db.rows(f"SELECT {ROW_COLS}{sql} ORDER BY {order} LIMIT ? OFFSET ?",
                    (*bargs, *args, page_size, (page - 1) * page_size))
    counts = {k: db.row(f"SELECT COUNT(*) n{base}{filt} AND {c}", (*bargs, *args))["n"] for k, c in FINDING_VIEWS.items()}
    n = lambda c: db.row(f"SELECT COUNT(*) n{base} AND {c}", tuple(bargs))["n"]  # noqa: E731
    stats = {"total": n("1=1"), "reproduced": n("f.status='reproduced'"), "patched": n("f.patch_status='verified'"),
             "unpatched": n("f.status='reproduced' AND COALESCE(f.patch_status,'')<>'verified'"),
             "triage": n("f.status IN ('kept','kept_static')"), "ai_confirmed": n("f.status='ai_confirmed'"), "both": n("f.found_by LIKE '%+%'")}
    return {"items": items, "total": total, "page": page, "page_size": page_size, "counts": counts, "stats": stats}


@app.get("/api/stats")
def stats() -> dict:
    one = lambda sql: db.row(sql)["n"]  # noqa: E731
    sev = db.rows("SELECT COALESCE(severity,'unrated') s, COUNT(*) n FROM findings "
                  "WHERE status IN ('reproduced','ai_confirmed','kept','kept_static') GROUP BY s")
    return {
        "audits": one("SELECT COUNT(*) n FROM runs"),
        "running": one("SELECT COUNT(*) n FROM runs WHERE status='running'"),
        "queued": one("SELECT COUNT(*) n FROM runs WHERE status='queued'"),
        "repos": one("SELECT COUNT(DISTINCT repo_url) n FROM runs"),
        "candidates": one("SELECT COUNT(*) n FROM findings"),
        "open": one("SELECT COUNT(*) n FROM findings WHERE status IN ('reproduced','ai_confirmed','kept','kept_static') "
                    "AND review_status NOT IN ('rejected','reported')"),
        "reproduced": one("SELECT COUNT(*) n FROM findings WHERE status='reproduced'"),
        "patched": one("SELECT COUNT(*) n FROM findings WHERE patch_status='verified'"),
        "needs_review": one("SELECT COUNT(*) n FROM findings WHERE status IN ('reproduced','ai_confirmed','kept','kept_static') "
                            "AND review_status='unreviewed'"),
        "reported": one("SELECT COUNT(*) n FROM findings WHERE review_status='reported'"),
        "cost_usd": db.row("SELECT COALESCE(SUM(usd),0) n FROM costs")["n"],
        "by_severity": {r["s"]: r["n"] for r in sev},
    }


EXPORT_COLS = ["id", "run_id", "repo_url", "commit_sha", "title", "file", "line", "function", "bug_class", "severity",
               "cvss", "cvss_vector", "privilege", "confidence", "status", "exploitability", "found_by", "screened_by",
               "patch_status", "review_status", "review_notes", "duplicate_of", "created_at", "description"]
SARIF_LEVEL = {"critical": "error", "high": "error", "medium": "warning", "low": "note", "info": "note"}


@app.get("/api/findings/export")
def export_findings(format: Literal["csv", "json", "sarif"] = "csv", run_id: int | None = None,
                    include_all: bool = False) -> Response:
    """Every finding (or one audit's) as CSV, JSON or SARIF 2.1.0 (GitHub code scanning,
    DefectDojo, IDEs). Screened-out candidates are left out unless include_all=1."""
    where, args = [], []
    if run_id is not None:
        where.append("f.run_id=?")
        args.append(run_id)
    if not include_all:
        where.append("f.status NOT IN ('candidate','screened_out')")
    rows = db.rows("SELECT f.*, r.repo_url, r.commit_sha, json_extract(f.triage, '$.exploitability') AS exploitability "
                   "FROM findings f JOIN runs r ON r.id=f.run_id" + (" WHERE " + " AND ".join(where) if where else "")
                   + " ORDER BY f.id", tuple(args))
    stamp = time.strftime("%Y%m%d-%H%M")
    name = f"hacktor-findings{'-run' + str(run_id) if run_id is not None else ''}-{stamp}"
    if format == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=EXPORT_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            # neutralise spreadsheet formulas in model-written text (CSV injection)
            w.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v) for k, v in r.items()})
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
    if format == "json":
        body = [_decode({k: r[k] for k in r}) for r in rows]
        return Response(json.dumps(body, indent=1, default=str), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
    by_repo: dict[tuple[str, str | None], list[dict]] = {}
    for r in rows:
        by_repo.setdefault((r["repo_url"], r["commit_sha"]), []).append(r)
    sarif_runs = []
    for (repo, sha), items in by_repo.items():
        rules: dict[str, dict] = {}
        results = []
        for r in items:
            rid = "".join(c if c.isalnum() else "-" for c in (r["bug_class"] or "finding").lower()).strip("-") or "finding"
            rules.setdefault(rid, {"id": rid, "name": r["bug_class"] or "finding",
                                   "shortDescription": {"text": r["bug_class"] or "finding"}})
            loc: dict[str, Any] = {"artifactLocation": {"uri": r["file"] or ""}}
            if r["line"]:
                loc["region"] = {"startLine": int(r["line"])}
            results.append({
                "ruleId": rid, "level": SARIF_LEVEL.get(r["severity"] or "", "warning"),
                "message": {"text": f"{r['title']}\n\n{r['description'] or ''}"},
                "locations": [{"physicalLocation": loc}],
                "partialFingerprints": {"hacktor/v1": r["dedup_key"] or f"{r['file']}:{r['function']}:{rid}"},
                "properties": {k: r[k] for k in ("id", "status", "cvss", "cvss_vector", "privilege", "confidence",
                                                 "exploitability", "patch_status", "review_status", "found_by")},
            })
        run: dict[str, Any] = {"tool": {"driver": {"name": "hacktor", "rules": list(rules.values())}}, "results": results}
        if sha:
            run["versionControlProvenance"] = [{"repositoryUri": repo, "revisionId": sha}]
        sarif_runs.append(run)
    doc = {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": sarif_runs}
    return Response(json.dumps(doc, indent=1), media_type="application/sarif+json",
                    headers={"Content-Disposition": f'attachment; filename="{name}.sarif"'})


@app.get("/api/findings/{fid}")
def finding(fid: int) -> dict:
    f = db.row("SELECT * FROM findings WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404, "vulnerability not found")
    f = _decode(f)
    f["run"] = db.row("SELECT id, repo_url, commit_sha FROM runs WHERE id=?", (f["run_id"],))
    return f


@app.get("/api/findings/{fid}/report", response_class=PlainTextResponse)
def finding_report(fid: int) -> PlainTextResponse:
    try:
        text, name = report.build(fid)
    except KeyError:
        raise HTTPException(404)
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/findings/{fid}/revalidate")
def revalidate(fid: int) -> dict:
    f = db.row("SELECT revalidation FROM findings WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404)
    cur = json.loads(f["revalidation"]) if f["revalidation"] else {}
    if cur.get("state") == "running" and time.time() - cur.get("at", 0) < 4 * 3600:
        return {"started": False}
    threading.Thread(target=pipeline.revalidate, args=(fid,), daemon=True).start()
    return {"started": True}


class Review(BaseModel):
    review_status: Literal["unreviewed", "confirmed", "rejected", "reported"]
    review_notes: str | None = None


@app.patch("/api/findings/{fid}")
def review(fid: int, body: Review) -> dict:
    if not db.row("SELECT id FROM findings WHERE id=?", (fid,)):
        raise HTTPException(404, "vulnerability not found")
    db.update("findings", fid, review_status=body.review_status, review_notes=body.review_notes)
    return {"ok": True}


# ====================================================================== notifications
@app.post("/api/notify/test")
def notify_test() -> dict:
    if not settings.load().notify.enabled():
        raise HTTPException(400, "no notification channel configured (save the settings first)")
    errors = notify.send_now("hacktor: test notification. If you can read this, notifications work.", "test")
    if errors:
        raise HTTPException(502, "; ".join(errors))
    return {"ok": True}


# ====================================================================== storage
def _du(path) -> int:
    """Bytes used under path (du is much faster than os.walk on a kernel tree)."""
    if not path.exists():
        return 0
    r = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, timeout=300)
    try:
        return int(r.stdout.split()[0]) * 1024
    except (IndexError, ValueError):
        return 0


def _active_runs() -> set[int]:
    return {r["id"] for r in db.rows("SELECT id FROM runs WHERE status IN ('running','queued')")}


def _clones() -> list[tuple[int, Any]]:
    out = []
    for p in REPOS_DIR.glob("*-*"):
        try:
            out.append((int(p.name.split("-", 1)[0]), p))
        except ValueError:
            pass
    return out


@app.get("/api/storage")
def storage() -> dict:
    ok, _ = sandbox.docker_ok()
    active = _active_runs()
    clones = _clones()
    return {
        "db_bytes": sum(_du(p) for p in (DB_PATH, DB_PATH.with_name(DB_PATH.name + "-wal"))),
        "work_bytes": _du(WORK_DIR),
        "repos_bytes": _du(REPOS_DIR),
        "clones": len(clones),
        "removable_clones": sum(1 for rid, _ in clones if rid not in active),
        "kernel_volumes": kernel.volumes() if ok else [],
        "docker": ok,
    }


class Prune(BaseModel):
    clones: bool = True
    kernel_volumes: bool = False


@app.post("/api/storage/prune")
def prune(body: Prune) -> dict:
    """Free disk: clones of finished audits, work dirs of deleted audits, and (optionally)
    the kernel source/build cache volumes, which are rebuilt on demand."""
    active = _active_runs()
    known = {r["id"] for r in db.rows("SELECT id FROM runs")}
    removed_clones = 0
    if body.clones:
        for rid, p in _clones():
            if rid not in active:
                shutil.rmtree(p, ignore_errors=True)
                removed_clones += 1
        for p in WORK_DIR.glob("*"):
            if p.name.isdigit() and int(p.name) not in known:
                shutil.rmtree(p, ignore_errors=True)
    vols: dict[str, list[str]] = {"removed": [], "in_use": []}
    if body.kernel_volumes:
        if db.row("SELECT COUNT(*) n FROM runs WHERE status='running'")["n"]:
            raise HTTPException(409, "an audit is running; prune kernel caches when nothing runs")
        ok, info = sandbox.docker_ok()
        if not ok:
            raise HTTPException(400, info)
        removed, busy = kernel.prune_volumes()
        vols = {"removed": removed, "in_use": busy}
    return {"removed_clones": removed_clones, "kernel_volumes": vols}
