"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Fragment, useEffect, useState } from "react";
import { IconGit } from "@/components/icons";
import { api, type AppSettings, type Health, type Routing, type Spec } from "@/lib/api";

const PRESETS: Record<string, { title: string; note: string }> = {
  cross: { title: "Cross-engine", note: "Recommended. Both engines analyse; the other engine judges each finding and reviews each patch." },
  "claude-only": { title: "Claude only", note: "Every stage on Claude Code." },
  "codex-only": { title: "Codex only", note: "Every stage on Codex." },
  "gateway-only": { title: "Gateway only", note: "Every stage on the custom gateway's default model." },
  cheap: { title: "Quick scan", note: "One Sonnet analyst, no patch review. For smoke tests." },
};

function SpecChip({ s }: { s: Spec | "cross" | null }) {
  if (s === null) return <span className="tag outline">off</span>;
  if (s === "cross") return <span className="tag accent">the other engine</span>;
  return (
    <span className="tag outline">
      <span className="dot" style={{ color: s.engine === "codex" ? "var(--series-codex)" : s.engine === "gateway" ? "var(--series-gateway)" : "var(--series-claude)" }} />
      {s.engine}{s.model ? ` · ${s.model}` : ""}
    </span>
  );
}

export function RoutingPicker({ presets, value, onChange, routing, hideStages }: {
  presets: Record<string, Routing>; value: string; onChange: (p: string) => void; routing?: Routing | null; hideStages?: boolean;
}) {
  const r = routing ?? presets[value];
  const rows: [string, React.ReactNode][] = r ? [
    ["Scout", <SpecChip key="s" s={r.scout} />],
    ["Analyst", <span key="a" className="row" style={{ gap: 6 }}>{r.analyst.map((a, i) => <SpecChip key={i} s={a} />)}</span>],
    ["Screen", <SpecChip key="sc" s={r.screen} />],
    ["Proof of concept", <SpecChip key="v" s={r.validate} />],
    ["AI validation", <SpecChip key="av" s={r.ai_validate === undefined ? "cross" : r.ai_validate} />],
    ["Exploitability triage", <SpecChip key="t" s={r.triage ?? null} />],
    ["Patch", <SpecChip key="p" s={r.patch} />],
    ["Patch review", <SpecChip key="pr" s={r.patch_review} />],
  ] : [];
  return (
    <>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10, marginBottom: 18 }}>
        {Object.entries(PRESETS).map(([k, v]) => (
          <button type="button" key={k} className={`preset ${value === k ? "on" : ""}`} onClick={() => onChange(k)} aria-pressed={value === k}>
            <div className="t">{v.title}</div>
            <div className="sub" style={{ marginTop: 4, fontSize: 13 }}>{v.note}</div>
          </button>
        ))}
      </div>
      {routing && !hideStages && <div className="hint" style={{ marginBottom: 8 }}>Custom stage routing from Settings.</div>}
      {r && !hideStages && <div className="kv">{rows.map(([k, v]) => <Fragment key={k}><div className="k">{k}</div><div>{v}</div></Fragment>)}</div>}
    </>
  );
}

export default function NewRun() {
  const router = useRouter();
  const [presets, setPresets] = useState<Record<string, Routing>>({});
  const [defaults, setDefaults] = useState<AppSettings["defaults"] | null>(null);
  const [url, setUrl] = useState("");
  const [ref, setRef] = useState("");
  const [include, setInclude] = useState("");
  const [preset, setPreset] = useState<string | null>(null);
  const [limits, setLimits] = useState<{ max_targets?: number; max_validate?: number; run_budget_usd?: number }>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api<Health>("/health").then((h) => setPresets(h.presets)).catch(() => {});
    api<AppSettings>("/settings").then((s) => setDefaults(s.defaults)).catch((e) => setErr(`Backend unreachable: ${e.message}`));
  }, []);

  const chosen = preset ?? defaults?.preset ?? "cross";
  const val = (k: keyof typeof limits) => limits[k] ?? (defaults ? (defaults[k] as number) : 0);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    const overrides: Record<string, unknown> = {
      include_paths: include.split(/[\n,]/).map((s) => s.trim().replace(/^\/+/, "")).filter(Boolean),
      ...limits,
    };
    if (ref.trim()) overrides.ref = ref.trim();
    if (preset && preset !== defaults?.preset) Object.assign(overrides, { preset, routing: null });
    try {
      const r = await api<{ id: number }>("/runs", { method: "POST", body: JSON.stringify({ repo_url: url.trim(), overrides }) });
      router.push(`/runs/${r.id}`);
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit}>
      <div className="page-head">
        <div>
          <div className="crumbs"><Link href="/audits">Audits</Link><span>/</span><span>New</span></div>
          <h1>New audit</h1>
          <div className="lede">Point the pipeline at a public GitHub repository. Defaults come from <Link className="link" href="/settings">Settings</Link>.</div>
        </div>
      </div>

      <div className="cols">
        <div className="stack">
          <div className="card">
            <div className="card-head"><h2>Repository</h2></div>
            <div className="card-body stack" style={{ gap: 18 }}>
              <div>
                <label className="field" htmlFor="url">GitHub URL</label>
                <div className="search" style={{ maxWidth: "none" }}>
                  <IconGit size={15} />
                  <input id="url" placeholder="https://github.com/owner/repo" value={url} onChange={(e) => setUrl(e.target.value)} required autoFocus />
                </div>
              </div>
              <div className="grid-form">
                <div>
                  <label className="field" htmlFor="inc">Scope: sub-paths to audit</label>
                  <textarea id="inc" rows={3} placeholder={"net/ipv4\nfs/ext4"} value={include} onChange={(e) => setInclude(e.target.value)} />
                  <div className="hint">One per line. Empty audits the whole repo. Strongly recommended for kernels and browsers (sparse clone).</div>
                </div>
                <div>
                  <label className="field" htmlFor="ref">Branch or tag</label>
                  <input id="ref" placeholder="default branch" value={ref} onChange={(e) => setRef(e.target.value)} />
                  <div className="hint">Leave empty for the repository’s default branch.</div>
                </div>
              </div>
            </div>
          </div>
          <div className="card">
            <div className="card-head"><h2>Engine routing</h2><span className="meta">who runs each stage</span></div>
            <div className="card-body"><RoutingPicker presets={presets} value={chosen} onChange={setPreset} routing={chosen === defaults?.preset ? defaults?.routing : null} /></div>
          </div>
        </div>

        <div className="stack">
          <div className="card">
            <div className="card-head"><h2>Limits</h2><span className="meta">this audit only</span></div>
            <div className="card-body stack" style={{ gap: 16 }}>
              <div><label className="field" htmlFor="mt">Max targets</label><input id="mt" type="number" min={1} value={val("max_targets")} onChange={(e) => setLimits({ ...limits, max_targets: +e.target.value })} /><div className="hint">Files the analysts audit in depth.</div></div>
              <div><label className="field" htmlFor="mv">Max PoCs</label><input id="mv" type="number" min={0} value={val("max_validate")} onChange={(e) => setLimits({ ...limits, max_validate: +e.target.value })} /><div className="hint">Findings that get sandbox validation.</div></div>
              <div><label className="field" htmlFor="bd">Budget (USD)</label><input id="bd" type="number" min={1} value={val("run_budget_usd")} onChange={(e) => setLimits({ ...limits, run_budget_usd: +e.target.value })} /><div className="hint">No new work is scheduled past this.</div></div>
            </div>
          </div>
          {err && <div className="tag bad" style={{ whiteSpace: "normal", padding: 12, lineHeight: 1.4 }}>{err}</div>}
          <button className="btn solid" disabled={busy || !url || !defaults} style={{ justifyContent: "center", padding: 13, fontSize: 15 }}>
            {busy ? "Queuing…" : "Start audit"}
          </button>
          <p className="sub" style={{ margin: 0 }}>The audit joins the queue and starts when a slot is free.</p>
        </div>
      </div>
    </form>
  );
}
