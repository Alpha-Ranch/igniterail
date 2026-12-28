---
name: ignite-handoff
description: Compress an IgniteRail lead thread into a 1-page STATE.md at ~25 turns to eliminate quadratic context replay and start a fresh thread cleanly.
---

# IgniteRail — Handoff (`ignite-handoff`)

Trigger whenever a lead thread exceeds ~25 turns or finishes a major milestone.

## Procedure
1. Run `igniterail handoff --project "<name>" --goal "<goal>" --sha "<git-sha>" --out STATE.md` (or write `STATE.md` directly using the 5-section template below).
2. Keep `STATE.md` strictly under **40 lines**:
   - **Goal & Current Status** (2 lines)
   - **Verified Done** (exact SHAs, passing tests, paths — max 5 bullets)
   - **Locked Decisions & Constraints** (max 5 bullets)
   - **Open Blockers / Unknowns** (max 3 bullets)
   - **Exact Next Step** (1 concrete command or brief for the fresh thread)
3. Start a new Neon thread with: `"Read STATE.md and execute the Exact Next Step."`
