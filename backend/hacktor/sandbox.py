"""Run PoCs in Docker. This is the only place repo-derived code executes.

Container: no network, read-only repo mount, capped memory/CPU/pids, all
capabilities dropped, non-root (the uid/gid of the service user, so the PoC can
write its build output into the bind-mounted /poc on Linux hosts too). The verdict is decided here, deterministically,
not by the agent: a run counts as reproduced only if a crash report appears (a sanitizer
report, or for other languages a runtime panic / uncaught exception, see detect())
AND its stack contains a frame the agent pre-committed to (the reported
function or file), so a PoC that crashes somewhere else does not count.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import procs
from .config import RunConfig

SAN_RE = re.compile(
    r"(==\d+==ERROR: (AddressSanitizer|LeakSanitizer|MemorySanitizer|ThreadSanitizer)[^\n]*"
    r"|(?m:^\S+:\d+:\d+: runtime error: [^\n]*)"  # UBSan (file:line:col prefix; Go panics also say "runtime error")
    r"|WARNING: (ThreadSanitizer|MemorySanitizer)[^\n]*)"
)
FRAME_RE = re.compile(r"^\s*#\d+ 0x[0-9a-f]+ in (\S+) (\S+)", re.M)
UBSAN_LOC_RE = re.compile(r"^(\S+?):(\d+):\d+: runtime error", re.M)


# Crash oracles for languages without sanitizers. Each returns (headline, frames top-first,
# as "function file:line"). Like sanitizer reports, they only count when the reported
# function is among the top frames (see matches()), so the harness throwing on its own
# or crashing elsewhere does not count.
def _go(out: str):
    m = re.search(r"^(panic: [^\n]*|fatal error: [^\n]*|WARNING: DATA RACE)", out, re.M)
    if not m:
        return None
    frames = [f"{fn} {loc}" for fn, loc in re.findall(r"^([\w./*()\[\]-]+)\(.*\)\n\t(\S+\.go:\d+)", out[m.start():], re.M)]
    return m.group(1), [f for f in frames if not f.startswith(("runtime.", "testing."))] or frames


def _rust(out: str):
    m = re.search(r"^thread '[^']*' panicked at ([^\n]*)", out, re.M)
    if not m:
        return None
    msg = out[m.end():].split("\n", 2)
    head = "Rust panic at " + m.group(1).rstrip(":") + (": " + msg[1].strip() if len(msg) > 1 and msg[1].strip() else "")
    frames = [f"{fn} {loc}" for fn, loc in re.findall(r"^\s*\d+: (\S+)\n\s+at (\S+)", out[m.start():], re.M)]
    skip = ("std::", "core::", "alloc::", "rust_begin_unwind", "__rust")
    return head, [f for f in frames if not f.startswith(skip)]


def _jvm(out: str):
    m = re.search(r"^(?:Exception in thread \"[^\"]*\" |Caused by: )?((?:[\w$]+\.)+[\w$]*(?:Exception|Error)\b[^\n]*)\n\s+at ",
                  out, re.M)
    if not m:
        return None
    frames = [f"{fn} {loc}" for fn, loc in re.findall(r"^\s+at (?:[\w.]+/)?([\w.$<>]+)\(([^)]*)\)", out[m.start():], re.M)]
    return "uncaught JVM " + m.group(1).strip(), [f for f in frames if not f.startswith(("java.", "jdk.", "sun.", "kotlin."))] or frames


def _python(out: str):
    i = out.rfind("Traceback (most recent call last):")
    if i < 0:
        return None
    tb = out[i:]
    frames = [f"{fn} {f}:{ln}" for f, ln, fn in re.findall(r'^\s+File "([^"]+)", line (\d+), in (\S+)', tb, re.M)][::-1]
    exc = re.search(r"^([A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)\b[^\n]*)$", tb, re.M)
    return "uncaught Python " + (exc.group(1) if exc else "exception"), [f for f in frames if "/usr/lib/python" not in f]


def _node(out: str):
    m = re.search(r"^(?:Uncaught )?((?:[A-Z]\w*)?Error\b[^\n]*)\n\s+at ", out, re.M)
    if not m:
        return None
    frames = []
    for fn, loc in re.findall(r"^\s+at (?:async )?(?:(\S+) \()?((?:file://)?[^()\s]+:\d+:\d+)\)?", out[m.start():], re.M):
        frames.append(f"{fn or '<anonymous>'} {loc.removeprefix('file://')}")
    return "uncaught JavaScript " + m.group(1).strip(), [f for f in frames if "node:internal" not in f]


def _php(out: str):
    m = re.search(r"(?:PHP )?Fatal error:\s+Uncaught ([^\n]*)", out)
    if not m:
        return None
    frames = [f"{fn} {f}:{ln}" for f, ln, fn in re.findall(r"^#\d+ ([^(\n]+)\((\d+)\): ([^\s(]+)", out[m.start():], re.M)]
    return "uncaught PHP " + m.group(1).strip(), frames


def _ruby(out: str):
    m = re.search(r"^(\S+?):(\d+):in [`']([^']+)': ([^\n]*)", out, re.M)
    if not m:
        return None
    frames = [f"{m.group(3)} {m.group(1)}:{m.group(2)}"]
    frames += [f"{fn} {f}:{ln}" for f, ln, fn in re.findall(r"^\s+from (\S+?):(\d+):in [`']([^']+)'", out[m.end():], re.M)]
    msg = m.group(4).strip()
    cls = re.search(r"\((\w+(?:::\w+)*)\)$", msg)
    return "uncaught Ruby " + (f"{cls.group(1)}: {msg[:cls.start()].strip()}" if cls else msg), frames


def _dotnet(out: str):
    m = re.search(r"^Unhandled exception\. ([^\n]*)", out, re.M)
    if not m:
        return None
    frames = [f"{fn} {f or '?'}:{ln or '0'}" for fn, f, ln in
              re.findall(r"^\s+at ([\w.<>`$|]+)\(.*?\)(?: in (\S+):line (\d+))?", out[m.start():], re.M)]
    return "uncaught .NET " + m.group(1).strip(), [f for f in frames if not f.startswith(("System.", "Microsoft."))] or frames


ORACLES = (_go, _rust, _jvm, _python, _node, _php, _ruby, _dotnet)


def detect(out: str) -> tuple[str | None, list[str]]:
    """First crash report in the run output: a sanitizer report (C/C++/ObjC/unsafe Rust/cgo),
    else a runtime panic or an uncaught exception, with its stack frames top-first."""
    m = SAN_RE.search(out)
    if m:
        frames = [f"{fn} {loc}" for fn, loc in FRAME_RE.findall(out)]
        frames += [f"? {f}:{l}" for f, l in UBSAN_LOC_RE.findall(out)]
        return m.group(0).strip(), frames
    run_part = out.split("[[RUN]]", 1)[-1]  # build output (compiler errors) is not a crash
    for oracle in ORACLES:
        hit = oracle(run_part)
        if hit:
            return hit[0][:300], hit[1]
    return None, []


@dataclass
class SandboxResult:
    ok: bool                 # sandbox itself worked
    exit_code: int | None
    output: str
    sanitizer: str | None    # first sanitizer headline
    frames: list[str]        # "func file:line"
    timed_out: bool = False


def docker_ok() -> tuple[bool, str]:
    if not shutil.which("docker"):
        return False, "docker CLI not installed (install OrbStack, Colima or Docker Desktop)"
    r = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True)
    if r.returncode != 0:
        return False, "docker daemon not running: " + r.stderr.strip()[-200:]
    return True, r.stdout.strip()


def container_user() -> str:
    """uid:gid for PoC containers. The host user that owns the work dir, so bind-mounted
    /poc is writable on Linux (Docker Desktop on macOS ignores ownership anyway).
    Never root: if the service itself runs as root, fall back to 1000:1000."""
    uid, gid = os.getuid(), os.getgid()
    return "1000:1000" if uid == 0 else f"{uid}:{gid}"


def image_ok(image: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0



def _deps_env() -> str:
    from .deps import ENV_SCRIPT
    return ENV_SCRIPT


DEPS_ENV = _deps_env()

def run(cfg: RunConfig, repo: Path, poc_dir: Path, build_cmd: str, run_cmd: str,
        overlays: dict[str, Path] | None = None, run_id: int | None = None, deps: Path | None = None) -> SandboxResult:
    """overlays maps repo-relative path -> host file to mount over /src/<path>
    (used to test patched sources without copying the whole repo)."""
    script = (
        "set -o pipefail\n"
        "export ASAN_OPTIONS=detect_leaks=1:abort_on_error=0:symbolize=1:allocator_may_return_null=1\n"
        "export UBSAN_OPTIONS=print_stacktrace=1:halt_on_error=1\n"
        "export RUST_BACKTRACE=1 GOTRACEBACK=single PYTHONDONTWRITEBYTECODE=1 NODE_OPTIONS=--stack-trace-limit=50\n"
        "export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1\n"
        + DEPS_ENV +
        f"cd /poc\n( {build_cmd} ) 2>&1 | tail -c 20000 || {{ echo '[[BUILD_FAILED]]'; exit 97; }}\n"
        f"echo '[[RUN]]'\n( {run_cmd} ) 2>&1 | tail -c 60000\n"
    )
    name = f"hacktor-poc-{uuid.uuid4().hex[:12]}"
    cmd = [
        "docker", "run", "--rm", "--name", name, "--network", "none",
        "--memory", cfg.sandbox_memory, "--cpus", cfg.sandbox_cpus, "--pids-limit", "512",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", container_user(), "--tmpfs", "/tmp:rw,exec,size=1g", *procs.docker_label(run_id),
        "-v", f"{repo}:/src:ro", "-v", f"{poc_dir}:/poc:rw",
    ]
    if cfg.sandbox_runtime:
        cmd += ["--runtime", cfg.sandbox_runtime]
    for rel, host in (overlays or {}).items():
        cmd += ["-v", f"{host}:/src/{rel}:ro"]
    if deps and deps.is_dir():
        cmd += ["-v", f"{deps}:/deps:rw"]
    cmd += [cfg.sandbox_image, "bash", "-c", script]
    try:
        p = procs.run(cmd, run_id, timeout=cfg.sandbox_run_timeout_s)
        out, code, to = p.stdout + p.stderr, p.returncode, False
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        code, to = None, True
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    report, frames = detect(out)
    return SandboxResult(ok=True, exit_code=code, output=out[-40000:], sanitizer=report, frames=frames, timed_out=to)


GENERIC_FRAMES = {"main", "LLVMFuzzerTestOneInput", "_start", "__libc_start_main", "harness", "run", "test",
                  "<module>", "<anonymous>", "Main", "<init>", "<clinit>", "Object.<anonymous>", "__init__", "constructor"}


def matches(frames: list[str], expected: list[str], file: str | None, function: str | None) -> bool:
    """Independent path check: did the crash happen where the *finding* claimed?

    Anchored to the analyst's reported function (or file, if no function was given),
    not to frames the PoC agent chose, so a PoC that crashes in `main` or in some
    other bug does not count. Agent-supplied frames are only used to recognise
    C++ qualified/mangled variants of the same function name.
    """
    top = frames[:12]
    names = [f.split(" ")[0] for f in top]
    if function:
        fn = re.split(r"::|#|\.|->", function.strip())[-1].strip("() ")
        if not fn or fn in GENERIC_FRAMES:
            return False
        ok_variants = {fn} | {e for e in expected if fn in e and e not in GENERIC_FRAMES}
        return any(v == n or n.endswith("::" + v) or n.startswith(v + "(") or v in n for v in ok_variants for n in names)
    if file:
        base = Path(file).name
        return any(base in f for f in top)
    return False


def signature(sanitizer: str | None, frames: list[str]) -> str:
    """Dedup key: sanitizer bug type + top two in-project frames (function names only)."""
    kind = "unknown"
    if sanitizer:
        m = re.search(r"AddressSanitizer: ([\w-]+)|runtime error: ([\w ]+?)(?: of| at|:|$)", sanitizer)
        if m:
            kind = (m.group(1) or m.group(2) or "unknown").strip()
        else:  # panics / uncaught exceptions: the exception type or panic kind
            m = re.search(r"uncaught \S+ ([\w.$:]+)|^(panic|fatal error|Rust panic|WARNING: DATA RACE)", sanitizer)
            if m:
                kind = re.split(r"\.|::", (m.group(1) or m.group(2)).rstrip(":"))[-1]
    fns = [f.split(" ")[0] for f in frames
           if not any(x in f for x in ("libc", "asan_", "__interceptor", "__sanitizer", "?"))
           and not f.startswith(("java.", "jdk.", "sun.", "runtime.", "std::", "core::", "System."))][:2]
    return f"{kind}|{'>'.join(fns)}"
