"use client";

import { Fragment, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Routing, Spec } from "@/lib/api";

type Engine = Spec["engine"];
const ENGINES: Engine[] = ["claude", "codex", "gateway"];
const MODELS: Record<Engine, string[]> = { claude: ["haiku", "sonnet", "opus"], codex: [], gateway: [] };
const EFFORTS: Record<Engine, string[]> = { claude: ["low", "medium", "high", "xhigh", "max"], codex: ["minimal", "low", "medium", "high", "xhigh"], gateway: [] };
const LABEL: Record<Engine, string> = { claude: "claude", codex: "codex", gateway: "gateway (custom)" };

type Single = "scout" | "validate" | "patch";
type Judge = "screen" | "triage" | "patch_review" | "ai_validate";
const STAGES: { key: Single | Judge | "analyst"; label: string; hint: string; cross?: boolean; off?: boolean }[] = [
  { key: "scout", label: "Scout", hint: "Ranks files to audit. A cheap model is enough." },
  { key: "analyst", label: "Analyst", hint: "Every checked engine audits every target; findings are merged." },
  { key: "screen", label: "Screen", hint: "Filters candidates before the sandbox.", cross: true },
  { key: "validate", label: "Proof of concept", hint: "Writes and iterates the crash PoC in the sandbox." },
  { key: "ai_validate", label: "AI validation", hint: "Judges what the sandbox can't (injection, logic, …), optionally with its own sandbox PoC.", cross: true, off: true },
  { key: "triage", label: "Exploitability triage", hint: "Judges reproduced bugs.", cross: true, off: true },
  { key: "patch", label: "Patch", hint: "Writes a candidate fix." },
  { key: "patch_review", label: "Patch review", hint: "Reviews each patch.", cross: true, off: true },
];

function SpecFields({ s, onChange }: { s: Spec; onChange: (s: Spec) => void }) {
  return (
    <>
      <input list={`m-${s.engine}`} aria-label="Model" placeholder={s.engine === "gateway" ? "model (gateway default)" : "model (engine default)"}
        value={s.model ?? ""} style={{ flex: "1 1 180px" }}
        onChange={(e) => onChange({ ...s, model: e.target.value.trim() || null })} />
      {s.engine !== "gateway" && <input list={`e-${s.engine}`} aria-label="Effort" placeholder="effort (default)" value={s.effort ?? ""} style={{ flex: "1 1 110px" }}
        onChange={(e) => onChange({ ...s, effort: e.target.value.trim() || null })} />}
    </>
  );
}

export default function RoutingEditor({ value, onChange }: { value: Routing; onChange: (r: Routing) => void }) {
  const set = (patch: Partial<Routing>) => onChange({ ...value, ...patch });
  const [gwModels, setGwModels] = useState<string[]>([]);
  useEffect(() => {
    // model catalog of the custom gateway (Settings → Engines); empty if it isn't configured yet
    api<{ models: string[] }>("/engines/gateway/models").then((r) => setGwModels(r.models)).catch(() => {});
  }, []);

  function row(key: (typeof STAGES)[number]) {
    if (key.key === "analyst") {
      return (
        <div className="stack" style={{ gap: 8 }}>
          {ENGINES.map((eng) => {
            const s = value.analyst.find((a) => a.engine === eng);
            const others = value.analyst.filter((a) => a.engine !== eng);
            return (
              <div key={eng} className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                <label className="row" style={{ gap: 6, minWidth: 150 }}>
                  <input type="checkbox" checked={!!s} disabled={!!s && others.length === 0}
                    onChange={(e) => set({ analyst: e.target.checked ? [...value.analyst, { engine: eng, model: null, effort: null }] : others })} />
                  {LABEL[eng]}
                </label>
                {s && <SpecFields s={s} onChange={(n) => set({ analyst: value.analyst.map((a) => (a.engine === eng ? n : a)) })} />}
              </div>
            );
          })}
        </div>
      );
    }
    const cur = (value[key.key] === undefined ? "cross" : value[key.key]) as Spec | "cross" | null;
    const mode = cur === null ? "off" : cur === "cross" ? "cross" : cur.engine;
    return (
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <select aria-label={`${key.label} engine`} value={mode} style={{ flex: "0 0 170px" }}
          onChange={(e) => {
            const v = e.target.value;
            const next = v === "off" ? null : v === "cross" ? "cross" : { engine: v as Engine, model: null, effort: null };
            set({ [key.key]: next } as Partial<Routing>);
          }}>
          {key.cross && <option value="cross">the other engine (cross)</option>}
          {ENGINES.map((e) => <option key={e} value={e}>{LABEL[e]}</option>)}
          {key.off && <option value="off">off</option>}
        </select>
        {cur && cur !== "cross" && <SpecFields s={cur} onChange={(n) => set({ [key.key]: n } as Partial<Routing>)} />}
      </div>
    );
  }

  return (
    <>
      {ENGINES.map((e) => (
        <Fragment key={e}>
          <datalist id={`m-${e}`}>{(e === "gateway" ? gwModels.slice(0, 200) : MODELS[e]).map((m) => <option key={m} value={m} />)}</datalist>
          <datalist id={`e-${e}`}>{EFFORTS[e].map((m) => <option key={m} value={m} />)}</datalist>
        </Fragment>
      ))}
      <div className="hint" style={{ marginBottom: 10 }}>
        <b>gateway (custom)</b> is the OpenAI-compatible gateway from Settings → Engines. It has no tools, so it gets the
        relevant source inlined instead of exploring the repo; Claude/Codex are stronger for Scout and Analyst.
      </div>
      <div className="kv" style={{ alignItems: "center" }}>
        {STAGES.map((st) => (
          <Fragment key={st.key}>
            <div className="k">{st.label}<div className="hint" style={{ fontWeight: 400 }}>{st.hint}</div></div>
            <div>{row(st)}</div>
          </Fragment>
        ))}
      </div>
    </>
  );
}
