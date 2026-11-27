"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { IconPlus, IconTrash } from "@/components/icons";
import { Stat } from "@/components/OverviewView";
import { Empty, repoName, RunTag, StatusTag } from "@/components/ui";
import { ago, api, type Bench, type BenchCase, type BenchCaseRef, type BenchOutcome, type Health, usd, usePoll } from "@/lib/api";

const OUTCOME: Record<BenchOutcome, { l: string; tone: string; hint: string }> = {
  proven: { l: "Found + proven", tone: "good", hint: "A finding on the fixed code, reproduced in the sandbox or AI-validated" },
  found: { l: "Found", tone: "good", hint: "A screened-in finding on the fixed code (not proven)" },
  refuted: { l: "Refuted by validator", tone: "warn", hint: "Passed the screener; the AI validator wrongly refuted it" },
  screened_out: { l: "Dropped by screen", tone: "warn", hint: "The analyst found it; the screener wrongly dropped it" },
  wrong_spot: { l: "Wrong spot", tone: "warn", hint: "Findings in the fixed file, but not at the fixed code" },
  not_scouted: { l: "Not scouted", tone: "bad", hint: "The fixed file never became an audit target" },
  missed: { l: "Missed", tone: "bad", hint: "The fixed file was audited; nothing found there" },
  deleted: { l: "Audit deleted", tone: "", hint: "" },
  cancelled: { l: "Cancelled", tone: "", hint: "The audit was cancelled: not counted in recall" },
};
const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);

export function OutcomeTag({ o }: { o: BenchOutcome }) {
  const v = OUTCOME[o];
  return <span className={`tag ${v.tone}`} title={v.hint}><span className="dot" />{v.l}</span>;
}

/** /benchmarks: list + start a new benchmark. */
export default function BenchList() {
  const router = useRouter();
  const { data, error } = usePoll<Bench[]>("/bench", 8000);
  const [creating, setCreating] = useState(false);
  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <h1>Benchmarks</h1>
          <div className="lede">Run hacktor against real, already-fixed CVEs and measure whether it finds them. Each case audits the commit <b>before</b> the fix, without being told about the CVE.</div>
        </div>
        {!creating && <button className="btn solid" onClick={() => setCreating(true)}><IconPlus size={15} />New benchmark</button>}
      </div>
      {creating && <NewBench onCancel={() => setCreating(false)} />}
      <div className="card">
        {error && !data && <div className="empty">Backend unreachable: {error}</div>}
        {data && !data.length && !creating && <Empty title="No benchmarks yet">Start one from the starter suite of 30 recent CVEs.</Empty>}
        {!!data?.length && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Benchmark</th><th>Cases</th><th>Recall</th><th>Proven</th><th>Progress</th><th>Cost</th><th>Started</th></tr></thead>
              <tbody>
                {data.map((b) => (
                  <tr key={b.id} className="click" onClick={() => router.push(`/benchmarks/${b.id}`)}>
                    <td><div className="vuln-title">{b.name}</div><div className="sub">scope: {b.config.scope === "repo" ? "whole repository" : "fixed directories"}{b.config.overrides.preset ? ` · ${String(b.config.overrides.preset)}` : ""}</div></td>
                    <td className="mono">{b.summary.cases}</td>
                    <td className="mono" style={{ fontWeight: 600 }}>{pct(b.summary.recall)}</td>
                    <td className="mono">{pct(b.summary.proven_rate)}</td>
                    <td className="sub">{b.summary.graded}/{b.summary.cases} graded{b.summary.running ? ` · ${b.summary.running} running` : ""}{b.summary.errors ? ` · ${b.summary.errors} errors` : ""}</td>
                    <td className="mono">{usd(b.summary.cost_usd)}</td>
                    <td className="sub">{ago(b.created_at)}</td>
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

function NewBench({ onCancel }: { onCancel: () => void }) {
  const router = useRouter();
  const [suite, setSuite] = useState<BenchCaseRef[]>([]);
  const [suiteName, setSuiteName] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [extra, setExtra] = useState<BenchCaseRef[]>([]);
  const [ref, setRef] = useState("");
  const [scope, setScope] = useState<"fix-dirs" | "repo">("fix-dirs");
  const [presets, setPresets] = useState<string[]>([]);
  const [preset, setPreset] = useState("");
  const [maxTargets, setMaxTargets] = useState(10);
  const [budget, setBudget] = useState(20);
  const [name, setName] = useState(`Benchmark ${new Date().toISOString().slice(0, 10)}`);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<{ name: string; cases: BenchCaseRef[] }>("/bench/starter").then((s) => {
      setSuite(s.cases); setSuiteName(s.name); setSel(new Set(s.cases.map((c) => c.id)));
    }).catch((e) => setErr(e.message));
    api<Health>("/health").then((h) => setPresets(Object.keys(h.presets))).catch(() => {});
  }, []);

  const chosen = [...suite.filter((c) => sel.has(c.id)), ...extra];
  const toggle = (id: string) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  async function addRef() {
    setErr(null);
    try {
      const r = await api<BenchCaseRef[]>("/bench/resolve", { method: "POST", body: JSON.stringify({ ref }) });
      setExtra((x) => [...x, ...r.filter((c) => !x.some((y) => y.fix_commit === c.fix_commit))]);
      setRef("");
    } catch (e) { setErr((e as Error).message); }
  }

  async function start() {
    setBusy(true); setErr(null);
    const overrides: Record<string, unknown> = { max_targets: maxTargets, run_budget_usd: budget };
    if (preset) overrides.preset = preset;
    try {
      const r = await api<{ id: number }>("/bench", { method: "POST", body: JSON.stringify({ name, cases: chosen, scope, overrides }) });
      router.push(`/benchmarks/${r.id}`);
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  }

  return (
    <div className="card">
      <div className="card-head"><h2>New benchmark</h2><span className="meta">{chosen.length} case(s)</span></div>
      <div className="card-body stack" style={{ gap: 16 }}>
        <div className="grid-form">
          <div><label className="field">Name</label><input value={name} onChange={(e) => setName(e.target.value)} /></div>
          <div>
            <label className="field">Scope per case</label>
            <select value={scope} onChange={(e) => setScope(e.target.value as "fix-dirs" | "repo")}>
              <option value="fix-dirs">Directories the fix touched (fast, like a scoped audit)</option>
              <option value="repo">Whole repository (realistic, slower and costlier)</option>
            </select>
          </div>
          <div>
            <label className="field">Engine preset</label>
            <select value={preset} onChange={(e) => setPreset(e.target.value)}>
              <option value="">Settings default (incl. per-stage routing)</option>
              {presets.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </div>
          <div><label className="field">Max targets per case</label><input type="number" min={1} value={maxTargets} onChange={(e) => setMaxTargets(+e.target.value)} /></div>
          <div><label className="field">Budget per case (USD)</label><input type="number" min={1} value={budget} onChange={(e) => setBudget(+e.target.value)} /><div className="hint">Claude spend; Codex counts once its prices are set.</div></div>
        </div>

        <div>
          <label className="field">Add a CVE</label>
          <div className="row">
            <input placeholder="CVE-2026-12345, GHSA-xxxx-xxxx-xxxx or https://github.com/o/r/commit/sha" value={ref} onChange={(e) => setRef(e.target.value)} style={{ flex: "1 1 360px" }} />
            <button className="btn" disabled={ref.trim().length < 3} onClick={addRef}>Add</button>
          </div>
          {!!extra.length && <div className="row" style={{ gap: 6, marginTop: 8 }}>{extra.map((c) => (
            <span key={c.fix_commit} className="tag outline">{c.id} · {repoName(c.repo_url)}
              <button className="btn ghost sm" style={{ padding: "0 4px" }} aria-label={`Remove ${c.id}`} onClick={() => setExtra((x) => x.filter((y) => y !== c))}>×</button></span>
          ))}</div>}
        </div>

        <div>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <label className="field" style={{ margin: 0 }}>Starter suite <span className="sub">{suiteName}</span></label>
            <div className="row" style={{ gap: 6 }}>
              <button className="btn ghost sm" onClick={() => setSel(new Set(suite.map((c) => c.id)))}>All</button>
              <button className="btn ghost sm" onClick={() => setSel(new Set())}>None</button>
            </div>
          </div>
          <div className="table-wrap" style={{ maxHeight: 360, overflow: "auto", marginTop: 8 }}>
            <table>
              <tbody>
                {suite.map((c) => (
                  <tr key={c.id} className="click" onClick={() => toggle(c.id)}>
                    <td style={{ width: 32 }}><input type="checkbox" checked={sel.has(c.id)} readOnly aria-label={`Include ${c.id}`} /></td>
                    <td className="mono" style={{ whiteSpace: "nowrap" }}>{c.id}</td>
                    <td><span className="tag outline">{c.language ?? c.ecosystem}</span></td>
                    <td className="sub">{repoName(c.repo_url)}</td>
                    <td className="sub">{c.summary}</td>
                    <td><span className="tag">{c.severity}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="callout">
          Each case is a full audit of the vulnerable commit and joins the normal audit queue. Expect roughly the cost of {chosen.length} scoped audits.
          The starter CVEs were published after the models&apos; training cutoff, so the models cannot have memorised them.
        </div>
        {err && <div className="tag bad" style={{ whiteSpace: "normal", padding: 10 }}>{err}</div>}
        <div className="row">
          <button className="btn solid" disabled={busy || !chosen.length} onClick={start}>{busy ? "Queuing…" : `Start benchmark (${chosen.length})`}</button>
          <button className="btn ghost" onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

/** /benchmarks/[id] */
export function BenchDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { data: b, error } = usePoll<Bench>(`/bench/${id}`, 6000);
  if (!b) return <div className="card empty">{error ? `Backend unreachable: ${error}` : "Loading…"}</div>;
  const s = b.summary;
  const cases = b.cases ?? [];
  async function remove(withAudits: boolean) {
    if (!confirm(withAudits ? "Delete this benchmark and all of its audits and findings?" : "Delete this benchmark (its audits stay)?")) return;
    await api(`/bench/${id}?with_audits=${withAudits}`, { method: "DELETE" });
    router.push("/benchmarks");
  }
  return (
    <div className="stack">
      <div className="page-head">
        <div>
          <div className="sub"><Link className="link" href="/benchmarks">Benchmarks</Link> /</div>
          <h1>{b.name}</h1>
          <div className="lede">Scope: {b.config.scope === "repo" ? "whole repository" : "directories the fix touched"} · {ago(b.created_at)}</div>
        </div>
        <div className="row">
          <button className="btn danger" onClick={() => remove(false)}><IconTrash size={14} />Delete</button>
          <button className="btn danger" onClick={() => remove(true)}><IconTrash size={14} />Delete with audits</button>
        </div>
      </div>
      <div className="stats">
        <Stat k="Recall" v={pct(s.recall)} s={`${s.by_outcome.proven + s.by_outcome.found} of ${s.graded} graded CVEs found`} dot="var(--good)" />
        <Stat k="Proven" v={pct(s.proven_rate)} s="found + reproduced / AI-validated" dot="var(--sev-critical)" />
        <Stat k="Dropped by screen" v={s.by_outcome.screened_out} s="analyst found, screener dropped" dot="var(--sev-medium)" />
        <Stat k="Refuted by validator" v={s.by_outcome.refuted ?? 0} s="real bug, AI validator said no" dot="var(--sev-medium)" />
        <Stat k="Not scouted" v={s.by_outcome.not_scouted} s="fixed file never audited" />
        <Stat k="Other findings" v={s.other_findings} s="not this CVE: new bugs or noise" />
        <Stat k="Cost" v={usd(s.cost_usd)} s={`${s.graded}/${s.cases} graded${s.running ? ` · ${s.running} running` : ""}`} />
      </div>
      <div className="card">
        <div className="table-wrap">
          <table>
            <thead><tr><th>CVE</th><th>Repository</th><th>Fixed code</th><th>Outcome</th><th>Matching finding</th><th>Other</th><th>Cost</th></tr></thead>
            <tbody>{cases.map((c) => <CaseRow key={c.id} c={c} />)}</tbody>
          </table>
        </div>
      </div>
      <p className="sub">A finding counts when it is in a file the fix changed, within a few lines of the changed code or in the changed function. &quot;Other findings&quot; are not graded: they may be noise, or real bugs the CVE did not cover.</p>
    </div>
  );
}

function CaseRow({ c }: { c: BenchCase }) {
  const m = c.meta;
  return (
    <tr>
      <td style={{ minWidth: 170 }}>
        <div className="mono">{c.case_id}</div>
        <div className="sub">{m?.language ?? m?.ecosystem ?? ""}{m?.severity ? ` · ${m.severity}` : ""}</div>
      </td>
      <td style={{ minWidth: 220 }}>
        <div>{repoName(c.repo_url)}</div>
        <div className="sub" title={m?.summary ?? ""}>{(m?.summary ?? "").slice(0, 90)}</div>
      </td>
      <td className="sub mono" style={{ fontSize: 12 }}>
        {c.truth?.map((t) => <div key={t.file}>{t.file}{t.functions.length ? ` · ${t.functions.join(", ")}` : ""}</div>)}
        <a className="link" href={`${c.repo_url}/commit/${c.fix_commit}`} target="_blank" rel="noreferrer">fix {c.fix_commit.slice(0, 8)}</a>
      </td>
      <td>
        {c.error ? <span className="tag bad" title={c.error}>Error</span>
          : c.result ? <OutcomeTag o={c.result.outcome} />
          : c.live ? <><RunTag s={c.live.status} />{c.live.stage && <div className="sub">{c.live.stage}</div>}</> : <span className="sub">–</span>}
        {c.error && <div className="sub" style={{ maxWidth: 260 }}>{c.error.slice(0, 160)}</div>}
        {c.result?.run_status === "failed" && <div className="sub" style={{ maxWidth: 260 }}>audit failed: {(c.result.run_error ?? "").slice(0, 120)}</div>}
        {c.run_id && <div><Link className="link sub" href={`/runs/${c.run_id}`}>audit #{c.run_id}</Link></div>}
      </td>
      <td>
        {c.result?.finding ? (
          <Link className="link" href={`/findings/${c.result.finding.id}`}>
            <div>{c.result.finding.title}</div>
            <StatusTag s={c.result.finding.status} />
          </Link>
        ) : <span className="sub">–</span>}
      </td>
      <td className="mono">{c.result?.other_findings ?? "–"}</td>
      <td className="mono">{c.result?.cost_usd != null ? usd(c.result.cost_usd) : "–"}</td>
    </tr>
  );
}
