"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { IconCheck, IconCopy, IconExternal } from "@/components/icons";
import { api } from "@/lib/api";

type Flow = {
  state: "idle" | "waiting" | "verifying" | "done" | "failed" | "expired";
  url: string | null; code: string | null; started: number | null; needs_code: boolean; output: string | null;
};
type Status = {
  claude: { installed: boolean; token_saved: boolean; token_hint: string | null; logged_in: boolean; method: string | null; login: Flow };
  codex: { installed: boolean; logged_in: boolean; detail: string | null; login: Flow };
};
type Msg = { ok: boolean; t: string } | null;
type Engine = "claude" | "codex";

function State({ ok, installed }: { ok: boolean; installed: boolean }) {
  if (!installed) return <span className="tag bad">CLI not installed on the server</span>;
  return ok ? <span className="tag good"><IconCheck size={12} />Signed in</span> : <span className="tag warn">Not signed in</span>;
}

function Note({ m }: { m: Msg }) {
  return m ? <span className={`tag ${m.ok ? "good" : "bad"}`} style={{ whiteSpace: "normal" }}>{m.t}</span> : null;
}

const host = (u: string) => { try { return new URL(u).host; } catch { return "sign-in page"; } };

/** A CLI sign-in running on the server: start it, show its link (and code), poll until done. */
function useFlow(engine: Engine, initial: Flow, onFinished: () => void) {
  const [flow, setFlow] = useState<Flow>(initial);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const active = flow.state === "waiting" || flow.state === "verifying";

  const finish = useCallback((f: Flow) => {
    if (f.state === "done") setMsg({ ok: true, t: "Signed in." });
    else if (f.state === "failed") setMsg({ ok: false, t: "Sign-in failed. Start again." });
    else if (f.state === "expired") setMsg({ ok: false, t: "The sign-in expired. Start again." });
    if (f.state !== "waiting" && f.state !== "verifying") onFinished();
  }, [onFinished]);

  useEffect(() => {
    if (!active) return;
    const t = setInterval(async () => {
      const r = await api<Flow>(`/engines/${engine}/login`).catch(() => null);
      if (!r) return;
      setFlow(r);
      finish(r);
    }, 2000);
    return () => clearInterval(t);
  }, [active, engine, finish]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setMsg(null);
    try { await fn(); } catch (e) { setMsg({ ok: false, t: (e as Error).message }); }
    setBusy(false);
  };
  return {
    flow, msg, setMsg, busy, active, run,
    start: () => run(async () => setFlow(await api<Flow>(`/engines/${engine}/login`, { method: "POST" }))),
    cancel: () => run(async () => setFlow(await api<Flow>(`/engines/${engine}/login`, { method: "DELETE" }))),
    submit: (code: string) => run(async () => {
      const r = await api<Flow>(`/engines/${engine}/login/code`, { method: "POST", body: JSON.stringify({ code }) });
      setFlow(r);
      finish(r);
    }),
  };
}

/** Settings → Engines: sign Claude Code and Codex in on the server without SSH. */
export default function EnginesTab({ children }: { children?: ReactNode }) {
  const [st, setSt] = useState<Status | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => { api<Status>("/engines").then(setSt).catch((e) => setErr(e.message)); }, []);
  useEffect(() => { load(); }, [load]);

  if (!st) return <div className="sub">{err ? `Couldn't read engine status: ${err}` : "Checking engines on the server…"}</div>;
  return (
    <div className="stack">
      <div>
        <h2 style={{ fontSize: 20, fontWeight: 500 }}>Engines</h2>
        <p className="sub" style={{ margin: "4px 0 0" }}>Sign the server&apos;s Claude Code and Codex in from here. Audits use these sessions.</p>
      </div>
      <ClaudeCard st={st.claude} onChange={setSt} reload={load} />
      <CodexCard st={st.codex} onChange={setSt} reload={load} />
      {children}
    </div>
  );
}

function ClaudeCard({ st, onChange, reload }: { st: Status["claude"]; onChange: (s: Status) => void; reload: () => void }) {
  const f = useFlow("claude", st.login, reload);
  const [code, setCode] = useState("");
  const [tok, setTok] = useState("");
  const [showTok, setShowTok] = useState(false);

  return (
    <div className="card"><div className="card-body stack" style={{ gap: 14 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ fontSize: 17, fontWeight: 600, margin: 0 }}>Claude Code</h3>
        <State ok={st.logged_in} installed={st.installed} />
      </div>
      <div className="sub">
        {st.token_saved ? <>Using the token saved here (<code>{st.token_hint}</code>), which overrides the subscription sign-in.</>
          : st.logged_in ? <>Signed in on the server{st.method ? ` (${st.method})` : ""}.</>
          : <>Sign in with your Claude subscription (Pro / Max). Audits then run on that plan.</>}
      </div>

      {f.active && f.flow.url ? (
        <div className="callout">
          <div style={{ fontWeight: 600, marginBottom: 8 }}>1. Open claude.ai and approve · 2. Paste the code it shows</div>
          <a className="btn primary" href={f.flow.url} target="_blank" rel="noreferrer"><IconExternal size={14} />Open {host(f.flow.url)}</a>
          <form className="row" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); f.submit(code); setCode(""); }}>
            <input autoComplete="off" spellCheck={false} placeholder="Paste the code from claude.ai" value={code}
              onChange={(e) => setCode(e.target.value.trim())} style={{ flex: "1 1 320px" }} />
            <button className="btn primary" disabled={f.busy || code.length < 8 || f.flow.state === "verifying"}>
              {f.flow.state === "verifying" || f.busy ? "Checking…" : "Finish sign-in"}
            </button>
          </form>
          <div className="sub" style={{ marginTop: 10 }}>The link is valid for 15 minutes. Use the same browser where you&apos;re signed in to claude.ai.</div>
        </div>
      ) : null}
      {f.flow.state === "failed" && f.flow.output && <pre style={{ maxHeight: 160 }}>{f.flow.output}</pre>}

      <div className="row">
        {f.active ? (
          <button className="btn sm" disabled={f.busy} onClick={f.cancel}>Cancel</button>
        ) : (
          <button className="btn primary sm" disabled={f.busy || !st.installed} onClick={f.start}>
            {st.logged_in && !st.token_saved ? "Sign in again" : "Sign in with Claude subscription"}
          </button>
        )}
        <button className="btn sm" disabled={f.busy || !st.installed || f.active} onClick={() => f.run(async () => {
          const r = await api<{ ok: boolean; message: string }>("/engines/claude/test", { method: "POST" });
          f.setMsg({ ok: r.ok, t: r.message });
        })}>Test Claude</button>
        {st.logged_in && !st.token_saved && !f.active && <button className="btn sm danger" disabled={f.busy} onClick={() => f.run(async () => {
          if (!confirm("Sign Claude Code out on the server? Audits can't use Claude until you sign in again.")) return;
          onChange(await api<Status>("/engines/claude/logout", { method: "POST" }));
          f.setMsg({ ok: true, t: "Signed out." });
        })}>Sign out</button>}
        <Note m={f.msg} />
      </div>

      <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
        <button className="btn ghost sm" onClick={() => setShowTok((v) => !v)}>
          {showTok ? "Hide" : "Or use a token / API key instead"}
        </button>
        {showTok && (
          <div className="stack" style={{ gap: 10, marginTop: 10 }}>
            <div className="sub">Paste a long-lived token from <code>claude setup-token</code> (also your subscription) or an Anthropic API key (<code>sk-ant-api…</code>, billed per use). A saved token takes priority over the sign-in above.</div>
            <form className="row" onSubmit={(e) => { e.preventDefault(); f.run(async () => {
              onChange(await api<Status>("/engines/claude/token", { method: "PUT", body: JSON.stringify({ token: tok }) }));
              setTok("");
              const r = await api<{ ok: boolean; message: string }>("/engines/claude/test", { method: "POST" });
              f.setMsg({ ok: r.ok, t: r.ok ? `Saved and tested: ${r.message}` : `Saved, but the test failed: ${r.message}` });
            }); }}>
              <input type="password" autoComplete="off" placeholder="sk-ant-oat01-… or sk-ant-api03-…" value={tok}
                onChange={(e) => setTok(e.target.value.trim())} style={{ flex: "1 1 320px" }} />
              <button className="btn" disabled={f.busy || tok.length < 20}>Save token</button>
              {st.token_saved && <button type="button" className="btn danger" disabled={f.busy} onClick={() => f.run(async () => {
                onChange(await api<Status>("/engines/claude/token", { method: "DELETE" }));
                f.setMsg({ ok: true, t: "Token removed." });
              })}>Remove token</button>}
            </form>
          </div>
        )}
      </div>
    </div></div>
  );
}

function CodexCard({ st, onChange, reload }: { st: Status["codex"]; onChange: (s: Status) => void; reload: () => void }) {
  const f = useFlow("codex", st.login, reload);
  const [copied, setCopied] = useState(false);
  return (
    <div className="card"><div className="card-body stack" style={{ gap: 14 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ fontSize: 17, fontWeight: 600, margin: 0 }}>Codex</h3>
        <State ok={st.logged_in} installed={st.installed} />
      </div>
      <div className="sub">{st.logged_in ? (st.detail ?? "Signed in.") : "Sign in with your ChatGPT account using a one-time device code."}
        {" "}Daybreak programs also need your hardware key; that step can&apos;t be done from here.</div>

      {f.active && f.flow.code ? (
        <div className="callout">
          <div style={{ fontWeight: 600, marginBottom: 8 }}>1. Open the sign-in page · 2. Enter this code</div>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            {f.flow.url && <a className="btn primary" href={f.flow.url} target="_blank" rel="noreferrer"><IconExternal size={14} />Open {host(f.flow.url)}</a>}
            <code style={{ fontSize: 22, letterSpacing: 2, padding: "6px 12px" }}>{f.flow.code}</code>
            <button className="btn sm" onClick={() => { navigator.clipboard.writeText(f.flow.code ?? ""); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
              <IconCopy size={13} />{copied ? "Copied" : "Copy code"}
            </button>
          </div>
          <div className="sub" style={{ marginTop: 10 }}>Waiting for you to approve… the code expires in 15 minutes. This page updates by itself.</div>
        </div>
      ) : null}
      {f.flow.state === "failed" && f.flow.output && <pre style={{ maxHeight: 160 }}>{f.flow.output}</pre>}

      <div className="row">
        {f.active ? (
          <button className="btn sm" disabled={f.busy} onClick={f.cancel}>Cancel</button>
        ) : (
          <button className="btn primary sm" disabled={f.busy || !st.installed} onClick={f.start}>
            {st.logged_in ? "Sign in again" : "Sign in with device code"}
          </button>
        )}
        {st.logged_in && !f.active && <button className="btn sm danger" disabled={f.busy} onClick={() => f.run(async () => {
          if (!confirm("Sign Codex out on the server? Stages routed to Codex will move to Claude.")) return;
          onChange(await api<Status>("/engines/codex/logout", { method: "POST" }));
          f.setMsg({ ok: true, t: "Signed out." });
        })}>Sign out</button>}
        <Note m={f.msg} />
      </div>
    </div></div>
  );
}
