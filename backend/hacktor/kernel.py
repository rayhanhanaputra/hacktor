"""Linux-kernel validation in a KASAN VM (the OpenAI pipeline's validator).

Flow per finding:
  1. source volume  hacktor-ksrc-<sha>   : the audited commit, fetched inside Docker
                                            (case-sensitive fs; network only for this step)
  2. build volume   hacktor-kbuild-<key> : x86_64 defconfig + KASAN (+ PoC's extra CONFIGs),
                                            cached per (commit, extra config)
  3. PoC run        --network none        : PoC compiled static, booted with our init,
                                            executed as uid 1000 inside QEMU; serial console captured
The verdict is deterministic: a KASAN/UBSAN/Oops report whose report line or top frames
name the finding's function.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
import uuid
from pathlib import Path

from . import procs
from .config import RunConfig
from .sandbox import SandboxResult, container_user

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

KREPORT_RE = re.compile(
    r"(BUG: KASAN: [^\n]+|UBSAN: [^\n]+|BUG: kernel NULL pointer dereference[^\n]*|"
    r"BUG: unable to handle page fault[^\n]*|general protection fault[^\n]*|kernel BUG at [^\n]+|"
    r"BUG: KFENCE: [^\n]+|refcount_t: [^\n]+)"
)
IN_FUNC_RE = re.compile(r"(?:BUG: KASAN: [\w-]+ in|RIP: 00\d\d:)\s*([A-Za-z_][\w.]*)\+0x")
TRACE_RE = re.compile(r"^\s*(?:\[\s*\d+\.\d+\]\s*)?(?:\?\s*)?([A-Za-z_][\w.]*)\+0x[0-9a-f]+/0x[0-9a-f]+", re.M)
NOISE = re.compile(r"^(dump_stack|print_report|print_address|kasan_|__kasan|check_memory_region|__asan|"
                   r"_printk|printk|show_stack|ubsan_|__ubsan|report_|handle_|asm_|entry_SYSCALL|do_syscall|"
                   r"x64_sys_call|__x64_sys|exc_|die|oops_|__die|panic|lock_|_raw_spin|__memcpy|memcpy|memset)")


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def is_kernel_tree(repo: Path) -> bool:
    """Root-level markers of a Linux tree. Uses git trees so it also works on sparse clones."""
    try:
        out = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", "HEAD"],
                             capture_output=True, text=True, timeout=60).stdout.split()
    except Exception:
        return False
    return {"Kbuild", "Kconfig", "MAINTAINERS", "arch", "kernel", "mm"} <= set(out)


def image_ok(cfg: RunConfig) -> bool:
    return subprocess.run(["docker", "image", "inspect", cfg.kernel_image], capture_output=True).returncode == 0


def _docker(args: list[str], timeout: int, run_id: int | None = None) -> tuple[int | None, str]:
    name = f"hacktor-k-{uuid.uuid4().hex[:10]}"
    try:
        p = procs.run(["docker", "run", "--rm", "--name", name, *procs.docker_label(run_id), *args], run_id, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return None, out + "\n[[TIMEOUT]]"


def _hardening(cfg: RunConfig) -> list[str]:
    a = ["--security-opt", "no-new-privileges", "--pids-limit", "4096"]
    if cfg.sandbox_runtime:
        a += ["--runtime", cfg.sandbox_runtime]
    return a


def ensure_build(cfg: RunConfig, repo_url: str, commit: str, extra_config: list[str], log,
                 patch: str | None = None, work: Path | None = None, run_id: int | None = None) -> str:
    """Return the name of a Docker volume holding /bzImage for (commit, extra config, patch)."""
    extra = "\n".join(sorted({c.strip() for c in extra_config if re.match(r"^CONFIG_[A-Za-z0-9_]+=", c.strip())}))
    base_src = f"hacktor-ksrc-{commit[:12]}"
    with _lock(base_src):
        code, out = _docker([*_hardening(cfg), "-v", f"{base_src}:/src", "-e", f"REPO_URL={repo_url}",
                             "-e", f"COMMIT={commit}", cfg.kernel_image, "/opt/hacktor/fetch-source.sh"], timeout=3600, run_id=run_id)
        if code != 0:
            raise RuntimeError(f"kernel source fetch failed: {out[-1500:]}")
    src = base_src
    if patch:
        # patched copy of the source in its own volume; the base stays pristine for other findings
        ph = hashlib.sha256(patch.encode()).hexdigest()[:10]
        src = f"{base_src}-p{ph}"
        pf = (work or Path("/tmp")) / f"kpatch-{ph}.diff"
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(patch if patch.endswith("\n") else patch + "\n")
        with _lock(src):
            script = ("[ -f /src/.hacktor-patched ] && exit 0; find /src -mindepth 1 -delete; cp -a /base/. /src/ "
                      "&& cd /src && git apply --whitespace=nowarn /patch.diff && touch /src/.hacktor-patched")
            code, out = _docker(["--network", "none", *_hardening(cfg), "-v", f"{base_src}:/base:ro", "-v", f"{src}:/src",
                                 "-v", f"{pf}:/patch.diff:ro", cfg.kernel_image, "bash", "-c", script], timeout=1800, run_id=run_id)
            if code != 0:
                raise RuntimeError(f"patch does not apply to the kernel tree: {out[-1500:]}")
    key = f"{src.removeprefix('hacktor-ksrc-')}-{hashlib.sha256(extra.encode()).hexdigest()[:8]}"
    build_vol = f"hacktor-kbuild-{key}"
    with _lock(build_vol):
        log(f"building KASAN kernel {key} (cached after the first build; can take 20-60 min)")
        script = f"printf '%s' {sh_quote(extra)} > /build/extra.config && /opt/hacktor/build-kernel.sh"
        code, out = _docker(["--network", "none", *_hardening(cfg), "--memory", "8g",
                             "-v", f"{src}:/src:ro", "-v", f"{build_vol}:/build",
                             cfg.kernel_image, "bash", "-c", script], timeout=cfg.kernel_build_timeout_s, run_id=run_id)
        if code != 0 or "[[KERNEL_READY]]" not in out:
            raise RuntimeError(f"kernel build failed: {out[-3000:]}")
    return build_vol


def sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def run_poc(cfg: RunConfig, build_vol: str, poc_dir: Path, build_cmd: str, run_id: int | None = None) -> SandboxResult:
    # The PoC itself runs as uid 1000 inside the VM (our init); this outer container only
    # compiles it and runs QEMU, as the service user so it can write ./poc into /poc.
    args = ["--network", "none", "--cap-drop", "ALL", *_hardening(cfg), "--user", container_user(),
            "--memory", "4g", "--cpus", cfg.sandbox_cpus, "--tmpfs", "/tmp:rw,exec,size=1g",
            "-v", f"{build_vol}:/build:ro", "-v", f"{poc_dir}:/poc:rw",
            "-e", f"BUILD_CMD={build_cmd}", "-e", f"VM_TIMEOUT={cfg.kernel_vm_timeout_s}"]
    if os.path.exists("/dev/kvm"):
        args += ["--device", "/dev/kvm", "--group-add", str(os.stat("/dev/kvm").st_gid)]
    code, out = _docker([*args, cfg.kernel_image, "/opt/hacktor/run-poc.sh"], timeout=cfg.kernel_vm_timeout_s + 300, run_id=run_id)
    report, frames = parse_console(out)
    return SandboxResult(ok=True, exit_code=code, output=out[-60000:], sanitizer=report, frames=frames,
                         timed_out=code is None or "[[TIMEOUT]]" in out)


def parse_console(out: str) -> tuple[str | None, list[str]]:
    """First kernel bug report, plus frames ordered most-relevant first: the function
    named in the report line / RIP, then the call trace with sanitizer noise removed."""
    m = KREPORT_RE.search(out)
    if not m:
        return None, []
    tail = out[m.start():m.start() + 20000]
    names: list[str] = []
    for n in IN_FUNC_RE.findall(tail) + TRACE_RE.findall(tail):
        n = n.split(".")[0]  # drop .isra/.constprop suffixes
        if not NOISE.match(n) and n not in names:
            names.append(n)
    return m.group(0).strip(), [f"{n} kernel" for n in names]


def signature(report: str | None, frames: list[str]) -> str:
    kind = "unknown"
    if report:
        m = re.search(r"BUG: KASAN: ([\w-]+)|UBSAN: ([\w-]+)|(NULL pointer dereference|page fault|general protection fault)", report)
        if m:
            kind = next(g for g in m.groups() if g)
    return f"{kind}|{'>'.join(f.split(' ')[0] for f in frames[:2])}"


# ------------------------------------------------------------------ storage
VOLUME_PREFIXES = ("hacktor-ksrc-", "hacktor-kbuild-")


def volumes() -> list[str]:
    """Kernel source/build cache volumes (several GB each, never removed automatically)."""
    try:
        out = subprocess.run(["docker", "volume", "ls", "-q", "--filter", "name=hacktor-k"],
                             capture_output=True, text=True, timeout=60).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return []
    return [v for v in out if v.startswith(VOLUME_PREFIXES)]


def prune_volumes() -> tuple[list[str], list[str]]:
    """Remove every kernel cache volume. Returns (removed, still_in_use)."""
    removed, busy = [], []
    for v in volumes():
        r = subprocess.run(["docker", "volume", "rm", v], capture_output=True, text=True, timeout=300)
        (removed if r.returncode == 0 else busy).append(v)
    return removed, busy
