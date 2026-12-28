---
name: ignite-verify
description: Run IgniteRail verification — deterministic tests, Gemini Helium QA, and cross-family independent review on the exact integrated revision.
---

# IgniteRail — Verify (`ignite-verify`)

Verify one integrated candidate at its exact git SHA (or manifest SHA-256). Any edit after testing or review invalidates both.

## 3-Step Gate
1. **Deterministic checks first (0 tokens):** Run unit tests, integration tests, linters, and `igniterail check-review` / `igniterail check-gpu`.
2. **Functional & Browser QA:** Delegate behavioral, browser, compatibility, and recovery checks to `antigravity / gemini-helium` (`opencode-go/deepseek-v4.1-flash` overflow).
3. **Cross-Family Independent Review** *(required ONLY for UI, safety-critical/incidents, and release candidates)*:
   - **MiniMax + Sol built** → `antigravity / gemini-4-carbon`
   - **Neon designed + UI** → `codex / gpt-6.2-sol` or `codex / gpt-6.3-astra`
   - **Neon + Sol touched** → `opencode-go/qwen4-max` or `opencode-go/deepseek-v4-pro`
   - Safety-critical work requires a different underlying model family from every implementer. No eligible reviewer means hold.

## Release Wall
Report exact revision, verified behaviors, known gaps, and rollback path. Never treat passing tests as live-release authorization.
