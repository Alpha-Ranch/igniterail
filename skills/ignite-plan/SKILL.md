---
name: ignite-plan
description: Frame a bounded IgniteRail engineering brief with file ownership, interfaces, acceptance tests, and explicit worker assignments before writing code.
---

# IgniteRail — Plan (`ignite-plan`)

Before dispatching any builder, produce a crisp 10-line build frame:

1. **Objective:** One sentence naming the user-visible outcome.
2. **Allowed files:** Exact paths each worker owns (zero overlapping edits across parallel workers).
3. **Interfaces & compatibility:** For any parser/schema/reader/API, require tests for valid, legacy, nullable, malformed (deep nesting / bad UTF-8), boundary, and downstream outputs.
4. **Acceptance test:** Exact command that fails before the change and passes after.
5. **Worker assignment:** Pick the lowest-cost qualified worker per slice from `manifest.json` (`MiniMax M4` UI, `Codex Sol` backend, `Gemini Helium` discovery, OpenCode Go flat-rate / local Qwen4 routine). Consult `GPT-6.3 Astra` only when systems complexity justifies it.
6. **Reviewer reservation:** If the change touches UI, safety-critical paths, or a release candidate, reserve an uninvolved cross-family reviewer before building.
