"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { IconPlus } from "@/components/icons";
import Setup from "@/components/Setup";
import { Empty, EngineTags, repoName, Risk, RunTag, StatusTag } from "@/components/ui";
import { ago, type FindingRow, type Run, type Stats, usd, usePoll } from "@/lib/api";

const SEVS = [
  ["critical", "Critical", "var(--sev-critical)"],
  ["high", "High", "var(--sev-high)"],
  ["medium", "Medium", "var(--sev-medium)"],
  ["low", "Low", "#7a7d85"],
] as const;

export default function OverviewView() {
  const router = useRouter();
  const stats = usePoll<Stats>("/stats", 5000).data;
  const vulns = usePoll<FindingRow[]>("/findings", 8000).data;
  const runs = usePoll<Run[]>("/runs", 5000).data;
  const top = (vulns ?? [])
    .filter((f) => ["reproduced", "ai_confirmed", "kept", "kept_static"].includes(f.status))
    .sort((a, b) => (b.cvss ?? 0) - (a.cvss ?? 0))
    .slice(0, 6);
  const sevMax = Math.max(1, ...SEVS.map(([k]) => stats?.by_severity[k] ?? 0));

  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h1>Dashboard</h1>
          <div className="lede">Vulnerability research across every open-source repository you audit.</div>
        </div>
        <Link href="/audits/new" className="btn solid"><IconPlus size={15} />New audit</Link>
      </div>

      {runs && <Setup compact hasAudits={runs.length > 0} />}

      <div className="stats">
        <Stat k="Open vulnerabilities" v={stats?.open} s="survived cross-engine screening" />
        <Stat k="Reproduced" v={stats?.reproduced} s="crash-confirmed, unique" dot="var(--sev-critical)" />
        <Stat k="Patch verified" v={stats?.patched} s="PoC no longer crashes" dot="var(--good)" />
        <Stat k="Needs review" v={stats?.needs_review} s="awaiting a human" dot="var(--sev-medium)" />
        <Stat k="Reported upstream" v={stats?.reported} s={`${stats?.repos ?? 0} ${stats?.repos === 1 ? "repository" : "repositories"}`} />
        <Stat k="Total spend" v={stats ? usd(stats.cost_usd) : undefined} s={`${stats?.audits ?? 0} ${stats?.audits === 1 ? "audit" : "audits"}`} />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head">
            <h2>Highest-risk open vulnerabilities</h2>
            <Link href="/vulnerabilities" className="link sub">View all →</Link>
          </div>
          {!vulns ? <div className="empty">Loading…</div> : !top.length ? (
            <Empty title="No open vulnerabilities">Start an audit and findings that survive screening will show up here.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <tbody>
                  {top.map((f) => (
                    <tr key={f.id} className="click" onClick={() => router.push(`/findings/${f.id}`)}>
                      <td>
                        <div className="vuln-comp"><span className="repo">{repoName(f.repo_url)}</span><span className="mono">{f.file}</span></div>
                        <div className="vuln-title">{f.title}</div>
                        <div className="vuln-tags"><StatusTag s={f.status} /><EngineTags s={f.found_by} /></div>
                      </td>
                      <td style={{ width: 180 }}><Risk cvss={f.cvss} severity={f.severity} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head"><h2>By severity</h2><span className="meta">open + validated</span></div>
            <div className="card-body">
              {SEVS.map(([k, label, c]) => {
                const n = stats?.by_severity[k] ?? 0;
                return (
                  <div className="hbar" key={k}>
                    <span>{label}</span>
                    <div className="track"><div className="fill" style={{ width: `${(100 * n) / sevMax}%`, background: c, minWidth: n ? 4 : 0 }} /></div>
                    <span className="val">{n}</span>
                  </div>
                );
              })}
            </div>
          </div>
          <div className="card">
            <div className="card-head">
              <h2>Recent audits</h2>
              <Link href="/audits" className="link sub">All audits →</Link>
            </div>
            {!runs?.length ? <Empty title="No audits yet" /> : (
              <table>
                <tbody>
                  {runs.slice(0, 5).map((r) => (
                    <tr key={r.id} className="click" onClick={() => router.push(`/runs/${r.id}`)}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{repoName(r.repo_url)}</div>
                        <div className="sub">{ago(r.created_at)} · {r.reproduced} reproduced</div>
                      </td>
                      <td style={{ textAlign: "right" }}><RunTag s={r.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Stat({ k, v, s, dot }: { k: string; v: React.ReactNode; s?: string; dot?: string }) {
  return (
    <div className="stat">
      <div className="k">{dot && <span className="led" style={{ background: dot }} />}{k}</div>
      <div className="v">{v ?? "–"}</div>
      {s && <div className="s">{s}</div>}
    </div>
  );
}

export { Stat };
