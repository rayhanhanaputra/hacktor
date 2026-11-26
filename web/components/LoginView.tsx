"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Logo } from "@/components/Logo";
import { api } from "@/lib/api";

/** Only allow same-site relative redirects after login. */
function safeNext(n: string | null) {
  return n && n.startsWith("/") && !n.startsWith("//") && !n.startsWith("/login") ? n : "/";
}

export default function LoginView() {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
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
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 16 }}>
      <form onSubmit={submit} style={{ width: "100%", maxWidth: 380 }}>
        <div style={{ marginBottom: 34 }}><Logo size={34} /></div>
        <h1 style={{ fontSize: 30, fontWeight: 500, marginBottom: 6 }}>Log in</h1>
        <p className="sub" style={{ marginBottom: 26 }}>Vulnerability research for open-source repositories.</p>

        {hasUsers === false ? (
          <div className="card card-body">
            <div style={{ fontWeight: 600, marginBottom: 6 }}>No account yet</div>
            <p className="sub" style={{ margin: 0 }}>
              Accounts are created on the server only. Run this in the project folder, then reload:
            </p>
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
              <input id="p" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </div>
            {err && <div className="tag bad" style={{ whiteSpace: "normal", padding: 11, lineHeight: 1.4 }}>{err}</div>}
            <button className="btn solid" disabled={busy || !username || !password} style={{ justifyContent: "center", padding: 12, fontSize: 15, marginTop: 4 }}>
              {busy ? "Logging in…" : "Log in"}
            </button>
          </div>
        )}
      </form>
    </div>
  );
}
