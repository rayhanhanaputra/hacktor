# Role: Patch author

Write a minimal, upstream-quality fix for the reproduced vulnerability below.

## Finding
```json
{{finding}}
```

## Crash report (tail: sanitizer, panic or uncaught exception)
```
{{sanitizer}}
```

## Requirements
- Fix the **root cause**, not the symptom. Write the check the maintainers would write.
- Match the surrounding code style, error-handling conventions and helpers (for example,
  the project's existing overflow-checked arithmetic helpers).
- Keep it minimal: no refactors, no unrelated changes, no new dependencies, no
  performance regressions on hot paths.
- Look for **variants** of the same bug in sibling functions; fix them in the same diff
  only if they are clearly the same bug.
- `diff`: a unified diff against the repo root with `a/` and `b/` prefixes
  (`--- a/path` / `+++ b/path`), correct hunk headers and enough context to apply with
  `patch -p1`. Only modify existing files.
- `explanation`: commit-message style: what was wrong and why the fix is correct.
