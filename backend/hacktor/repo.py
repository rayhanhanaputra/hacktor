"""Clone a GitHub repo, profile it, and cheaply pre-rank files before the Scout.

Big repos (Linux, Chromium, Firefox) have 50k+ source files; sending all of
them to an LLM is wasteful. A keyword heuristic for attacker-controlled input
handling ranks files first, then the Scout agent picks real targets.
"""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from .config import REPOS_DIR, RunConfig

GITHUB_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")

# Signals that a file parses or copies attacker-influenced data.
HOT = re.compile(
    rb"\b(memcpy|memmove|strcpy|strncpy|strcat|sprintf|alloca|copy_from_user|copy_to_user|"
    rb"get_user|put_user|ioctl|recv|recvfrom|recvmsg|read\(|fread|parse|decode|deserial|"
    rb"unpack|inflate|decompress|skb_|nla_|netlink|setsockopt|getsockopt|mmap|"
    rb"length|len\b|size_t|offset|header|packet|buffer|unsafe|from_raw|transmute|"
    rb"IPC|Mojo|postMessage|JSON|XML|HTML|URL|image|font|codec)\b",
    re.IGNORECASE,
)


def parse_github_url(url: str) -> tuple[str, str]:
    m = GITHUB_RE.match(url.strip())
    if not m:
        raise ValueError("expected https://github.com/<owner>/<repo>")
    return m.group(1), m.group(2)


def clone(url: str, run_id: int, cfg: RunConfig) -> tuple[Path, str]:
    owner, name = parse_github_url(url)
    return clone_to(url, REPOS_DIR / f"{run_id}-{owner}-{name}", cfg)


def clone_to(url: str, dest: Path, cfg: RunConfig) -> tuple[Path, str]:
    owner, name = parse_github_url(url)
    if dest.exists():
        import shutil
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["git", "clone", "--depth", "1", "--single-branch", "--no-tags",
           "-c", "core.hooksPath=/dev/null"]
    if cfg.include_paths:
        cmd += ["--filter=blob:none", "--sparse"]
    if cfg.ref:
        cmd += ["--branch", cfg.ref]
    cmd += [f"https://github.com/{owner}/{name}.git", str(dest)]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=3600, env=env)
    if cfg.include_paths:
        subprocess.run(
            ["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone", *[
                p.strip("/") + "/" if not Path(p).suffix else p.strip("/") for p in cfg.include_paths
            ]],
            check=True, capture_output=True, text=True, timeout=3600, env=env,
        )
    sha = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"],
                         check=True, capture_output=True, text=True).stdout.strip()
    return dest, sha


def source_files(repo: Path, cfg: RunConfig) -> list[Path]:
    exts = set(cfg.extensions)
    roots = [repo / p.strip("/") for p in cfg.include_paths] or [repo]
    out: list[Path] = []
    for root in roots:
        if root.is_file():
            out.append(root)
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.suffix not in exts or p.is_symlink():
                    continue
                rel = "/" + str(p.relative_to(repo))
                if any(fnmatch.fnmatch(rel, g) for g in cfg.exclude_globs):
                    continue
                out.append(p)
    return out


def profile(repo: Path, files: list[Path]) -> dict:
    langs = Counter(p.suffix for p in files)
    build = [n for n in ("Makefile", "CMakeLists.txt", "meson.build", "configure.ac", "BUILD.gn",
                         "Cargo.toml", "go.mod", "Kconfig", "moz.build", "BUILD.bazel")
             if (repo / n).exists()]
    loc = 0
    for p in files[:20000]:
        try:
            loc += p.read_bytes().count(b"\n")
        except OSError:
            pass
    return {"files": len(files), "loc_sampled": loc, "extensions": dict(langs.most_common()), "build_systems": build}


def prerank(repo: Path, files: list[Path], limit: int) -> list[tuple[str, int, int]]:
    """Return [(relpath, score, loc)] for the top `limit` files by heuristic score."""
    scored = []
    for p in files:
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if len(data) > 2_000_000:
            continue
        loc = data.count(b"\n")
        if loc < 20:
            continue
        hits = len(HOT.findall(data))
        score = int(1000 * hits / (loc ** 0.5 + 1))
        scored.append((str(p.relative_to(repo)), score, loc))
    scored.sort(key=lambda t: -t[1])
    return scored[:limit]
