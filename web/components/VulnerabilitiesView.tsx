"use client";

import { useState } from "react";
import ExportButtons from "@/components/ExportButtons";
import { Stat } from "@/components/OverviewView";
import VulnTable from "@/components/VulnTable";
import type { FindingStats } from "@/lib/api";

export default function VulnerabilitiesView() {
  const [s, setS] = useState<FindingStats | null>(null);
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
        <Stat k="Total" v={s?.total} s="screened in" />
        <Stat k="Reproduced" v={s?.reproduced} s="crash-confirmed in sandbox" dot="var(--sev-critical)" />
        <Stat k="Patch available" v={s?.patched} s="verified against PoC" dot="var(--good)" />
        <Stat k="No patch yet" v={s?.unpatched} s="reproduced, unfixed" />
        <Stat k="In triage" v={s?.triage} s="awaiting PoC / manual" dot="var(--sev-medium)" />
        <Stat k="AI-validated" v={s?.ai_confirmed} s="confirmed by the AI validator" dot="var(--sev-high)" />
        <Stat k="Found by both" v={s?.both} s="claude + codex agree" />
      </div>
      <div className="card">
        <VulnTable server onStats={setS} />
      </div>
    </div>
  );
}
