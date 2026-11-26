# hacktor

LLM vulnerability research for open-source repositories. Paste a GitHub URL; get
sandbox-validated vulnerabilities with exploitability assessments, verified candidate
patches, and disclosure-ready reports, all reviewed by a human before anything goes upstream.

The pipeline follows OpenAI's Linux-kernel research
([“A thousand fewer paths to root”](https://openai.com/index/a-thousand-fewer-paths-to-root/)),
with the analyst methodology of the open-source
[Codex Security plugin](https://github.com/openai/plugins/tree/main/plugins/codex-security).
It is generalised to projects in any mainstream language (C/C++, Rust, Go, Java/Kotlin, Python,
JavaScript/TypeScript, PHP, Ruby, C#, ...) and runs on two engines: **Claude Code**
(`claude -p`) and **Codex** (`codex exec`), plus an optional OpenAI-compatible gateway.

```
GitHub URL
 └ clone (shallow; sparse to your scope) + profile
   └ Scout     rank files by low-privilege reachability             cheap model
     └ Analyst  threat model + source→control→sink candidates        BOTH engines
       └ Dedup   merge the same bug across engines and target files
         └ Screen  kill false positives; severity rubric; human FP feedback   the OTHER engine
           └ Privilege gate  only low-privilege-reachable bugs go to the sandbox
             └ Validate  PoC → sandbox → feedback loop (time-boxed, give-up conditions)
               │   userspace: ASan/UBSan harness in Docker
               │   Linux kernel: KASAN kernel in QEMU, PoC runs as uid 1000
               │   verdict: report must fire IN the reported function (independent path check)
               └ Dedup   by crash signature
                 └ Triage  exploitability: primitive, impact class, mitigations   the OTHER engine
                   └ Patch  → re-run PoC on patched code → adversarial review (the OTHER engine)
                     └ Variant merge  findings fixed by the same patch = one vulnerability
                       └ Human review · revalidate on latest HEAD · export report
```

## How this maps to the OpenAI research

| OpenAI pipeline | hacktor |
|---|---|
| Scout agents pick targets by low-privilege reachability and security relevance | `scout` stage: heuristic pre-rank, then an LLM picks targets with a stated attack surface |
| Analyst agents: threat model, then hunt (workflow “similar to the Codex Security plugin”) | `analyst` prompt follows the plugin's method: threat model, forward/backward tracing, sibling checks, source→control→sink, counterevidence, proof gaps |
| 2,308 candidates **after dedup** | Run-wide dedup across both engines and all target files before screening |
| Validate only low-privilege-reachable, no-capability bugs that show memory corruption | Privilege gate (configurable) + `sanitizer_detectable` screen; others go to manual review |
| Triage agent writes a PoC, runs it in an isolated VM with **KASAN**, reads program output and console, iterates | `validate` stage: PoC → sandbox → feedback loop. Kernel trees: x86_64 defconfig + KASAN kernel built from the audited commit, PoC booted in QEMU as uid 1000, serial console parsed |
| “Validate the path, not just the result”; independent check that the exploit used its assigned bug | A run counts only if the crash report (sanitizer/KASAN; for other languages a runtime panic or uncaught exception) names the **analyst's** function in its top frames; a crash elsewhere is rejected |
| Give-up conditions | Attempts and wall-clock limit per finding, per-call budget, run budget |
| Screening agent after reproduction: leaks vs. memory corruption, drop no-exploitation-path | `triage` stage: impact class, exploitability, primitive, mitigations, final CVSS. **No weaponised exploits** (see below) |
| Variant analysis → 948 **distinct patches** | Dedup by crash signature, then merge findings fixed by the same patch |
| Patches: minimal, project style, variants, static checks | `patch` stage, then **re-run the PoC against the patched code** (the patched kernel is rebuilt), then adversarial review by the other engine |
| Human review before reporting; critical first | Review workflow in the dashboard; findings ordered by exploitability and severity; Markdown report export |
| Revalidate against current code before reporting | “Revalidate on latest”: fresh clone of HEAD, replay the stored PoC |
| Rescan as models improve | “Re-run on latest” per audit; human false-positive verdicts carry over to later scans of the same repo |
| Re-evaluate scaffolding per model generation | Thin harness: one prompt per stage, structured output, no technique library |
| Isolation, defense in depth (gVisor, Firecracker) | Docker with no network, read-only source, no capabilities, non-root, resource limits; optional gVisor (`runsc`) runtime |

**Deliberately not implemented: ExploitDev.** OpenAI also built full privilege-escalation
exploits against hardened kernels to measure impact. hacktor assesses exploitability instead
(triage stage). Weaponised exploits are not needed to fix or disclose a bug, and producing them
from a hosted service is a liability.

## Engine scheme (preset `cross`, recommended)

| Stage | Engine | Why |
|---|---|---|
| scout | claude `haiku` | High volume, shallow judgement |
| analyst | **claude `opus` + codex**, in parallel | Different models miss different bugs; union = recall |
| screen | **cross** | The engine that did *not* find the bug judges it |
| validate | codex | PoC writing; the verdict is deterministic, so engine bias doesn't matter |
| triage | **cross** (claude) | Independent of the PoC author |
| patch | claude `sonnet` | Small, style-matching diffs |
| patch review | **cross** (codex) | Hunts bypasses and missed variants |

Other presets: `claude-only`, `codex-only`, `cheap`. If an engine is blocked for account
reasons (e.g. Codex Daybreak without hardware-key auth), its stages fall back to the other
engine for that audit, with a warning.

## Setup

```bash
# 1. engines (log in once)
claude --version && codex --version

# 2. Docker runtime for PoC validation
brew install --cask orbstack            # or Colima / Docker Desktop

# 3. create your login (password is prompted, never echoed)
./scripts/create-user.sh rayhan

# 4. run
./start.sh                              # production build -> http://127.0.0.1:3000
./dev.sh                                # development (hot reload)
```

On first login the Dashboard shows a setup checklist with **Build sandbox image** and
(for kernel audits) **Build kernel image** buttons. All data lives in `backend/data/`.

Manage accounts: `./scripts/create-user.sh <name>` · `./scripts/create-user.sh <name> --passwd` ·
`cd backend && .venv/bin/python -m hacktor.users list|remove <name>`.

## Hosting online

**Step-by-step VPS guide (systemd, Caddy, backups): [DEPLOY.md](DEPLOY.md).**

hacktor runs Claude, Codex and Docker on the host, so treat it as an admin tool.

1. Put it behind HTTPS. Example Caddyfile:
   ```
   hacktor.example.com {
       reverse_proxy 127.0.0.1:3000
   }
   ```
2. Start it with the public URL (enables `Secure` cookies; `start.sh` refuses to listen on a
   non-local address without an `https://` URL):
   ```bash
   HACKTOR_PUBLIC_URL=https://hacktor.example.com ./start.sh          # Caddy on the same host
   HOST=0.0.0.0 HACKTOR_PUBLIC_URL=https://hacktor.example.com ./start.sh   # proxy elsewhere
   ```
3. Create the account on the server: `./scripts/create-user.sh rayhan`. For containers/PaaS
   you can bootstrap once with `HACKTOR_ADMIN_USER` / `HACKTOR_ADMIN_PASSWORD`.

The FastAPI backend always binds to `127.0.0.1:8000`; only the dashboard server reaches it.

### Login security
- No public sign-up; accounts are created from the server shell.
- Passwords: scrypt with per-user salt, minimum 12 characters.
- Sessions: random 256-bit token in an `HttpOnly`, `SameSite=Lax` (and `Secure` on HTTPS)
  cookie; only its SHA-256 is stored. 7-day lifetime (`HACKTOR_SESSION_DAYS`). Changing the
  password logs out every other session.
- Every `/api` route requires a session (enforced in the backend, not just the UI).
  State-changing requests also need the `X-Requested-With: hacktor` header (CSRF), and there
  is no CORS.
- Failed logins are throttled per client address (8 per 15 min). The per-username limit is
  much higher (60 per 15 min) so a stranger can't lock the owner out with wrong passwords.

## Using it

- **New audit**: GitHub URL, optional sub-path scope and branch, engine routing, limits.
  Audits queue; **Settings → General → Audits at the same time** controls concurrency.
- **Vulnerabilities**: every screened-in finding across audits, with filters (status,
  minimum CVSS, patch available, found by both engines), and **export** as CSV, JSON or
  SARIF 2.1.0 (GitHub code scanning, DefectDojo, IDEs). Each audit page exports its own findings.
- **Vulnerability page**:
  - **Risks**: root cause (source → control → sink), exploitability assessment, counterevidence.
  - **Solution**: verified patch and its adversarial review.
  - **Proof of concept**: every attempt with its output.
  - Sidebar: Details, Timeline, **Revalidate on latest**, human review, and **Export report**.
- **Audit page**: live stage progress, funnel, spend by stage and engine, targets with each
  analyst's threat model, activity log, **Re-run on latest**, **Delete**. **Cancel** stops
  at once: it kills the audit's Claude/Codex processes and removes its sandbox containers.
- **Settings**: **Engines** (sign the server's Claude Code in with your Claude subscription, or a
  `claude setup-token` token / API key, and Codex with a device code; no SSH needed), routing, limits and budgets, privilege gate, validation mode (auto / harness /
  KASAN VM), gVisor runtime, Codex cyber program and price table, **Notifications** (webhook
  for Slack/Discord, or Telegram: audit finished, vulnerability reproduced), **Storage** (disk
  usage, delete old clones and kernel caches), account password.

For 9Router or another OpenAI-compatible gateway, open **Settings → Engines**, save the
base URL (for example `https://9router.com/v1`), save its API key, load/select a model,
then pick **gateway (custom)** as the engine for any stage under **Settings → General →
Choose the engine for each stage** (a stage can name its own gateway model; empty = the default
model). The key is stored separately from run configurations and is never returned by the
settings API. The gateway has no tools, so each call gets the relevant source inlined (the
target file for Analyst, the code around the finding for later stages) and is sent to
`/chat/completions`; the sandbox still builds and runs any PoC it returns. Gateway token usage
is recorded; gateway spend counts as $0 toward the audit budget.

## Scoping huge projects

Always set sub-paths for kernels and browsers; the clone becomes sparse.

| Project | Good first scopes |
|---|---|
| torvalds/linux | `net/netfilter`, `net/ipv4`, `fs/ext4`, `io_uring`, `drivers/usb/core` |
| chromium/chromium | `third_party/blink/renderer/core/html/parser`, `net/http`, `media/formats` |
| mozilla/gecko-dev | `image/decoders`, `netwerk/protocol/http`, `dom/media` |
| FFmpeg, libarchive, curl, ImageMagick | `libavformat`, `libarchive`, `lib`, `coders` |

Kernel validation fetches the full commit into a Docker volume (the analysis clone stays
sparse). The first KASAN build per commit takes 20–60 min and is cached. A PoC that needs extra
`CONFIG_*` options gets its own cached build. On Apple Silicon the x86_64 kernel runs under
QEMU TCG (slower). On x86_64 Linux hosts with `/dev/kvm` it uses KVM.

## Cost controls

`max_targets`, `max_validate` and `max_patch` cap the funnel. `validate_attempts` and
`validate_timeout_s` are the give-up conditions. `per_call_budget_usd` is passed to
`claude --max-budget-usd`, and `run_budget_usd` stops scheduling new work. Codex reports
tokens only, so set its price table in Settings to count it toward the budget (until then
each audit logs a warning that only Claude spend is counted).

Transient engine errors (network, 5xx, overloaded, rate limits) are retried with backoff
(`agent_retries`, default 2: after 30 s and 90 s, doubled for rate limits). Timeouts and
account blocks are not retried; a blocked engine's stages move to the other engine.

## Disk

After an audit, its clone and agent workspaces are deleted (set **Keep the cloned repository**
in Settings → Storage to keep them). PoCs, logs and findings stay. Kernel source/KASAN build
volumes are kept as a cache; delete them from Settings → Storage when disk runs low.

## Safety model (the repository under audit is untrusted)

- Agents get **read-only** access (Claude: `Read/Grep/Glob` only; Codex: `-s read-only`). They
  run from a neutral workspace, so a planted `CLAUDE.md`/`AGENTS.md` isn't loaded, along with
  `--setting-sources user` (no repo hooks), `--strict-mcp-config`, and git hooks disabled.
- **Only the orchestrator executes code**, and only in containers: no network, read-only
  source, all capabilities dropped, non-root (the service user's uid, so the PoC can write to
  its bind-mounted work dir on Linux), memory/CPU/pid limits, optional gVisor. Kernel
  PoCs additionally run inside a QEMU VM as an unprivileged user.
- Nothing is reported automatically.

## Limits

- Userspace PoCs are harnesses around the real source. For full-engine browser bugs, the
  project's own ASan build is a better target (not automated yet).
- Bugs whose harm is not a crash (injection, deserialisation, path traversal, SSRF, logic and
  permission bugs; `kept_static`) are not validated in the sandbox and go to human review.
- Managed-language PoCs run without network, so third-party dependencies (Maven, pip, npm,
  NuGet) are unavailable; harnesses compile the real files and stub what is missing.
- The kernel validator targets x86_64.
