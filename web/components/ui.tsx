import { IconCheck, IconX } from "@/components/icons";

export type Sev = "critical" | "high" | "medium" | "low" | "info" | "none";

export function sevOf(cvss: number | null | undefined, severity?: string | null): Sev {
  if (cvss != null && cvss > 0) return cvss >= 9 ? "critical" : cvss >= 7 ? "high" : cvss >= 4 ? "medium" : "low";
  if (severity && ["critical", "high", "medium", "low", "info"].includes(severity)) return severity as Sev;
  return "none";
}

const PRIO: Record<Sev, string> = {
  critical: "Critical priority", high: "High priority", medium: "Medium priority",
  low: "Low priority", info: "Informational", none: "Unrated",
};

/** Colored CVSS box + text priority label: severity is never color-alone. */
export function Risk({ cvss, severity, size }: { cvss: number | null; severity: string | null; size?: "lg" }) {
  const s = sevOf(cvss, severity);
  const shown = cvss != null && cvss > 0 ? cvss.toFixed(1) : severity ? severity.slice(0, 4).toUpperCase() : "–";
  return (
    <div className="risk" style={size === "lg" ? { flexDirection: "column", alignItems: "flex-start", gap: 8 } : undefined}>
      <span className={`score ${s} ${size ?? ""}`} title={cvss ? `CVSS ${cvss.toFixed(1)} (estimated)` : undefined}>{shown}</span>
      <span className={`prio ${s}`}>{PRIO[s]}</span>
    </div>
  );
}

const STATUS: Record<string, { label: string; tone: string }> = {
  candidate: { label: "Candidate", tone: "" },
  screened_out: { label: "Screened out", tone: "" },
  kept_static: { label: "Needs manual validation", tone: "warn" },
  kept: { label: "Awaiting validation", tone: "warn" },
  ai_confirmed: { label: "AI-validated", tone: "bad" },
  ai_refuted: { label: "AI: not exploitable", tone: "" },
  not_reproduced: { label: "Not reproduced", tone: "" },
  reproduced: { label: "Reproduced", tone: "bad" },
  duplicate: { label: "Duplicate", tone: "" },
};

export function StatusTag({ s }: { s: string }) {
  const v = STATUS[s] ?? { label: s, tone: "" };
  return <span className={`tag ${v.tone}`}><span className="dot" />{v.label}</span>;
}

export function PatchTag({ s }: { s: string | null }) {
  if (s === "verified") return <span className="tag good"><IconCheck size={12} />Patch verified</span>;
  if (s === "failed") return <span className="tag bad"><IconX size={12} />Patch rejected</span>;
  return <span className="tag outline">No patch yet</span>;
}

const RUN: Record<string, string> = { queued: "warn", running: "accent", done: "good", failed: "bad", cancelled: "" };
export function RunTag({ s }: { s: string }) {
  return <span className={`tag ${RUN[s] ?? ""}`}><span className="dot" />{s[0].toUpperCase() + s.slice(1)}</span>;
}

const REVIEW: Record<string, { l: string; t: string }> = {
  unreviewed: { l: "Unreviewed", t: "outline" }, confirmed: { l: "Confirmed", t: "bad" },
  rejected: { l: "False positive", t: "" }, reported: { l: "Reported upstream", t: "good" },
};
export function ReviewTag({ s }: { s: string }) {
  const v = REVIEW[s] ?? { l: s, t: "" };
  return <span className={`tag ${v.t}`}>{v.l}</span>;
}

export function EngineTags({ s }: { s: string | null }) {
  if (!s) return null;
  return (
    <>
      {s.split("+").map((e) => (
        <span key={e} className="tag outline" title={`found by ${e}`}>
          <span className="dot" style={{ color: e.startsWith("codex") ? "var(--series-codex)" : "var(--series-claude)" }} />
          {e}
        </span>
      ))}
    </>
  );
}

export const PRIV: Record<string, string> = {
  "remote-unauthenticated": "Unauthenticated (remote)",
  "remote-authenticated": "Authenticated (remote)",
  "local-unprivileged": "Local user",
  "local-privileged": "Local privileged",
  physical: "Physical access",
};

export function repoName(url: string) {
  return url.replace("https://github.com/", "");
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return <div className="empty"><b>{title}</b>{children}</div>;
}

const EXPLOIT: Record<string, { l: string; t: string }> = {
  likely: { l: "Likely exploitable", t: "bad" }, plausible: { l: "Plausibly exploitable", t: "warn" },
  unlikely: { l: "Exploitation unlikely", t: "" }, "not-exploitable": { l: "Not exploitable", t: "" },
};
export function ExploitTag({ e }: { e: string | null | undefined }) {
  if (!e) return null;
  const v = EXPLOIT[e] ?? { l: e, t: "" };
  return <span className={`tag ${v.t}`}>{v.l}</span>;
}

/** "1–25 of 120" + page size + prev/next. `page` is 1-based. */
export function Pager({ page, pageSize, total, onPage, onPageSize }: {
  page: number; pageSize: number; total: number; onPage: (p: number) => void; onPageSize: (n: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total ? (page - 1) * pageSize + 1 : 0;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="pager">
      <span className="sub">{from}–{to} of {total}</span>
      <label className="sub row" style={{ gap: 6 }}>
        Rows
        <select value={pageSize} onChange={(e) => onPageSize(+e.target.value)} style={{ width: "auto", padding: "4px 8px" }} aria-label="Rows per page">
          {[10, 25, 50, 100].map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <div className="row" style={{ gap: 6, marginLeft: "auto" }}>
        <button className="btn sm" disabled={page <= 1} onClick={() => onPage(1)} aria-label="First page">«</button>
        <button className="btn sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>Prev</button>
        <span className="sub mono">{page} / {pages}</span>
        <button className="btn sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
        <button className="btn sm" disabled={page >= pages} onClick={() => onPage(pages)} aria-label="Last page">»</button>
      </div>
    </div>
  );
}
