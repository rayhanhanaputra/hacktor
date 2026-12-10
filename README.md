<div align="center">

<img src="docs/banner.svg" alt="hacktor: hack the open source" width="100%">

### Point it at a GitHub repo. Get proven vulnerabilities, not a wall of warnings.

**hacktor** is a self-hosted AI vulnerability researcher for open-source maintainers.
It reads your code like a security engineer, **proves** each bug in a sandbox,
writes the patch, and hands you a disclosure-ready report. Web apps, libraries, parsers, CLIs,
daemons, kernels: if it has source code, hacktor can audit it.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-a3e635?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776ab?style=flat-square&logo=python&logoColor=white)](backend/requirements.txt)
[![Next.js](https://img.shields.io/badge/dashboard-Next.js-000?style=flat-square&logo=nextdotjs)](web/package.json)
[![Engines](https://img.shields.io/badge/engines-Claude%20Code%20%C2%B7%20Codex%20%C2%B7%20any%20OpenAI--compatible-5ea8ff?style=flat-square)](#-engines)
[![Languages](https://img.shields.io/badge/languages-any-e76624?style=flat-square)](#-any-language-any-codebase)

[Quickstart](#-quickstart) · [How it works](#-how-it-works) · [Languages](#-any-language-any-codebase) · [Proof, not guesses](#-proof-not-guesses) · [Self-hosting](DEPLOY.md) · [Safety](#-safety-model)

</div>

---

## Why hacktor

Static analyzers drown maintainers in false positives. Asking one chatbot "is my code secure?"
gives you confident guesses. hacktor works more like a small security team:

- 🔎 **Hunts like a researcher.** It builds a threat model, then traces attacker input from source
  to sink across files. Bug classes: memory corruption, injection, deserialisation, path traversal,
  SSRF, XXE, auth bypass, ReDoS, prototype pollution, and more.
- 🧪 **Proves what it reports.** Every finding gets a proof of concept that runs **your real code**
  in an isolated sandbox. A crash only counts if it fires *inside the reported function*.
- 🤝 **Two models check each other.** Claude Code and Codex audit in parallel. The engine that
  did *not* find a bug is the one that judges it.
- 🩹 **Ships the fix.** It writes a minimal patch, re-runs the PoC against the patched code, and
  has the other model review the patch for bypasses.
- 🧑‍⚖️ **You stay in charge.** Nothing is reported automatically. You review every finding, then
  export Markdown, CSV, JSON or **SARIF** (GitHub code scanning).
- 🏠 **Runs on your machine.** Self-hosted, using your own Claude / Codex subscription or any
  OpenAI-compatible gateway. Your code never goes anywhere you didn't choose.

## 🚀 Quickstart

**You need:** `git`, Python 3.12+, Node.js 20+, Docker (for sandbox validation), and at
least one engine: [Claude Code](https://docs.anthropic.com/en/docs/claude-code),
[Codex CLI](https://github.com/openai/codex), or an OpenAI-compatible API.

```bash
git clone https://github.com/rayhanhanaputra/hacktor.git && cd hacktor

./scripts/create-user.sh admin     # your login (password is prompted, never echoed)
./start.sh                         # installs deps, builds, serves http://127.0.0.1:3000
```

Then open the dashboard and follow the setup checklist:

1. **Sign in an engine**: *Settings → Engines*. Use a Claude subscription, an API key, a Codex
   device code, or a custom gateway URL and key.
2. **Build the sandbox image**: one click on the Dashboard. Do the same for the kernel image if
   you audit Linux.
3. **New audit**: paste `https://github.com/<you>/<repo>` and press *Start*.

> [!TIP]
> Big codebase? Give the audit an **include path** (`net/ipv4`, `src/parser`, …). The clone
> becomes sparse, and the scan stays fast and cheap.

## 🧠 How it works

```mermaid
flowchart LR
    A["GitHub URL"] --> B["Clone + profile"]
    B --> C["Scout<br/><sub>rank files by attacker reachability</sub>"]
    C --> D["Analyst ×2<br/><sub>Claude + Codex in parallel</sub>"]
    D --> E["Dedup + Screen<br/><sub>the other model kills false positives</sub>"]
    E --> F{"Crash-provable?"}
    F -- yes --> G["Sandbox PoC<br/><sub>sanitizer · panic · exception · KASAN</sub>"]
    F -- no --> H["AI validator<br/><sub>evidence + optional sandbox PoC</sub>"]
    G --> I["Exploitability triage"]
    I --> J["Patch → re-run PoC → adversarial review"]
    H --> K["Human review"]
    J --> K
    K --> L["Report · SARIF · disclosure"]
```

| Stage | What happens | Default engine |
|---|---|---|
| **Scout** | Heuristic pre-rank, then an LLM picks files where a real attacker's input lands | Claude Haiku |
| **Analyst** | Threat model → forward/backward tracing → source → control → sink candidates, with counterevidence and proof gaps | Claude Opus **+** Codex |
| **Screen** | Skeptical second opinion, severity and CVSS rubric, learns from your past false-positive verdicts | the *other* engine |
| **Sandbox PoC** | Writes a harness around the real code, runs it, reads the output, iterates (time-boxed) | Codex |
| **AI validation** | For bugs that don't crash (injection, auth, logic): traces the full path and can run a sandbox PoC that shows the effect. Verdict: confirmed, refuted or inconclusive | the *other* engine |
| **Triage** | Impact class, primitive, mitigations, exploitability, final CVSS | the *other* engine |
| **Patch** | Minimal diff → PoC re-run on the patched code → review for bypasses and missed variants | Claude Sonnet → *other* |
| **Human review** | Confirm, mark false positive, or mark reported. Revalidate on the latest commit before you disclose | **you** |

Every stage is configurable: pick Claude, Codex or a custom gateway **per stage**, with its own model
and effort (*Settings → General*).

## 🌍 Any language, any codebase

| Language | How a bug is proven in the sandbox |
|---|---|
| C, C++, Objective-C | ASan / UBSan / MSan report in a harness built from the real source |
| Rust, Go | Runtime panic (index, nil, overflow, data race); ASan for `unsafe` / cgo |
| Java, Kotlin, Scala | Uncaught exception whose stack passes through the vulnerable method |
| Python, JavaScript / TypeScript, PHP, Ruby, C# / .NET | Uncaught exception / fatal error through the vulnerable function |
| Linux kernel | KASAN kernel built from the audited commit, booted in QEMU, PoC runs as an unprivileged user |
| Any language, non-crash bugs | **AI validator**: injection, deserialisation, traversal, SSRF, authz. Evidence plus a sandbox PoC that prints the effect |

The sandbox ships clang, gcc, Rust, Go, OpenJDK 21, Node.js + TypeScript, Python, PHP, Ruby
and .NET 8. Scope covers about 40 file types by default. Edit them in *Settings → General*.

**What it looks for** depends on your code: memory corruption in C/C++, injection and auth
bypass in web backends, unsafe deserialisation in Java/.NET/Python, path traversal and
zip-slip in file handling, SSRF and XXE in network code, ReDoS and crash-on-input DoS
anywhere. Each finding is ranked by **who can reach it**: an unauthenticated remote attacker
ranks above a logged-in user, a logged-in user above a local user, and a local user above an admin.

## ✅ Proof, not guesses

LLM bug hunters hallucinate. hacktor is built to reject its own mistakes:

- **The verdict is decided by code, not by the model.** A PoC "reproduces" only when the
  orchestrator sees a real crash report, *and* the analyst's reported function is in its top
  stack frames. A crash somewhere else doesn't count. An exception the harness throws itself
  doesn't count either.
- **Cross-model judging.** The model that found a bug never screens it, validates it with AI,
  triages it or reviews its patch.
- **Dedup by crash signature and by fix.** Bugs fixed by the same patch merge into one vulnerability.
- **Revalidate before disclosure.** A fresh clone of the latest commit replays the stored PoC.
- **Your verdicts carry over.** Findings you mark as false positives are fed back to the
  screener on later scans of the same repo.

## 🔌 Engines

| Engine | How it connects | Good at |
|---|---|---|
| **Claude Code** (`claude -p`) | Sign in from the dashboard with your Claude subscription, a `setup-token`, or an API key | Deep analysis, patches |
| **Codex** (`codex exec`) | Device-code sign-in from the dashboard | Analysis, PoC writing |
| **Custom gateway** | Any OpenAI-compatible `/v1/chat/completions` (e.g. 9Router, LiteLLM, OpenRouter) | Any model you like, per stage |

Presets: `cross` (recommended), `claude-only`, `codex-only`, `cheap`. An engine blocked
mid-audit (account or policy block) hands its stages to another engine automatically.
Rate limits and network errors are retried with backoff.

## 🖥️ The dashboard

- **Audits**: queue, live stage progress, funnel, spend by stage and engine, search, bulk delete.
- **Vulnerabilities**: every finding across all repos, with server-side search, filters and pagination.
- **Finding page**: root cause, PoC attempts with output, AI-validation evidence, verified patch,
  timeline, one-click **Revalidate on latest** and **Export report**.
- **Notifications**: Slack, Discord or Telegram when an audit finishes or a bug is proven.
- **Exports**: CSV, JSON, **SARIF 2.1.0** (GitHub code scanning, DefectDojo, IDEs), Markdown reports.

## 🛡️ Safety model

The repository under audit is **untrusted input**:

- Agents are **read-only** (Claude: `Read/Grep/Glob`; Codex: `-s read-only`). They run from a
  neutral workspace, so a planted `CLAUDE.md` / `AGENTS.md`, repo hooks or MCP config never load.
- **Only the orchestrator executes code, and only in a container**: no network, read-only source,
  all capabilities dropped, non-root, memory/CPU/pid limits, optional **gVisor** (`runsc`).
  Kernel PoCs additionally run inside a QEMU VM as an unprivileged user.
- The optional dependency-install step is the only container with network. It runs with the same
  hardening, sees only the clone and its own `/deps` folder, and disables package lifecycle scripts where
  the package manager allows it.
- Logins: no public sign-up, scrypt passwords, `HttpOnly` session cookies, CSRF header, rate-limited
  login. Every `/api` route requires a session.

> [!WARNING]
> **Known limitation:** read-only is not repo-only. The agents' file reads are not confined to
> the clone, so a prompt injection planted in an audited repo could steer an agent into reading
> other files your user can read (e.g. `~/.aws/credentials`) and quoting them in a finding. The
> agents have no shell or web access, so nothing is sent out directly, but the text would land in
> your database and in any report you export. Run hacktor as a dedicated user with no secrets in
> its home directory (as [DEPLOY.md](DEPLOY.md) does), and read findings before sharing them.

Found a security bug in hacktor itself? See [SECURITY.md](SECURITY.md).

## 💸 Cost controls

Hard caps on every funnel stage (`max_targets`, `max_validate`, `max_ai_validate`, `max_patch`).
Each PoC has an attempt and time limit, every Claude call has a USD cap, and each audit has a run
budget that stops new work. Transient errors are retried with backoff. Spend is shown per stage
and per engine.

## ☁️ Self-hosting

hacktor runs well on a 4 vCPU / 8 GB VPS (16 GB and KVM for kernel work). The
**[DEPLOY.md](DEPLOY.md)** guide covers systemd, Caddy (HTTPS), backups and updates.

## 🤝 Responsible use

hacktor is for **defenders**: maintainers auditing their own projects, and researchers doing
coordinated disclosure.

- Scan code you own or are allowed to test, and report findings privately to the maintainers first.
- hacktor **proves** vulnerabilities and assesses exploitability. It deliberately does **not**
  generate weaponised exploits (shells, persistence, exploit chains). A fix or a disclosure doesn't
  need one, and building one is a liability.
- Every finding passes **human review**. Nothing is filed or published automatically.

## 🗺️ Limitations and roadmap

- PoCs are harnesses around the real source, not full builds. For whole-browser bugs, the
  project's own ASan build would be a better target (not automated yet).
- PoC containers have no network. Turn on *Settings → Sandbox → Install project dependencies* to have
  one hardened install step fetch the project's packages (and build C/C++ projects with ASan) first;
  otherwise third-party packages are stubbed.
- The kernel validator targets x86_64.
- AI-validated findings are verdicts with evidence, not crashes. Treat them as strong leads for review.

## 🙏 Acknowledgements

The pipeline follows OpenAI's Linux kernel research,
[*A thousand fewer paths to root*](https://openai.com/index/a-thousand-fewer-paths-to-root/), and
the analyst method of the open-source
[Codex Security plugin](https://github.com/openai/plugins/tree/main/plugins/codex-security).
hacktor generalises that design to every language, runs two engines that check each other, and
adds AI validation for bugs that don't crash.

## 📄 License

[Apache-2.0](LICENSE). Use it, fork it, ship it. Please hack responsibly.
