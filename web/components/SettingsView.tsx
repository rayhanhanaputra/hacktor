"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import EnginesTab from "@/components/EnginesTab";
import { RoutingPicker } from "@/components/NewRun";
import Setup from "@/components/Setup";
import { api, type AppSettings, bytes, type Health, type Storage } from "@/lib/api";

const TABS = ["General", "Engines", "Limits", "Codex", "Sandbox", "Notifications", "Storage", "Account"] as const;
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
  const setNotify = (patch: Partial<AppSettings["notify"]>) => setS({ ...s, notify: { ...s.notify, ...patch } });
  const codexUnpriced = !d.codex.price_input_per_mtok && !d.codex.price_cached_input_per_mtok && !d.codex.price_output_per_mtok;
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
                {num("Budget per audit (USD)", d.run_budget_usd, (n) => set({ run_budget_usd: n }), codexUnpriced ? "Counts Claude only until Codex prices are set (Codex tab)." : "No new agent work is scheduled past this.", 5, 1)}
                {num("Budget per agent call (USD)", d.per_call_budget_usd, (n) => set({ per_call_budget_usd: n }), "Passed to claude --max-budget-usd.", 0.5, 0.1)}
                {num("PoC attempts", d.validate_attempts, (n) => set({ validate_attempts: n }), "Write → run → feedback iterations before giving up.", 1, 1)}
                {num("PoC time limit (s)", d.validate_timeout_s, (n) => set({ validate_timeout_s: n }), "Wall clock per finding, all attempts.", 60, 60)}
                {num("Agent call timeout (s)", d.agent_timeout_s, (n) => set({ agent_timeout_s: n }), "Kill a single agent session after this.", 60, 60)}
                {num("Retries per agent call", d.agent_retries, (n) => set({ agent_retries: Math.max(0, Math.min(5, n)) }), "After a network error, 5xx or rate limit (backoff 30s, 90s, …). Timeouts aren't retried.", 1, 0)}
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
              {codexUnpriced && (
                <div className="callout warn">
                  Codex prices are 0, so Codex spend is <b>not</b> counted toward the audit budget. Only Claude spend stops an audit. Fill in the price table below.
                </div>
              )}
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

          {tab === "Notifications" && (
            <>
              <h2 style={{ fontSize: 20, fontWeight: 500 }}>Notifications</h2>
              <p className="sub" style={{ margin: 0 }}>Audits take hours. Get a message when one finishes or a vulnerability reproduces.</p>
              <div className="grid-form">
                <div>
                  <label className="field">Webhook URL</label>
                  <input placeholder="https://hooks.slack.com/… or https://discord.com/api/webhooks/…" value={s.notify.webhook_url}
                    onChange={(e) => setNotify({ webhook_url: e.target.value.trim() })} />
                  <div className="hint">POSTs JSON <code>{"{text, content, event, data}"}</code>. Works with Slack and Discord webhooks.</div>
                </div>
                <div>
                  <label className="field">Telegram bot token</label>
                  <input type="password" autoComplete="off" placeholder="123456789:AA…" value={s.notify.telegram_bot_token}
                    onChange={(e) => setNotify({ telegram_bot_token: e.target.value.trim() })} />
                  <div className="hint">From @BotFather.</div>
                </div>
                <div>
                  <label className="field">Telegram chat ID</label>
                  <input placeholder="e.g. 123456789" value={s.notify.telegram_chat_id}
                    onChange={(e) => setNotify({ telegram_chat_id: e.target.value.trim() })} />
                  <div className="hint">Send your bot a message, then read <code>chat.id</code> from getUpdates.</div>
                </div>
              </div>
              <div className="stack" style={{ gap: 12 }}>
                <label className="switch"><input type="checkbox" checked={s.notify.on_run_finished} onChange={(e) => setNotify({ on_run_finished: e.target.checked })} /><span className="track" />When an audit finishes, fails or is cancelled</label>
                <label className="switch"><input type="checkbox" checked={s.notify.on_reproduced} onChange={(e) => setNotify({ on_reproduced: e.target.checked })} /><span className="track" />When a vulnerability is reproduced in the sandbox</label>
              </div>
              <NotifyTest dirty={dirty} />
            </>
          )}

          {tab === "Storage" && (
            <>
              <h2 style={{ fontSize: 20, fontWeight: 500 }}>Storage</h2>
              <label className="switch">
                <input type="checkbox" checked={d.keep_clone} onChange={(e) => set({ keep_clone: e.target.checked })} />
                <span className="track" />Keep the cloned repository after an audit
              </label>
              <div className="hint" style={{ marginTop: -8 }}>Off by default: clones of big projects take GBs, and revalidation clones the latest commit anyway. PoCs, logs and findings are always kept.</div>
              <StorageCard />
            </>
          )}

          {tab === "Engines" && <EnginesTab />}

          {tab === "Account" && <AccountTab />}

          {tab !== "Account" && tab !== "Engines" && <div className="savebar">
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

function NotifyTest({ dirty }: { dirty: boolean }) {
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="row">
      <button className="btn" disabled={busy || dirty} title={dirty ? "Save the settings first" : undefined} onClick={async () => {
        setBusy(true); setMsg(null);
        try { await api("/notify/test", { method: "POST" }); setMsg({ ok: true, t: "Test message sent." }); }
        catch (e) { setMsg({ ok: false, t: (e as Error).message }); }
        setBusy(false);
      }}>{busy ? "Sending…" : "Send test message"}</button>
      {dirty && <span className="sub">Save first to test the new values.</span>}
      {msg && <span className={`tag ${msg.ok ? "good" : "bad"}`} style={{ whiteSpace: "normal" }}>{msg.t}</span>}
    </div>
  );
}

function StorageCard() {
  const [st, setSt] = useState<Storage | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api<Storage>("/storage").then(setSt).catch((e) => setMsg({ ok: false, t: e.message }));
  useEffect(() => { load(); }, []);
  async function prune(kernel: boolean) {
    if (kernel && !confirm("Delete all cached kernel sources and KASAN builds? The next kernel validation rebuilds them (20-60 min).")) return;
    setBusy(true); setMsg(null);
    try {
      const r = await api<{ removed_clones: number; kernel_volumes: { removed: string[]; in_use: string[] } }>(
        "/storage/prune", { method: "POST", body: JSON.stringify({ clones: !kernel, kernel_volumes: kernel }) });
      setMsg({ ok: true, t: kernel
        ? `Removed ${r.kernel_volumes.removed.length} kernel cache volume(s)${r.kernel_volumes.in_use.length ? `, ${r.kernel_volumes.in_use.length} in use` : ""}.`
        : `Removed ${r.removed_clones} clone(s) of finished audits.` });
      await load();
    } catch (e) { setMsg({ ok: false, t: (e as Error).message }); }
    setBusy(false);
  }
  if (!st) return <div className="sub">{msg ? msg.t : "Measuring disk usage…"}</div>;
  return (
    <div className="stack" style={{ gap: 14 }}>
      <div className="kv">
        <div className="k">Database</div><div>{bytes(st.db_bytes)}</div>
        <div className="k">Repository clones</div><div>{bytes(st.repos_bytes)} ({st.clones}, {st.removable_clones} from finished audits)</div>
        <div className="k">PoCs and work files</div><div>{bytes(st.work_bytes)}</div>
        <div className="k">Kernel caches</div><div>{st.docker ? `${st.kernel_volumes.length} Docker volume(s)` : "Docker unavailable"}</div>
      </div>
      <div className="row">
        <button className="btn" disabled={busy || !st.removable_clones} onClick={() => prune(false)}>Delete clones of finished audits</button>
        <button className="btn danger" disabled={busy || !st.docker || !st.kernel_volumes.length} onClick={() => prune(true)}>Delete kernel caches</button>
        {msg && <span className={`tag ${msg.ok ? "good" : "bad"}`} style={{ whiteSpace: "normal" }}>{msg.t}</span>}
      </div>
    </div>
  );
}
