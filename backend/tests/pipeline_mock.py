"""End-to-end pipeline test with fake engines and a fake sandbox (no Docker, no API spend).
Run via backend/tests/run_all.py (sets HACKTOR_DATA_DIR to a temp dir)."""
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hacktor import db, engines, kernel, pipeline, report, sandbox
from hacktor.config import RunConfig
from hacktor.sandbox import SandboxResult

MODE = sys.argv[2] if len(sys.argv) > 2 else "harness"
calls, prompts = [], {}

CAND = dict(cwe="CWE-787", violated_invariant="len <= 16", source="hdr.len from network", control="none",
            sink="memcpy into 16-byte buffer", impact="heap overflow", attacker_input="len=200",
            preconditions="none", counterevidence="none found", proof_gaps="none", description="unchecked len")


def fake_ask(spec, *, stage, prompt_text, run_id, **kw):
    calls.append((stage, spec.engine)); prompts.setdefault(stage, prompt_text)
    if stage == "scout":
        d = {"targets": [{"path": "a.c", "priority": 5, "attack_surface": "net", "reason": "parser"},
                         {"path": "b.c", "priority": 4, "attack_surface": "net", "reason": "caller"}]}
    elif stage == "analyst":
        base = {**CAND, "title": "OOB write in read_hdr", "file": "a.c", "line": 7, "function": "read_hdr",
                "bug_class": "heap-buffer-overflow", "confidence": "high"}
        priv = {**CAND, "title": "Root-only ioctl overflow", "file": "a.c", "line": 40, "function": "admin_ioctl",
                "bug_class": "heap-buffer-overflow", "confidence": "medium"}
        twin = {**CAND, "title": "Overflow in read_hdr2", "file": "a.c", "line": 60, "function": "read_hdr2",
                "bug_class": "heap-buffer-overflow", "confidence": "high"}
        # same bug reported from target b.c too (cross-target dedup), only by claude
        d = {"summary": "s", "threat_model": "t", "candidates": [base, priv, twin] if spec.engine == "codex" or "b.c" not in prompt_text else [base]}
    elif stage == "screen":
        f = json.loads(prompt_text.split("```json")[1].split("```")[0])
        priv = "local-privileged" if f["function"] == "admin_ioctl" else "remote-unauthenticated"
        d = {"verdict": "keep", "reason": f"judged by {spec.engine}", "severity": "high", "cvss_score": 8.1,
             "cvss_vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", "attacker_privilege": priv,
             "sanitizer_detectable": True, "file": f["file"], "line": f["line"], "function": f["function"]}
    elif stage == "validate":
        fn = "read_hdr2" if "read_hdr2" in prompt_text else "read_hdr"
        first = "Previous attempts\n```json\n[]" in prompt_text
        d = {"give_up": False, "notes": "n", "files": [{"path": "h.c", "content": f"// target {fn}\nint main(){{}}"}],
             "build_cmd": "cc h.c -o h" if first and fn == "read_hdr" else "clang -fsanitize=address h.c -o h",
             "run_cmd": "./h", "expected_frames": ["main"], "kernel_config": ["CONFIG_FOO=y"] if MODE == "kernel-vm" else []}
    elif stage == "triage":
        d = {"impact_class": "memory-write", "exploitability": "likely", "primitive": "184-byte write past kmalloc-16",
             "reasoning": "r", "relevant_mitigations": "none blocking", "severity": "critical", "cvss_score": 9.8,
             "cvss_vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
    elif stage == "patch":
        d = {"diff": "--- a/a.c\n+++ b/a.c\n@@ -6,2 +6,3 @@\n void read_hdr(char *d, const char *s, int len) {\n+  if (len > 16) return;\n   memcpy(d, s, len);\n", "explanation": "bound len"}
    elif stage == "patch_review":
        d = {"verdict": "approve", "issues": [], "bypasses": [], "missed_variants": []}
    else:
        raise AssertionError(stage)
    db.add_cost(run_id, stage, spec.engine, 0.01, 0.1)
    return engines.AgentResult(data=d, engine=spec.engine, cost_usd=0.01, seconds=0.1)


runs = []


def fake_run(cfg, repo, poc_dir, build_cmd, run_cmd, overlays=None, run_id=None, deps=None):
    runs.append(("patched" if overlays else "orig", build_cmd))
    if overlays:  # patched source -> clean
        return SandboxResult(ok=True, exit_code=0, output="ok", sanitizer=None, frames=[])
    if build_cmd.startswith("cc "):  # first attempt: crash in the wrong place -> must NOT count
        return SandboxResult(ok=True, exit_code=1, output="==1==ERROR: AddressSanitizer: heap-buffer-overflow",
                             sanitizer="==1==ERROR: AddressSanitizer: heap-buffer-overflow", frames=["main /poc/h.c:3"])
    fn = "read_hdr2" if "read_hdr2" in (Path(poc_dir) / "h.c").read_text() else "read_hdr"
    return SandboxResult(ok=True, exit_code=1, output="==1==ERROR: AddressSanitizer: heap-buffer-overflow",
                         sanitizer="==1==ERROR: AddressSanitizer: heap-buffer-overflow", frames=[f"{fn} /src/a.c:7", "main /poc/h.c:9"])


builds = []


def fake_build(cfg, repo_url, commit, extra, log, patch=None, work=None, run_id=None):
    builds.append((tuple(extra), bool(patch)))
    return "vol-patched" if patch else "vol"


def fake_kpoc(cfg, vol, poc_dir, build_cmd, run_id=None):
    if vol == "vol-patched":
        return SandboxResult(ok=True, exit_code=0, output="[[HACKTOR_POC_EXIT]] status=0", sanitizer=None, frames=[])
    if build_cmd.startswith("cc "):
        out = "BUG: KASAN: slab-out-of-bounds in other_fn+0x1/0x2\n other_fn+0x1/0x2\n"
    else:
        fn = "read_hdr2" if "read_hdr2" in (Path(poc_dir) / "h.c").read_text() else "read_hdr"
        out = f"BUG: KASAN: slab-out-of-bounds in {fn}+0x2a/0x40\n {fn}+0x2a/0x40\n sys_foo+0x1/0x2\n"
    r, fr = kernel.parse_console(out)
    return SandboxResult(ok=True, exit_code=0, output=out, sanitizer=r, frames=fr)


engines.ask = fake_ask
sandbox.docker_ok = lambda: (True, "fake")
sandbox.image_ok = lambda img: True
sandbox.run = fake_run
kernel.image_ok = lambda cfg: True
kernel.ensure_build = fake_build
kernel.run_poc = fake_kpoc
kernel.is_kernel_tree = lambda repo: MODE == "kernel-vm"

db.init()
repo = Path(sys.argv[1]); repo.mkdir(parents=True, exist_ok=True)
for n in ("a.c", "b.c"):
    (repo / n).write_text("#include <string.h>\n" + "\n" * 4 + "void read_hdr(char *d, const char *s, int len) {\n  memcpy(d, s, len);\n}\n" + "\n" * 60)
subprocess.run(["git", "-C", str(repo), "init", "-q"]); subprocess.run(["git", "-C", str(repo), "add", "."])
subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"])

# an earlier audit of the same repo where a human rejected a finding in a.c (FP feedback)
old = db.execute("INSERT INTO runs(repo_url,status,config,created_at) VALUES (?,?,?,?)", ("https://github.com/x/y", "done", RunConfig().model_dump_json(), time.time()))
db.execute("INSERT INTO findings(run_id,title,file,function,bug_class,status,review_status,review_notes,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
           (old, "Old FP", "a.c", "parse_opt", "oob", "kept", "rejected", "len clamped by caller", time.time()))

cfg = RunConfig(preset="cross", validate_attempts=3)
rid = db.execute("INSERT INTO runs(repo_url,status,config,created_at) VALUES (?,?,?,?)", ("https://github.com/x/y", "running", cfg.model_dump_json(), time.time()))
ctx = pipeline.Ctx(run_id=rid, cfg=cfg, routing=cfg.resolved_routing(), repo=repo, work=repo.parent / "work",
                   repo_url="https://github.com/x/y", commit="deadbeef" * 5)
for st in (pipeline.stage_scout, pipeline.stage_analyst, pipeline.stage_screen, pipeline.stage_validate,
           pipeline.stage_dedup, pipeline.stage_triage, pipeline.stage_patch):
    st(ctx)

F = {f["function"]: f for f in db.rows("SELECT * FROM findings WHERE run_id=?", (rid,))}
FAILED = []


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        FAILED.append(m)

ok(len(F) == 3, f"cross-target dedup: 3 unique candidates (got {sorted(F)})")
ok(F["read_hdr"]["found_by"] == "claude+codex", f"found_by merged across engines ({F['read_hdr']['found_by']})")
ok(F["read_hdr"]["screened_by"].startswith("claude"), f"cross screen: both-engine finding judged by {F['read_hdr']['screened_by']}")
ok(F["read_hdr2"]["screened_by"].startswith("claude"), f"codex-only finding screened by the other engine ({F['read_hdr2']['screened_by']})")
ok("len clamped by caller" in prompts["screen"], "human false-positive feedback reached the screener")
ok(F["admin_ioctl"]["status"] == "kept_static", f"privilege gate: root-only bug not auto-validated ({F['admin_ioctl']['status']})")
log = json.loads(F["read_hdr"]["validation_log"])
ok(log[0]["verdict"] != "REPRODUCED" and log[-1]["verdict"] == "REPRODUCED", f"crash in wrong place rejected, then reproduced ({[a['verdict'][:30] for a in log]})")
ok(F["read_hdr"]["validation_mode"] == MODE, f"validation mode recorded ({F['read_hdr']['validation_mode']})")
tri = json.loads(F["read_hdr"]["triage"] or "{}")
ok(tri.get("exploitability") == "likely" and F["read_hdr"]["cvss"] == 9.8, f"triage stored + severity updated ({tri.get('exploitability')}, {F['read_hdr']['cvss']})")
ok(tri.get("by") == "claude", f"triage cross-engine vs codex validator (by {tri.get('by')})")
ok(F["read_hdr"]["patch_status"] == "verified", f"patch verified by PoC re-run ({F['read_hdr']['patch_status']})")
statuses = sorted((f["function"], f["status"], f["duplicate_of"]) for f in F.values())
ok(any(s == "duplicate" for _, s, _ in statuses), f"dedup by crash signature / shared patch: {statuses}")
if MODE == "kernel-vm":
    ok(("CONFIG_FOO=y",) in [b[0] for b in builds] and any(b[1] for b in builds), f"kernel: PoC kernel_config passed to build, patched kernel rebuilt ({builds})")
    ok("unprivileged" in prompts["validate"].lower() and "uid 1000" in prompts["validate"], "kernel PoC prompt used")
text, name = report.build(F["read_hdr"]["id"])
ok("## Root cause" in text and "## Impact assessment" in text and "CWE-787" in text, f"report has root cause + impact ({name})")
order = [c[0] for c in calls]
ok(order.index("triage") < order.index("patch"), "triage runs before patching")

sys.exit(1 if FAILED else 0)
