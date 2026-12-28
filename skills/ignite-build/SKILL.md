---
name: ignite-build
description: Dispatch parallel IgniteRail implementation slices across MiniMax M4, Codex Sol, Gemini Helium, and OpenCode Go flat-rate / local GPU workers.
---

# IgniteRail — Build (`ignite-build`)

Execute bounded slices in parallel using `delegate_task` (`isolation: "worktree"` when parallel branches touch the same repo).

## Worker Routing
- **Frontend & UI:** `opencode / opencode-go/minimax-m4` (fast tweaks: `opencode-go/minimax-m3.1-flash`).
- **Backend, APIs & Data:** `codex / gpt-6.2-sol`.
- **Discovery & Test Prep:** `antigravity / gemini-helium` (fallback: `opencode-go/deepseek-v4.1-flash` or `codex / gpt-6.1-terra`).
- **Routine (OpenCode Go flat-rate, always-on):** Tools first, then `opencode-go/deepseek-v4.1-flash`, `opencode-go/deepseek-v4-pro`, `agnes/agnes-3.0-flash`, or `opencode-go/glm-5.4`. Never route to rate-limited `-free` variants.
- **Routine (Local GPU, respects optional Quiet Hours):** Local GPU worker configured in `manifest.json` / `~/.igniterail/local.json` (max 1 slot; verify `igniterail check-gpu` first — paused automatically if GPU Quiet Hours are enabled).

## Worker Brief Contract
Every delegated brief MUST specify:
1. Exact owned files and forbidden protected paths.
2. Acceptance test command to run before replying.
3. Zero AI commit trailers / `Co-Authored-By`, zero printed secrets.
4. **Compact return (`<=15` lines):** changed files, git SHA, test result, open blockers.

## 2-Strike Rule
One correction round max per model-caused failure. On a 2nd failure, stop retrying, write a discriminating repro test, and escalate to the specialist owner.
