"use client";

import { useEffect, useRef, useState } from "react";

let redirecting = false;

/** Call the backend. Sends the CSRF header on every request; a 401 (session expired /
 *  logged out) sends the browser to /login unless `noRedirect` is set. */
export async function api<T>(path: string, init?: RequestInit & { noRedirect?: boolean }): Promise<T> {
  const { noRedirect, ...rest } = init ?? {};
  const r = await fetch(`/api${path}`, {
    ...rest,
    headers: { "content-type": "application/json", "x-requested-with": "hacktor", ...(rest.headers ?? {}) },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (r.status === 401 && !noRedirect && typeof window !== "undefined" && !redirecting) {
    redirecting = true;
    const next = window.location.pathname + window.location.search;
    // full reload on purpose: drops all in-memory data from the previous session
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/login${next && next !== "/" ? `?next=${encodeURIComponent(next)}` : ""}`);
  }
  if (!r.ok) {
    let msg = `${r.status}`;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}

/** Poll an endpoint. Stops polling once `stop(data)` returns true. */
export function usePoll<T>(path: string | null, ms = 2500, stop?: (d: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stopRef = useRef(stop);
  useEffect(() => {
    stopRef.current = stop;
  });
  useEffect(() => {
    if (!path) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const d = await api<T>(path);
        if (!alive) return;
        setData(d);
        setError(null);
        if (stopRef.current?.(d)) return;
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
      if (alive) timer = setTimeout(tick, ms);
    };
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [path, ms]);
  return { data, error, setData };
}

export const usd = (n: number) => (n >= 100 ? `$${n.toFixed(0)}` : `$${n.toFixed(2)}`);
export const ago = (ts: number) => {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(ts * 1000).toLocaleDateString();
};
export const dur = (a: number, b?: number | null) => {
  const s = Math.max(0, (b ?? Date.now() / 1000) - a);
  return s < 3600 ? `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};
export const tokens = (n: number) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}k` : `${n}`;

export type Run = {
  id: number; repo_url: string; commit_sha: string | null; status: string; stage: string | null;
  error: string | null; created_at: number; finished_at: number | null; preset?: string;
  cost_usd: number; reproduced?: number; findings?: number;
};
export type Cost = {
  stage: string; engine: string; usd: number; usd_estimated: number;
  input_tokens: number; output_tokens: number; calls: number; seconds: number;
};
export type Target = {
  id: number; path: string; priority: number; attack_surface: string; reason: string; status: string;
  analysis: Record<string, { summary?: string; threat_model?: string; candidates?: number; error?: string; skipped?: string }> | null;
};
export type Spec = { engine: "claude" | "codex" | "gateway"; model: string | null; effort: string | null };
export type Routing = {
  scout: Spec; analyst: Spec[]; screen: Spec | "cross"; validate: Spec; patch: Spec; patch_review: Spec | "cross" | null;
  triage: Spec | "cross" | null; ai_validate?: Spec | "cross" | null;
};
export type Health = {
  engines: Record<string, boolean>;
  engine_login?: Record<string, boolean>;
  docker: {
    ok: boolean; info: string; image: string; image_built: boolean; kernel_image: string; kernel_image_built: boolean;
    runtime: string; runtime_ok: boolean;
  };
  sandbox_build: Record<"harness" | "kernel", { running: boolean; ok: boolean | null; started: number | null }>;
  presets: Record<string, Routing>;
};
export type RunConfig = {
  preset: string; routing: Routing | null; validate_gateway: boolean; gateway_model: string | null; include_paths: string[]; exclude_globs: string[]; extensions: string[];
  max_targets: number; max_validate: number; max_patch: number; max_ai_validate: number; scout_batch_size: number; max_scout_files: number;
  concurrency: number; validate_attempts: number; validate_timeout_s: number; sandbox_run_timeout_s: number;
  agent_timeout_s: number; agent_retries: number; per_call_budget_usd: number; run_budget_usd: number; keep_clone: boolean; install_deps: boolean; ai_poc_rounds: number; run_token_budget: number; deps_timeout_s: number;
  sandbox_image: string; sandbox_memory: string; sandbox_cpus: string; ref: string | null; sandbox_runtime: string;
  validate_mode: "auto" | "harness" | "kernel-vm"; validate_privileges: string[];
  kernel_image: string; kernel_build_timeout_s: number; kernel_vm_timeout_s: number;
  codex: { cyber_access_program: string | null; price_input_per_mtok: number; price_cached_input_per_mtok: number; price_output_per_mtok: number };
};
export type NotifySettings = {
  webhook_url: string; telegram_bot_token: string; telegram_chat_id: string; on_run_finished: boolean; on_reproduced: boolean;
};
export type AppSettings = { max_parallel_runs: number; defaults: RunConfig; notify: NotifySettings; gateway: { base_url: string; model: string } };
export type Storage = {
  db_bytes: number; work_bytes: number; repos_bytes: number; clones: number; removable_clones: number;
  kernel_volumes: string[]; docker: boolean;
};
export const bytes = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(0)} MB` : `${Math.round(n / 1e3)} kB`;

export type RunDetail = Run & {
  queue_position: number | null;
  config: Record<string, unknown>;
  profile: { files?: number; loc_sampled?: number; extensions?: Record<string, number>; build_systems?: string[];
    sandbox?: { available: boolean; info: string }; engines?: Record<string, boolean> } | null;
  funnel: { stage: string; label: string; n: number }[];
  by_status: Record<string, number>;
  found_by: { found_by: string | null; n: number }[];
  costs: Cost[];
  targets: Target[];
};
export type FindingRow = {
  id: number; title: string; file: string; line: number | null; function: string | null; bug_class: string;
  severity: string | null; confidence: string; status: string; found_by: string; screened_by: string | null;
  patch_status: string | null; review_status: string; duplicate_of: number | null;
  run_id: number; cvss: number | null; privilege: string | null; created_at: number; summary: string | null;
  repo_url: string; commit_sha: string | null; exploitability: string | null; validation_mode: string | null;
};
export type Attempt = {
  attempt: number; verdict: string; build_cmd?: string; run_cmd?: string; notes?: string;
  expected_frames?: string[]; output_tail?: string;
};
export type Evidence = {
  cwe: string | null; violated_invariant: string; source: string; control: string; sink: string;
  impact: string; counterevidence: string; proof_gaps: string;
};
export type Triage = {
  impact_class: string; exploitability: string; primitive: string; reasoning: string; relevant_mitigations: string;
  severity: string; cvss_score: number; cvss_vector: string; by?: string;
};
export type Revalidation = {
  at: number; state: "running" | "done"; sha?: string; same_commit?: boolean; file_changed?: boolean;
  result?: "still_reproduces" | "not_reproduced" | "poc_broken" | "file_gone" | "no_poc" | "no_sandbox" | "error";
  detail?: string; output_tail?: string;
};
export type Finding = FindingRow & {
  evidence: Evidence | null; triage: Triage | null; revalidation: Revalidation | null;
  cvss_vector: string | null; description: string; attacker_input: string; preconditions: string; screen_reason: string | null;
  poc: { files: { path: string; content: string }[]; build_cmd: string; run_cmd: string; expected_frames: string[];
    kernel_config?: string[]; mode?: string } | null;
  validation_log: Attempt[] | null; sanitizer_report: string | null; dedup_key: string | null;
  patch_diff: string | null; patch_explanation: string | null;
  patch_review: { poc_rerun?: string; poc_rerun_tail?: string; error?: string;
    review?: { verdict?: string; issues?: string[]; bypasses?: string[]; missed_variants?: string[]; by?: string; error?: string } } | null;
  review_notes: string | null;
  ai_validation: AiValidation | null;
  run: { id: number; repo_url: string; commit_sha: string | null };
};
export type Stats = {
  audits: number; running: number; queued: number; repos: number; candidates: number; open: number; reproduced: number;
  patched: number; needs_review: number; reported: number; cost_usd: number; by_severity: Record<string, number>;
};
export type Event = { id: number; ts: number; stage: string; level: string; message: string };

/** `value`, but only after it stopped changing for `ms` (search boxes). */
export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export type Page<T> = { items: T[]; total: number; page: number; page_size: number };
export type RunPage = Page<Run> & { counts: Record<"all" | "active" | "done" | "failed" | "cancelled", number> };
export type FindingStats = { total: number; reproduced: number; patched: number; unpatched: number; triage: number; both: number; ai_confirmed: number };
export type AiValidation = {
  verdict: "confirmed" | "refuted" | "inconclusive" | "error"; confidence?: string | null; reasoning?: string | null;
  evidence?: { file: string; line: number | null; note: string }[] | null; exploit_scenario?: string | null; by?: string;
  rounds?: { round: number; build_cmd: string; run_cmd: string; expected_evidence: string; output_tail: string }[];
  poc?: { files: { path: string; content: string }[]; build_cmd: string; run_cmd: string; expected_evidence: string } | null;
};
export type FindingPage = Page<FindingRow> & { counts: Record<"open" | "reproduced" | "review" | "all", number>; stats: FindingStats };

export type BenchCaseRef = {
  id: string; repo_url: string; fix_commit: string; summary?: string | null; severity?: string | null; cwes?: string[];
  ecosystem?: string | null; language?: string | null; published?: string | null;
};
export type BenchOutcome = "proven" | "found" | "refuted" | "cancelled" | "screened_out" | "wrong_spot" | "not_scouted" | "missed" | "deleted";
export type BenchResult = {
  outcome: BenchOutcome; run_status?: string; run_error?: string | null; hits?: number; other_findings?: number; cost_usd?: number;
  finding?: { id: number; title: string; status: string } | null;
};
export type BenchCase = {
  id: number; case_id: string; repo_url: string; fix_commit: string; vuln_commit: string | null; run_id: number | null; error: string | null;
  meta: Omit<BenchCaseRef, "id" | "repo_url" | "fix_commit"> | null;
  truth: { file: string; ranges: [number, number][]; functions: string[] }[] | null;
  result: BenchResult | null; live?: { status: string; stage: string | null } | null;
};
export type BenchSummary = {
  cases: number; graded: number; errors: number; running: number; by_outcome: Record<BenchOutcome, number>;
  recall: number | null; proven_rate: number | null; cost_usd: number; other_findings: number;
};
export type Bench = { id: number; name: string; created_at: number; config: { scope: string; overrides: Record<string, unknown> }; summary: BenchSummary; cases?: BenchCase[] };
