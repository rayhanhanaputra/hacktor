"""Structured-output schemas shared by both engines.

Written to satisfy OpenAI strict structured outputs (codex --output-schema):
every object lists all properties in `required` and sets additionalProperties
false; optional values are expressed as nullable types. Claude accepts the same.
"""


def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
NS = {"type": ["string", "null"]}
NI = {"type": ["integer", "null"]}
B = {"type": "boolean"}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}


def enum(*vals: str) -> dict:
    return {"type": "string", "enum": list(vals)}


SCOUT = obj({
    "targets": arr(obj({
        "path": S,
        "priority": {"type": "integer", "minimum": 1, "maximum": 5},
        "attack_surface": S,
        "reason": S,
    })),
})

ANALYST = obj({
    "summary": S,
    "threat_model": S,
    "candidates": arr(obj({
        "title": S,
        "file": S,
        "line": NI,
        "function": NS,
        "bug_class": S,
        "cwe": NS,
        "description": S,
        "violated_invariant": S,
        "source": S,
        "control": S,
        "sink": S,
        "impact": S,
        "attacker_input": S,
        "preconditions": S,
        "counterevidence": S,
        "proof_gaps": S,
        "confidence": enum("low", "medium", "high"),
    })),
})

SCREEN = obj({
    "verdict": enum("keep", "drop"),
    # drop only: "certain" = a concrete guard / unreachable state you can cite in blocking_evidence;
    # "doubtful" = it looks like a false positive but you could not prove it (the AI validator decides)
    "drop_certainty": enum("n/a", "certain", "doubtful"),
    "blocking_evidence": NS,
    "reason": S,
    "severity": enum("critical", "high", "medium", "low", "info"),
    "cvss_score": {"type": "number", "minimum": 0, "maximum": 10},
    "cvss_vector": S,
    "attacker_privilege": enum("remote-unauthenticated", "remote-authenticated", "local-unprivileged",
                               "local-privileged", "physical"),
    "sanitizer_detectable": B,
    "file": S,
    "line": NI,
    "function": NS,
})

POC = obj({
    "give_up": B,
    "notes": S,
    "files": arr(obj({"path": S, "content": S})),
    "build_cmd": S,
    "run_cmd": S,
    "expected_frames": arr(S),
    "kernel_config": arr(S),   # kernel-vm mode only: extra CONFIG_FOO=y options the bug needs
})

AI_VALIDATE = obj({
    # confirmed / refuted are final; needs_poc = run the PoC below in the sandbox and show me the output
    "verdict": enum("confirmed", "refuted", "inconclusive", "needs_poc"),
    "confidence": enum("high", "medium", "low"),
    "reasoning": S,
    "evidence": arr(obj({"file": S, "line": NI, "note": S})),
    "exploit_scenario": S,
    "poc": obj({
        "files": arr(obj({"path": S, "content": S})),
        "build_cmd": S,
        "run_cmd": S,
        "expected_evidence": S,   # what in the output proves the effect
    }),
})

TRIAGE = obj({
    "impact_class": enum("memory-write", "memory-read", "use-after-free", "double-free", "type-confusion",
                         "uninitialized-leak", "info-leak", "dos-only", "logic", "not-security"),
    "exploitability": enum("likely", "plausible", "unlikely", "not-exploitable"),
    "primitive": S,
    "reasoning": S,
    "relevant_mitigations": S,
    "severity": enum("critical", "high", "medium", "low", "info"),
    "cvss_score": {"type": "number", "minimum": 0, "maximum": 10},
    "cvss_vector": S,
})

PATCH = obj({
    "diff": S,
    "explanation": S,
})

PATCH_REVIEW = obj({
    "verdict": enum("approve", "reject"),
    "issues": arr(S),
    "bypasses": arr(S),
    "missed_variants": arr(S),
})
