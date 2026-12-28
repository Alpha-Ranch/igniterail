---
name: ignite-agents
description: Find the IgniteRail specialist for each engineering phase and task.
---

# IgniteRail specialists

Dispatch using `igniterail__<slug>` when native agents are available. Read the listed spec before dispatch. Installed copies of the specs sit alongside this skill, and source copies are under `agents/`. Use `igniterail route "<task>"` for the configured model and fallback.

| Agent spec | Phase | Role | Dispatch when |
| --- | --- | --- | --- |
| `conductor.md` | 01–06 (owns the whole lifecycle) | Orchestrator — brainstorm to ship | A lead needs to coordinate checkpoints, workers, and the integrated candidate. |
| `context-engineer.md` | 01 Orient (and on demand in every phase) | Codebase memory and token economy | Work needs the local memory map, entry points, or targeted context. |
| `backend-architect.md` | 03 Architecture, 04 Parallel Build | APIs, service boundaries, distributed flows | A change introduces service contracts, state transitions, or distributed failure modes. |
| `frontend-engineer.md` | 03 Architecture, 04 Parallel Build | Accessible, responsive, well-crafted UI | A user-facing feature needs interface design or implementation. |
| `data-engineer.md` | 03 Architecture, 04 Parallel Build | Schemas, migrations, queries, pipelines | Work changes stored data, query behavior, or a data pipeline. |
| `test-engineer.md` | 02 Spec, 04 Parallel Build, 05 Verify | Test strategy, E2E, and visual QA | Acceptance criteria, fixtures, behavior checks, or regressions need coverage. |
| `infra-devops-engineer.md` | 04 Parallel Build, 05 Verify, 06 Human Release (prepares only) | CI/CD, containers, deploy and sync automation | Work needs a pipeline, deployment preparation, or a rollback rehearsal. |
| `security-engineer.md` | 03 Architecture, 05 Verify (hard gate) | Threat modeling, auth, and the release wall | Work touches trust boundaries, authentication, authorization, or sensitive handling. |
| `code-reviewer.md` | 05 Verify & Cross-Family Review | Two-stage cross-family independent review | The exact tested revision needs independent spec and code review. |
| `debugger.md` | Any phase (interrupt-driven) | Root-cause investigation and incident repair | A bug, test failure, or incident needs a reproducible diagnosis. |
| `perf-observability-engineer.md` | 03 Architecture, 05 Verify, post-release | Profiling, load, metrics, traces, SLOs | Work needs profiling, capacity evidence, or observability checks. |
