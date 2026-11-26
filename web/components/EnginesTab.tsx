"use client";

import { useCallback, useEffect, useState } from "react";
import { IconCheck, IconCopy, IconExternal } from "@/components/icons";
import { api } from "@/lib/api";

type CodexLogin = { state: "idle" | "waiting" | "done" | "failed" | "expired"; url: string | null; code: string | null; started: number | null; output: string | null };
type Status = {
  claude: { installed: boolean; token_saved: boolean; token_hint: string | null; logged_in: boolean; method: string | null };
  codex: { installed: boolean; logged_in: boolean; detail: string | null; login: CodexLogin };
};
type Msg = { ok: boolean; t: string } | null;

function State({ ok, installed }: { ok: boolean; installed: boolean }) {
  if (!installed) return <span className="tag bad">CLI not installed on the server</span>;
  return ok ? <span className="tag good"><IconCheck size={12} />Signed in</span> : <span className="tag warn">Not signed in</span>;
}

function Note({ m }: { m: Msg }) {
  return m ? <span className={`tag ${m.ok ? "good" : "bad"}`} style={{ whiteSpace: "normal" }}>{m.t}</span> : null;
}

/** Settings → Engines: sign Claude Code and Codex in on the server without SSH. */
export default function EnginesTab() {
  const [st, setSt] = useState<Status | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => api<Status>("/engines").then(setSt).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);

  if (!st) return <div className="sub">{err ? `Couldn't read engine status: ${err}` : "Checking engines on the server…"}</div>;
  return (
    <div className="stack">
      <div>
        <h2 style={{ fontSize: 20, fontWeight: 500 }}>Engines</h2>
        <p className="sub" style={{ margin: "4px 0 0" }}>Sign the server&apos;s Claude Code and Codex in from here. Audits use these sessions.</p>
      </div>
      <ClaudeCard st={st.claude} onChange={setSt} />
      <CodexCard st={st.codex} onChange={setSt} reload={load} />
    </div>
  );
}

function ClaudeCard({ st, onChange }: { st: Status["claude"]; onChange: (s: Status) => void }) {
  const [tok, setTok] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const run = async (fn: () => Promise<void>) => { setBusy(true); setMsg(null); try { await fn(); } catch (e) { setMsg({ ok: false, t: (e as Error).message }); } setBusy(false); };
  return (
    <div className="card"><div className="card-body stack" style={{ gap: 14 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ fontSize: 17, fontWeight: 600, margin: 0 }}>Claude Code</h3>
        <State ok={st.logged_in} installed={st.installed} />
      </div>
      <div className="sub">
        {st.token_saved ? <>Using the token saved here (<code>{st.token_hint}</code>).</>
          : st.logged_in ? <>Signed in on the server ({st.method}). You can also paste a token to replace that session.</>
          : <>Not signed in yet.</>}
      </div>
      <ol className="sub" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7 }}>
        <li>On your own computer (where Claude Code is logged in), run <code>claude setup-token</code>.</li>
        <li>Paste the <code>sk-ant-oat…</code> token it prints below. An Anthropic API key (<code>sk-ant-api…</code>) also works.</li>
      </ol>
      <form className="row" onSubmit={(e) => { e.preventDefault(); run(async () => {
        onChange(await api<Status>("/engines/claude/token", { method: "PUT", body: JSON.stringify({ token: tok }) }));
        setTok("");
        const r = await api<{ ok: boolean; message: string }>("/engines/claude/test", { method: "POST" });
        setMsg({ ok: r.ok, t: r.ok ? `Saved and tested: ${r.message}` : `Saved, but the test failed: ${r.message}` });
      }); }}>
        <input type="password" autoComplete="off" placeholder="sk-ant-oat01-…" value={tok} onChange={(e) => setTok(e.target.value.trim())}
          style={{ flex: "1 1 320px" }} />
        <button className="btn primary" disabled={busy || tok.length < 20}>{busy ? "Working…" : "Save token"}</button>
      </form>
      <div className="row">
        <button className="btn sm" disabled={busy || !st.installed} onClick={() => run(async () => {
          const r = await api<{ ok: boolean; message: string }>("/engines/claude/test", { method: "POST" });
          setMsg({ ok: r.ok, t: r.message });
        })}>Test Claude</button>
        {st.token_saved && <button className="btn sm danger" disabled={busy} onClick={() => run(async () => {
          onChange(await api<Status>("/engines/claude/token", { method: "DELETE" }));
          setMsg({ ok: true, t: "Token removed." });
        })}>Remove saved token</button>}
        <Note m={msg} />
      </div>
    </div></div>
  );
}

function CodexCard({ st, onChange, reload }: { st: Status["codex"]; onChange: (s: Status) => void; reload: () => void }) {
  const [login, setLogin] = useState<CodexLogin>(st.login);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Msg>(null);
  const [copied, setCopied] = useState(false);
  const waiting = login.state === "waiting";

  useEffect(() => {
    if (!waiting) return;
    const t = setInterval(async () => {
      const r = await api<CodexLogin>("/engines/codex/login").catch(() => null);
      if (!r) return;
      setLogin(r);
      if (r.state !== "waiting") {
        setMsg(r.state === "done" ? { ok: true, t: "Codex is signed in." } : { ok: false, t: r.state === "expired" ? "The code expired. Start again." : "Sign-in failed." });
        reload();
      }
    }, 2000);
    return () => clearInterval(t);
  }, [waiting, reload]);

  const run = async (fn: () => Promise<void>) => { setBusy(true); setMsg(null); try { await fn(); } catch (e) { setMsg({ ok: false, t: (e as Error).message }); } setBusy(false); };
  return (
    <div className="card"><div className="card-body stack" style={{ gap: 14 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ fontSize: 17, fontWeight: 600, margin: 0 }}>Codex</h3>
        <State ok={st.logged_in} installed={st.installed} />
      </div>
      <div className="sub">{st.logged_in ? (st.detail ?? "Signed in.") : "Sign in with your ChatGPT account using a one-time device code."}
        {" "}Daybreak programs also need your hardware key; that step can&apos;t be done from here.</div>

      {waiting && login.code ? (
        <div className="callout">
          <div style={{ fontWeight: 600, marginBottom: 8 }}>1. Open the sign-in page · 2. Enter this code</div>
          <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
            {login.url && <a className="btn primary" href={login.url} target="_blank" rel="noreferrer"><IconExternal size={14} />Open {new URL(login.url).host}</a>}
            <code style={{ fontSize: 22, letterSpacing: 2, padding: "6px 12px" }}>{login.code}</code>
            <button className="btn sm" onClick={() => { navigator.clipboard.writeText(login.code ?? ""); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
              <IconCopy size={13} />{copied ? "Copied" : "Copy code"}
            </button>
          </div>
          <div className="sub" style={{ marginTop: 10 }}>Waiting for you to approve… the code expires in 15 minutes. This page updates by itself.</div>
        </div>
      ) : null}
      {login.state === "failed" && login.output && <pre style={{ maxHeight: 160 }}>{login.output}</pre>}

      <div className="row">
        {waiting ? (
          <button className="btn sm" disabled={busy} onClick={() => run(async () => setLogin(await api<CodexLogin>("/engines/codex/login", { method: "DELETE" })))}>Cancel</button>
        ) : (
          <button className="btn primary sm" disabled={busy || !st.installed} onClick={() => run(async () => setLogin(await api<CodexLogin>("/engines/codex/login", { method: "POST" })))}>
            {st.logged_in ? "Sign in again" : "Sign in with device code"}
          </button>
        )}
        {st.logged_in && !waiting && <button className="btn sm danger" disabled={busy} onClick={() => run(async () => {
          if (!confirm("Sign Codex out on the server? Stages routed to Codex will move to Claude.")) return;
          onChange(await api<Status>("/engines/codex/logout", { method: "POST" }));
          setMsg({ ok: true, t: "Signed out." });
        })}>Sign out</button>}
        <Note m={msg} />
      </div>
    </div></div>
  );
}
