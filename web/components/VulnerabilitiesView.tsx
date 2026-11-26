"use client";

import ExportButtons from "@/components/ExportButtons";
import { Stat } from "@/components/OverviewView";
import VulnTable from "@/components/VulnTable";
import { type FindingRow, usePoll } from "@/lib/api";

export default function VulnerabilitiesView() {
  const { data, error } = usePoll<FindingRow[]>("/findings", 6000);
  const rows = data ?? [];
  const n = (p: (f: FindingRow) => boolean) => rows.filter(p).length;
  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h1>Vulnerabilities</h1>
          <div className="lede">Every finding that survived cross-engine screening, across all audited repositories.</div>
        </div>
        <ExportButtons />
      </div>
      <div className="stats">
        <Stat k="Total" v={data ? rows.length : undefined} s="screened in" />
        <Stat k="Reproduced" v={data ? n((f) => f.status === "reproduced") : undefined} s="sanitizer-confirmed" dot="var(--sev-critical)" />
        <Stat k="Patch available" v={data ? n((f) => f.patch_status === "verified") : undefined} s="verified against PoC" dot="var(--good)" />
        <Stat k="No patch yet" v={data ? n((f) => f.status === "reproduced" && f.patch_status !== "verified") : undefined} s="reproduced, unfixed" />
        <Stat k="In triage" v={data ? n((f) => f.status === "kept" || f.status === "kept_static") : undefined} s="awaiting PoC / manual" dot="var(--sev-medium)" />
        <Stat k="Found by both" v={data ? n((f) => (f.found_by ?? "").includes("+")) : undefined} s="claude + codex agree" />
      </div>
      <div className="card">
        {error && !data ? <div className="empty">Backend unreachable: {error}</div> : <VulnTable rows={rows} />}
      </div>
    </div>
  );
}
