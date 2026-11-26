"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { IconSearch } from "@/components/icons";
import { EngineTags, Empty, ExploitTag, PatchTag, Pager, PRIV, repoName, Risk, sevOf, StatusTag } from "@/components/ui";
import { ago, type FindingPage, type FindingRow, type FindingStats, useDebounced, usePoll } from "@/lib/api";

const VIEWS: Record<string, (f: FindingRow) => boolean> = {
  Open: (f) => !["candidate", "screened_out", "duplicate", "not_reproduced", "ai_refuted"].includes(f.status),
  Reproduced: (f) => f.status === "reproduced",
  "Needs review": (f) => ["reproduced", "ai_confirmed", "kept", "kept_static"].includes(f.status) && f.review_status === "unreviewed",
  Everything: (f) => f.status !== "candidate",
};

const VIEW_KEY: Record<string, keyof FindingPage["counts"]> = { Open: "open", Reproduced: "reproduced", "Needs review": "review", Everything: "all" };

const SEV_ORDER = { critical: 0, high: 1, medium: 2, low: 3, info: 4, none: 5 };

/** Either `rows` (filtered and paged in the browser: one audit's findings) or `server`
 *  (search, filters, sort and paging done by /api/findings: every audit). */
export default function VulnTable({ rows: given, server = false, showRepo = true, initialView = "Open", onStats, onError }: {
  rows?: FindingRow[]; server?: boolean; showRepo?: boolean; initialView?: string;
  onStats?: (s: FindingStats | null) => void; onError?: (e: string | null) => void;
}) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [view, setView] = useState(initialView);
  const [minCvss, setMinCvss] = useState(0);
  const [patched, setPatched] = useState(false);
  const [both, setBoth] = useState(false);
  const [sort, setSort] = useState<"risk" | "recent">("risk");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const dq = useDebounced(q);
  const qs = new URLSearchParams({
    q: dq, view: VIEW_KEY[view], min_cvss: String(minCvss), patched: String(patched), both: String(both), sort,
    page: String(page), page_size: String(pageSize),
  });
  const remote = usePoll<FindingPage>(server ? `/findings?${qs}` : null, 6000);
  useEffect(() => { onStats?.(remote.data?.stats ?? null); }, [remote.data, onStats]);
  useEffect(() => { onError?.(remote.error); }, [remote.error, onError]);
  const rows = useMemo(() => given ?? [], [given]);
  const reset = <T,>(fn: (v: T) => void) => (v: T) => { fn(v); setPage(1); };

  const local = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const out = rows.filter((f) =>
      VIEWS[view](f) &&
      (f.cvss ?? 0) >= minCvss &&
      (!patched || f.patch_status === "verified") &&
      (!both || (f.found_by ?? "").includes("+")) &&
      (!needle || [f.title, f.file, f.function, f.bug_class, f.repo_url].some((x) => x?.toLowerCase().includes(needle))),
    );
    return out.sort((a, b) =>
      sort === "recent"
        ? b.created_at - a.created_at
        : SEV_ORDER[sevOf(a.cvss, a.severity)] - SEV_ORDER[sevOf(b.cvss, b.severity)] || (b.cvss ?? 0) - (a.cvss ?? 0),
    );
  }, [rows, q, view, minCvss, patched, both, sort]);
  const total = server ? remote.data?.total ?? 0 : local.length;
  const cur = server ? page : Math.min(page, Math.max(1, Math.ceil(total / pageSize)));  // rows can shrink under a page
  const shown = server ? remote.data?.items ?? [] : local.slice((cur - 1) * pageSize, cur * pageSize);
  const count = (v: string) => (server ? remote.data?.counts[VIEW_KEY[v]] : rows.filter(VIEWS[v]).length);
  const anyRows = server ? (remote.data?.stats.total ?? 0) > 0 : rows.length > 0;

  const filtered = q || minCvss > 0 || patched || both;

  return (
    <>
      <div className="filters">
        <div className="search">
          <IconSearch size={15} />
          <input placeholder="Search title, file, function, repository…" value={q} onChange={(e) => reset(setQ)(e.target.value)} aria-label="Search vulnerabilities" />
        </div>
        <div className="seg" role="tablist">
          {Object.keys(VIEWS).map((v) => (
            <button key={v} className={view === v ? "on" : ""} onClick={() => reset(setView)(v)} role="tab" aria-selected={view === v}>
              {v} <span className="muted">{count(v) ?? "…"}</span>
            </button>
          ))}
        </div>
        <label className="range">
          CVSS ≥ <b className="mono" style={{ minWidth: 26 }}>{minCvss.toFixed(1)}</b>
          <input type="range" min={0} max={10} step={0.5} value={minCvss} onChange={(e) => reset(setMinCvss)(+e.target.value)} />
        </label>
        <label className="chk"><input type="checkbox" checked={patched} onChange={(e) => reset(setPatched)(e.target.checked)} />Patch available</label>
        <label className="chk"><input type="checkbox" checked={both} onChange={(e) => reset(setBoth)(e.target.checked)} />Both engines</label>
        <div className="row" style={{ marginLeft: "auto" }}>
          <select value={sort} onChange={(e) => reset(setSort)(e.target.value as "risk" | "recent")} style={{ width: "auto", padding: "6px 10px" }} aria-label="Sort">
            <option value="risk">Highest risk</option>
            <option value="recent">Most recent</option>
          </select>
          {filtered && (
            <button className="btn ghost sm" onClick={() => { setQ(""); setMinCvss(0); setPatched(false); setBoth(false); setPage(1); }}>Clear filters</button>
          )}
        </div>
      </div>
      {server && !remote.data ? <div className="empty">{remote.error ? `Backend unreachable: ${remote.error}` : "Loading…"}</div> : !shown.length ? (
        <Empty title={anyRows ? "No vulnerabilities match these filters" : "No vulnerabilities yet"}>
          {anyRows ? "Try clearing filters or switching to Everything." : "Findings that survive screening appear here."}
        </Empty>
      ) : (
        <div className="table-wrap">
          <table className="vt">
            <thead>
              <tr>
                <th>Affected component · Vulnerability</th>
                <th style={{ width: 190 }}>Risk</th>
                <th style={{ width: 210 }}>Status</th>
                <th style={{ width: 110 }}>Found</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((f) => (
                <tr key={f.id} className="click" onClick={() => router.push(`/findings/${f.id}`)}>
                  <td style={{ minWidth: 340 }}>
                    <div className="vuln-comp">
                      {showRepo && <span className="repo">{repoName(f.repo_url)}</span>}
                      <span className="mono">{f.file}{f.line ? `:${f.line}` : ""}</span>
                    </div>
                    <div className="vuln-title">{f.title}</div>
                    <div className="vuln-tags">
                      <span className="tag">{f.bug_class}</span>
                      {f.privilege && <span className="tag">{PRIV[f.privilege] ?? f.privilege}</span>}
                      {f.validation_mode === "kernel-vm" && <span className="tag">KASAN VM</span>}
                      <EngineTags s={f.found_by} />
                    </div>
                  </td>
                  <td><Risk cvss={f.cvss} severity={f.severity} /></td>
                  <td>
                    <div className="row" style={{ gap: 6 }}>
                      <StatusTag s={f.status} />
                      <ExploitTag e={f.exploitability} />
                      {f.status === "reproduced" && <PatchTag s={f.patch_status} />}
                    </div>
                  </td>
                  <td className="sub found">{ago(f.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > 0 && (
        <Pager page={cur} pageSize={pageSize} total={total} onPage={setPage} onPageSize={reset(setPageSize)} />
      )}
    </>
  );
}
