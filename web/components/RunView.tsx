"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Fragment, useEffect, useRef, useState } from "react";
import { CostByStage, Funnel } from "@/components/Charts";
import ExportButtons from "@/components/ExportButtons";
import { IconExternal, IconRefresh, IconTrash } from "@/components/icons";
import { Stat } from "@/components/OverviewView";
import { EngineTags, Empty, repoName, RunTag } from "@/components/ui";
import VulnTable from "@/components/VulnTable";
import { api, dur, type Event, type FindingRow, type RunDetail, tokens, usd, usePoll } from "@/lib/api";

const LIVE = (s?: string) => s === "running" || s === "queued";
const STAGES = ["clone", "scout", "analyst", "screen", "validate", "dedup", "triage", "patch"];

export default function RunView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [actErr, setActErr] = useState<string | null>(null);
  const { data: run, error, setData } = usePoll<RunDetail>(`/runs/${id}`, 2500, (d) => !LIVE(d.status));
  const live = LIVE(run?.status);
  const { data: findings } = usePoll<FindingRow[]>(`/runs/${id}/findings`, live ? 3000 : 60000);
  const [tab, setTab] = useState<"vulns" | "targets" | "log">("vulns");

  if (error && !run) return <div className="card empty">Error: {error}</div>;
  if (!run) return <div className="card empty">Loading audit…</div>;

  const both = run.found_by.find((f) => f.found_by?.includes("+"))?.n ?? 0;
  const totalTokens = run.costs.reduce((a, c) => a + c.input_tokens + c.output_tokens, 0);
  const sandbox = run.profile?.sandbox;
  const visible = (findings ?? []).filter((f) => f.status !== "candidate");

  return (
    <div className="stack">
      <div className="page-head">
        <div style={{ minWidth: 0 }}>
          <div className="crumbs"><Link href="/audits">Audits</Link><span>/</span><span>#{run.id}</span></div>
          <h1 style={{ wordBreak: "break-all" }}>{repoName(run.repo_url)}</h1>
          <div className="row sub" style={{ marginTop: 6 }}>
            <RunTag s={run.status} />
            {run.commit_sha && <span className="mono">@{run.commit_sha.slice(0, 12)}</span>}
            <span>·</span><span>{String(run.config.preset)} routing</span>
            <span>·</span><span>{dur(run.created_at, run.finished_at)}</span>
          </div>
        </div>
        <div className="row">
          <ExportButtons runId={run.id} />
          <a className="btn" href={run.repo_url} target="_blank" rel="noreferrer"><IconExternal size={14} />GitHub</a>
          {live ? (
            <button className="btn danger" disabled={busy}
              onClick={() => { setBusy(true); api(`/runs/${id}/cancel`, { method: "POST" }).then(() => setData({ ...run, status: "cancelled" })).finally(() => setBusy(false)); }}>
              Cancel audit
            </button>
          ) : (
            <>
              <button className="btn primary" disabled={busy} title="Same repo, scope and limits on the latest commit"
                onClick={async () => {
                  setBusy(true); setActErr(null);
                  try { const r = await api<{ id: number }>(`/runs/${id}/rerun`, { method: "POST" }); router.push(`/runs/${r.id}`); }
                  catch (e) { setActErr((e as Error).message); setBusy(false); }
                }}>
                <IconRefresh size={14} />Re-run on latest
              </button>
              <button className="btn danger" disabled={busy}
                onClick={async () => {
                  if (!confirm(`Delete audit #${run.id} and all of its findings? This cannot be undone.`)) return;
                  setBusy(true); setActErr(null);
                  try { await api(`/runs/${id}`, { method: "DELETE" }); router.push("/audits"); }
                  catch (e) { setActErr((e as Error).message); setBusy(false); }
                }}>
                <IconTrash size={14} />Delete
              </button>
            </>
          )}
        </div>
      </div>

      <div className="card card-body">
        <div className="stages">
          {STAGES.map((s, i) => {
            const idx = run.stage === "done" ? STAGES.length : STAGES.indexOf(run.stage ?? "");
            const cls = i < idx ? "done" : i === idx ? (run.status === "failed" ? "fail" : LIVE(run.status) ? "now" : "") : "";
            return <div key={s} className={cls}><div className="bar" /><div className="lbl">{s}</div></div>;
          })}
        </div>
        {run.status === "queued" && (
          <div className="tag warn" style={{ marginTop: 14, whiteSpace: "normal", padding: 10 }}>
            Queued{run.queue_position ? ` (position ${run.queue_position})` : ""}: starts when a slot is free. Change “Audits at the same time” in Settings.
          </div>
        )}
        {actErr && <div className="tag bad" style={{ marginTop: 14, whiteSpace: "normal", padding: 10 }}>{actErr}</div>}
        {run.error && <div className="tag bad" style={{ marginTop: 14, whiteSpace: "normal", padding: 10 }}>{run.error}</div>}
        {sandbox && !sandbox.available && (
          <div className="tag warn" style={{ marginTop: 14, whiteSpace: "normal", padding: 10 }}>
            Sandbox unavailable ({sandbox.info}). Findings stop at “Awaiting PoC”.
          </div>
        )}
      </div>

      <div className="stats">
        <Stat k="Spend" v={usd(run.cost_usd)} s={`${tokens(totalTokens)} tokens`} />
        <Stat k="Candidates" v={run.funnel[1]?.n ?? 0} s={`from ${run.targets.length} targets`} />
        <Stat k="Reproduced" v={run.by_status.reproduced ?? 0} s={`${run.by_status.duplicate ?? 0} duplicates merged`} dot="var(--sev-critical)" />
        <Stat k="Patch verified" v={run.funnel[run.funnel.length - 1]?.n ?? 0} s="PoC re-run clean" dot="var(--good)" />
        <Stat k="Found by both" v={both} s="claude + codex agree" />
      </div>

      <div className="cols-2">
        <div className="card">
          <div className="card-head"><h2>Funnel</h2><span className="meta">each stage filters the next</span></div>
          <div className="card-body"><Funnel steps={run.funnel} /></div>
        </div>
        <div className="card">
          <div className="card-head"><h2>Spend by stage</h2><span className="meta">{usd(run.cost_usd)} total</span></div>
          <div className="card-body"><CostByStage costs={run.costs} /></div>
        </div>
      </div>

      <div className="card">
        <div className="tabs" role="tablist">
          {([["vulns", "Vulnerabilities", visible.length], ["targets", "Targets", run.targets.length], ["log", "Activity log", null]] as const).map(([k, l, n]) => (
            <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
              {l}{n !== null && <span className="n">{n}</span>}
            </button>
          ))}
        </div>
        {tab === "vulns" && <VulnTable rows={visible} showRepo={false} initialView="Everything" />}
        {tab === "targets" && <Targets run={run} />}
        {tab === "log" && <EventLog runId={id} live={live} />}
      </div>
    </div>
  );
}

function Targets({ run }: { run: RunDetail }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!run.targets.length) return <Empty title="No targets yet">The scout selects files once the clone finishes.</Empty>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th style={{ width: 90 }}>Priority</th><th>Target file</th><th>Attack surface</th><th style={{ width: 240 }}>Analysts</th></tr></thead>
        <tbody>
          {run.targets.map((t) => (
            <Fragment key={t.id}>
              <tr className="click" onClick={() => setOpen(open === t.id ? null : t.id)}>
                <td><span className={`score ${t.priority >= 5 ? "critical" : t.priority >= 4 ? "high" : "medium"}`} style={{ minWidth: 36, height: 26, fontSize: 12.5 }}
                  title="Scout priority: P1 = highest (attacker input parsed directly here)">P{Math.max(1, 6 - t.priority)}</span></td>
                <td className="mono">{t.path}</td>
                <td className="sub">{t.attack_surface}</td>
                <td>
                  <div className="row" style={{ gap: 6 }}>
                    {t.analysis ? Object.entries(t.analysis).map(([eng, a]) => (
                      <span key={eng} className={`tag ${a.error ? "bad" : "outline"}`}>
                        <span className="dot" style={{ color: eng.startsWith("codex") ? "var(--series-codex)" : "var(--series-claude)" }} />
                        {eng.split(":")[0]} · {a.error ? "failed" : a.skipped ? "skipped" : `${a.candidates}`}
                      </span>
                    )) : <span className="muted">pending</span>}
                  </div>
                </td>
              </tr>
              {open === t.id && (
                <tr>
                  <td />
                  <td colSpan={3} style={{ background: "var(--surface-2)" }}>
                    <div className="section-title">Why the scout picked it</div>
                    <p>{t.reason}</p>
                    {t.analysis && Object.entries(t.analysis).map(([eng, a]) => (
                      <div key={eng}>
                        <div className="section-title"><EngineTags s={eng} /></div>
                        {a.error ? <pre>{a.error}</pre> : a.skipped ? <p className="sub">Skipped: {a.skipped}</p> : (
                          <>
                            <p><b>Threat model.</b> {a.threat_model}</p>
                            <p className="prose sub">{a.summary}</p>
                          </>
                        )}
                      </div>
                    ))}
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EventLog({ runId, live }: { runId: string; live: boolean }) {
  const [events, setEvents] = useState<Event[]>([]);
  const last = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let alive = true;
    let t: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const ev = await api<Event[]>(`/runs/${runId}/events?after=${last.current}`);
        if (!alive) return;
        if (ev.length) {
          last.current = ev[ev.length - 1].id;
          setEvents((p) => [...p, ...ev]);
          requestAnimationFrame(() => box.current?.scrollTo({ top: box.current.scrollHeight }));
        }
      } catch {}
      if (alive && (live || last.current === 0)) t = setTimeout(tick, 2000);
    };
    tick();
    return () => { alive = false; clearTimeout(t); };
  }, [runId, live]);
  return (
    <div className="events" ref={box}>
      {events.map((e) => (
        <div key={e.id} className={`lvl-${e.level}`}>
          <span className="muted">{new Date(e.ts * 1000).toLocaleTimeString()} </span>
          <span className="muted">[{e.stage}] </span>
          {e.level !== "info" && <b>{e.level.toUpperCase()} </b>}
          {e.message}
        </div>
      ))}
      {!events.length && <span className="muted">No events yet.</span>}
    </div>
  );
}
