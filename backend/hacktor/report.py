"""Markdown disclosure report for one finding, ready to adapt for a maintainer
security contact / GitHub private vulnerability report."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import db

PRIV = {
    "remote-unauthenticated": "Remote, unauthenticated", "remote-authenticated": "Remote, authenticated",
    "local-unprivileged": "Local, unprivileged user", "local-privileged": "Local, privileged user",
    "physical": "Physical access",
}


def build(fid: int) -> tuple[str, str]:
    f = db.row("SELECT * FROM findings WHERE id=?", (fid,))
    if not f:
        raise KeyError(fid)
    r = db.row("SELECT repo_url, commit_sha FROM runs WHERE id=?", (f["run_id"],))
    repo = r["repo_url"].replace("https://github.com/", "")
    sha = r["commit_sha"] or "unknown"
    loc = f"{f['file']}{':' + str(f['line']) if f['line'] else ''}"
    link = f"{r['repo_url']}/blob/{sha}/{f['file']}{'#L' + str(f['line']) if f['line'] else ''}" if r["commit_sha"] else None
    poc = json.loads(f["poc"]) if f["poc"] else None
    reproduced = f["status"] in ("reproduced", "duplicate")

    L: list[str] = []
    L += [f"# {f['title']}", ""]
    L += [f"**Project:** {repo}  ", f"**Affected commit:** `{sha}`  ",
          f"**Location:** {'[' + loc + '](' + link + ')' if link else '`' + loc + '`'}"
          + (f" in `{f['function']}()`" if f["function"] else "") + "  ",
          f"**Bug class:** {f['bug_class']}  "]
    if f["cvss"]:
        L.append(f"**Severity (estimated):** CVSS {f['cvss']:.1f} ({f['severity']}), `{f['cvss_vector']}`  ")
    elif f["severity"]:
        L.append(f"**Severity (estimated):** {f['severity']}  ")
    if f["privilege"]:
        L.append(f"**Attacker position:** {PRIV.get(f['privilege'], f['privilege'])}  ")
    L.append(f"**Status:** {'Reproduced under AddressSanitizer/UBSan' if reproduced else 'Not dynamically reproduced (static analysis only)'}")
    ev = json.loads(f["evidence"]) if f.get("evidence") else {}
    tri = json.loads(f["triage"]) if f.get("triage") else {}
    rv = json.loads(f["revalidation"]) if f.get("revalidation") else {}
    if ev.get("cwe"):
        L.append(f"**Weakness:** {ev['cwe']}  ")
    L += ["", "## Summary", "", f["description"] or ""]
    if ev.get("violated_invariant"):
        L += ["", f"**Violated invariant:** {ev['violated_invariant']}"]
    if ev.get("source") or ev.get("sink"):
        L += ["", "## Root cause", "", f"- **Source (attacker input):** {ev.get('source') or '-'}",
              f"- **Control (missing or insufficient):** {ev.get('control') or '-'}",
              f"- **Sink:** {ev.get('sink') or '-'}"]
    L += ["", "## Attacker input", "", f["attacker_input"] or "", "", "## Preconditions", "", f["preconditions"] or ""]
    if tri:
        L += ["", "## Impact assessment", "", f"- **Impact class:** {tri.get('impact_class')}",
              f"- **Exploitability:** {tri.get('exploitability')}", f"- **Primitive:** {tri.get('primitive')}",
              f"- **Relevant mitigations:** {tri.get('relevant_mitigations')}", "", tri.get("reasoning") or ""]
    elif ev.get("impact"):
        L += ["", "## Impact", "", ev["impact"]]
    if poc:
        if poc.get("mode") == "kernel-vm":
            intro = ("Userspace program run as an unprivileged user (uid 1000) in a QEMU VM booting the affected "
                     "commit built from defconfig + KASAN" + (f" with {', '.join(poc['kernel_config'])}" if poc.get("kernel_config") else "") + ":")
            cmds = [poc["build_cmd"]]
        else:
            intro = "Standalone harness, built and run in an isolated container with the repository mounted read-only at `/src`:"
            cmds = [poc["build_cmd"], poc["run_cmd"]]
        L += ["", "## Proof of concept", "", intro, "", "```sh", *cmds, "```"]
        for fl in poc.get("files", []):
            ext = fl["path"].rsplit(".", 1)[-1] if "." in fl["path"] else ""
            L += ["", f"`{fl['path']}`", "", f"```{ext}", fl["content"].rstrip(), "```"]
    if f["sanitizer_report"]:
        L += ["", "## Sanitizer output", "", "```", f["sanitizer_report"][-6000:].strip(), "```"]
    if f["patch_diff"]:
        st = {"verified": "verified: the PoC no longer triggers after applying it", "failed": "NOT verified, needs rework"}
        L += ["", "## Suggested fix", "", f"Status: {st.get(f['patch_status'], f['patch_status'] or 'unverified')}.", ""]
        if f["patch_explanation"]:
            L += [f["patch_explanation"], ""]
        L += ["```diff", f["patch_diff"].rstrip(), "```"]
    if rv.get("state") == "done" and rv.get("result"):
        L += ["", f"_Re-checked against `{(rv.get('sha') or '?')[:12]}` on "
                  f"{datetime.fromtimestamp(rv['at'], timezone.utc):%Y-%m-%d}: {rv.get('detail')}._"]
    L += ["", "---", "",
          f"_Found {datetime.fromtimestamp(f['created_at'], timezone.utc):%Y-%m-%d} with an LLM-assisted audit pipeline "
          f"(found by: {f['found_by']}; independently screened by: {f['screened_by']}), then reviewed by a human. "
          "Please re-check against the latest commit; we are happy to adjust the patch to your conventions._"]
    slug = "".join(c if c.isalnum() else "-" for c in f["title"].lower()).strip("-")[:60]
    return "\n".join(L) + "\n", f"{repo.replace('/', '_')}-{fid}-{slug}.md"
