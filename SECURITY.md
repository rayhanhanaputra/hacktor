# Security policy

hacktor runs AI agents and proof-of-concept code against untrusted repositories, so we take
reports about its own security seriously.

## Reporting a vulnerability

**Please do not open a public issue.** Report privately through GitHub instead:
[**Security → Report a vulnerability**](https://github.com/rayhanhanaputra/hacktor/security/advisories/new).

Include what you can of:

- the affected component (backend API, dashboard, sandbox, engine adapters, kernel validator);
- steps to reproduce, or a proof of concept;
- the impact as you understand it, and the commit you tested.

You can expect an acknowledgement within **7 days**. We will keep you updated while we work on a
fix, agree a disclosure date with you, and credit you in the advisory unless you prefer otherwise.

## Supported versions

hacktor has not cut a stable release yet. Fixes land on `main`; please test against the latest
commit before reporting.

## Scope

Especially interesting:

- escaping the PoC sandbox (Docker container or kernel QEMU VM) to the host;
- a repository under audit making an agent run commands, write files, or reach the network;
- authentication or session bypass, CSRF, or any `/api` route reachable without a login;
- leaking engine credentials (Claude / Codex / gateway keys) or other users' audit data.

Out of scope:

- vulnerabilities that hacktor finds in *other* projects: report those to those projects'
  maintainers (see [Responsible use](README.md#-responsible-use));
- the known limitation that agents can read files outside the repository under audit
  (see [Safety model](README.md#-safety-model));
- findings that require an already-authenticated hacktor admin acting against their own instance;
- missing hardening headers or best-practice suggestions without a concrete attack.
