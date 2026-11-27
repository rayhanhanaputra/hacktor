"""Sandbox preparation: install the project's dependencies (and, for C/C++, build the project
with ASan) once per audit, so PoCs can run the *real* code instead of stubs.

The install step is the only container that gets network access. It runs with the same
hardening as PoC containers (non-root, all capabilities dropped, no-new-privileges, memory /
pid limits, optional gVisor) and sees nothing but the clone (read-only) and the per-audit
/deps directory. Package-manager lifecycle scripts are disabled where the tool allows it
(npm --ignore-scripts, composer --no-scripts --no-plugins). Some ecosystems still evaluate
project files while resolving (a Gemfile is Ruby, Maven/MSBuild run plugins), which is why
this is opt-in per audit (`install_deps`). PoC containers keep `--network none`; they get
/deps mounted and the environment variables below.
"""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

from . import procs
from .config import RunConfig

# Environment for PoC containers (only variables whose directory exists are exported, see ENV_SCRIPT).
ENV_SCRIPT = r"""
if [ -d /deps ]; then
  [ -d /deps/py ] && export PYTHONPATH="/src:/src/src:/src/lib:/deps/py${PYTHONPATH:+:$PYTHONPATH}"
  [ -d /deps/node/node_modules ] && export NODE_PATH=/deps/node/node_modules
  [ -d /deps/go/mod ] && export GOMODCACHE=/deps/go/mod GOPROXY=off GOSUMDB=off GOFLAGS=-mod=mod
  [ -d /deps/cargo ] && export CARGO_HOME=/deps/cargo CARGO_NET_OFFLINE=true
  [ -d /deps/nuget ] && export NUGET_PACKAGES=/deps/nuget
  [ -f /deps/ruby/bundler/setup.rb ] && export RUBYOPT="-r/deps/ruby/bundler/setup${RUBYOPT:+ $RUBYOPT}"
  _cp=""; [ -d /deps/java/classes ] && _cp="/deps/java/classes"; [ -d /deps/java/lib ] && _cp="${_cp:+$_cp:}/deps/java/lib/*"
  [ -n "$_cp" ] && export CLASSPATH="${_cp}${CLASSPATH:+:$CLASSPATH}"
fi
"""

# One block per ecosystem; each runs only if its manifest exists, is time-boxed, and logs a
# one-line result to /deps/SUMMARY.txt. The repo is copied to /deps/w because most tools
# write next to their manifest (lockfiles, target/, obj/).
PREP_SCRIPT = r"""
set -u
S=/deps/SUMMARY.txt; : > $S
note() { echo "$1" >> $S; echo "[[DEPS]] $1"; }
step() { # name, seconds, command
  local n=$1 t=$2; shift 2
  if timeout "$t" bash -c "$*" > /deps/logs/$n.log 2>&1; then note "$n: ok"; else note "$n: FAILED (exit $?, see /deps/logs/$n.log)"; tail -n 15 /deps/logs/$n.log; fi
}
mkdir -p /deps/logs
cp -a /src/. /deps/w/ 2>/dev/null; cd /deps/w
export HOME=/tmp PIP_DISABLE_PIP_VERSION_CHECK=1 npm_config_update_notifier=false COMPOSER_HOME=/tmp/composer

if [ -f pyproject.toml ] || ls requirements*.txt >/dev/null 2>&1 || [ -f setup.cfg ]; then
  step python 900 'python3 - > /tmp/reqs.txt <<"PY"
import glob, re, tomllib, configparser
out = []
try:
    d = tomllib.load(open("pyproject.toml", "rb"))
    out += d.get("project", {}).get("dependencies", [])
    for k, v in (d.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}).items():
        if k.lower() != "python":
            out.append(k)
except (OSError, ValueError):
    pass
for f in glob.glob("requirements*.txt"):
    if "dev" in f or "test" in f or "doc" in f:
        continue
    for line in open(f):
        line = line.split("#")[0].strip()
        if line and not line.startswith(("-", "git+", "http", ".", "/")):
            out.append(line)
try:
    c = configparser.ConfigParser(); c.read("setup.cfg")
    out += [x.strip() for x in c.get("options", "install_requires", fallback="").splitlines() if x.strip()]
except configparser.Error:
    pass
print("\n".join(dict.fromkeys(out)))
PY
[ -s /tmp/reqs.txt ] || { echo "no declared dependencies"; exit 0; }
cat /tmp/reqs.txt
python3 -m pip install --no-input --break-system-packages --target /deps/py -r /tmp/reqs.txt'
fi

if [ -f package.json ]; then
  step node 900 'mkdir -p /deps/node && cp package.json /deps/node/ && { cp package-lock.json /deps/node/ 2>/dev/null || true; } &&
cd /deps/node && npm install --ignore-scripts --no-audit --no-fund --omit=dev --loglevel=error'
fi

if [ -f composer.json ]; then
  step php 900 'mkdir -p /deps/php && cp composer.json /deps/php/ && { cp composer.lock /deps/php/ 2>/dev/null || true; } &&
cd /deps/php && composer install --no-dev --no-scripts --no-plugins --no-interaction --ignore-platform-reqs --no-progress &&
for e in /src/*; do b=$(basename "$e"); [ -e "/deps/php/$b" ] || ln -s "$e" "/deps/php/$b"; done'
fi

if [ -f Gemfile ]; then
  step ruby 1200 'bundle config set --local path /deps/ruby && bundle config set --local without "development" &&
bundle install --standalone --jobs 4 --retry 2'
fi

if [ -f pom.xml ]; then
  step java 1200 'mvn -B -q -Dmaven.repo.local=/deps/java/m2 -DskipTests -Dmaven.javadoc.skip=true -Drat.skip=true \
-Dcheckstyle.skip=true -Denforcer.skip=true dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=/deps/java/lib compile &&
{ for d in $(find . -path "*/target/classes" -type d); do mkdir -p /deps/java/classes && cp -a "$d"/. /deps/java/classes/; done; true; }'
elif [ -x gradlew ] && { [ -f build.gradle ] || [ -f build.gradle.kts ]; }; then
  cat > /tmp/hacktor-deps.gradle <<"GR"
allprojects {
  afterEvaluate { p ->
    if (p.plugins.hasPlugin("java")) {
      p.tasks.register("hacktorDeps", Copy) { from p.configurations.runtimeClasspath; into "/deps/java/lib" }
    }
  }
}
GR
  step java 1500 'export GRADLE_USER_HOME=/deps/java/gradle; ./gradlew --no-daemon -q -I /tmp/hacktor-deps.gradle hacktorDeps classes -x test &&
{ for d in $(find . -path "*/build/classes/*/main" -type d); do mkdir -p /deps/java/classes && cp -a "$d"/. /deps/java/classes/; done; true; }'
fi

if ls *.sln >/dev/null 2>&1 || find . -maxdepth 3 -name "*.csproj" | grep -q .; then
  step dotnet 1200 'export NUGET_PACKAGES=/deps/nuget DOTNET_CLI_HOME=/tmp
for p in $(find . -name "*.csproj" -not -ipath "*test*" -not -ipath "*sample*" -not -ipath "*benchmark*" | head -8); do
  n=$(basename "$p" .csproj); dotnet build "$p" -c Debug -o "/deps/dotnet/$n" -nologo -v q || exit 1
done'
fi

if [ -f go.mod ]; then
  step go 900 'GOMODCACHE=/deps/go/mod GOFLAGS=-mod=mod go mod download all'
fi

if [ -f Cargo.toml ]; then
  step rust 900 'CARGO_HOME=/deps/cargo cargo fetch'
fi

# C / C++: build the project itself with sanitizers, so a harness can link the real objects.
SAN="-fsanitize=address,undefined -fno-omit-frame-pointer -g -O1"
if [ -f CMakeLists.txt ] && ! ls *.sln >/dev/null 2>&1; then
  step c-build 1800 "cmake -S . -B /deps/build -G Ninja -DCMAKE_BUILD_TYPE=Debug -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \\
-DCMAKE_C_FLAGS='$SAN' -DCMAKE_CXX_FLAGS='$SAN' -DCMAKE_EXE_LINKER_FLAGS=-fsanitize=address,undefined \\
-DCMAKE_SHARED_LINKER_FLAGS=-fsanitize=address,undefined -DBUILD_SHARED_LIBS=OFF -DBUILD_TESTING=OFF \\
-DENABLE_GUI=OFF -DENABLE_DOCS=OFF -DENABLE_PYTHON_SCRIPTING=OFF -DENABLE_PYTHON_EXTENSION=OFF -Wno-dev && ninja -C /deps/build -k 0"
elif [ -f meson.build ]; then
  step c-build 1800 "CC=clang CXX=clang++ meson setup /deps/build -Db_sanitize=address,undefined -Db_lundef=false -Dbuildtype=debug && ninja -C /deps/build -k 0"
elif [ -x configure ] || [ -f configure.ac ]; then
  step c-build 1800 "{ [ -x configure ] || autoreconf -fi; } && ./configure CC=clang CXX=clang++ CFLAGS='$SAN' CXXFLAGS='$SAN' LDFLAGS=-fsanitize=address,undefined \\
--disable-shared && make -k -j2; mkdir -p /deps/build && cp -a . /deps/build/"
elif [ -f Makefile ] && ! [ -f package.json ]; then
  step c-build 1800 "make -k -j2 CC=clang CXX=clang++ CFLAGS='$SAN' CXXFLAGS='$SAN' LDFLAGS=-fsanitize=address,undefined; mkdir -p /deps/build && cp -a . /deps/build/"
fi
[ -d /deps/build ] && find /deps/build \( -name "*.a" -o -name "*.so*" \) -type f | head -20 | sed "s|^|  library: |" >> $S
[ -s $S ] || note "no supported manifest found (nothing installed)"
"""

# How PoC authors are told to use /deps (appended to the validate / ai_validate prompts).
USAGE = """Dependencies were installed for this audit under `/deps` (read the summary below; a FAILED
line means you must stub that part). Already exported for you in every sandbox run:
- Python: `PYTHONPATH=/src:/src/src:/src/lib:/deps/py` (import the real package);
- Node: `NODE_PATH=/deps/node/node_modules`;
- PHP: `require '/deps/php/vendor/autoload.php';` loads both the vendor packages and the project's own classes;
- Ruby: Bundler's standalone setup is preloaded via `RUBYOPT` (just `require` the gem / files);
- Java: `CLASSPATH=/deps/java/classes:/deps/java/lib/*` (the project's compiled classes + its jars);
- .NET: the built project assemblies are in `/deps/dotnet/<Project>/` (reference the .dll);
  `NUGET_PACKAGES=/deps/nuget` holds the restored packages;
- Go / Rust: module cache / crate registry are offline-ready (`GOMODCACHE`, `CARGO_HOME`);
- C/C++: the project was built with ASan+UBSan into `/deps/build` (link the `.a` / object files;
  the full source tree is `/deps/w`).
Summary:
"""


def prepare(cfg: RunConfig, repo: Path, deps_dir: Path, run_id: int | None = None) -> str:
    """Run the install container. Returns the summary (also kept in deps_dir/SUMMARY.txt)."""
    deps_dir.mkdir(parents=True, exist_ok=True)
    (deps_dir / "w").mkdir(exist_ok=True)
    name = f"hacktor-deps-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "--rm", "--name", name,
           "--memory", cfg.sandbox_memory, "--cpus", cfg.sandbox_cpus, "--pids-limit", "1024",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--user", _user(), "--tmpfs", "/tmp:rw,exec,size=2g", *procs.docker_label(run_id),
           "-v", f"{repo}:/src:ro", "-v", f"{deps_dir}:/deps:rw"]
    if cfg.sandbox_runtime:
        cmd += ["--runtime", cfg.sandbox_runtime]
    cmd += [cfg.sandbox_image, "bash", "-c", PREP_SCRIPT]
    try:
        procs.run(cmd, run_id, timeout=cfg.deps_timeout_s)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        with open(deps_dir / "SUMMARY.txt", "a") as f:
            f.write(f"install step timed out after {cfg.deps_timeout_s}s (partial)\n")
    try:
        return (deps_dir / "SUMMARY.txt").read_text().strip() or "nothing installed"
    except OSError:
        return "install step did not run"


def _user() -> str:
    from .sandbox import container_user
    return container_user()


def widen_checkout(repo: Path, run_id: int | None, max_files: int = 25000) -> str | None:
    """A sparse (include-paths) clone has only the audited directories. PoCs and builds need the
    rest of the tree (manifests, sibling packages), so check out everything when it's not huge.
    Returns a note for the log, or None when nothing was needed."""
    if subprocess.run(["git", "-C", str(repo), "config", "core.sparseCheckout"], capture_output=True, text=True).stdout.strip() != "true":
        return None
    n = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "HEAD"], capture_output=True, text=True).stdout.count("\n")
    if n > max_files:
        return f"kept the sparse checkout ({n} files in the full tree; PoCs see only the audited paths)"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    p = procs.run(["git", "-C", str(repo), "sparse-checkout", "disable"], run_id, env=env, timeout=1800)
    return f"checked out the full tree ({n} files) for PoCs" if p.returncode == 0 else f"could not widen the checkout: {p.stderr[-300:]}"
