"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { IconBug, IconHome, IconPlus, IconScan, IconSettings } from "@/components/icons";
import { Logo, LogoMark } from "@/components/Logo";
import { api, type Health, type Stats, usePoll } from "@/lib/api";

const NAV = [
  { href: "/", label: "Dashboard", icon: IconHome, match: (p: string) => p === "/" },
  { href: "/vulnerabilities", label: "Vulnerabilities", icon: IconBug, match: (p: string) => p.startsWith("/vulnerabilities") || p.startsWith("/findings") },
  { href: "/audits", label: "Audits", icon: IconScan, match: (p: string) => (p.startsWith("/audits") && p !== "/audits/new") || p.startsWith("/runs") },
  { href: "/settings", label: "Settings", icon: IconSettings, match: (p: string) => p.startsWith("/settings") },
];

export default function Sidebar() {
  const path = usePathname();
  const health = usePoll<Health>("/health", 15000).data;
  const stats = usePoll<Stats>("/stats", 8000).data;
  const me = usePoll<{ user: { username: string } }>("/auth/me", 60000).data?.user;
  const logout = async () => {
    await api("/auth/logout", { method: "POST", noRedirect: true }).catch(() => {});
    // full reload on purpose: drops all in-memory data from the previous session
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  };
  const sandbox = !!health && health.docker.ok && health.docker.image_built;
  const sys: [string, "ok" | "bad" | "warn" | "off", string][] = [
    ["Claude Code", !health ? "off" : health.engines.claude ? "ok" : "bad", !health ? "…" : health.engines.claude ? "ready" : "not found"],
    ["Codex", !health ? "off" : health.engines.codex ? "ok" : "bad", !health ? "…" : health.engines.codex ? "ready" : "not found"],
    ["Sandbox", !health ? "off" : sandbox ? "ok" : "warn", !health ? "…" : sandbox ? "ready" : health.docker.ok ? "image not built" : "no docker"],
  ];
  return (
    <>
      <aside className="side">
        <Link href="/" className="side-brand" aria-label="hacktor home"><Logo size={30} /></Link>
        <div className="side-cta"><Link href="/audits/new"><IconPlus size={16} />New audit</Link></div>
        <nav className="side-nav">
          {NAV.map(({ href, label, icon: Icon, match }) => (
            <Link key={href} href={href} className={match(path) ? "on" : ""}>
              <Icon size={19} />
              {label}
              {href === "/vulnerabilities" && stats?.needs_review ? <span className="count" title="need review">{stats.needs_review}</span> : null}
              {href === "/audits" && (stats?.running || stats?.queued) ? (
                <span className="count ok" title="running / queued">{stats.running + stats.queued}</span>
              ) : null}
            </Link>
          ))}
        </nav>
        <div className="side-foot">
          <div className="side-label">System</div>
          {sys.map(([k, st, v]) => (
            <Link href="/settings" className="sys" key={k} title={k === "Sandbox" ? health?.docker.info : undefined}>
              <span><span className={`led ${st}`} />{k}</span>
              <span>{v}</span>
            </Link>
          ))}
          {me && (
            <div className="side-user">
              <span className="avatar" aria-hidden="true">{me.username[0]?.toUpperCase()}</span>
              <div style={{ minWidth: 0, flex: 1 }}>
                <div className="name">{me.username}</div>
                <Link href="/settings?tab=Account" className="role">Account</Link>
              </div>
              <button className="btn ghost sm" onClick={logout} title="Log out">Log out</button>
            </div>
          )}
        </div>
      </aside>
      <div className="mobile-bar">
        <Link href="/"><LogoMark size={26} /></Link>
        <nav>
          {NAV.map(({ href, label, match }) => (
            <Link key={href} href={href} className={match(path) ? "on" : ""}>{label}</Link>
          ))}
          <Link href="/audits/new">+ New</Link>
          <button className="linkbtn" onClick={logout}>Log out</button>
        </nav>
      </div>
    </>
  );
}
