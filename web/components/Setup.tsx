"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { IconCheck } from "@/components/icons";
import { api, type Health, usePoll } from "@/lib/api";

type Kind = "harness" | "kernel";
type Build = { running: boolean; ok: boolean | null; log: string };

function BuildButton({ kind, h, onDone, label }: { kind: Kind; h: Health; onDone: () => void; label: string }) {
  const [b, setB] = useState<Build | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const running = !!b?.running || !!h.sandbox_build[kind]?.running;

  useEffect(() => {
    if (!running) return;
    const t = setInterval(async () => {
      const r = await api<Build>(`/sandbox/build?kind=${kind}`).catch(() => null);
      if (r) setB(r);
      if (r && !r.running) onDone();
    }, 1500);
    return () => clearInterval(t);
  }, [running, kind, onDone]);

  return (
    <>
      <div className="row" style={{ marginTop: 10 }}>
        <button className="btn primary sm" disabled={!h.docker.ok || running}
          onClick={async () => {
            setErr(null);
            try { await api(`/sandbox/build?kind=${kind}`, { method: "POST" }); setB({ running: true, ok: null, log: "" }); }
            catch (e) { setErr((e as Error).message); }
          }}>
          {running ? "Building…" : label}
        </button>
        {!h.docker.ok && <span className="sub">Start Docker first.</span>}
        {b?.ok === false && <span className="tag bad">Build failed</span>}
      </div>
      {err && <div className="tag bad" style={{ marginTop: 8 }}>{err}</div>}
      {b && (b.running || b.ok === false) && b.log && <pre style={{ marginTop: 10, maxHeight: 200 }}>{b.log.slice(-4000)}</pre>}
    </>
  );
}

/** Readiness checklist. `compact` (dashboard) hides itself once the required steps are done. */
export default function Setup({ compact = false, hasAudits = true }: { compact?: boolean; hasAudits?: boolean }) {
  const { data: h, setData } = usePoll<Health>("/health", 5000);
  if (!h) return null;
  const refresh = () => { api<Health>("/health").then(setData).catch(() => {}); };

  const steps: { ok: boolean; t: string; d: React.ReactNode; optional?: boolean }[] = [
    {
      ok: h.engines.claude && !!h.engine_login?.claude, t: "Claude Code",
      d: !h.engines.claude ? "Install Claude Code on the server, then restart hacktor."
        : h.engine_login?.claude ? "Installed and signed in." : <>Installed but not signed in. <Link href="/settings?tab=Engines">Sign in under Settings → Engines</Link>.</>,
    },
    {
      ok: h.engines.codex && !!h.engine_login?.codex, t: "Codex",
      d: !h.engines.codex ? <>Install Codex, or switch the routing to <b>Claude only</b> in Settings.</>
        : h.engine_login?.codex ? "Installed and signed in. If Codex answers with a hardware-key / Daybreak error, sign in again with your hardware key."
        : <>Installed but not signed in. <Link href="/settings?tab=Engines">Sign in under Settings → Engines</Link>, or switch the routing to <b>Claude only</b>.</>,
    },
    {
      ok: h.docker.ok, t: "Docker runtime",
      d: h.docker.ok ? `Running (server ${h.docker.info}).` : <>Needed to run PoCs in isolation. Install one, e.g. <code>brew install --cask orbstack</code>, then start it.</>,
    },
    {
      ok: h.docker.image_built, t: "Sandbox image (sanitizer harness)",
      d: h.docker.image_built ? <>Image <code>{h.docker.image}</code> is ready.</> : (
        <><div>Clang + ASan/UBSan toolchain for PoCs against userspace code. One-time build, a few minutes.</div>
          <BuildButton kind="harness" h={h} onDone={refresh} label="Build sandbox image" /></>
      ),
    },
    {
      ok: h.docker.kernel_image_built, t: "Kernel image (KASAN VM)", optional: true,
      d: h.docker.kernel_image_built ? <>Image <code>{h.docker.kernel_image}</code> is ready for Linux-kernel audits.</> : (
        <><div>Only needed to validate Linux-kernel findings: builds the audited kernel with KASAN and boots PoCs in QEMU as an unprivileged user.</div>
          <BuildButton kind="kernel" h={h} onDone={refresh} label="Build kernel image" /></>
      ),
    },
    ...(h.docker.runtime !== "runc" ? [{
      ok: h.docker.runtime_ok, t: `Container runtime “${h.docker.runtime}”`,
      d: h.docker.runtime_ok ? "Installed; PoCs run under it." : "Configured in Settings but not registered with Docker; install it or clear the setting.",
    }] : []),
    {
      ok: hasAudits, t: "Run your first audit",
      d: hasAudits ? "Done." : <><Link className="link" href="/audits/new">Start an audit</Link> by pasting a GitHub URL. Scope big projects to a few sub-paths.</>,
    },
  ];
  const required = steps.filter((s) => !s.optional);
  const done = required.filter((s) => s.ok).length;
  if (compact && done === required.length) return null;

  return (
    <div className="card">
      <div className="card-head">
        <h2>{compact ? "Finish setting up" : "System readiness"}</h2>
        <span className="meta">{done} of {required.length} required ready</span>
      </div>
      <div className="card-body">
        {steps.map((s) => (
          <div className="check" key={s.t}>
            <span className={`ic ${s.ok ? "ok" : "todo"}`}>{s.ok && <IconCheck size={14} />}</span>
            <div style={{ minWidth: 0 }}>
              <div className="t">{s.t}{s.optional && <span className="tag outline" style={{ marginLeft: 8 }}>optional</span>}</div>
              <div className="sub">{s.d}</div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
