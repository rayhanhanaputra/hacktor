"""Run configuration. Every field can be overridden per run from the API / CLI."""
from __future__ import annotations

import os
import warnings
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = BACKEND_DIR / "prompts"
DATA_DIR = Path(os.environ.get("HACKTOR_DATA_DIR", BACKEND_DIR / "data"))
DB_PATH = DATA_DIR / "hacktor.db"
REPOS_DIR = DATA_DIR / "repos"
WORK_DIR = DATA_DIR / "work"

EngineName = Literal["claude", "codex"]

# Routing has a stage called "validate", which shadows a deprecated BaseModel method; harmless.
warnings.filterwarnings("ignore", message='Field name "validate"')


class EngineSpec(BaseModel):
    engine: EngineName
    model: str | None = None   # None -> the engine's own default (codex: ~/.codex/config.toml)
    effort: str | None = None  # claude: --effort; codex: model_reasoning_effort


class Routing(BaseModel):
    """Which engine runs which stage.

    `analyst` is a list: every engine in it audits every target independently
    and the candidates are merged (diversity = recall).
    `screen` and `patch_review` may be the literal "cross": use the engine that
    did NOT produce the thing being judged, so one model's blind spots are not
    rubber-stamped by the same model.
    """
    scout: EngineSpec
    analyst: list[EngineSpec]
    screen: EngineSpec | Literal["cross"]
    validate: EngineSpec
    patch: EngineSpec
    patch_review: EngineSpec | Literal["cross"] | None
    # post-reproduction exploitability triage ("cross" = not the engine that wrote the PoC)
    triage: EngineSpec | Literal["cross"] | None = "cross"


PRESETS: dict[str, Routing] = {
    # Recommended: find with both, judge with the other, prove in the sandbox.
    "cross": Routing(
        scout=EngineSpec(engine="claude", model="haiku"),
        analyst=[EngineSpec(engine="claude", model="opus"), EngineSpec(engine="codex")],
        screen="cross",
        validate=EngineSpec(engine="codex"),
        patch=EngineSpec(engine="claude", model="sonnet"),
        patch_review="cross",
        triage="cross",
    ),
    "claude-only": Routing(
        scout=EngineSpec(engine="claude", model="haiku"),
        analyst=[EngineSpec(engine="claude", model="opus")],
        screen=EngineSpec(engine="claude", model="sonnet"),
        validate=EngineSpec(engine="claude", model="sonnet"),
        patch=EngineSpec(engine="claude", model="sonnet"),
        patch_review=EngineSpec(engine="claude", model="opus"),
        triage=EngineSpec(engine="claude", model="opus"),
    ),
    "codex-only": Routing(
        scout=EngineSpec(engine="codex", effort="low"),
        analyst=[EngineSpec(engine="codex", effort="high")],
        screen=EngineSpec(engine="codex", effort="medium"),
        validate=EngineSpec(engine="codex"),
        patch=EngineSpec(engine="codex"),
        patch_review=EngineSpec(engine="codex", effort="high"),
        triage=EngineSpec(engine="codex", effort="high"),
    ),
    # Single analyst, no patch review: for quick smoke runs.
    "cheap": Routing(
        scout=EngineSpec(engine="claude", model="haiku"),
        analyst=[EngineSpec(engine="claude", model="sonnet")],
        screen=EngineSpec(engine="claude", model="haiku"),
        validate=EngineSpec(engine="claude", model="sonnet"),
        patch=EngineSpec(engine="claude", model="sonnet"),
        patch_review=None,
        triage=None,
    ),
}


class CodexSettings(BaseModel):
    # OpenAI cyber access program for `codex exec --cyber-access-program`.
    # "standard" is explicit on purpose: if your account is approved for Daybreak,
    # the server default may route to it, and Daybreak sessions require hardware-key
    # authentication ("...not authenticated with one of your authorized hardware keys").
    # To use daybreak_blue: re-auth codex with your hardware key, then set it per run.
    # None = let the server decide.
    cyber_access_program: Literal["standard", "daybreak_blue", "daybreak_red"] | None = "standard"
    # codex reports tokens, not dollars. USD per 1M tokens, used for an *estimate* on the dashboard.
    # Set these to your actual plan prices; leave 0 to show tokens only.
    price_input_per_mtok: float = 0.0
    price_cached_input_per_mtok: float = 0.0
    price_output_per_mtok: float = 0.0


class RunConfig(BaseModel):
    # --- engines -------------------------------------------------------------
    preset: str = "cross"
    routing: Routing | None = None  # full override; otherwise PRESETS[preset]
    codex: CodexSettings = Field(default_factory=CodexSettings)

    # --- scope -------------------------------------------------------------
    ref: str | None = Field(None, description="Branch/tag to clone (default branch if empty)")
    include_paths: list[str] = Field(
        default_factory=list,
        description="Only audit these sub-paths, e.g. ['net/ipv4', 'fs/ext4']. "
        "Strongly recommended for huge repos (kernel, browsers).",
    )
    exclude_globs: list[str] = Field(
        default_factory=lambda: [
            "*/test/*", "*/tests/*", "*/testing/*", "*/third_party/*", "*/vendor/*",
            "*/docs/*", "*/doc/*", "*/examples/*", "*/samples/*", "*/benchmarks/*",
            "*/Documentation/*", "*/tools/testing/*", "*_test.*", "*_unittest.*",
        ]
    )
    extensions: list[str] = Field(
        default_factory=lambda: [".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".rs", ".go", ".m", ".mm"]
    )

    # --- funnel sizes (the cost knobs) ---------------------------------------
    scout_batch_size: int = 60          # files per scout call
    max_scout_files: int = 3000         # heuristic pre-filter cap before scout
    max_targets: int = 25               # targets handed to analysts
    max_validate: int = 15              # candidates that get sandbox validation
    max_patch: int = 10

    # --- agent loop limits (the "give-up conditions") ------------------------
    concurrency: int = 4
    validate_attempts: int = 4          # PoC write -> run -> feedback iterations
    validate_timeout_s: int = 900       # wall clock per candidate, all attempts
    sandbox_run_timeout_s: int = 120    # per docker run (build + execute)
    agent_timeout_s: int = 1800         # per single agent call
    per_call_budget_usd: float = 3.0    # claude --max-budget-usd
    run_budget_usd: float = 150.0       # stop scheduling new work beyond this (known + estimated USD)

    # --- sandbox -------------------------------------------------------------
    sandbox_image: str = "hacktor-sandbox:latest"
    sandbox_memory: str = "4g"
    sandbox_cpus: str = "2"
    sandbox_runtime: str = Field("", description="Docker --runtime, e.g. 'runsc' for gVisor (defense in depth). Empty = default runc.")

    # --- validation policy (from the OpenAI pipeline) ------------------------
    validate_mode: Literal["auto", "harness", "kernel-vm"] = Field(
        "auto", description="auto: Linux kernel trees use the KASAN VM, everything else a sanitizer harness")
    validate_privileges: list[str] = Field(
        default_factory=lambda: ["remote-unauthenticated", "remote-authenticated", "local-unprivileged"],
        description="Only findings reachable from these attacker positions are auto-validated; the rest need manual validation.")
    kernel_image: str = "hacktor-kernel:latest"
    kernel_build_timeout_s: int = 5400
    kernel_vm_timeout_s: int = 240

    def resolved_routing(self) -> Routing:
        if self.routing:
            return self.routing
        if self.preset not in PRESETS:
            raise ValueError(f"unknown preset {self.preset!r}; choose from {sorted(PRESETS)}")
        return PRESETS[self.preset]


def cross_of(found_by: str, analysts: list[EngineSpec]) -> EngineSpec:
    """Pick a judge that is not the engine that produced the item. If both found
    it (or only one engine is configured), fall back to the first analyst that
    differs, else the first analyst."""
    producers = set(found_by.split("+")) if found_by else set()
    for spec in analysts:
        if spec.engine not in producers:
            return spec
    other = {"claude": "codex", "codex": "claude"}
    if len(producers) == 1:
        p = next(iter(producers))
        return EngineSpec(engine=other[p])  # type: ignore[arg-type]
    return analysts[0]
