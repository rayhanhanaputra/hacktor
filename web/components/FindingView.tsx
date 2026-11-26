"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { IconCheck, IconCopy, IconDownload, IconExternal, IconX } from "@/components/icons";
import { EngineTags, ExploitTag, PatchTag, PRIV, repoName, ReviewTag, Risk, StatusTag } from "@/components/ui";
import { ago, api, type Finding, type Revalidation, usePoll } from "@/lib/api";

export default function FindingView() {
  const { id } = useParams<{ id: string }>();
  const { data: f, error, setData } = usePoll<Finding>(`/findings/${id}`, 6000);
  const [tab, setTab] = useState<"risk" | "solution" | "poc" | "ai">("risk");

  if (error && !f) return <div className="card empty">Error: {error}</div>;
  if (!f) return <div className="card empty">Loading vulnerability…</div>;

  const blob = f.run.commit_sha ? `${f.run.repo_url}/blob/${f.run.commit_sha}/${f.file}${f.line ? `#L${f.line}` : ""}` : null;
  const tabs = [
    ["risk", "Risks", null],
    ["solution", "Solution", f.patch_diff ? 1 : null],
    ["poc", "Proof of concept", f.validation_log?.length ?? null],
    ["ai", "AI validation", f.ai_validation ? 1 : null],
  ] as const;

  return (
    <div className="stack">
      <div className="page-head" style={{ alignItems: "flex-start" }}>
        <div style={{ minWidth: 0, flex: "1 1 520px" }}>
          <div className="crumbs">
            <Link href="/vulnerabilities">Vulnerabilities</Link><span>/</span>
            <Link href={`/runs/${f.run_id}`}>{repoName(f.run.repo_url)}</Link><span>/</span><span>#{f.id}</span>
          </div>
          <h1 style={{ fontSize: 26, lineHeight: 1.25 }}>{f.title}</h1>
          <div className="lede" style={{ marginTop: 8 }}>
            {f.bug_class} in <b>{repoName(f.run.repo_url)}</b>{" "}
            <span className="mono">{f.file}{f.line ? `:${f.line}` : ""}</span>
            {f.function && <> · <span className="mono">{f.function}()</span></>}
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <StatusTag s={f.status} />
            <ExploitTag e={f.triage?.exploitability} />
            {(f.status === "reproduced" || f.patch_status) && <PatchTag s={f.patch_status} />}
            <ReviewTag s={f.review_status} />
            <EngineTags s={f.found_by} />
          </div>
        </div>
        <div className="row" style={{ alignItems: "flex-start", gap: 20 }}>
          <ReportButtons id={f.id} />
          <Risk cvss={f.cvss} severity={f.severity} size="lg" />
        </div>
      </div>

      <div className="cols">
        <div className="card">
          <div className="tabs" role="tablist">
            {tabs.map(([k, l, n]) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
                {l}{n ? <span className="n">{n}</span> : null}
              </button>
            ))}
          </div>
          <div className="card-body">
            {tab === "risk" && <RiskTab f={f} />}
            {tab === "solution" && <SolutionTab f={f} />}
            {tab === "poc" && <PocTab f={f} />}
            {tab === "ai" && <AiTab f={f} />}
          </div>
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head"><h2>Details</h2>{blob && <a className="link sub row" style={{ gap: 4 }} href={blob} target="_blank" rel="noreferrer">Source <IconExternal size={12} /></a>}</div>
            <div className="card-body" style={{ paddingTop: 6, paddingBottom: 6 }}>
              <div className="kv">
                <div className="k">Repository</div><div><a className="link" href={f.run.repo_url} target="_blank" rel="noreferrer">{repoName(f.run.repo_url)}</a></div>
                <div className="k">Commit</div><div className="mono">{f.run.commit_sha?.slice(0, 12) ?? "–"}</div>
                <div className="k">Location</div><div className="mono">{f.file}{f.line ? `:${f.line}` : ""}</div>
                <div className="k">Function</div><div className="mono">{f.function ?? "–"}</div>
                <div className="k">Bug class</div><div>{f.bug_class}</div>
                <div className="k">Required privilege</div><div>{f.privilege ? PRIV[f.privilege] ?? f.privilege : "–"}</div>
                <div className="k">CVSS (est.)</div><div>{f.cvss ? <><b>{f.cvss.toFixed(1)}</b>{f.cvss_vector && <div className="mono muted" style={{ fontSize: 11.5 }}>{f.cvss_vector}</div>}</> : "–"}</div>
                <div className="k">Found by</div><div className="row" style={{ gap: 6 }}><EngineTags s={f.found_by} /></div>
                <div className="k">Screened by</div><div className="row" style={{ gap: 6 }}><EngineTags s={f.screened_by} /></div>
                <div className="k">Confidence</div><div style={{ textTransform: "capitalize" }}>{f.confidence}</div>
                {f.dedup_key && (<><div className="k">Crash signature</div><div className="mono" style={{ fontSize: 12 }}>{f.dedup_key}</div></>)}
                {f.duplicate_of && (<><div className="k">Duplicate of</div><div><Link className="link" href={`/findings/${f.duplicate_of}`}>#{f.duplicate_of}</Link></div></>)}
              </div>
            </div>
          </div>
          <Timeline f={f} />
          <RevalidateBox f={f} onStart={() => setData({ ...f, revalidation: { at: Date.now() / 1000, state: "running" } })} />
          <ReviewBox key={f.id} f={f} onSaved={(r) => setData({ ...f, ...r })} />
        </div>
      </div>
    </div>
  );
}

function RiskTab({ f }: { f: Finding }) {
  const ev = f.evidence;
  const t = f.triage;
  return (
    <>
      <div className="section-title">Description</div>
      <p className="prose">{f.description}</p>
      {ev && (ev.source || ev.sink) && (
        <>
          <div className="section-title">Root cause{ev.cwe ? ` · ${ev.cwe}` : ""}</div>
          <div className="flow">
            <div><span className="k">Source</span><span>{ev.source || "–"}</span></div>
            <div><span className="k">Control</span><span>{ev.control || "–"}</span></div>
            <div><span className="k">Sink</span><span>{ev.sink || "–"}</span></div>
            {ev.violated_invariant && <div><span className="k">Invariant</span><span>{ev.violated_invariant}</span></div>}
          </div>
        </>
      )}
      {t ? (
        <>
          <div className="section-title">Exploitability assessment{t.by ? ` · ${t.by}` : ""}</div>
          <div className={`callout ${t.exploitability === "likely" ? "bad" : t.exploitability === "plausible" ? "warn" : ""}`}>
            <div className="row" style={{ marginBottom: 8 }}>
              <ExploitTag e={t.exploitability} /><span className="tag">{t.impact_class}</span>
            </div>
            <p style={{ marginBottom: 8 }}><b>Primitive.</b> {t.primitive}</p>
            <p className="sub" style={{ marginBottom: 8 }}><b>Mitigations.</b> {t.relevant_mitigations}</p>
            <p className="prose sub" style={{ margin: 0 }}>{t.reasoning}</p>
          </div>
        </>
      ) : ev?.impact ? (<><div className="section-title">Impact (analyst)</div><p className="prose">{ev.impact}</p></>) : null}
      <div className="section-title">Attacker input</div>
      <p className="prose">{f.attacker_input}</p>
      <div className="section-title">Preconditions</div>
      <p className="prose">{f.preconditions}</p>
      {ev && (ev.counterevidence || ev.proof_gaps) && (
        <>
          <div className="section-title">Counterevidence &amp; proof gaps</div>
          {ev.counterevidence && <p className="prose sub"><b>Counterevidence.</b> {ev.counterevidence}</p>}
          {ev.proof_gaps && <p className="prose sub"><b>Proof gaps.</b> {ev.proof_gaps}</p>}
        </>
      )}
      {f.screen_reason && (
        <>
          <div className="section-title">Independent screening verdict</div>
          <div className="row" style={{ marginBottom: 8 }}><EngineTags s={f.screened_by} /></div>
          <p className="prose sub">{f.screen_reason}</p>
        </>
      )}
      {f.sanitizer_report && (
        <>
          <div className="section-title">{f.validation_mode === "kernel-vm" ? "Kernel console (KASAN)" : "Sanitizer report"}</div>
          <pre>{f.sanitizer_report.length > 8000 ? "…" + f.sanitizer_report.slice(-8000) : f.sanitizer_report}</pre>
        </>
      )}
    </>
  );
}

function SolutionTab({ f }: { f: Finding }) {
  if (!f.patch_diff)
    return <p className="muted">No patch yet. Candidate patches are written for unique, reproduced vulnerabilities.</p>;
  const rv = f.patch_review?.review;
  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        <PatchTag s={f.patch_status} />
        {f.patch_review?.poc_rerun && <span className={`tag ${f.patch_review.poc_rerun === "crash gone" ? "good" : "bad"}`}>PoC re-run: {f.patch_review.poc_rerun}</span>}
        {rv?.verdict && <span className={`tag ${rv.verdict === "approve" ? "good" : "bad"}`}>Review by {rv.by}: {rv.verdict}</span>}
      </div>
      {f.patch_explanation && (<><div className="section-title">What the patch does</div><p className="prose">{f.patch_explanation}</p></>)}
      <div className="section-title">Diff</div>
      <pre style={{ padding: 0 }}>
        <code style={{ display: "block", padding: "12px 0" }}>
          {f.patch_diff.split("\n").map((l, i) => (
            <div key={i} style={{ padding: "0 14px" }}
              className={l.startsWith("@@") ? "diff-hunk" : l.startsWith("+") && !l.startsWith("+++") ? "diff-add" : l.startsWith("-") && !l.startsWith("---") ? "diff-del" : ""}>
              {l || " "}
            </div>
          ))}
        </code>
      </pre>
      {f.patch_review?.error && <p className="tag bad" style={{ marginTop: 12 }}>{f.patch_review.error}</p>}
      {rv && (["issues", "bypasses", "missed_variants"] as const).map((k) =>
        rv[k]?.length ? (
          <div key={k}>
            <div className="section-title">{k.replace("_", " ")}</div>
            <ul style={{ margin: 0, paddingLeft: 18 }}>{rv[k]!.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </div>
        ) : null,
      )}
    </>
  );
}

function PocTab({ f }: { f: Finding }) {
  if (!f.validation_log?.length)
    return <p className="muted">{f.ai_validation ? "Not demonstrable as a crash: see the AI validation tab." : f.status === "kept_static" ? "Not demonstrable as a crash (injection, deserialisation, logic or permission bug)." : "No validation attempts yet."}</p>;
  return (
    <>
      {f.poc && (
        <>
          <div className="section-title">{f.poc.mode === "kernel-vm" ? "Reproducing PoC (KASAN VM, runs as uid 1000)" : "Reproducing harness"}</div>
          <div className="kv" style={{ marginBottom: 12 }}>
            <div className="k">Build</div><div className="mono">{f.poc.build_cmd}</div>
            {f.poc.mode === "kernel-vm"
              ? <><div className="k">Kernel config</div><div className="mono">{f.poc.kernel_config?.length ? f.poc.kernel_config.join(" ") : "defconfig + KASAN"}</div></>
              : <><div className="k">Run</div><div className="mono">{f.poc.run_cmd}</div></>}
            <div className="k">Must crash in</div><div className="mono">{f.function ?? f.poc.expected_frames.join(", ")}</div>
          </div>
          {f.poc.files.map((fl) => (
            <details key={fl.path} className="attempt"><summary className="mono">{fl.path}</summary><div className="inner"><pre>{fl.content}</pre></div></details>
          ))}
        </>
      )}
      <div className="section-title">Attempts</div>
      {f.validation_log.map((a) => {
        const ok = a.verdict === "REPRODUCED";
        return (
          <details key={a.attempt} className="attempt" open={ok}>
            <summary>
              <span className={`tag ${ok ? "bad" : ""}`}>{ok ? <IconCheck size={12} /> : <IconX size={12} />}#{a.attempt}</span>
              <span className={ok ? "" : "sub"}>{a.verdict}</span>
            </summary>
            <div className="inner">
              {a.notes && <p className="sub" style={{ margin: 0 }}>{a.notes}</p>}
              {a.build_cmd && <pre>{`$ ${a.build_cmd}\n$ ${a.run_cmd}`}</pre>}
              {a.output_tail && <pre>{a.output_tail}</pre>}
            </div>
          </details>
        );
      })}
    </>
  );
}

function Timeline({ f }: { f: Finding }) {
  const screened = !["candidate"].includes(f.status);
  const validated = ["reproduced", "not_reproduced", "duplicate"].includes(f.status);
  const ai = f.ai_validation;
  const reproduced = f.status === "reproduced" || f.status === "duplicate";
  const steps: { t: string; d: string; st: "done" | "fail" | "" }[] = [
    { t: "Discovered", d: `${f.found_by} analyst · ${ago(f.created_at)}`, st: "done" },
    { t: "Screened", d: !screened ? "pending" : f.status === "screened_out" ? `dropped by ${f.screened_by ?? "screener"}` : `kept by ${f.screened_by ?? "screener"}`, st: screened ? (f.status === "screened_out" ? "fail" : "done") : "" },
    { t: "Sandbox validation", d: validated ? (reproduced ? "crash confirmed" : "not reproduced") : ai || f.status === "kept_static" ? "not a crash bug: AI validator" : "pending", st: validated ? (reproduced ? "done" : "fail") : "" },
    { t: "AI validation", d: ai ? `${ai.verdict}${ai.confidence ? ` (${ai.confidence})` : ""}${ai.by ? ` · ${ai.by}` : ""}${ai.rounds?.length ? ` · ${ai.rounds.length} sandbox PoC run(s)` : ""}` : validated ? "n/a (sandbox decided)" : "pending",
      st: ai ? (ai.verdict === "confirmed" ? "done" : ai.verdict === "refuted" ? "fail" : "") : "" },
    { t: "Exploitability triage", d: f.triage ? `${f.triage.exploitability} · ${f.triage.impact_class}` : reproduced ? "pending" : "n/a", st: f.triage ? "done" : "" },
    { t: "Patch", d: f.patch_status === "verified" ? "verified against PoC + reviewed" : f.patch_status === "failed" ? "rejected, needs rework" : "not yet", st: f.patch_status === "verified" ? "done" : f.patch_status === "failed" ? "fail" : "" },
    { t: "Revalidated on latest", d: f.revalidation?.state === "done" ? `${(f.revalidation.result ?? "").replaceAll("_", " ")} · ${ago(f.revalidation.at)}` : f.revalidation?.state === "running" ? "running…" : "not yet", st: f.revalidation?.state === "done" ? (f.revalidation.result === "still_reproduces" ? "done" : "fail") : "" },
    { t: "Human review", d: f.review_status === "unreviewed" ? "pending" : f.review_status, st: f.review_status === "rejected" ? "fail" : f.review_status !== "unreviewed" ? "done" : "" },
    { t: "Reported upstream", d: f.review_status === "reported" ? "disclosed to maintainers" : "not yet", st: f.review_status === "reported" ? "done" : "" },
  ];
  return (
    <div className="card">
      <div className="card-head"><h2>Timeline</h2></div>
      <div className="card-body">
        <ul className="timeline">
          {steps.map((s) => (
            <li key={s.t} className={s.st}><span className="node" /><div className="t">{s.t}</div><div className="d">{s.d}</div></li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function ReviewBox({ f, onSaved }: { f: Finding; onSaved: (r: Partial<Finding>) => void }) {
  const [notes, setNotes] = useState(f.review_notes ?? "");
  const [saving, setSaving] = useState(false);
  async function save(review_status: string) {
    setSaving(true);
    await api(`/findings/${f.id}`, { method: "PATCH", body: JSON.stringify({ review_status, review_notes: notes }) });
    onSaved({ review_status, review_notes: notes });
    setSaving(false);
  }
  return (
    <div className="card">
      <div className="card-head"><h2>Review</h2><ReviewTag s={f.review_status} /></div>
      <div className="card-body">
        <p className="sub">Check the PoC, the patch and the severity on the latest commit before disclosing.</p>
        <textarea rows={3} placeholder="Notes: reasoning, upstream issue link, CVE…" value={notes} onChange={(e) => setNotes(e.target.value)} />
        <div className="row" style={{ marginTop: 10 }}>
          <button className="btn primary sm" disabled={saving} onClick={() => save("confirmed")}>Confirm</button>
          <button className="btn sm" disabled={saving} onClick={() => save("reported")}>Mark reported</button>
          <button className="btn sm" disabled={saving} onClick={() => save("rejected")}>False positive</button>
          {f.review_status !== "unreviewed" && <button className="btn ghost sm" disabled={saving} onClick={() => save("unreviewed")}>Reset</button>}
        </div>
      </div>
    </div>
  );
}

function ReportButtons({ id }: { id: number }) {
  const [copied, setCopied] = useState<string | null>(null);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <a className="btn primary" href={`/api/findings/${id}/report`} download><IconDownload size={15} />Export report</a>
      <button className="btn ghost sm" onClick={async () => {
        try {
          const r = await fetch(`/api/findings/${id}/report`);
          await navigator.clipboard.writeText(await r.text());
          setCopied("Copied as Markdown");
        } catch { setCopied("Copy failed"); }
        setTimeout(() => setCopied(null), 2200);
      }}>
        <IconCopy size={14} />{copied ?? "Copy as Markdown"}
      </button>
    </div>
  );
}

const REVAL: Record<string, { l: string; t: string }> = {
  still_reproduces: { l: "Still reproduces on latest", t: "bad" },
  not_reproduced: { l: "No longer reproduces (likely fixed)", t: "good" },
  poc_broken: { l: "PoC no longer builds", t: "warn" },
  file_gone: { l: "File removed upstream", t: "good" },
  no_poc: { l: "No PoC to replay", t: "" },
  no_sandbox: { l: "Sandbox unavailable", t: "warn" },
  error: { l: "Revalidation error", t: "bad" },
};

function RevalidateBox({ f, onStart }: { f: Finding; onStart: () => void }) {
  const rv: Revalidation | null = f.revalidation;
  const [err, setErr] = useState<string | null>(null);
  const running = rv?.state === "running";
  const v = rv?.result ? REVAL[rv.result] ?? { l: rv.result, t: "" } : null;
  return (
    <div className="card">
      <div className="card-head"><h2>Revalidate before reporting</h2></div>
      <div className="card-body">
        <p className="sub">Fetches the repository’s latest commit and replays the stored PoC against it. Patches land fast, so check before you disclose.</p>
        {v && rv?.state === "done" && (
          <div style={{ marginBottom: 12 }}>
            <span className={`tag ${v.t}`}>{v.l}</span>
            <div className="sub" style={{ marginTop: 8 }}>
              {rv.detail}{rv.sha ? <> · <span className="mono">{rv.sha.slice(0, 12)}</span></> : null}{rv.file_changed !== undefined ? ` · file ${rv.file_changed ? "changed" : "unchanged"} since the audit` : ""}
            </div>
          </div>
        )}
        <button className="btn primary sm" disabled={running}
          onClick={async () => {
            setErr(null);
            try { await api(`/findings/${f.id}/revalidate`, { method: "POST" }); onStart(); }
            catch (e) { setErr((e as Error).message); }
          }}>
          {running ? "Revalidating…" : "Revalidate on latest"}
        </button>
        {err && <div className="tag bad" style={{ marginTop: 8 }}>{err}</div>}
      </div>
    </div>
  );
}

function AiTab({ f }: { f: Finding }) {
  const a = f.ai_validation;
  if (!a) return <p className="muted">{["reproduced", "not_reproduced", "duplicate"].includes(f.status) ? "The crash sandbox decided this finding; no AI validation needed." : "Not AI-validated yet."}</p>;
  const tone = a.verdict === "confirmed" ? "bad" : a.verdict === "refuted" ? "good" : "warn";
  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        <span className={`tag ${tone}`}>{a.verdict === "confirmed" ? "Confirmed exploitable" : a.verdict === "refuted" ? "Not exploitable" : a.verdict === "error" ? "Validator error" : "Inconclusive: needs a human"}</span>
        {a.confidence && <span className="tag outline">{a.confidence} confidence</span>}
        {a.by && <EngineTags s={a.by} />}
      </div>
      {a.reasoning && (<><div className="section-title">Reasoning</div><p className="prose">{a.reasoning}</p></>)}
      {a.exploit_scenario && (<><div className="section-title">Scenario</div><p className="prose">{a.exploit_scenario}</p></>)}
      {!!a.evidence?.length && (
        <>
          <div className="section-title">Evidence</div>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {a.evidence.map((e, i) => <li key={i}><span className="mono">{e.file}{e.line ? `:${e.line}` : ""}</span> {e.note}</li>)}
          </ul>
        </>
      )}
      {a.rounds?.map((r) => (
        <div key={r.round}>
          <div className="section-title">Sandbox PoC round {r.round}</div>
          <p className="sub" style={{ margin: "0 0 6px" }}>Expected evidence: {r.expected_evidence}</p>
          <pre>{`$ ${r.build_cmd}\n$ ${r.run_cmd}\n\n${r.output_tail}`}</pre>
        </div>
      ))}
      {a.poc?.files?.map((fl) => (
        <div key={fl.path}><div className="section-title mono">{fl.path}</div><pre>{fl.content}</pre></div>
      ))}
      <p className="sub" style={{ marginTop: 14 }}>An AI verdict, not a sandbox crash. Confirm or reject it in Human review.</p>
    </>
  );
}
