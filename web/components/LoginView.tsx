"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { IconBug, IconCheck, IconShield } from "@/components/icons";
import { Logo } from "@/components/Logo";
import { api } from "@/lib/api";

/** Only allow same-site relative redirects after login. */
function safeNext(n: string | null) {
  return n && n.startsWith("/") && !n.startsWith("//") && !n.startsWith("/login") ? n : "/";
}

const POINTS: [React.ReactNode, React.ReactNode][] = [
  [<IconBug key="b" size={14} />, <><b>Two engines, cross-checked.</b> Claude and Codex both audit; the other one judges every finding.</>],
  [<IconShield key="s" size={14} />, <><b>Proven, not guessed.</b> Each bug is reproduced in an isolated sandbox (KASAN VM for the kernel) before it counts.</>],
  [<IconCheck key="c" size={14} />, <><b>Ready to disclose.</b> Exploitability triage, verified patches and a report for the maintainers.</>],
];

export default function LoginView() {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [hasUsers, setHasUsers] = useState<boolean | null>(null);

  useEffect(() => {
    api<{ has_users: boolean; logged_in: boolean }>("/auth/status", { noRedirect: true })
      .then((s) => {
        if (s.logged_in) router.replace(next);
        setHasUsers(s.has_users);
      })
      .catch(() => setErr("Can’t reach the hacktor backend."));
  }, [router, next]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api("/auth/login", { method: "POST", body: JSON.stringify({ username, password }), noRedirect: true });
      router.replace(next);
      router.refresh();
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <div style={{ width: "100%", maxWidth: 880, position: "relative" }}>
        <div className="login-card">
          <aside className="login-aside">
            <Logo size={32} />
            <h2>Find, prove and fix vulnerabilities in <em>open-source</em> code.</h2>
            <ul className="login-points">
              {POINTS.map(([ic, t], i) => (
                <li key={i}><span className="ic">{ic}</span><span>{t}</span></li>
              ))}
            </ul>
            <div className="login-flow" aria-label="Pipeline stages">
              {["scout", "analyst", "screen", "validate", "triage", "patch"].map((s, i, a) => (
                <span key={s} style={{ display: "contents" }}>
                  <span>{s}</span>{i < a.length - 1 && "→"}
                </span>
              ))}
            </div>
          </aside>

          <form className="login-form" onSubmit={submit}>
            <h1>Welcome back</h1>
            <p className="sub" style={{ marginBottom: 26 }}>Log in to your hacktor workspace.</p>

            {hasUsers === false ? (
              <div className="callout">
                <div style={{ fontWeight: 600, marginBottom: 6 }}>No account yet</div>
                <p className="sub" style={{ margin: 0 }}>Accounts are created on the server only. Run this in the project folder, then reload:</p>
                <pre style={{ marginTop: 12 }}>./scripts/create-user.sh rayhan</pre>
              </div>
            ) : (
              <div className="stack" style={{ gap: 16 }}>
                <div>
                  <label className="field" htmlFor="u">Username</label>
                  <input id="u" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
                </div>
                <div>
                  <label className="field" htmlFor="p">Password</label>
                  <div className="pw-field">
                    <input id="p" type={show ? "text" : "password"} autoComplete="current-password" value={password}
                      onChange={(e) => setPassword(e.target.value)} required />
                    <button type="button" onClick={() => setShow((v) => !v)} aria-label={show ? "Hide password" : "Show password"}>
                      {show ? "Hide" : "Show"}
                    </button>
                  </div>
                </div>
                {err && <div className="tag bad" style={{ whiteSpace: "normal", padding: 11, lineHeight: 1.4 }}>{err}</div>}
                <button className="btn solid" disabled={busy || !username || !password}
                  style={{ justifyContent: "center", padding: 12, fontSize: 15, marginTop: 4 }}>
                  {busy ? "Logging in…" : "Log in"}
                </button>
                <p className="hint" style={{ margin: 0, textAlign: "center" }}>Forgot your password? Reset it on the server with <code>create-user.sh rayhan --passwd</code>.</p>
              </div>
            )}
          </form>
        </div>
        <div className="login-foot">
          <b>hacktor</b> · vulnerability research · by <span className="by">hanz0x17</span>
        </div>
      </div>
    </div>
  );
}
