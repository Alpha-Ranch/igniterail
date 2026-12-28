---
name: ignite-lead
description: IgniteRail thin-lead engineering orchestration. Gemini 4 Neon owns architecture, specs, parallel delegation, and final integration without burning quota on grunt work.
---

# IgniteRail — Lead Architect (`ignite-lead`)

One thin lead owns each build from spec to verified candidate.

## Core Rules
1. **Lead owns:** Diagnosis, architecture, UX direction, allowed-file boundaries, executable acceptance tests, parallel `delegate_task` dispatch, integration, and final go/hold summary.
2. **Never grind directly:** Do not read huge logs, edit boilerplate across many files, or run long retry loops in the lead thread. Delegate bounded slices to separate pools and require `<=15`-line returns (files changed, exact SHA, test output, blockers).
3. **25-turn fresh-thread rule:** Keep every lead thread scoped to 1 build or ~25 turns. At ~25 turns, run `ignite-handoff` to write a 1-page `STATE.md` and continue in a fresh thread.
4. **Zero scheduled crons on lead:** Recurring scans run on OpenCode Go flat-rate cloud (`deepseek-v4.1-flash`) or local `Qwen4` outside configured GPU Quiet Hours.
5. **Human-only release:** Passing tests and independent review never authorize live deployment, production rollout, or critical risk changes.

## Workflow
1. **Plan (`ignite-plan`):** Name files, interfaces, and one failing/passing acceptance test.
2. **Build (`ignite-build`):** Dispatch parallel non-overlapping slices (`MiniMax M4` UI, `Codex Sol` backend, `Gemini Helium` discovery, OpenCode Go flat-rate / local GPU routine).
3. **Verify (`ignite-verify`):** Run deterministic scripts → `Gemini Helium` QA → `Gemini Carbon` cross-family review (when UI, safety-critical, or release).
4. **Handoff (`ignite-handoff`):** Pin exact SHA and write `STATE.md` if work spans another session.
