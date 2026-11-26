"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { IconGit, IconPlus, IconSearch, IconTrash } from "@/components/icons";
import { Empty, Pager, repoName, RunTag } from "@/components/ui";
import { ago, api, dur, type RunPage, usd, useDebounced, usePoll } from "@/lib/api";

const STATUSES: [keyof RunPage["counts"], string][] = [
  ["all", "All"], ["active", "Running / queued"], ["done", "Done"], ["failed", "Failed"], ["cancelled", "Cancelled"],
];
const busyStatus = (s: string) => s === "running" || s === "queued";

export default function AuditsView() {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<keyof RunPage["counts"]>("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [nonce, setNonce] = useState(0);
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const dq = useDebounced(q);
  const qs = new URLSearchParams({ q: dq, status, page: String(page), page_size: String(pageSize), _: String(nonce) });
  const { data, error } = usePoll<RunPage>(`/runs?${qs}`, 4000);
  const items = data?.items ?? [];
  const deletable = items.filter((r) => !busyStatus(r.status));
  const allOnPage = deletable.length > 0 && deletable.every((r) => sel.has(r.id));
  const filtered = !!dq || status !== "all";

  const reset = (fn: () => void) => { fn(); setPage(1); setSel(new Set()); };
  const toggle = (id: number) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  async function remove(ids: number[]) {
    if (!ids.length) return;
    if (!confirm(`Delete ${ids.length === 1 ? `audit #${ids[0]}` : `${ids.length} audits`} with all findings, PoCs and logs? This cannot be undone.`)) return;
    setDeleting(true); setMsg(null);
    try {
      const r = await api<{ deleted: number[]; skipped: number[] }>("/runs/delete", { method: "POST", body: JSON.stringify({ ids }) });
      setMsg({ ok: true, t: `Deleted ${r.deleted.length} audit${r.deleted.length === 1 ? "" : "s"}.${r.skipped.length ? ` Skipped ${r.skipped.length} still running or queued (cancel them first).` : ""}` });
      setSel(new Set());
      if (items.length === r.deleted.length && page > 1) setPage(page - 1);
      setNonce((n) => n + 1);
    } catch (e) {
      setMsg({ ok: false, t: (e as Error).message });
    }
    setDeleting(false);
  }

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
        {data && data.counts.all > 0 && (
          <div className="filters">
            <div className="search">
              <IconSearch size={15} />
              <input placeholder="Search repository, commit or #id…" value={q} onChange={(e) => reset(() => setQ(e.target.value))} aria-label="Search audits" />
            </div>
            <div className="seg" role="tablist">
              {STATUSES.map(([k, l]) => (
                <button key={k} className={status === k ? "on" : ""} role="tab" aria-selected={status === k} onClick={() => reset(() => setStatus(k))}>
                  {l} <span className="muted">{data.counts[k]}</span>
                </button>
              ))}
            </div>
            {filtered && <button className="btn ghost sm" onClick={() => reset(() => { setQ(""); setStatus("all"); })}>Clear filters</button>}
          </div>
        )}
        {sel.size > 0 && (
          <div className="bulkbar">
            <b>{sel.size} selected</b>
            <button className="btn danger sm" disabled={deleting} onClick={() => remove([...sel])}><IconTrash size={14} />{deleting ? "Deleting…" : "Delete selected"}</button>
            <button className="btn ghost sm" onClick={() => setSel(new Set())}>Clear selection</button>
          </div>
        )}
        {msg && <div className={`callout ${msg.ok ? "" : "warn"}`} style={{ margin: "12px 22px" }}>{msg.t}</div>}
        {error && !data && <div className="empty">Backend unreachable: {error}</div>}
        {data && data.counts.all === 0 && (
          <Empty title="No audits yet"><div style={{ marginTop: 12 }}><Link href="/audits/new" className="btn solid">Start your first audit</Link></div></Empty>
        )}
        {data && data.counts.all > 0 && !items.length && <Empty title="No audits match these filters">Try another search or clear the filters.</Empty>}
        {!!items.length && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style={{ width: 36 }}>
                    <input type="checkbox" aria-label="Select all on this page" checked={allOnPage} disabled={!deletable.length}
                      onChange={(e) => setSel((s) => { const n = new Set(s); deletable.forEach((r) => (e.target.checked ? n.add(r.id) : n.delete(r.id))); return n; })} />
                  </th>
                  <th>Repository</th><th>Status</th><th>Engines</th><th>Findings</th><th>Reproduced</th><th>Cost</th><th>Duration</th><th>Started</th><th style={{ width: 44 }} />
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id} className="click" onClick={() => router.push(`/runs/${r.id}`)}>
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`Select audit #${r.id}`} checked={sel.has(r.id)} disabled={busyStatus(r.status)}
                        title={busyStatus(r.status) ? "Cancel the audit before deleting it" : undefined} onChange={() => toggle(r.id)} />
                    </td>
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
                    <td onClick={(e) => e.stopPropagation()}>
                      <button className="btn ghost sm danger" aria-label={`Delete audit #${r.id}`} disabled={deleting || busyStatus(r.status)}
                        title={busyStatus(r.status) ? "Cancel the audit before deleting it" : "Delete audit"} onClick={() => remove([r.id])}>
                        <IconTrash size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && data.total > 0 && (
          <Pager page={page} pageSize={pageSize} total={data.total} onPage={(p) => { setPage(p); setSel(new Set()); }}
            onPageSize={(n) => reset(() => setPageSize(n))} />
        )}
      </div>
    </div>
  );
}
