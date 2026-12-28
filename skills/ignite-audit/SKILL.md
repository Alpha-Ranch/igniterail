---
name: ignite-audit
description: Run an adversarial codebase speed, slop, test-quality, and CI audit with cross-family Finder-vs-Defender verification, measured before/after metrics, and human approval gates.
---

# Ignite Audit

Run one mode at a time or run the requested modes in sequence. Apply these rules to every mode.

## Ground rules

1. **Branches and PRs.** Use a branch or worktree for each change and open a PR for review. Never push directly to `main`.
2. **No number, no theory.** Every performance, cost, test, or CI PR needs measured before/after metrics. Record the revisions, workload, environment, sample count, units, and commands so both measurements can be repeated under comparable conditions.
3. **Cross-family Finder vs. Defender.** Assign every candidate finding or optimization to a Defender from a different model family than the Finder. Check eligibility with `igniterail check-review --authors <finder-model> --reviewers <defender-model> --safety-critical`. Include other authors and any designers when checking the proposed change.
   The Defender's job is to prove the code or test is needed or the optimization is flawed. Require evidence from config files, entry points, build scripts, packaging hooks, dynamic imports, external callers, and the last 30 days of failure history.
   Only candidates that survive the challenge advance. Hold candidates when no eligible Defender is available or necessary evidence is missing.
4. **Human approval wall.** Get explicit human approval before deleting code, tests, or data, closing PRs or issues, or merging changes to authentication, billing, or migrations.
5. **Stop rule and handoffs.** Stop iterative optimization after two consecutive rounds yield no verified wins. Around 25 turns, use `igniterail handoff --project <project> --goal <goal> --out STATE.md` to preserve the baseline, decisions, pending candidates, and next step.
6. **Specialist and quota routing.** Run `igniterail memory status` before broad reads and use the memory index to locate entry points. Route file and history scans to `igniterail__context-engineer`. Use a local GPU worker only after `igniterail check-gpu --active <active-workers>` returns exit code 0.
   Route profiling to `igniterail__perf-observability-engineer`, service and data-path investigations to `igniterail__backend-architect`, CI investigations to `igniterail__infra-devops-engineer`, and Defender challenges to `igniterail__code-reviewer`.

## Audit modes

### 01 Agent History Retention

- Check transcript retention settings across installed harnesses. Target at least 180 days of retention.
- Show current settings, gaps or unsupported settings, and proposed config diffs. Wait for explicit approval before editing configs.

### 02 Compute Bottlenecks (COMPUTE WINS)

- Use agent session history to find CPU, RAM, and other compute stalls across codebase and workflow operations. Reproduce stalls with representative inputs.
- Rank small PRs by measured win and label each risk low, medium, or high.

### 03 Slow Tool Calls (TOOL CALL WINS)

- Use agent session history to measure time spent in slow tool calls and waiting for them. Rank by cumulative time and frequency.
- Target 10x faster agent tooling. Open ranked PRs with observed gains and the workloads used to measure them.

### 04 Measured 10x Perf Hunt (10WH)

- Measure startup, rendering, network, database, memory, and background jobs before proposing changes.
- Repeat under degraded conditions including large datasets, slow networks, constrained devices, and dropped connections.
- Open one PR on a branch or worktree per verified win.

### 05 History to Evals

- Collect recurring real-world agent failures from session history and build a minimal reproducible eval that confirms the same failure.
- Record the baseline score, then iterate on skills, prompts, tools, or `AGENTS.md` to improve it. Report the resulting score on the same eval.

### 06 Slop Audit (Report-Only)

- Read every source and test file in full. Record the files covered and any access gaps.
- Look for tests that cannot fail, no-op wrappers, comments that repeat code, triplicated logic, unused legacy shims, and impossible branches.
- Have a cross-family Defender challenge every candidate. Merge duplicate findings so each affected line counts once.
- Return a ranked report with file and line references, evidence, and Defender outcomes. Make zero code edits.

### 07 Cost & Wait-Time Trim

- Look for repeated database trips, over-fetching queries, missing caches, oversized payloads, noisy logs, and idle jobs.
- Have a cross-family Defender challenge every idea. Open one small PR with before/after numbers per survivor.
- Stop after two consecutive rounds with no verified wins.

### 08 PR & Issue Triage (Approval-Gated)

- Review open PRs and issues in parallel within host RAM and CPU budgets and API rate limits.
- Skip items a maintainer touched in the last seven days. Show totals and 20 examples, including the lowest-confidence cases. If fewer qualify, show all of them.
- Present three sample comments and the proposed closures for human approval. Wait for approval before closing anything.

### 09 Test Suite Purge & Faster CI (CI Win)

- Baseline suite runtime and run the suite ten times to detect flakes. Record wall time and intermittent failures.
- Mine 30 days of CI and local failures. Label tests that caught regressions **PROTECTED** and retain them. Flag gaps in failure history.
- Classify remaining tests as **KEEP**, **TRIM**, or **DELETE**. Require cross-family Defender review and explicit human approval before deletion.
- Parallelize or optimize CI, targeting a 2x to 4x speedup. Report measured before/after wall time, estimated 30-day savings using observed run volume, and risk.

*Inspired by Theo's Codebase Speed Playbook, adapted for IgniteRail's cross-family Finder-vs-Defender verification, specialist routing, and human release gates.*
