"""Real Docker integration test for the PoC sandbox. Skips (exit 0) when Docker or the
sandbox image is missing. Build the image first:  docker build -t hacktor-sandbox:latest backend/sandbox
Run via backend/tests/run_all.py."""
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hacktor import procs, sandbox  # noqa: E402
from hacktor.config import RunConfig  # noqa: E402

cfg = RunConfig(sandbox_run_timeout_s=180)
up, info = sandbox.docker_ok()
if not up or not sandbox.image_ok(cfg.sandbox_image):
    print(f"SKIP docker sandbox: {info if not up else cfg.sandbox_image + ' not built'}")
    sys.exit(0)

FAILED = []


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        FAILED.append(m)


with tempfile.TemporaryDirectory() as td:
    repo, poc = Path(td) / "repo", Path(td) / "poc"
    repo.mkdir()
    (repo / "lib.c").write_text("#include <string.h>\nvoid victim(char *d, const char *s, int n) { memcpy(d, s, n); }\n")
    poc.mkdir()
    (poc / "h.c").write_text(
        "#include <stdlib.h>\nvoid victim(char *, const char *, int);\n"
        "int main(void) { char *d = malloc(16); char s[64] = {0}; victim(d, s, 64); return 0; }\n")
    build = "clang -g -fsanitize=address -fno-omit-frame-pointer /src/lib.c h.c -o h"
    sr = sandbox.run(cfg, repo, poc, build, "./h")
    ok("[[BUILD_FAILED]]" not in sr.output, "PoC builds and writes its binary into the bind-mounted /poc "
       "(container runs as the host uid)" + ("" if "[[BUILD_FAILED]]" not in sr.output else ": " + sr.output[-400:]))
    ok(bool(sr.sanitizer) and "heap-buffer-overflow" in sr.sanitizer, f"ASan report captured ({sr.sanitizer})")
    ok(sandbox.matches(sr.frames, [], "lib.c", "victim"), f"crash attributed to the claimed function ({sr.frames[:3]})")
    ok(not sandbox.matches(sr.frames, [], "lib.c", "other_fn"), "a different claimed function does not match")

    net = sandbox.run(cfg, repo, poc, "true", "getent hosts github.com && echo NET_OK || echo NET_BLOCKED")
    ok("NET_BLOCKED" in net.output, "no network inside the sandbox")
    ro = sandbox.run(cfg, repo, poc, "true", "touch /src/x 2>&1 && echo RW || echo RO")
    ok("RO" in ro.output and "RW" not in ro.output.split("[[RUN]]")[-1], "repository is read-only")

    # Cancel removes the labelled container (killing the docker CLI alone would leave it running)
    res = {}
    th = threading.Thread(target=lambda: res.update(r=sandbox.run(cfg, repo, poc, "true", "sleep 120", run_id=987654)))
    t0 = time.time()
    th.start()
    time.sleep(4)
    procs.kill(987654)
    th.join(30)
    ok(not th.is_alive() and time.time() - t0 < 30, f"cancel stops the sandbox container ({time.time() - t0:.0f}s)")
    import subprocess  # noqa: E402
    left = subprocess.run(["docker", "ps", "-q", "--filter", "label=hacktor.run=987654"], capture_output=True, text=True).stdout
    ok(not left.strip(), "no container left behind")
    procs.forget(987654)

sys.exit(1 if FAILED else 0)
