"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { IconBug, IconHome, IconLogout, IconMenu, IconPlus, IconScan, IconSettings, IconTarget } from "@/components/icons";
import { LogoMark } from "@/components/Logo";
import { api, type Stats, usePoll } from "@/lib/api";

const NAV = [
  { href: "/", label: "Dashboard", icon: IconHome, match: (p: string) => p === "/" },
  { href: "/vulnerabilities", label: "Vulnerabilities", icon: IconBug, match: (p: string) => p.startsWith("/vulnerabilities") || p.startsWith("/findings") },
  { href: "/audits", label: "Audits", icon: IconScan, match: (p: string) => (p.startsWith("/audits") && p !== "/audits/new") || p.startsWith("/runs") },
  { href: "/benchmarks", label: "Benchmarks", icon: IconTarget, match: (p: string) => p.startsWith("/benchmarks") },
  { href: "/settings", label: "Settings", icon: IconSettings, match: (p: string) => p.startsWith("/settings") },
];

const KEY = "hacktor.sidebar.collapsed";

export default function Sidebar() {
  const path = usePathname();
  const stats = usePoll<Stats>("/stats", 8000).data;
  const me = usePoll<{ user: { username: string } }>("/auth/me", 60000).data?.user;
  const [collapsed, setCollapsed] = useState(false); // desktop rail
  const [open, setOpen] = useState(false);           // mobile drawer
  const [openedAt, setOpenedAt] = useState(path);    // drawer closes when the route changes

  // restore the remembered desktop preference after mount (keeps SSR markup stable)
  useEffect(() => {
    try {
      if (localStorage.getItem(KEY) === "1") setCollapsed(true); // eslint-disable-line react-hooks/set-state-in-effect
    } catch {}
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const drawerOpen = open && openedAt === path;
  const openDrawer = () => { setOpenedAt(path); setOpen(true); };

  const toggleRail = () => {
    setCollapsed((c) => {
      try { localStorage.setItem(KEY, c ? "0" : "1"); } catch {}
      return !c;
    });
  };
  // the same hamburger closes the drawer on mobile and collapses the rail on desktop
  const onBurger = () => (window.matchMedia("(max-width: 860px)").matches ? setOpen(false) : toggleRail());

  const logout = async () => {
    await api("/auth/logout", { method: "POST", noRedirect: true }).catch(() => {});
    // full reload on purpose: drops all in-memory data from the previous session
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  };

  const badge = (href: string) =>
    href === "/vulnerabilities" && stats?.needs_review ? <span className="count" title={`${stats.needs_review} need review`}>{stats.needs_review}</span>
      : href === "/audits" && (stats?.running || stats?.queued) ? <span className="count ok" title="running / queued">{stats.running + stats.queued}</span>
        : null;

  return (
    <>
      <div className="mobile-bar">
        <button className="burger" onClick={openDrawer} aria-label="Open menu" aria-expanded={drawerOpen}><IconMenu size={20} /></button>
        <Link href="/" className="row" style={{ gap: 9, fontWeight: 700, fontSize: 17 }}><LogoMark size={24} />hacktor</Link>
      </div>
      <div className={`backdrop ${drawerOpen ? "open" : ""}`} onClick={() => setOpen(false)} aria-hidden="true" />

      <aside className={`side ${collapsed ? "collapsed" : ""} ${drawerOpen ? "open" : ""}`} aria-label="Main navigation">
        <div className="side-top">
          <Link href="/" className="side-brand" aria-label="hacktor home" title="hacktor">
            <span style={{ display: "inline-flex", alignItems: "center", gap: 10 }}>
              <LogoMark size={28} />
              <span className="word" style={{ fontWeight: 700, fontSize: 21, letterSpacing: "-0.03em" }}>hacktor</span>
            </span>
          </Link>
          <button className="burger" onClick={onBurger} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand" : "Collapse"}>
            <IconMenu size={20} />
          </button>
        </div>

        <div className="side-cta">
          <Link href="/audits/new" title="New audit"><IconPlus size={16} /><span className="label">New audit</span></Link>
        </div>

        <nav className="side-nav">
          {NAV.map(({ href, label, icon: Icon, match }) => (
            <Link key={href} href={href} className={match(path) ? "on" : ""} title={collapsed ? label : undefined} aria-current={match(path) ? "page" : undefined}>
              <Icon size={19} />
              <span className="label">{label}</span>
              {badge(href)}
            </Link>
          ))}
        </nav>

        {me && (
          <div className="side-foot">
            <div className="side-user">
              <Link href="/settings?tab=Account" className="avatar" title={`${me.username} · account`}>{me.username[0]?.toUpperCase()}</Link>
              <div className="who">
                <div className="name">{me.username}</div>
                <Link href="/settings?tab=Account" className="role">Account</Link>
              </div>
              <button className="burger" onClick={logout} title="Log out" aria-label="Log out"><IconLogout size={18} /></button>
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
