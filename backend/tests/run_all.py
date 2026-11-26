"""Run every test (no API calls; the Docker test skips itself without Docker), each in its own temp data dir.

    cd backend && .venv/bin/python tests/run_all.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = [
    ("auth / access control", ["auth_api.py"]),
    ("pipeline: userspace harness", ["pipeline_mock.py", "{repo}", "harness"]),
    ("pipeline: kernel KASAN VM", ["pipeline_mock.py", "{repo}", "kernel-vm"]),
    ("retry / cancel / export / storage / notify", ["features.py"]),
    ("docker sandbox (real Docker; skips without it)", ["sandbox_docker.py"]),
]

failed = 0
for name, argv in CASES:
    with tempfile.TemporaryDirectory() as td:
        args = [a.replace("{repo}", str(Path(td) / "repo")) for a in argv]
        env = {**os.environ, "HACKTOR_DATA_DIR": str(Path(td) / "data")}
        p = subprocess.run([sys.executable, str(HERE / args[0]), *args[1:]], env=env, capture_output=True, text=True)
        lines = [l for l in p.stdout.splitlines() if l.startswith(("PASS", "FAIL"))]
        bad = [l for l in lines if l.startswith("FAIL")]
        skip = [l for l in p.stdout.splitlines() if l.startswith("SKIP")]
        if skip and p.returncode == 0:
            print(f"skip {name}: {skip[0][5:]}")
            continue
        print(f"{'ok  ' if p.returncode == 0 else 'FAIL'} {name}: {len(lines) - len(bad)}/{len(lines)} checks")
        for l in bad:
            print("     " + l)
        if p.returncode != 0 and not bad:
            print(p.stdout[-1500:] + p.stderr[-1500:])
        failed += p.returncode != 0
sys.exit(1 if failed else 0)
