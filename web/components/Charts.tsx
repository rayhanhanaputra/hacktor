"use client";

import { useState } from "react";
import { type Cost, tokens, usd } from "@/lib/api";

type Tip = { x: number; y: number; lines: string[] } | null;

function Tooltip({ tip }: { tip: Tip }) {
  if (!tip) return null;
  return (
    <div className="tip" style={{ left: tip.x + 12, top: tip.y + 12 }}>
      {tip.lines.map((l, i) => (
        <div key={i} style={i === 0 ? { fontWeight: 600 } : { color: "var(--text-secondary)" }}>{l}</div>
      ))}
    </div>
  );
}

/** Funnel: one series, ordinal stages -> horizontal bars in a single hue, direct value labels. */
export function Funnel({ steps }: { steps: { label: string; n: number }[] }) {
  const [tip, setTip] = useState<Tip>(null);
  const max = Math.max(1, ...steps.map((s) => s.n));
  return (
    <div role="img" aria-label={"Funnel: " + steps.map((s) => `${s.label} ${s.n}`).join(", ")}>
      {steps.map((s, i) => {
        const prev = i > 0 ? steps[i - 1].n : null;
        // a conversion rate only makes sense from candidates onward, and when the step narrows the previous one
        const pct = i >= 2 && prev && s.n <= prev ? Math.round((100 * s.n) / prev) : null;
        return (
          <div
            key={s.label}
            style={{ display: "grid", gridTemplateColumns: "120px 1fr 64px", alignItems: "center", gap: 10, padding: "3px 0" }}
            onMouseMove={(e) => setTip({ x: e.clientX, y: e.clientY, lines: [s.label, `${s.n}`, ...(pct !== null ? [`${pct}% of previous stage`] : [])] })}
            onMouseLeave={() => setTip(null)}
          >
            <span className="sub" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{s.label}</span>
            <div style={{ height: 18, background: "var(--grid)", borderRadius: 4 }}>
              <div style={{ width: `${(100 * s.n) / max}%`, minWidth: s.n ? 4 : 0, height: "100%", background: "var(--funnel)", borderRadius: 4 }} />
            </div>
            <span className="mono" style={{ textAlign: "right" }}>
              {s.n}
              {pct !== null && <span className="muted" style={{ fontSize: 11 }}> {pct}%</span>}
            </span>
          </div>
        );
      })}
      <Tooltip tip={tip} />
    </div>
  );
}

const ENGINES = ["claude", "codex"] as const;
const STAGE_ORDER = ["scout", "analyst", "screen", "validate", "patch", "patch_review"];

/** Cost per stage, stacked by engine (2 categorical slots), legend + hover. */
export function CostByStage({ costs }: { costs: Cost[] }) {
  const [tip, setTip] = useState<Tip>(null);
  const stages = STAGE_ORDER.filter((s) => costs.some((c) => c.stage === s));
  const anyEst = costs.some((c) => c.engine === "codex");
  const val = (c: Cost) => c.usd;
  const totals = stages.map((s) => costs.filter((c) => c.stage === s).reduce((a, c) => a + val(c), 0));
  const max = Math.max(0.0001, ...totals);
  if (!stages.length) return <p className="muted">No agent calls yet.</p>;
  return (
    <div>
      <div className="legend">
        {ENGINES.map((e) => (
          <span key={e}><i style={{ background: `var(--series-${e})` }} />{e}{e === "codex" ? " (estimated)" : ""}</span>
        ))}
      </div>
      {stages.map((s, i) => (
        <div key={s} style={{ display: "grid", gridTemplateColumns: "100px 1fr 70px", alignItems: "center", gap: 10, padding: "3px 0" }}>
          <span className="sub">{s}</span>
          <div style={{ display: "flex", gap: 2, height: 18 }}>
            {ENGINES.map((e) => {
              const c = costs.find((x) => x.stage === s && x.engine === e);
              if (!c) return null;
              const w = (100 * val(c)) / max;
              return (
                <div
                  key={e}
                  style={{ width: `${w}%`, minWidth: 4, background: `var(--series-${e})`, borderRadius: 4, cursor: "default" }}
                  onMouseMove={(ev) => setTip({ x: ev.clientX, y: ev.clientY, lines: [
                    `${s} · ${e}`,
                    `${usd(c.usd)}${e === "codex" ? " est." : ""}`,
                    `${c.calls} calls · ${Math.round(c.seconds)}s`,
                    `${tokens(c.input_tokens)} in / ${tokens(c.output_tokens)} out tokens`,
                  ] })}
                  onMouseLeave={() => setTip(null)}
                />
              );
            })}
          </div>
          <span className="mono" style={{ textAlign: "right" }}>{usd(totals[i])}</span>
        </div>
      ))}
      {anyEst && (
        <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
          Codex reports tokens only; its dollars are estimated from the price table in the run config (0 = not set).
        </p>
      )}
      <Tooltip tip={tip} />
    </div>
  );
}
