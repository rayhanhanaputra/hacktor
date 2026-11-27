"""Run configuration. Every field can be overridden per run from the API / CLI."""
from __future__ import annotations

import os
import warnings
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = BACKEND_DIR / "prompts"
DATA_DIR = Path(os.environ.get("HACKTOR_DATA_DIR", BACKEND_DIR / "data"))
DB_PATH = DATA_DIR / "hacktor.db"
REPOS_DIR = DATA_DIR / "repos"
WORK_DIR = DATA_DIR / "work"

EngineName = Literal["claude", "codex", "gateway"]  # gateway = the OpenAI-compatible one in Settings → Engines

# Routing has a stage called "validate", which shadows a deprecated BaseModel method; harmless.
warnings.filterwarnings("ignore", message='Field name "validate"')


# Model / effort names end up as CLI arguments: keep them to plain identifiers.
CLI_TOKEN = r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}$"
MODEL_ID = r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,119}$"  # gateway model IDs look like "provider/model"


class EngineSpec(BaseModel):
    engine: EngineName
    model: str | None = Field(None, pattern=MODEL_ID)    # None -> the engine's own default (codex: ~/.codex/config.toml; gateway: Settings)
    effort: str | None = Field(None, pattern=CLI_TOKEN)  # claude: --effort; codex: model_reasoning_effort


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
    # AI validator for every finding the sandbox can't decide (non-crash bugs, privilege-gated,
    # over the PoC limit, no Docker). "cross" = not the engine that found it. None = manual.
    ai_validate: EngineSpec | Literal["cross"] | None = "cross"

    @field_validator("analyst")
    @classmethod
    def _analysts(cls, v: list[EngineSpec]) -> list[EngineSpec]:
        # analyst work is keyed per engine (one session per target per engine)
        if not v:
            raise ValueError("at least one analyst engine is required")
        if len({s.engine for s in v}) != len(v):
            raise ValueError("each engine may appear only once among the analysts")
        return v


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
        ai_validate=EngineSpec(engine="claude", model="opus"),
    ),
    "codex-only": Routing(
        scout=EngineSpec(engine="codex", effort="low"),
        analyst=[EngineSpec(engine="codex", effort="high")],
        screen=EngineSpec(engine="codex", effort="medium"),
        validate=EngineSpec(engine="codex"),
        patch=EngineSpec(engine="codex"),
        patch_review=EngineSpec(engine="codex", effort="high"),
        triage=EngineSpec(engine="codex", effort="high"),
        ai_validate=EngineSpec(engine="codex", effort="high"),
    ),
    # Everything on the custom OpenAI-compatible gateway (its default model from Settings → Engines).
    "gateway-only": Routing(
        scout=EngineSpec(engine="gateway"),
        analyst=[EngineSpec(engine="gateway")],
        screen=EngineSpec(engine="gateway"),
        validate=EngineSpec(engine="gateway"),
        patch=EngineSpec(engine="gateway"),
        patch_review=EngineSpec(engine="gateway"),
        triage=EngineSpec(engine="gateway"),
        ai_validate=EngineSpec(engine="gateway"),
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
        ai_validate=EngineSpec(engine="claude", model="sonnet"),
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
    price_input_per_mtok: float = Field(0.0, ge=0)
    price_cached_input_per_mtok: float = Field(0.0, ge=0)
    price_output_per_mtok: float = Field(0.0, ge=0)

    def priced(self) -> bool:
        return any((self.price_input_per_mtok, self.price_cached_input_per_mtok, self.price_output_per_mtok))


DOCKER_IMAGE = r"^[a-z0-9][a-z0-9._/:@-]{0,199}$"

# Source files in scope. Every mainstream language, so any repository can be audited.
DEFAULT_EXTENSIONS = [
    # memory-unsafe / systems
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".m", ".mm", ".rs", ".go", ".zig", ".swift",
    # JVM
    ".java", ".kt", ".kts", ".scala", ".groovy",
    # web / scripting
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue", ".svelte", ".py", ".php", ".rb", ".pl", ".pm", ".lua",
    # .NET and others
    ".cs", ".fs", ".vb", ".dart", ".ex", ".exs", ".erl", ".hs", ".sol",
]
DEFAULT_EXCLUDES = [
    "*/test/*", "*/tests/*", "*/testing/*", "*/__tests__/*", "*/spec/*", "*/third_party/*", "*/vendor/*",
    "*/node_modules/*", "*/dist/*", "*/build/*", "*/target/*", "*/.venv/*", "*/site-packages/*",
    "*/docs/*", "*/doc/*", "*/examples/*", "*/samples/*", "*/benchmarks/*",
    "*/Documentation/*", "*/tools/testing/*", "*_test.*", "*_unittest.*", "*Test.java", "*Tests.java",
    "*.test.*", "*.spec.*", "*/test_*.py", "*.min.js", "*.d.ts",
]
# What older settings stored before every language was in scope (migrated to the lists above).
LEGACY_EXTENSIONS = [".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".rs", ".go", ".m", ".mm"]
LEGACY_EXCLUDES = [
    "*/test/*", "*/tests/*", "*/testing/*", "*/third_party/*", "*/vendor/*",
    "*/docs/*", "*/doc/*", "*/examples/*", "*/samples/*", "*/benchmarks/*",
    "*/Documentation/*", "*/tools/testing/*", "*_test.*", "*_unittest.*",
]


class RunConfig(BaseModel):
    # --- engines -------------------------------------------------------------
    preset: str = "cross"
    routing: Routing | None = None  # full override; otherwise PRESETS[preset]
    codex: CodexSettings = Field(default_factory=CodexSettings)
    # Use the configured OpenAI-compatible gateway for PoC generation only.
    validate_gateway: bool = False
    gateway_model: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")

    # --- scope -------------------------------------------------------------
    ref: str | None = Field(None, description="Branch/tag to clone (default branch if empty)")
    commit: str | None = Field(None, pattern=r"^[0-9a-fA-F]{7,40}$",
                               description="Audit this exact commit (benchmarks: the parent of a CVE's fix)")
    include_paths: list[str] = Field(
        default_factory=list,
        description="Only audit these sub-paths, e.g. ['net/ipv4', 'fs/ext4']. "
        "Strongly recommended for huge repos (kernel, browsers).",
    )
    exclude_globs: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDES))
    extensions: list[str] = Field(default_factory=lambda: list(DEFAULT_EXTENSIONS))

    @field_validator("extensions", mode="before")
    @classmethod
    def _exts(cls, v: Any) -> Any:
        # the old C/C++/Rust/Go-only default (saved settings, re-runs of old audits) means "the default"
        if v == LEGACY_EXTENSIONS:
            return list(DEFAULT_EXTENSIONS)
        if isinstance(v, list):  # accept "java" as well as ".java"
            return [e if not isinstance(e, str) or e.startswith(".") else "." + e for e in (x.strip() for x in v if isinstance(x, str)) if e]
        return v

    @field_validator("exclude_globs", mode="before")
    @classmethod
    def _excl(cls, v: Any) -> Any:
        return list(DEFAULT_EXCLUDES) if v == LEGACY_EXCLUDES else v

    # --- funnel sizes (the cost knobs) ---------------------------------------
    scout_batch_size: int = Field(60, ge=1, le=500)       # files per scout call
    max_scout_files: int = Field(3000, ge=1, le=100000)   # heuristic pre-filter cap before scout
    max_targets: int = Field(25, ge=1, le=1000)           # targets handed to analysts
    max_validate: int = Field(15, ge=0, le=1000)          # candidates that get sandbox validation
    max_patch: int = Field(10, ge=0, le=1000)
    max_ai_validate: int = Field(10, ge=0, le=1000)    # findings the AI validator judges (sandbox couldn't decide)
    ai_poc_rounds: int = Field(2, ge=0, le=5)          # sandbox PoC rounds the AI validator may ask for per finding

    # --- agent loop limits (the "give-up conditions") ------------------------
    concurrency: int = Field(4, ge=1, le=32)
    validate_attempts: int = Field(4, ge=1, le=20)        # PoC write -> run -> feedback iterations
    validate_timeout_s: int = Field(900, ge=30)           # wall clock per candidate, all attempts
    sandbox_run_timeout_s: int = Field(180, ge=10)        # per docker run (build + execute)
    agent_timeout_s: int = Field(1800, ge=60)             # per single agent call
    agent_retries: int = Field(2, ge=0, le=5)             # retries after a transient engine error (backoff 30s, 90s, ...)
    per_call_budget_usd: float = Field(3.0, gt=0)         # claude --max-budget-usd
    run_budget_usd: float = Field(150.0, gt=0)            # stop scheduling new work beyond this (known + estimated USD)
    run_token_budget: int = Field(0, ge=0)                # 0 = off; else stop scheduling new work past this many tokens
                                                          # (in + out, every engine). The gateway reports tokens, not USD.

    # --- sandbox -------------------------------------------------------------
    sandbox_image: str = Field("hacktor-sandbox:latest", pattern=DOCKER_IMAGE)
    sandbox_memory: str = Field("4g", pattern=r"^\d+(\.\d+)?[bkmgBKMG]?$")
    sandbox_cpus: str = Field("2", pattern=r"^\d+(\.\d+)?$")
    sandbox_runtime: str = Field("", pattern=r"^[A-Za-z0-9._-]{0,40}$",
                                 description="Docker --runtime, e.g. 'runsc' for gVisor (defense in depth). Empty = default runc.")

    # --- storage -------------------------------------------------------------
    install_deps: bool = Field(False, description="Before PoCs run, install the project's dependencies (pip, npm, "
                               "composer, bundler, maven, dotnet, go, cargo) and build C/C++ projects with ASan, so PoCs exercise the "
                               "real code. This one install container has network access; PoC containers never do.")
    deps_timeout_s: int = Field(2400, ge=60, le=14400)    # install / build step, once per audit
    keep_clone: bool = Field(False, description="Keep the cloned repository after the audit finishes (it is deleted by "
                                                "default; revalidation clones the latest commit anyway).")

    # --- validation policy (from the OpenAI pipeline) ------------------------
    validate_mode: Literal["auto", "harness", "kernel-vm"] = Field(
        "auto", description="auto: Linux kernel trees use the KASAN VM, everything else a sanitizer harness")
    validate_privileges: list[str] = Field(
        default_factory=lambda: ["remote-unauthenticated", "remote-authenticated", "local-unprivileged"],
        description="Only findings reachable from these attacker positions are auto-validated; the rest need manual validation.")
    kernel_image: str = Field("hacktor-kernel:latest", pattern=DOCKER_IMAGE)
    kernel_build_timeout_s: int = Field(5400, ge=300)
    kernel_vm_timeout_s: int = Field(240, ge=30)

    def uses_codex(self) -> bool:
        r = self.resolved_routing()
        specs = [r.scout, *r.analyst, r.validate, r.patch] + [x for x in (r.screen, r.patch_review, r.triage, r.ai_validate)
                                                               if isinstance(x, EngineSpec)]
        cross = any(x == "cross" for x in (r.screen, r.patch_review, r.triage, r.ai_validate))
        return any(s.engine == "codex" for s in specs) or cross  # "cross" judges with the other engine

    def uses_gateway(self) -> bool:
        r = self.resolved_routing()
        specs = [r.scout, *r.analyst, r.validate, r.patch, r.screen, r.patch_review, r.triage, r.ai_validate]
        return any(isinstance(s, EngineSpec) and s.engine == "gateway" for s in specs)

    def resolved_routing(self) -> Routing:
        if self.routing:
            r = self.routing
        elif self.preset not in PRESETS:
            raise ValueError(f"unknown preset {self.preset!r}; choose from {sorted(PRESETS)}")
        else:
            r = PRESETS[self.preset]
        if self.validate_gateway:  # older settings: "use the gateway for validation"
            r = r.model_copy(update={"validate": EngineSpec(engine="gateway", model=self.gateway_model)})
        return r


def cross_of(found_by: str, analysts: list[EngineSpec]) -> EngineSpec:
    """Pick a judge that is not the engine that produced the item. If both found
    it (or only one engine is configured), fall back to the first analyst that
    differs, else the first analyst."""
    producers = set(found_by.split("+")) if found_by else set()
    for spec in analysts:
        if spec.engine not in producers:
            return spec
    other = {"claude": "codex", "codex": "claude", "gateway": "claude"}
    if len(producers) == 1:
        p = next(iter(producers))
        return EngineSpec(engine=other[p])  # type: ignore[arg-type]
    return analysts[0]
