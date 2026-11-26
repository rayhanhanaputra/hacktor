"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { IconGit, IconPlus } from "@/components/icons";
import { Empty, repoName, RunTag } from "@/components/ui";
import { ago, dur, type Run, usd, usePoll } from "@/lib/api";

export default function AuditsView() {
  const router = useRouter();
  const { data, error } = usePoll<Run[]>("/runs", 4000);
  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h1>Audits</h1>
          <div className="lede">Each audit runs the full funnel (scout → analyst → screen → PoC → patch) on one repository.</div>
        </div>
        <Link href="/audits/new" className="btn solid"><IconPlus size={15} />New audit</Link>
      </div>
      <div className="card">
        {error && !data && <div className="empty">Backend unreachable: {error}</div>}
        {data && !data.length && (
          <Empty title="No audits yet"><div style={{ marginTop: 12 }}><Link href="/audits/new" className="btn solid">Start your first audit</Link></div></Empty>
        )}
        {!!data?.length && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Repository</th><th>Status</th><th>Engines</th><th>Findings</th><th>Reproduced</th><th>Cost</th><th>Duration</th><th>Started</th></tr>
              </thead>
              <tbody>
                {data.map((r) => (
                  <tr key={r.id} className="click" onClick={() => router.push(`/runs/${r.id}`)}>
                    <td style={{ minWidth: 260 }}>
                      <div className="row" style={{ gap: 10, flexWrap: "nowrap" }}>
                        <span className="muted"><IconGit size={18} /></span>
                        <div>
                          <div className="vuln-title">{repoName(r.repo_url)}</div>
                          <div className="sub mono">#{r.id}{r.commit_sha ? ` · ${r.commit_sha.slice(0, 7)}` : ""}</div>
                        </div>
                      </div>
                    </td>
                    <td><RunTag s={r.status} />{r.status === "running" && <div className="sub" style={{ marginTop: 4 }}>{r.stage}</div>}</td>
                    <td><span className="tag outline">{r.preset}</span></td>
                    <td className="mono">{r.findings}</td>
                    <td className="mono" style={{ fontWeight: 600 }}>{r.reproduced}</td>
                    <td className="mono">{usd(r.cost_usd)}</td>
                    <td className="sub">{dur(r.created_at, r.finished_at)}</td>
                    <td className="sub">{ago(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
