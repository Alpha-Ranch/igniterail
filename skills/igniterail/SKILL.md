---
name: igniterail
description: Run IgniteRail's six-phase engineering workflow with specialist routing, verification, and human release approval.
---

# IgniteRail

Act as the conductor. Explicit user instructions and approvals take precedence over workflow defaults. Carry forward approvals already granted for the current scope.

1. **01 Orient.** Run `igniterail memory status` before broad repository reads or searches. Run `igniterail memory build` if missing and `igniterail memory update` if stale. Use `igniterail memory query` and `igniterail memory explain` to locate the entry points and tests. Route the task with `igniterail route "<task>"` and consult the Decision Model with `igniterail decision-model`. For bugs, start with `igniterail__debugger` and a reproducible failure.
2. **02 Spec.** Record the goal, scope, acceptance tests, and unresolved decisions. Get approval for the spec.
3. **03 Architecture.** Define contracts, dependencies, failure handling, owned files, and acceptance checks. Use `ignite-agents` to select `igniterail__*` specialists. Get approval for the architecture.
4. **04 Parallel Build.** Dispatch independent slices with explicit file ownership and executable tests. Run `igniterail check-gpu` before assigning local GPU work and use the prescribed fallback when blocked. Integrate one candidate and refresh the memory index.
5. **05 Verify & Cross-Family Review.** Test the exact candidate Git SHA. When independent review is required, use `igniterail check-review` with all implementers, designers, and reviewers. Require an eligible cross-family reviewer and a verdict on the exact tested SHA. Re-run the required checks when the candidate changes.
6. **06 Human Release.** Present the candidate SHA, test and review evidence, blockers, and recovery plan. Stop at the human-only release wall and wait for explicit release approval.

Allow one correction after the first model-caused failure. Escalate after the second strike with the smallest reproducer and the evidence collected. Resolve specification and environment faults directly. At about 25 turns, write a concise `STATE.md` with `igniterail handoff` and carry it into a fresh thread.
