"""Retry, cancel, scheduler, patch overlays, export, storage, settings, notifications.
No Docker and no API spend. Run via backend/tests/run_all.py (temp data dir)."""
import csv
import io
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from hacktor import api, auth, db, engines, notify, pipeline, procs, scheduler, settings  # noqa: E402
from hacktor.config import WORK_DIR, RunConfig  # noqa: E402

FAILED = []


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        FAILED.append(m)


db.init()
auth.init()
pipeline.RETRY_BASE_S = 0


def new_run(status="running", cfg=None):
    return db.execute("INSERT INTO runs(repo_url,status,config,created_at) VALUES (?,?,?,?)",
                      ("https://github.com/x/y", status, (cfg or RunConfig()).model_dump_json(), time.time()))


def ctx_for(rid, **cfg):
    c = RunConfig(**cfg)
    return pipeline.Ctx(run_id=rid, cfg=c, routing=c.resolved_routing(), repo=Path("/nonexistent"),
                        work=WORK_DIR / str(rid), repo_url="https://github.com/x/y")


# ---------------------------------------------------------------- path normalisation
ok(pipeline._rel("./.github/a.c") == ".github/a.c" and pipeline._rel("././src/x.c") == "src/x.c"
   and pipeline._rel("/abs/x.c") == "abs/x.c", "agent paths normalised without eating leading dots")

# ---------------------------------------------------------------- engine error classes
ok(isinstance(engines._classify("HTTP 429 Too Many Requests", "m"), engines.EngineRateLimited), "429 is a transient rate limit")
ok(isinstance(engines._classify("not authenticated with one of your authorized hardware keys", "m"), engines.EngineBlocked),
   "hardware-key refusal benches the engine")
ok(type(engines._classify("connection reset", "m")) is engines.EngineError, "other errors are plain (retryable)")
ok(isinstance(engines._classify("API Error: the model's safeguards flagged this message", "m"), engines.EngineRefused),
   "a safeguards refusal is classified as a refusal (not retried)")

# ---------------------------------------------------------------- retry
real_ask = engines.ask
seq = []


def flaky(spec, **kw):
    seq.append(spec.engine)
    if len(seq) < 3:
        raise engines.EngineRateLimited("overloaded") if len(seq) == 1 else engines.EngineError("connection reset")
    return engines.AgentResult(data={"ok": 1}, engine=spec.engine, cost_usd=0, seconds=0)


engines.ask = flaky
rid = new_run()
pipeline._cancel[rid] = threading.Event()
r = ctx_for(rid, agent_retries=2).ask("scout", RunConfig().resolved_routing().scout, "p", {}, "t")
ok(r.data == {"ok": 1} and len(seq) == 3, f"transient errors retried until success ({len(seq)} calls)")
ok(any("retry 1/2" in e["message"] for e in db.rows("SELECT message FROM events WHERE run_id=?", (rid,))), "retries are logged")

seq.clear()


def timeout(spec, **kw):
    seq.append(1)
    raise engines.EngineTimeout("timed out")


engines.ask = timeout
try:
    ctx_for(rid, agent_retries=3)._ask("scout", RunConfig().resolved_routing().scout, "p", {}, "t")
    ok(False, "timeout raised")
except engines.EngineTimeout:
    ok(len(seq) == 1, "timeouts are not retried")

# cancel during a retry wait stops at once
seq.clear()
pipeline.RETRY_BASE_S = 60


def always_fail(spec, **kw):
    seq.append(1)
    raise engines.EngineError("boom")


engines.ask = always_fail
threading.Timer(0.3, lambda: pipeline._cancel[rid].set()).start()
t0 = time.time()
try:
    ctx_for(rid, agent_retries=3)._ask("scout", RunConfig().resolved_routing().scout, "p", {}, "t")
except pipeline.Cancelled:
    pass
ok(time.time() - t0 < 5, f"cancel interrupts the retry backoff ({time.time() - t0:.1f}s)")
engines.ask = real_ask
pipeline.RETRY_BASE_S = 0
pipeline._cancel.pop(rid, None)

# ---------------------------------------------------------------- cancel kills child processes
rid2 = new_run()
pipeline._cancel[rid2] = threading.Event()
res = {}


def long_child():
    t = time.time()
    res["p"] = procs.run(["bash", "-c", "sleep 30 & sleep 30; wait"], rid2, timeout=60)
    res["t"] = time.time() - t


th = threading.Thread(target=long_child)
th.start()
time.sleep(0.5)
pipeline.cancel(rid2)
th.join(10)
ok(not th.is_alive() and res.get("t", 99) < 5, f"cancel kills the agent's process group ({res.get('t', 'still running')})")
p2 = procs.run(["sleep", "5"], rid2, timeout=20)
ok(p2.returncode != 0, "a process started after cancel is killed immediately")
procs.forget(rid2)
pipeline._cancel.pop(rid2, None)

# ---------------------------------------------------------------- scheduler compare-and-set
rid3 = new_run("queued")
db.update("runs", rid3, status="cancelled")
ok(not scheduler.claim(rid3), "scheduler won't start an audit cancelled after it was picked")
rid4 = new_run("queued")
ok(scheduler.claim(rid4) and not scheduler.claim(rid4), "a queued audit is claimed exactly once")

# ---------------------------------------------------------------- patch overlays for new files
repo = WORK_DIR / "ovl-repo"
(repo / "src" / "net").mkdir(parents=True, exist_ok=True)
(repo / "src" / "a.c").write_text("a")
(repo / "src" / "net" / "b.c").write_text("b")
tree = WORK_DIR / "ovl-tree"
ov, whole = pipeline._patch_tree(repo, tree, ["src/a.c", "src/net/b.c", "src/net/new/helper.h"])
ok(not whole and set(ov) == {"src/a.c", "src/net"} and (tree / "src/net/b.c").exists(),
   f"new file overlays its nearest existing dir, other files one by one ({sorted(ov)})")
ov2, whole2 = pipeline._patch_tree(repo, WORK_DIR / "ovl-tree2", ["newtop/x.c"])
ok(whole2 and (WORK_DIR / "ovl-tree2/src/a.c").exists(), "new top-level dir: small repo copied whole")

# ---------------------------------------------------------------- cleanup after a run
from hacktor.config import REPOS_DIR  # noqa: E402
rid5 = new_run()
(REPOS_DIR / f"{rid5}-x-y").mkdir(parents=True)
(WORK_DIR / str(rid5) / "agents" / "scout").mkdir(parents=True)
(WORK_DIR / str(rid5) / "poc" / "f1").mkdir(parents=True)
pipeline._cleanup(rid5, RunConfig())
ok(not (REPOS_DIR / f"{rid5}-x-y").exists() and not (WORK_DIR / str(rid5) / "agents").exists()
   and (WORK_DIR / str(rid5) / "poc" / "f1").exists(), "finished audit: clone + agent workspaces removed, PoCs kept")

# ---------------------------------------------------------------- settings validation
try:
    RunConfig(concurrency=0)
    ok(False, "concurrency=0 rejected")
except Exception:
    ok(True, "concurrency=0 rejected")
db.execute("CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
db.execute("INSERT OR REPLACE INTO settings(k,v) VALUES ('app', ?)",
           (json.dumps({"max_parallel_runs": 3, "defaults": {"max_targets": 77, "concurrency": 0}}),))
st = settings.load()
ok(st.max_parallel_runs == 3 and st.defaults.max_targets == 77 and st.defaults.concurrency == 4,
   "an invalid stored value falls back alone; the other settings survive")

# Gateway key stays outside settings responses and run snapshots; model catalog and
# completion use the same OpenAI-compatible endpoint.
class GatewayHandler(BaseHTTPRequestHandler):
    seen = []
    sse = False
    queue = []  # non-streamed answers to send before the default one

    def do_GET(self):
        self.seen.append((self.path, self.headers.get("Authorization")))
        payload = {"data": [{"id": "cx/test-model"}]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.seen.append((self.path, self.headers.get("Authorization"), body))
        if GatewayHandler.sse:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for part in ('{"choices":[{"delta":{"role":"assistant"}}]}', '{"choices":[{"delta":{"content":"{\\"give_"}}]}',
                         '{"choices":[{"delta":{"content":"up\\":true}"}}]}', '{"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":2}}'):
                self.wfile.write(b": keep-alive\n\n" + f"data: {part}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            return
        content = GatewayHandler.queue.pop(0) if GatewayHandler.queue else '{"give_up":true}'
        payload = {"choices": [{"message": {"content": content}}],
                   "usage": {"prompt_tokens": 11, "completion_tokens": 3}}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def log_message(self, *a):
        pass


gateway_server = HTTPServer(("127.0.0.1", 0), GatewayHandler)
threading.Thread(target=gateway_server.serve_forever, daemon=True).start()
st.gateway.base_url = f"http://127.0.0.1:{gateway_server.server_port}"
st.gateway.model = "cx/test-model"
settings.save(st)
settings.save_gateway_key("test-gateway-secret")
ok("test-gateway-secret" not in settings.load().model_dump_json(), "gateway key excluded from settings")
ok(engines.gateway_models(st.gateway, settings.gateway_key()) == ["cx/test-model"], "gateway model catalog")
ok(GatewayHandler.seen[0][0] == "/v1/models", "origin-only gateway URL uses /v1")
source_dir = WORK_DIR / "gateway-source"
source_dir.mkdir(parents=True, exist_ok=True)
(source_dir / "source.c").write_text("int vulnerable(void) { return 1; }\n")
from hacktor.config import CodexSettings, EngineSpec, PRESETS, RunConfig
gw_kw = dict(run_id=new_run(), schema={}, repo_dir=source_dir, workspace=source_dir / "ws", codex=CodexSettings(), timeout_s=10)
gateway_result = engines.ask(EngineSpec(engine="gateway"), stage="validate", prompt_text="Write a PoC",
                             context=[("source.c", 1)], **gw_kw)
ok(gateway_result.data["give_up"] and GatewayHandler.seen[-1][2]["model"] == "cx/test-model"
   and "vulnerable" in GatewayHandler.seen[-1][2]["messages"][1]["content"],
   "gateway receives default model and relevant source")
engines.ask(EngineSpec(engine="gateway", model="kr/other-model"), stage="screen", prompt_text="Screen", context=[], **gw_kw)
ok(GatewayHandler.seen[-1][2]["model"] == "kr/other-model", "per-stage gateway model overrides the default")
ok(GatewayHandler.seen[-1][2].get("stream") is True, "gateway requests a streamed response")
from hacktor import schemas  # noqa: E402
cand_schema = schemas.ANALYST["properties"]["candidates"]["items"]
fixed, probs = engines.conform({"title": "t", "file": "a.c", "line": "12", "bug_class": "uaf", "description": "d", "violated_invariant": "",
                                "source": "", "control": "", "sink": "", "impact": "", "attacker_input": "", "preconditions": "",
                                "counterevidence": "", "proof_gaps": "", "confidence": "High"}, cand_schema)
ok(not probs and fixed["line"] == 12 and fixed["function"] is None and fixed["cwe"] is None and fixed["confidence"] == "high",
   f"schema check repairs small gaps (nullable -> null, '12' -> 12, enum case) {probs}")
ok(any("bug_class is missing" in p for p in engines.conform({"title": "t"}, cand_schema)[1]), "schema check reports a missing required field")
ok(engines._parse_json('Sure! Here it is:\n{"give_up": true}\nHope that helps.', "g") == {"give_up": True}, "JSON wrapped in prose is extracted")
GatewayHandler.queue = ['{"verdict": "keep"}']  # missing "give_up": the gateway gets one repair round
before = len(GatewayHandler.seen)
rep = engines.ask(EngineSpec(engine="gateway"), stage="screen", prompt_text="Screen", context=[],
                  **{**gw_kw, "schema": schemas.obj({"give_up": schemas.B})})
ok(rep.data == {"give_up": True} and len(GatewayHandler.seen) - before == 2 and "did not match the required JSON schema" in GatewayHandler.seen[-1][2]["messages"][-1]["content"],
   "a schema mismatch triggers one repair round with the problems listed")
GatewayHandler.queue = ["", ""]
try:
    engines.ask(EngineSpec(engine="gateway"), stage="screen", prompt_text="Screen", context=[], **{**gw_kw, "schema": schemas.obj({"give_up": schemas.B})})
    ok(False, "a still-invalid answer after the repair round is an engine error (retried by the pipeline)")
except engines.EngineError as e:
    ok("empty answer" in str(e), f"a still-invalid answer after the repair round is an engine error ({str(e)[:80]})")
GatewayHandler.sse = True
sse_run = new_run()
sse_res = engines.ask(EngineSpec(engine="gateway"), stage="validate", prompt_text="PoC", context=[], **{**gw_kw, "run_id": sse_run})
GatewayHandler.sse = False
ok(sse_res.data == {"give_up": True}, f"streamed gateway answer is reassembled ({sse_res.data})")
ok(db.row("SELECT input_tokens, output_tokens FROM costs WHERE run_id=? AND engine='gateway'", (sse_run,)) == {"input_tokens": 7, "output_tokens": 2},
   "token usage read from the final stream chunk")
custom = PRESETS["cross"].model_copy(update={"screen": EngineSpec(engine="gateway", model="kr/other-model")})
ok(RunConfig(routing=custom).uses_gateway() and not RunConfig().uses_gateway(), "routing detects gateway stages")
ok(RunConfig(validate_gateway=True, gateway_model="cx/test-model").resolved_routing().validate.engine == "gateway",
   "legacy validate_gateway maps to the validate stage")
ok(all(entry[1] == "Bearer test-gateway-secret" for entry in GatewayHandler.seen), "gateway key sent as bearer token")
gateway_server.shutdown()

# ---------------------------------------------------------------- notifications
got = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        got.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
s = settings.load()
s.notify.webhook_url = f"http://127.0.0.1:{srv.server_port}/hook"
settings.save(s)

# ---------------------------------------------------------------- API: export, storage, notify test
H_ = {"x-requested-with": "hacktor"}
auth.set_password("rayhan", "test-only-Passw0rd-1", create=True)
rid6 = new_run("done")
db.update("runs", rid6, commit_sha="abc123")
for title, st_, sev in (("=HYPERLINK(evil)", "reproduced", "high"), ("noise", "screened_out", None)):
    db.execute("INSERT INTO findings(run_id,title,file,line,function,bug_class,status,severity,description,created_at) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)", (rid6, title, "src/a.c", 7, "f", "heap-buffer-overflow", st_, sev, "d", time.time()))
with TestClient(api.app) as c:
    c.post("/api/auth/login", json={"username": "rayhan", "password": "test-only-Passw0rd-1"}, headers=H_)
    r = c.get(f"/api/findings/export?format=csv&run_id={rid6}")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    ok(r.status_code == 200 and len(rows) == 1 and rows[0]["title"].startswith("'="),
       "CSV export: screened-out left out, formulas neutralised")
    r = c.get(f"/api/findings/export?format=sarif&run_id={rid6}&include_all=true")
    doc = r.json()
    res_ = doc["runs"][0]["results"]
    ok(doc["version"] == "2.1.0" and len(res_) == 2 and res_[0]["level"] == "error"
       and res_[0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 7
       and doc["runs"][0]["versionControlProvenance"][0]["revisionId"] == "abc123", "SARIF 2.1.0 export")
    ok(c.get("/api/findings/export?format=json").status_code == 200, "JSON export")
    ok(c.get("/api/storage").status_code == 200, "storage usage endpoint")
    ok(c.post("/api/storage/prune", json={"clones": True}, headers=H_).status_code == 200, "prune clones endpoint")
    ok(c.patch("/api/findings/999999", json={"review_status": "confirmed"}, headers=H_).status_code == 404,
       "reviewing a missing finding is a 404")
    ok(c.post("/api/notify/test", headers=H_).status_code == 200 and got and "test notification" in got[-1]["text"],
       "webhook test notification delivered")
    # per-username throttle no longer locks the owner out after a handful of strangers' guesses
    c.post("/api/auth/logout", headers=H_)
    for i in range(10):
        auth.record_failure("user:rayhan", f"ip:10.0.0.{i}")
    r = c.post("/api/auth/login", json={"username": "rayhan", "password": "test-only-Passw0rd-1"}, headers=H_)
    ok(r.status_code == 200, f"10 failures from other addresses don't lock the owner out ({r.status_code})")

got.clear()
notify.reproduced(db.row("SELECT id FROM findings WHERE run_id=? AND status='reproduced'", (rid6,))["id"])
for _ in range(50):
    if got:
        break
    time.sleep(0.1)
ok(got and got[0]["event"] == "reproduced" and "HYPERLINK" in got[0]["text"], "reproduced-finding notification")
srv.shutdown()

# ---------------------------------------------------------------- engine sign-in (Claude token storage)
import os, stat  # noqa: E401,E402
from hacktor import engine_auth  # noqa: E402
try:
    engine_auth.set_claude_token("not-a-token")
    ok(False, "malformed Claude token rejected")
except ValueError:
    ok(True, "malformed Claude token rejected")
engine_auth.set_claude_token("sk-ant-oat01-" + "A" * 40)
mode = stat.S_IMODE(os.stat(engine_auth.CLAUDE_FILE).st_mode)
ok(mode == 0o600 and engine_auth.claude_env() == {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-" + "A" * 40},
   f"OAuth token stored 0600 and passed as CLAUDE_CODE_OAUTH_TOKEN ({oct(mode)})")
engine_auth.set_claude_token("sk-ant-api03-" + "B" * 40)
ok(list(engine_auth.claude_env()) == ["ANTHROPIC_API_KEY"], "API key passed as ANTHROPIC_API_KEY")
with TestClient(api.app) as c:
    c.post("/api/auth/login", json={"username": "rayhan", "password": "test-only-Passw0rd-1"}, headers=H_)
    body = c.get("/api/engines").text
    ok("B" * 40 not in body and "BBBB" in body, "engine status shows only the token's last 4 characters")
    ok(c.put("/api/engines/claude/token", json={"token": "nope"}, headers=H_).status_code == 400, "bad token → 400")
    c.delete("/api/engines/claude/token", headers=H_)
    ok(engine_auth.claude_env() == {}, "token removed")

# ---------------------------------------------------------------- sign-in flows with fake CLIs
import tempfile as _tf  # noqa: E402
fake_bin = Path(_tf.mkdtemp())
(fake_bin / "claude").write_text("""#!/bin/bash
echo "Opening browser to sign in…"
echo "If the browser didn't open, visit:"
printf '\\e]8;;https://claude.ai/oauth/authorize?code=true&state=abc\\e\\\\https://claude.ai/oauth/authorize?code=true&state=abc\\e]8;;\\e\\\\\\n'
printf 'Paste code here if prompted > '
read code
[ "$code" = "good-code-1234#state" ] && { echo "Login successful."; exit 0; }
echo "Invalid code"; exit 1
""")
(fake_bin / "codex").write_text("""#!/bin/bash
echo "1. Open this link in your browser"
printf '   \\e[94mhttps://auth.openai.com/codex/device\\e[0m\\n'
printf '2. Enter this one-time code\\n   \\e[94m3VJR-1YM8I\\e[0m\\n'
sleep 1; exit 0
""")
for f in ("claude", "codex"):
    os.chmod(fake_bin / f, 0o755)
os.environ["PATH"] = f"{fake_bin}:{os.environ['PATH']}"

st1 = engine_auth.FLOWS["claude"].start()
ok(st1["state"] == "waiting" and st1["url"] == "https://claude.ai/oauth/authorize?code=true&state=abc",
   f"claude subscription sign-in shows the claude.ai link ({st1['url']})")
try:
    engine_auth.FLOWS["claude"].submit("bad code with spaces")
    ok(False, "malformed sign-in code rejected")
except ValueError:
    ok(True, "malformed sign-in code rejected")
st2 = engine_auth.FLOWS["claude"].submit("good-code-1234#state")
ok(st2["state"] == "done", f"pasting the code completes the sign-in ({st2['state']})")
engine_auth.FLOWS["claude"].start()
st3 = engine_auth.FLOWS["claude"].submit("wrong-code-9999")
ok(st3["state"] == "failed" and "Invalid code" in (st3["output"] or ""), "a wrong code reports failure")
st4 = engine_auth.FLOWS["codex"].start()
ok(st4["url"] == "https://auth.openai.com/codex/device" and st4["code"] == "3VJR-1YM8I", f"codex device code parsed ({st4['code']})")
time.sleep(1.5)
ok(engine_auth.FLOWS["codex"].state()["state"] == "done", "codex flow finishes when the CLI exits 0")

# ---------------------------------------------------------------- search, pagination, bulk delete
for x in db.rows("SELECT id FROM runs"):
    api._delete_run(x["id"])
srch = [new_run("done") for _ in range(7)]
db.execute("UPDATE runs SET repo_url='https://github.com/acme/needle_lib' WHERE id=?", (srch[0],))
busy = new_run("running")
for i, rid in enumerate(srch[:3]):
    for j in range(4):
        db.execute("INSERT INTO findings(run_id,title,file,line,function,bug_class,status,severity,cvss,found_by,description,created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (rid, f"bug {i}-{j}", f"src/f{j}.c", 1, "fn", "uaf", ["reproduced", "kept", "screened_out", "duplicate"][j],
                    "high", [9.8, 5.0, 3.0, 7.5][j], "claude+codex" if j == 0 else "codex", "d", time.time() + i * 10 + j))
pg = api.list_runs(page=1, page_size=3)
ok(pg["total"] == 8 and len(pg["items"]) == 3 and pg["items"][0]["id"] == busy, "audits paginate newest first")
ok(api.list_runs(page=3, page_size=3)["items"][-1]["id"] == srch[0], "last audits page holds the oldest")
ok([r["id"] for r in api.list_runs(q="needle_", page=1)["items"]] == [srch[0]], "audit search matches repo (LIKE escaped)")
ok(api.list_runs(q="needle%", page=1)["total"] == 0, "a % in the search is literal")
ok(api.list_runs(status="active", page=1)["total"] == 1 and api.list_runs(page=1)["counts"]["done"] == 7, "audit status filter and counts")
fp = api.all_findings(page=1, page_size=2, view="all")
ok(fp["total"] == 9 and len(fp["items"]) == 2 and fp["items"][0]["cvss"] == 9.8, "vulns paginate, highest risk first, screened-out excluded")
ok(fp["counts"] == {"open": 6, "reproduced": 3, "review": 6, "all": 9}, f"vuln view counts ({fp['counts']})")
ok(api.all_findings(page=1, q="bug 1-", view="all")["total"] == 3, "vuln search by title")
ok(api.all_findings(page=1, both=True, view="all")["total"] == 3 and api.all_findings(page=1, min_cvss=7, view="all")["total"] == 6,
   "vuln filters (both engines, CVSS)")
ok(api.all_findings(page=1, view="all")["stats"]["reproduced"] == 3, "vuln stats cover every page")
res = api.delete_runs(api.DeleteRuns(ids=[srch[0], srch[1], busy, 999999]))
ok(res == {"deleted": [srch[0], srch[1]], "skipped": [busy]}, f"bulk delete skips running audits ({res})")
ok(db.row("SELECT COUNT(*) n FROM findings WHERE run_id IN (?,?)", (srch[0], srch[1]))["n"] == 0, "bulk delete removes findings")

# ---------------------------------------------------------------- every language in scope
from hacktor import repo as repomod, sandbox  # noqa: E402
from hacktor.config import LEGACY_EXTENSIONS  # noqa: E402
ok(".java" in RunConfig.model_validate({"extensions": LEGACY_EXTENSIONS}).extensions,
   "old C/C++-only extension default migrates to every language (re-runs of old audits too)")
jrepo = WORK_DIR / "java-repo"
for rel, body in {"core/src/main/java/com/x/Parser.java": "class Parser {}\n", "core/src/test/java/com/x/ParserTest.java": "x",
                  "web/app.py": "x", "web/node_modules/dep/index.js": "x", "README.md": "x"}.items():
    (jrepo / rel).parent.mkdir(parents=True, exist_ok=True)
    (jrepo / rel).write_text(body)
scoped = sorted(str(p.relative_to(jrepo)) for p in repomod.source_files(jrepo, RunConfig()))
ok(scoped == ["core/src/main/java/com/x/Parser.java", "web/app.py"], f"Java/Python sources in scope, tests and node_modules out ({scoped})")
ok(repomod.profile(jrepo, repomod.source_files(jrepo, RunConfig()))["languages"] == {"Java": 1, "Python": 1}, "profile names languages")
R = "build ok\n[[RUN]]\n"
jv = sandbox.detect(R + 'Exception in thread "main" java.lang.ArrayIndexOutOfBoundsException: Index 5\n\tat com.x.Parser.parseHeader(Parser.java:88)\n\tat Poc.main(Poc.java:5)\n')
ok(jv[0].startswith("uncaught JVM java.lang.ArrayIndexOutOfBoundsException") and sandbox.matches(jv[1], [], "Parser.java", "Parser.parseHeader"),
   "uncaught Java exception in the reported method reproduces")
ok(not sandbox.matches(sandbox.detect(R + 'Exception in thread "main" java.lang.IllegalStateException\n\tat Poc.main(Poc.java:5)\n')[1], [], "Parser.java", "parseHeader"),
   "an exception thrown by the harness itself does not count")
py = sandbox.detect(R + 'Traceback (most recent call last):\n  File "/poc/poc.py", line 3, in <module>\n    f()\n  File "/src/codec.py", line 42, in parse_chunk\n    x[n]\nIndexError: index out of range\n')
ok(py[0] == "uncaught Python IndexError: index out of range" and py[1][0].startswith("parse_chunk"), "Python traceback parsed innermost-first")
go = sandbox.detect(R + "panic: runtime error: index out of range [5] with length 4\n\ngoroutine 1 [running]:\ngithub.com/x/y.decode(...)\n\t/src/y/f.go:77 +0x1d\nmain.main()\n\t/poc/main.go:9 +0x25\n")
ok(go[0].startswith("panic:") and sandbox.matches(go[1], [], "f.go", "decode"), "Go panic is a crash report (not mistaken for UBSan)")
ok(sandbox.detect(R + "/src/a.c:10:5: runtime error: signed integer overflow\n")[0].startswith("/src/a.c:10:5: runtime error"), "UBSan still detected")
ok(sandbox.detect('Poc.java:3: error\nException in thread "main" java.lang.X\n\tat a.b(C.java:1)\n[[RUN]]\nok\n')[0] is None,
   "exceptions in build output are not a reproduction")
ok(sandbox.signature(jv[0], jv[1]).startswith("ArrayIndexOutOfBoundsException|"), "dedup key uses the exception type")

# ---------------------------------------------------------------- AI validator
def _ai_finding(rid, status, title):
    return db.execute("INSERT INTO findings(run_id,title,file,line,function,bug_class,status,severity,confidence,found_by,description,created_at) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (rid, title, "app/db.py", 10, "find_user", "sqli", status, "high", "high",
                                                           "claude", "d", time.time()))
air = new_run()
f_conf, f_ref, f_inc, f_done, f_echo, f_lazy = (_ai_finding(air, s, n) for s, n in
                                                (("kept_static", "conf"), ("kept", "ref"), ("kept_static", "inc"), ("reproduced", "done"),
                                                 ("kept_static", "echo"), ("kept_static", "lazy")))
db.update("findings", f_echo, screen_doubt=1, screened_by="codex:gpt")
calls, plans = [], {"conf": ["needs_poc", "confirmed"], "ref": ["refuted", "refuted"], "inc": ["needs_poc"] * 4,
                    "echo": ["refuted", "refuted"], "lazy": ["confirmed", "confirmed"]}
poc = {"files": [{"path": "poc.py", "content": "import sys; sys.path.insert(0, '/src/app'); import db; print(db.find_user(\"' OR 1=1\"))"}], "build_cmd": "true", "run_cmd": "python3 poc.py", "expected_evidence": "payload in query"}
no_poc = {"files": [], "build_cmd": "", "run_cmd": "", "expected_evidence": ""}


def fake_ai(spec, **kw):
    title = next(n for n in plans if f'"title": "{n}"' in kw["prompt_text"])
    calls.append((title, spec.engine, kw["stage"], "rounds left: none" in kw["prompt_text"]))
    v = plans[title].pop(0)
    return engines.AgentResult(data={"verdict": v, "confidence": "high", "reasoning": "r", "evidence": [{"file": "app/db.py", "line": 10, "note": "sink"}],
                                     "exploit_scenario": "s", "poc": poc if v == "needs_poc" else no_poc}, engine=spec.engine, cost_usd=0, seconds=0)


ran = []
saved = (engines.ask, sandbox.docker_ok, sandbox.image_ok, sandbox.run)
engines.ask = fake_ai
sandbox.docker_ok = lambda: (True, "test")
sandbox.image_ok = lambda img: True
sandbox.run = lambda cfg, repo, d, b, r, **kw: ran.append(r) or sandbox.SandboxResult(True, 0, "[[RUN]]\nSELECT * FROM u WHERE n='' OR 1=1", None, [])
try:
    pipeline.stage_ai_validate(ctx_for(air))
finally:
    engines.ask, sandbox.docker_ok, sandbox.image_ok, sandbox.run = saved
st = {r["title"]: r for r in db.rows("SELECT title, status, ai_validation FROM findings WHERE run_id=?", (air,))}
ok(st["conf"]["status"] == "ai_confirmed" and json.loads(st["conf"]["ai_validation"])["rounds"][0]["output_tail"].endswith("1=1"),
   "AI validator confirms after a sandbox PoC round, output kept as evidence")
ok(st["ref"]["status"] == "ai_refuted" and [c[0] for c in calls].count("ref") == 2,
   "AI validator refutes, but only after being asked once to test the guard")
ok(st["echo"]["status"] == "kept_static", "the screener's own engine refuting its doubt untested is not final: a human decides")
ok(st["inc"]["status"] == "kept_static" and json.loads(st["inc"]["ai_validation"])["verdict"] == "inconclusive",
   "no final verdict after the last PoC round -> inconclusive, stays for a human")
ok(st["done"]["status"] == "reproduced" and all(c[0] != "done" for c in calls), "sandbox-decided findings are not AI-validated")
ok(all(c[1] == "codex" and c[2] == "ai_validate" for c in calls), "cross routing: the engine that did not find it validates")
ok(len(ran) == 3 and [c[3] for c in calls if c[0] == "inc"] == [False, False, True], "PoC rounds are bounded and the last asks for a final verdict")
ok(st["lazy"]["status"] == "kept_static" and [c[0] for c in calls].count("lazy") == 2,
   "a confirmation without a PoC run that drove the real code is not accepted: a human decides")
ok(json.loads(st["conf"]["ai_validation"])["proof"] == "sandbox", "a confirmation after a PoC run is marked as sandbox proof")

# ---------------------------------------------------------------- benchmark (known CVEs)
from hacktor import bench  # noqa: E402
FAKE_GH = {
    "/repos/acme/lib/commits/" + "f" * 40: {"parents": [{"sha": "a" * 40}], "files": [
        {"filename": "src/parse.c", "status": "modified",
         "patch": "@@ -40,7 +40,9 @@ static int parse_header(struct ctx *c)\n ctx\n-  memcpy(buf, p, n);\n+  if (n > sizeof buf) return -1;\n"},
        {"filename": "tests/test_parse.c", "status": "modified", "patch": "@@ -1,2 +1,3 @@\n x\n"},
        {"filename": "CHANGELOG.md", "status": "modified", "patch": "@@ -1,2 +1,3 @@\n x\n"}]},
    "/advisories?cve_id=CVE-2026-1111": [{"ghsa_id": "GHSA-aaaa-bbbb-cccc", "cve_id": "CVE-2026-1111", "summary": "overflow", "severity": "high",
                                          "cwes": [{"cwe_id": "CWE-787"}], "published_at": "2026-09-01T00:00:00Z", "vulnerabilities": [],
                                          "references": ["https://nvd.nist.gov/x", "https://github.com/acme/lib/commit/" + "f" * 40]}],
}
real_get = bench._get
bench._get = lambda path: FAKE_GH[path]
try:
    refs = bench.resolve("CVE-2026-1111")
    ok(refs[0]["repo_url"] == "https://github.com/acme/lib" and refs[0]["fix_commit"] == "f" * 40, "CVE id resolves to its fix commit")
    vuln, truth = bench.ground_truth("https://github.com/acme/lib", "f" * 40)
    ok(vuln == "a" * 40 and truth == [{"file": "src/parse.c", "ranges": [[40, 46]], "functions": ["parse_header"]}],
       f"ground truth = pre-fix hunk lines + function, tests and changelogs ignored ({truth})")
    queued = []
    bid = bench.create("t", refs * 4, "fix-dirs", {"max_targets": 3}, lambda url, ov: queued.append(ov) or new_run("done"))
finally:
    bench._get = real_get
ok(queued[0]["commit"] == "a" * 40 and queued[0]["include_paths"] == ["src"] and queued[0]["max_targets"] == 3,
   "benchmark audits the parent commit, scoped to the fixed directories")
cs = db.rows("SELECT * FROM bench_cases WHERE bench_id=? ORDER BY id", (bid,))


def _bf(rid, line, status, fn="x", file="src/parse.c"):
    db.execute("INSERT INTO findings(run_id,title,file,line,function,bug_class,status,description,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
               (rid, "t", file, line, fn, "oob", status, "d", time.time()))


_bf(cs[0]["run_id"], 43, "reproduced")                       # proven
_bf(cs[1]["run_id"], 200, "kept_static", fn="parse_header")  # found via function name
_bf(cs[2]["run_id"], 41, "screened_out")                     # analyst found it, screen dropped it
db.execute("INSERT INTO targets(run_id,path,priority,status) VALUES (?,?,?,?)", (cs[3]["run_id"], "src/other.c", 5, "analyzed"))
got = [c["result"]["outcome"] for c in bench.refresh(bid)]
ok(got == ["proven", "found", "screened_out", "not_scouted"], f"grading outcomes ({got})")
_bf(cs[2]["run_id"], 42, "ai_refuted")                       # passed the screener, validator said no
got = [c["result"]["outcome"] for c in bench.refresh(bid)]
ok(got[2] == "refuted", f"a validator-refuted hit is its own outcome, not 'found' ({got})")
db.execute("DELETE FROM findings WHERE run_id=? AND status='ai_refuted'", (cs[2]["run_id"],))
s = bench.summary(bench.refresh(bid))
ok(s["recall"] == 0.5 and s["proven_rate"] == 0.25 and s["graded"] == 4, f"recall / proven rate ({s['recall']}, {s['proven_rate']})")
ok(RunConfig(commit="a" * 40).commit == "a" * 40, "audits can be pinned to a commit")
ok(len(bench.starter()["cases"]) >= 20, "starter suite ships real advisories")

# screener: a drop sticks only when certain and backed by a cited guard
dd = pipeline._doubtful_drop
ok(not dd({"verdict": "keep"}) and not dd({"verdict": "drop", "drop_certainty": "certain", "blocking_evidence": "a.c:10 len check"})
   and dd({"verdict": "drop", "drop_certainty": "doubtful", "blocking_evidence": "a.c:10"})
   and dd({"verdict": "drop", "drop_certainty": "certain", "blocking_evidence": " "}) and dd({"verdict": "drop"}),
   "doubtful or unsupported screener drops go to the AI validator")
ok({"drop_certainty", "blocking_evidence"} <= set(schemas.SCREEN["required"]), "screen schema asks for drop evidence")

# other processes (create-user, scripts) must not kill audits in flight; only server start does
live = new_run("running")
db.init()
ok(db.row("SELECT status FROM runs WHERE id=?", (live,))["status"] == "running", "db.init() from a script leaves running audits alone")
db.init(server_start=True)
ok(db.row("SELECT status FROM runs WHERE id=?", (live,))["status"] == "failed", "server start marks runs it can't resume as interrupted")

# dependency prep: opt-in, mounted into PoC containers, env exported
from hacktor import deps as depsmod  # noqa: E402
ok(RunConfig().install_deps is False, "dependency install (network step) is opt-in")
seen = {}
real_procs_run = procs.run
procs.run = lambda cmd, run_id=None, **kw: seen.setdefault("cmd", cmd) and __import__("subprocess").CompletedProcess(cmd, 0, "", "")
try:
    import tempfile as _tf
    dd = Path(_tf.mkdtemp())
    sandbox.run(RunConfig(), Path("/tmp"), Path("/tmp"), "true", "true", deps=dd)
finally:
    procs.run = real_procs_run
ok(f"{dd}:/deps:rw" in seen["cmd"] and "none" in seen["cmd"] and "NODE_PATH=/deps/node/node_modules" in seen["cmd"][-1],
   "PoC containers get /deps and its env, still without network")
ok("--network" not in depsmod.PREP_SCRIPT and "--ignore-scripts" in depsmod.PREP_SCRIPT and "--no-scripts" in depsmod.PREP_SCRIPT,
   "install step disables package lifecycle scripts")
# a benchmark 'proven' needs a sandbox run, not an AI opinion alone
ok(bench._proven({"status": "ai_confirmed", "ai_validation": json.dumps({"proof": "sandbox"})})
   and not bench._proven({"status": "ai_confirmed", "ai_validation": json.dumps({"proof": "reasoning"})})
   and bench._proven({"status": "reproduced", "ai_validation": None}), "proven = sandbox crash or AI confirmation with a PoC run")

# gateway can't list files: PoC stages get the layout (target's directory first) and manifests
import tempfile as _tf2  # noqa: E402
lr = Path(_tf2.mkdtemp())
for f in ("a/x.py", "b/c/y.py", "b/c/z.py", "pyproject.toml", ".git/HEAD", "node_modules/m/i.js"):
    (lr / f).parent.mkdir(parents=True, exist_ok=True); (lr / f).write_text("[project]\n" if f.endswith("toml") else "x")
lay = engines._layout(lr, "b/c/y.py").splitlines()
ok(lay[:2] == ["b/c/y.py", "b/c/z.py"] and ".git/HEAD" not in lay and not any("node_modules" in x for x in lay), f"gateway layout ({lay})")
ok("--- pyproject.toml" in engines._manifests(lr), "gateway PoC stages see build manifests")
ok(PRESETS["gateway-only"].screen.engine == "gateway" and PRESETS["gateway-only"].ai_validate.engine == "gateway", "gateway-only preset")

# token budget (the gateway reports tokens, not dollars)
tb = new_run("running", RunConfig(run_token_budget=1000))
db.execute("INSERT INTO costs(run_id,stage,engine,usd,input_tokens,output_tokens,calls) VALUES (?,?,?,?,?,?,?)", (tb, "analyst", "gateway", 0, 700, 400, 1))
try:
    ctx_for(tb, run_token_budget=1000).check()
    ok(False, "token budget stops new work")
except pipeline.BudgetExceeded as e:
    ok("token budget" in str(e), "token budget stops new work")
# refusals: another engine the audit already uses takes the item; gateway-only has none
from hacktor.config import Routing  # noqa: E402
rc = ctx_for(new_run())
rc.routing = PRESETS["cross"].model_copy(update={"screen": EngineSpec(engine="gateway")})
seen_eng = []
def _refuse_claude(stage, spec, *a, **k):
    seen_eng.append(spec.engine)
    if spec.engine == "claude":
        raise engines.EngineRefused("safeguards flagged")
    return engines.AgentResult(data={}, engine=spec.engine, cost_usd=0, seconds=0)
rc._ask = _refuse_claude
rc.ask("screen", EngineSpec(engine="claude"), "p", {}, "t")
ok(seen_eng[:1] == ["claude"] and seen_eng[1] != "claude", f"a refused item is retried on another configured engine ({seen_eng})")
rc.routing = PRESETS["gateway-only"]
def _refuse_all(stage, spec, *a, **k):
    raise engines.EngineRefused("no")
rc._ask = _refuse_all
try:
    rc.ask("screen", EngineSpec(engine="gateway"), "p", {}, "t"); ok(False, "x")
except engines.EngineRefused:
    ok(True, "with one engine configured, a refusal is reported, not rerouted to an unused engine")
# a cancelled benchmark audit is not a miss
cr = new_run("cancelled")
ok(bench.grade({"run_id": cr, "truth": "[]"})["outcome"] == "cancelled", "cancelled benchmark audits are not graded as misses")

sys.exit(1 if FAILED else 0)
