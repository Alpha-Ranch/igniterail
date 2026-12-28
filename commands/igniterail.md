# /igniterail

Run the requested engineering task as `igniterail__conductor`. Apply explicit user instructions and existing approvals before workflow defaults. Use the `igniterail`, `ignite-agents`, and `ignite-memory` skills.

1. **01 Orient (Phase 0 memory preflight).** Run `igniterail memory status` before broad repository reads or searches. Build or update the index as needed, then query it for entry points and tests. Run `igniterail route "<task>"` to select specialists through the Decision Model. For a bug or incident, start with `igniterail__debugger` to establish a reproducible failure before proposing a repair.
2. **02 Spec.** Agree on scope and executable acceptance criteria. Pause for the **Spec checkpoint**.
3. **03 Architecture.** Choose contracts, boundaries, failure handling, specialists, and owned files. Pause for the **Architecture checkpoint**.
4. **04 Parallel Build.** Give each `igniterail__*` specialist one bounded slice and its acceptance check. Run `igniterail check-gpu` before local GPU dispatch. Integrate the slices into one candidate and run `igniterail memory update`.
5. **05 Verify & Cross-Family Review.** Test the candidate and record its exact Git SHA. Run `igniterail check-review` with the implementer, designer, and reviewer models. When independent review is required, hold for a cross-family verdict on the exact tested SHA. Any revision change requires fresh test and review evidence.
6. **06 Human Release.** At the **Release checkpoint**, present the SHA, evidence, and recovery plan. Stop at the human-only release wall until the user explicitly approves release.

Allow one correction after the first model-caused failure. On the second strike, escalate with the reproducer and evidence. Fix specification and environment faults directly. At about 25 turns, write `STATE.md` with `igniterail handoff` and carry it into a fresh thread.
