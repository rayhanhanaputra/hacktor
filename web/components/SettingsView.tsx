"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { RoutingPicker } from "@/components/NewRun";
import Setup from "@/components/Setup";
import { api, type AppSettings, type Health } from "@/lib/api";

const TABS = ["General", "Limits", "Codex", "Sandbox", "Account"] as const;
const PRIVS: [string, string][] = [
  ["remote-unauthenticated", "Unauthenticated remote attacker"],
  ["remote-authenticated", "Authenticated remote attacker"],
  ["local-unprivileged", "Unprivileged local user"],
  ["local-privileged", "Privileged local user (root / CAP_*)"],
  ["physical", "Physical access"],
];
type Tab = (typeof TABS)[number];

export default function SettingsView() {
  const [s, setS] = useState<AppSettings | null>(null);
  const [saved, setSaved] = useState<string>("");
  const [presets, setPresets] = useState<Health["presets"]>({});
  const initialTab = useSearchParams().get("tab");
  const [tab, setTab] = useState<Tab>(TABS.includes(initialTab as Tab) ? (initialTab as Tab) : "General");
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<AppSettings>("/settings").then((x) => { setS(x); setSaved(JSON.stringify(x)); }).catch((e) => setMsg({ ok: false, t: e.message }));
    api<Health>("/health").then((h) => setPresets(h.presets)).catch(() => {});
  }, []);

  if (!s) return <div className="card empty">{msg ? `Backend unreachable: ${msg.t}` : "Loading settings…"}</div>;
  const d = s.defaults;
  const set = (patch: Partial<AppSettings["defaults"]>) => setS({ ...s, defaults: { ...d, ...patch } });
  const setCodex = (patch: Partial<AppSettings["defaults"]["codex"]>) => set({ codex: { ...d.codex, ...patch } });
  const dirty = JSON.stringify(s) !== saved;

  async function save() {
    setSaving(true);
    setMsg(null);
    try {
      const r = await api<AppSettings>("/settings", { method: "PUT", body: JSON.stringify(s) });
      setS(r);
      setSaved(JSON.stringify(r));
      setMsg({ ok: true, t: "Settings saved. New audits use these defaults." });
    } catch (e) {
      setMsg({ ok: false, t: (e as Error).message });
    }
    setSaving(false);
  }

  const num = (label: string, v: number, on: (n: number) => void, hint: string, step = 1, min = 0) => (
    <div>
      <label className="field">{label}</label>
      <input type="number" value={v} step={step} min={min} onChange={(e) => on(+e.target.value)} />
      <div className="hint">{hint}</div>
    </div>
  );

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <div className="lede">Defaults for every new audit. You can still override scope and limits per audit.</div>
        </div>
      </div>

      <div className="card">
        <div className="tabs" role="tablist">
          {TABS.map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t}</button>
          ))}
        </div>
        <div className="card-body stack">
          {tab === "General" && (
            <>
              <div>
                <h2 style={{ fontSize: 20, fontWeight: 500, marginBottom: 14 }}>Default engine routing</h2>
                <RoutingPicker presets={presets} value={d.preset} onChange={(preset) => set({ preset, routing: null })} />
              </div>
              <div className="grid-form">
                {num("Audits at the same time", s.max_parallel_runs, (n) => setS({ ...s, max_parallel_runs: Math.max(1, Math.min(8, n)) }),
                  "Extra audits wait in the queue. 1 is safest for cost.", 1, 1)}
                {num("Agent calls in parallel (per audit)", d.concurrency, (n) => set({ concurrency: n }), "Concurrent Claude/Codex sessions inside one audit.", 1, 1)}
              </div>
            </>
          )}

          {tab === "Limits" && (
            <>
              <h2 style={{ fontSize: 20, fontWeight: 500 }}>Funnel sizes and budgets</h2>
              <div className="grid-form">
                {num("Max targets", d.max_targets, (n) => set({ max_targets: n }), "Files audited in depth by the analysts.", 1, 1)}
                {num("Max PoCs", d.max_validate, (n) => set({ max_validate: n }), "Findings that get sandbox validation.")}
                {num("Max patches", d.max_patch, (n) => set({ max_patch: n }), "Reproduced findings that get a candidate patch.")}
                {num("Budget per audit (USD)", d.run_budget_usd, (n) => set({ run_budget_usd: n }), "No new agent work is scheduled past this.", 5, 1)}
                {num("Budget per agent call (USD)", d.per_call_budget_usd, (n) => set({ per_call_budget_usd: n }), "Passed to claude --max-budget-usd.", 0.5, 0.1)}
                {num("PoC attempts", d.validate_attempts, (n) => set({ validate_attempts: n }), "Write → run → feedback iterations before giving up.", 1, 1)}
                {num("PoC time limit (s)", d.validate_timeout_s, (n) => set({ validate_timeout_s: n }), "Wall clock per finding, all attempts.", 60, 60)}
                {num("Agent call timeout (s)", d.agent_timeout_s, (n) => set({ agent_timeout_s: n }), "Kill a single agent session after this.", 60, 60)}
              </div>
              <div>
                <h2 style={{ fontSize: 16, marginBottom: 4 }}>Auto-validate findings reachable by</h2>
                <p className="sub">Like the OpenAI pipeline, only bugs a low-privileged attacker can reach go to the sandbox automatically. The rest are kept for manual validation.</p>
                <div className="stack" style={{ gap: 12, marginTop: 12 }}>
                  {PRIVS.map(([k, l]) => (
                    <label key={k} className="switch">
                      <input type="checkbox" checked={d.validate_privileges.includes(k)}
                        onChange={(e) => set({ validate_privileges: e.target.checked ? [...d.validate_privileges, k] : d.validate_privileges.filter((x) => x !== k) })} />
                      <span className="track" />{l}
                    </label>
                  ))}
                </div>
              </div>
            </>
          )}

          {tab === "Codex" && (
            <>
              <h2 style={{ fontSize: 20, fontWeight: 500 }}>Codex</h2>
              <div className="grid-form">
                <div>
                  <label className="field">Cyber access program</label>
                  <select value={d.codex.cyber_access_program ?? "default"} onChange={(e) => setCodex({ cyber_access_program: e.target.value === "default" ? null : e.target.value })}>
                    <option value="standard">standard</option>
                    <option value="daybreak_blue">daybreak_blue</option>
                    <option value="daybreak_red">daybreak_red</option>
                    <option value="default">server default</option>
                  </select>
                  <div className="hint">Daybreak programs need a Codex session authenticated with your hardware key.</div>
                </div>
              </div>
              <div>
                <h2 style={{ fontSize: 16, marginBottom: 4 }}>Price table (USD per 1M tokens)</h2>
                <p className="sub">Codex reports tokens, not dollars. Fill these to see estimated spend and to count Codex toward the audit budget. 0 = tokens only.</p>
                <div className="grid-form">
                  {num("Input", d.codex.price_input_per_mtok, (n) => setCodex({ price_input_per_mtok: n }), "Uncached input tokens.", 0.01)}
                  {num("Cached input", d.codex.price_cached_input_per_mtok, (n) => setCodex({ price_cached_input_per_mtok: n }), "Cached input tokens.", 0.01)}
                  {num("Output", d.codex.price_output_per_mtok, (n) => setCodex({ price_output_per_mtok: n }), "Output + reasoning tokens.", 0.01)}
                </div>
              </div>
            </>
          )}

          {tab === "Sandbox" && (
            <>
              <h2 style={{ fontSize: 20, fontWeight: 500 }}>PoC sandbox</h2>
              <p className="sub" style={{ margin: 0 }}>
                Every PoC runs in a container with no network, a read-only repository, no capabilities and a non-root user.
              </p>
              <div className="grid-form">
                <div><label className="field">Image</label><input value={d.sandbox_image} onChange={(e) => set({ sandbox_image: e.target.value })} /><div className="hint">Built from backend/sandbox/Dockerfile.</div></div>
                <div><label className="field">Memory limit</label><input value={d.sandbox_memory} onChange={(e) => set({ sandbox_memory: e.target.value })} /><div className="hint">Docker --memory, e.g. 4g.</div></div>
                <div><label className="field">CPU limit</label><input value={d.sandbox_cpus} onChange={(e) => set({ sandbox_cpus: e.target.value })} /><div className="hint">Docker --cpus.</div></div>
                {num("Run timeout (s)", d.sandbox_run_timeout_s, (n) => set({ sandbox_run_timeout_s: n }), "Build + run of one PoC attempt.", 10, 10)}
                <div>
                  <label className="field">Container runtime</label>
                  <input placeholder="runc (default)" value={d.sandbox_runtime} onChange={(e) => set({ sandbox_runtime: e.target.value.trim() })} />
                  <div className="hint">Set <code>runsc</code> to run PoCs under gVisor (defense in depth). Must be installed in Docker.</div>
                </div>
              </div>
              <div>
                <h2 style={{ fontSize: 16, marginBottom: 4 }}>Validation mode</h2>
                <p className="sub">Auto uses the KASAN VM for Linux kernel trees and a sanitizer harness for everything else.</p>
                <div className="grid-form" style={{ marginTop: 12 }}>
                  <div>
                    <label className="field">Mode</label>
                    <select value={d.validate_mode} onChange={(e) => set({ validate_mode: e.target.value as typeof d.validate_mode })}>
                      <option value="auto">auto</option>
                      <option value="harness">sanitizer harness (userspace)</option>
                      <option value="kernel-vm">KASAN VM (Linux kernel)</option>
                    </select>
                  </div>
                  <div><label className="field">Kernel image</label><input value={d.kernel_image} onChange={(e) => set({ kernel_image: e.target.value })} /><div className="hint">Built from backend/sandbox/kernel.</div></div>
                  {num("Kernel build timeout (s)", d.kernel_build_timeout_s, (n) => set({ kernel_build_timeout_s: n }), "First build per commit/config; cached after.", 300, 600)}
                  {num("VM run timeout (s)", d.kernel_vm_timeout_s, (n) => set({ kernel_vm_timeout_s: n }), "Boot + PoC + report per attempt.", 30, 60)}
                </div>
              </div>
            </>
          )}

          {tab === "Account" && <AccountTab />}

          {tab !== "Account" && <div className="savebar">
            <button className="btn primary" disabled={!dirty || saving} onClick={save} style={{ padding: "11px 22px" }}>
              {saving ? "Saving…" : "Save settings"}
            </button>
            {dirty && <span className="sub">Unsaved changes</span>}
            {msg && <span className={`tag ${msg.ok ? "good" : "bad"}`}>{msg.t}</span>}
          </div>}
        </div>
      </div>

      <Setup />
    </div>
  );
}

function AccountTab() {
  const [cur, setCur] = useState("");
  const [n1, setN1] = useState("");
  const [n2, setN2] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = n2.length > 0 && n1 !== n2;
  return (
    <form className="stack" style={{ maxWidth: 460 }} onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true); setMsg(null);
      try {
        await api("/auth/password", { method: "POST", body: JSON.stringify({ current: cur, new: n1 }) });
        setMsg({ ok: true, t: "Password changed. Other sessions were logged out." });
        setCur(""); setN1(""); setN2("");
      } catch (e) { setMsg({ ok: false, t: (e as Error).message }); }
      setBusy(false);
    }}>
      <h2 style={{ fontSize: 20, fontWeight: 500 }}>Change password</h2>
      <div><label className="field" htmlFor="pc">Current password</label><input id="pc" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} required /></div>
      <div><label className="field" htmlFor="p1">New password</label><input id="p1" type="password" autoComplete="new-password" minLength={12} value={n1} onChange={(e) => setN1(e.target.value)} required /><div className="hint">At least 12 characters.</div></div>
      <div><label className="field" htmlFor="p2">Repeat new password</label><input id="p2" type="password" autoComplete="new-password" value={n2} onChange={(e) => setN2(e.target.value)} required />{mismatch && <div className="hint" style={{ color: "var(--bad-text)" }}>Passwords don’t match.</div>}</div>
      <div className="savebar">
        <button className="btn primary" disabled={busy || !cur || n1.length < 12 || n1 !== n2} style={{ padding: "11px 22px" }}>{busy ? "Saving…" : "Change password"}</button>
        {msg && <span className={`tag ${msg.ok ? "good" : "bad"}`} style={{ whiteSpace: "normal" }}>{msg.t}</span>}
      </div>
    </form>
  );
}
