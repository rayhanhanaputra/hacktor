"use client";

import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { IconSearch } from "@/components/icons";
import { EngineTags, Empty, ExploitTag, PatchTag, PRIV, repoName, Risk, sevOf, StatusTag } from "@/components/ui";
import { ago, type FindingRow } from "@/lib/api";

const VIEWS: Record<string, (f: FindingRow) => boolean> = {
  Open: (f) => !["candidate", "screened_out", "duplicate", "not_reproduced"].includes(f.status),
  Reproduced: (f) => f.status === "reproduced",
  "Needs review": (f) => ["reproduced", "kept", "kept_static"].includes(f.status) && f.review_status === "unreviewed",
  Everything: (f) => f.status !== "candidate",
};

const SEV_ORDER = { critical: 0, high: 1, medium: 2, low: 3, info: 4, none: 5 };

export default function VulnTable({ rows, showRepo = true, initialView = "Open" }: { rows: FindingRow[]; showRepo?: boolean; initialView?: string }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [view, setView] = useState(initialView);
  const [minCvss, setMinCvss] = useState(0);
  const [patched, setPatched] = useState(false);
  const [both, setBoth] = useState(false);
  const [sort, setSort] = useState<"risk" | "recent">("risk");

  const shown = useMemo(() => {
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

  const filtered = q || minCvss > 0 || patched || both;

  return (
    <>
      <div className="filters">
        <div className="search">
          <IconSearch size={15} />
          <input placeholder="Search title, file, function, repository…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search vulnerabilities" />
        </div>
        <div className="seg" role="tablist">
          {Object.keys(VIEWS).map((v) => (
            <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)} role="tab" aria-selected={view === v}>
              {v} <span className="muted">{rows.filter(VIEWS[v]).length}</span>
            </button>
          ))}
        </div>
        <label className="range">
          CVSS ≥ <b className="mono" style={{ minWidth: 26 }}>{minCvss.toFixed(1)}</b>
          <input type="range" min={0} max={10} step={0.5} value={minCvss} onChange={(e) => setMinCvss(+e.target.value)} />
        </label>
        <label className="chk"><input type="checkbox" checked={patched} onChange={(e) => setPatched(e.target.checked)} />Patch available</label>
        <label className="chk"><input type="checkbox" checked={both} onChange={(e) => setBoth(e.target.checked)} />Both engines</label>
        <div className="row" style={{ marginLeft: "auto" }}>
          <select value={sort} onChange={(e) => setSort(e.target.value as "risk" | "recent")} style={{ width: "auto", padding: "6px 10px" }} aria-label="Sort">
            <option value="risk">Highest risk</option>
            <option value="recent">Most recent</option>
          </select>
          {filtered && (
            <button className="btn ghost sm" onClick={() => { setQ(""); setMinCvss(0); setPatched(false); setBoth(false); }}>Clear filters</button>
          )}
        </div>
      </div>
      {!shown.length ? (
        <Empty title={rows.length ? "No vulnerabilities match these filters" : "No vulnerabilities yet"}>
          {rows.length ? "Try clearing filters or switching to Everything." : "Findings that survive screening appear here."}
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
    </>
  );
}
