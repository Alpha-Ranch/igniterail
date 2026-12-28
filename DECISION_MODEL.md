# IgniteRail Decision Model & Routing Specification

**Status:** canonical · **Applies to:** every IgniteRail build · **Source of truth
for slots:** `manifest.json`

This document answers three questions for any task: **which agent** does it,
**which model slot** runs that agent, and **which rules** can stop it. Agents live
in `agents/`. Slots are resolved from your manifest, so the same rules hold whether
you run one subscription or five.

---

## 1. Core idea: tasks route to agents, agents route to slots

```
task ──▶ specialist agent ──▶ model slot ──▶ concrete model (from manifest.json)
                                   │
                                   └─ guardrails: GPU Quiet Hours · family independence
                                      · 2-strike escalation · 25-turn budget
```

Agents never hard-code a model. Each agent declares a `default_slot`; the Intake
Wizard (`igniterail wizard`) fills each slot from the subscriptions you actually
hold. Change subscriptions, re-run the wizard, and routing follows.

### Slots

| Slot | Manifest key | Purpose | Shipped default |
| --- | --- | --- | --- |
| Lead | `lead` | Diagnosis, architecture, dispatch, integration | Gemini 4 Neon |
| Sparring | `sparring` | On-demand systems and security challenge | GPT-6.3 Astra |
| Frontend | `specialists.frontend` | UI, components, visual craft | MiniMax M4 |
| Backend | `specialists.backend` | APIs, data, integration, debugging | GPT-6.2 Sol |
| Discovery | `specialists.discovery` | Repo maps, test prep, context briefs | Gemini Helium |
| Routine | `routine_workers` | Scripts, CI, refactors, scans | Tools → DeepSeek V4.1 Flash |
| QA | `verification.qa` | Functional, browser, regression tests | Gemini Helium |
| Review | `verification.independent_review` | Cross-family independent review | Gemini 4 Carbon |
| Reserve | `specialists.heavy_reserve` | Escalation only, off by default | Claude Fable 5.2 / Opus 5.6 |
| Local | `routine_workers` (`capacity_pool: local-gpu`) | Local coding, profiling & bulk scans (24/7 default; optional Quiet Hours) | Local Qwen4 35B |

"Shipped default" is the bundled manifest. Your wizard output replaces it.

---

## 2. The 6-phase lifecycle

| # | Phase | Owner | Exit gate |
| --- | --- | --- | --- |
| 01 | **Orient** | `context-engineer` | SHA-stamped repo map and a brief of 40 lines or fewer |
| 02 | **Spec** | `conductor` + `test-engineer` | Acceptance criteria are executable · **human approves** |
| 03 | **Architecture** | `conductor` + relevant architects | File boundaries, interfaces, failure strategy · **human approves** |
| 04 | **Parallel Build** | specialists, dispatched by `conductor` | Every slice returns: files, exact SHA, passing test command |
| 05 | **Verify & Cross-Family Review** | `test-engineer` → `security-engineer` → `code-reviewer` | QA `PASS`, security `PASS`, review `GO` — all on the same SHA |
| 06 | **Human Release** | a human | Explicit human approval. No agent holds this gate. |

Rules that hold across phases:

- **Phases do not skip.** A failed gate returns to the phase that can fix it; any
  code change in 05 sends the candidate back through all of 05.
- **Slices in 04 never share a file.** The conductor issues a per-slice allow-list.
- **Returns are 15 lines or fewer:** files changed, exact git SHA, test output,
  blockers.
- **Tools first.** If a linter, test runner, or script can answer, no model runs.

---

## 3. Task → Agent → Model decision table

| Task type | Agent | Slot | Fallback |
| --- | --- | --- | --- |
| Multi-phase build, planning, integration | `conductor` | Lead | Sparring |
| Locate code, map dependencies, compress `STATE.md` | `context-engineer` | Discovery | Routine |
| API contract, service boundary, distributed flow | `backend-architect` | Backend | Sparring |
| Backend module, adapter, integration | `backend-architect` | Backend | Routine (pro tier) |
| Screen, component, layout, styling | `frontend-engineer` | Frontend | Routine (pro tier) |
| Major UI or new product design | `frontend-engineer` + `conductor` | Sparring leads, Lead co-designs | Frontend |
| Schema, migration, index, slow query | `data-engineer` | Backend | Sparring |
| Pipeline, import/export, parser, reader | `data-engineer` | Backend | Routine (pro tier) |
| Acceptance tests, test-first scaffolding | `test-engineer` | Discovery | Routine |
| Functional, browser, mobile, regression QA | `test-engineer` | QA | Routine |
| CI/CD, container, deploy or sync script | `infra-devops-engineer` | Routine | Backend |
| Recurring scheduled job | `infra-devops-engineer` | Routine (cloud during Quiet Hours, Local otherwise) | — never Lead |
| Threat model, auth, secrets, untrusted input | `security-engineer` | Sparring | Reserve |
| Release-wall security gate | `security-engineer` | Sparring or Review (must differ from author family) | Reserve |
| Independent review of UI, safety-critical, release | `code-reviewer` | Review | Any slot passing the family check |
| Bug, failing test, log spike | `debugger` | Backend | Reserve after 2 strikes |
| Complex refactor across modules | `backend-architect` | Backend | Reserve after 2 strikes |
| Mechanical refactor, rename, boilerplate | `infra-devops-engineer` | Routine | Local (outside Quiet Hours) |
| Profiling, load test, SLO, instrumentation | `perf-observability-engineer` | Routine | Backend |
| Bulk log scan, batch analysis | `perf-observability-engineer` | Local (outside Quiet Hours) | Routine (cloud) |

**Selection order when several slots qualify:** deterministic tool → lowest-cost
qualified slot → specialist slot → sparring → reserve. Move up only on evidence
(a failed attempt, a safety flag, real uncertainty), never by default.

---

## 4. Paid flat-rate policy

OpenCode Go is a **paid flat-rate subscription pool**. It is not a free tier.

- **Label it honestly.** Pool labels read `OpenCode Go (flat-rate)`. Never `$0`,
  never "free." Marginal cost per task is low *inside your quota*; the
  subscription itself is a real monthly cost and the quota is finite.
- **Never route to `-free` model variants.** Any model ID ending in `-free` is
  rate-limited and unsuitable for a build pipeline: a throttled worker stalls a
  parallel slice and the conductor waits on it. The router must reject them.
- **Budget it like any pool.** Flat-rate workers are the default for routine
  slices because they are predictable, not because they are costless. Respect
  `guardrails.concurrency.max_per_provider`.
- **Local GPU is not free either.** It costs power and it is exclusive — see §6.

A manifest, chart, or rationale string that shows `$0` beside a paid pool is a
defect and fails review.

---

## 5. 2-strike escalation rule

A **strike** is one failed attempt by a slot to resolve a specific problem: the
fix did not pass the repro, or the slice came back still failing its acceptance
test.

| Strikes | Action |
| --- | --- |
| 0 → 1 | Same slot retries **once**, with the failure evidence and a new hypothesis. |
| 2 | **Stop.** No third attempt on that slot. Escalate to the reserve. |
| Immediate | Skip the count and escalate at once on: safety-critical uncertainty, scope change, or suspected data loss. |

- **Escalation target:** the heavy reserve — **Claude Fable 5.2** or
  **Claude Opus 5.6** (`specialists.heavy_reserve`). It is off by default and
  enabled per escalation.
- **Applies to:** stuck debugging and complex refactors. It does not apply to
  environment faults or a wrong spec — fix those directly; they are not strikes.
- **Escalation packet (required):** the repro command, both failed hypotheses and
  why each was wrong, what has been ruled out, and the current SHA. The reserve
  must not start from zero.
- **After escalation:** the reserve's change is new authorship. It re-enters
  Phase 05, and its family now counts in the review matrix (§7).

Why two: a model that has failed twice on the same problem usually re-derives the
same wrong idea a third time. A stronger or different model is cheaper than the
loop.

---

## 6. Optional GPU Quiet Hours rule

**Optional (OFF by default):** When enabled, you can reserve your local GPU
during a custom weekday window (for example `09:00–17:00` local time for work
calls, rendering, gaming, or daytime workloads).

| Situation | Routing |
| --- | --- |
| Quiet Hours disabled (default) | Local slot is available whenever enabled, **at most one** concurrent local worker (`max_local_gpu: 1`). |
| Inside Quiet Hours window | Local slot is **unavailable**. Redirect to a cloud worker (`quiet_hours_safe: true`). |
| Outside Quiet Hours window | Local slot available, **at most one** concurrent local worker (`max_local_gpu: 1`). |
| Job straddles the window start | Do not start it. A job that cannot finish before the quiet window starts runs on cloud or waits. |
| Gate cannot be evaluated | **Treat as blocked.** Unknown time or missing telemetry is never "allowed." |

- Check before dispatch: `igniterail check-gpu --at <ISO-8601 with offset> --active <N>`.
  Exit `0` admits one more local worker; exit `2` blocks.
- The window is evaluated in your configured IANA timezone, so daylight-saving
  shifts are handled by the gate, not by the caller.
- Configure under `guardrails.quiet_hours`. Enabling or changing the window is a
  human decision made in the wizard or `~/.igniterail/local.json`.

---

## 7. Cross-family independent review matrix

**Builder family ≠ reviewer family, on the exact git SHA delivered.**

Required for: all UI work, all safety-critical work, every release candidate.

| Built by (family) | Eligible reviewer families | Shipped default reviewer |
| --- | --- | --- |
| MiniMax and/or OpenAI | Google, DeepSeek, Qwen, Claude | Gemini 4 Carbon |
| Google (lead designed or built UI) | OpenAI, DeepSeek, Qwen, Claude | GPT-6.2 Sol / GPT-6.3 Astra |
| Google **and** OpenAI both touched it | DeepSeek, Qwen, Claude | Qwen4 Max / DeepSeek V4 Pro |
| Claude reserve touched it | Google, OpenAI, DeepSeek, Qwen (minus other authors) | Gemini 4 Carbon |

The rules behind the table:

1. **Family, not model.** Two models from one vendor share a family and cannot
   review each other. Families are resolved from `model_families` in the
   manifest; a model routed through another harness keeps its true family.
2. **Every author counts.** If three models touched the diff, the reviewer must
   differ from all three.
3. **Safety-critical adds designers.** The reviewer must also differ from every
   model that designed the change.
4. **Exact SHA.** The review names the commit it read. Any later change — however
   small — invalidates QA and review; both re-run on the new SHA.
5. **The reviewer does not fix.** Findings go back to the author; the reviewer
   re-reads the new revision.
6. **No eligible reviewer means `HOLD`.** Never fall back to a same-family pass.
7. **Unknown family means `HOLD`.** A model missing from `model_families` cannot
   author or review gated work until it is classified.

Verify mechanically:
`igniterail check-review --authors <models> --reviewers <models> [--designers <models>] [--safety-critical]`
— exit `0` independent, exit `2` blocked.

---

## 8. 25-turn context handoff rule

**One build or ~25 turns per lead thread, whichever comes first. Then write
`STATE.md` and continue in a fresh thread.**

Every turn replays the whole conversation as input, so cumulative input cost grows
with the *square* of thread length:

| Thread shape | Turns | Cumulative input (illustrative, ~4k tokens added per turn) |
| --- | --- | --- |
| One long thread | 75 | ~11.4M tokens |
| Three threads with `STATE.md` handoffs | 3 × 25 | ~3.9M tokens |

Same work, roughly a third of the input — and the model reasons over a clean page
instead of 70 turns of stale tool output.

`STATE.md` is one page and contains only:

1. **Goal and current status** — one paragraph.
2. **Verified done** — with the exact git SHA and the evidence (test command, QA
   and review verdicts).
3. **Locked decisions and constraints** — what must not be re-litigated.
4. **Open blockers** — each with an owner.
5. **Exact next step** — a command or a named action, not a theme.

It never contains: narrative, dead ends, raw tool output, secrets, or
machine-specific paths. Write it with
`igniterail handoff --project <name> --goal <text> --sha <revision>`; the
`context-engineer` owns the compression.

Specialist threads follow the same budget, but most finish in far fewer turns
because they receive a brief, not a history.

---

## 9. Hard gates (non-negotiable)

- Human-only release. Passing tests and a `GO` review never authorize deployment.
- QA and review cover the **exact** delivered SHA; any change invalidates both.
- No local GPU work inside configured GPU Quiet Hours; at most one local worker outside them.
- No same-family review on gated work; no eligible reviewer means hold.
- No `-free` models in the pipeline; no `$0` label on a paid pool.
- No scheduled or recurring jobs on the lead slot.
- No AI attribution trailers in commits.
- Parsers, readers, and schemas ship with legacy and malformed-input tests.
- A healthy heartbeat never masks an integrity stop; missing telemetry is never
  read as healthy.
- No secrets, personal paths, or organization identifiers in the repo or bundle.

## 10. How the Decision Model wires up

`igniterail apply <manifest>` writes the local overlay and runs the same
harness sync as `igniterail sync` unless you pass `--no-sync`. Sync installs
the managed workflow in the enabled harnesses. The `/igniterail` workflow
uses `igniterail route` in Phase 01, `igniterail check-gpu` before starting
local GPU work, and `igniterail check-review` to verify reviewer eligibility.

| Mode | Routing behavior |
| --- | --- |
| `deterministic` | The CLI selects a specialist with built-in task rules. This is the default. |
| `subscription` | The selected model runs inside the harness in Phase 01. The CLI reports the configured model and pool and uses the deterministic baseline. |
| `openai` | The CLI sends the task and specialist criteria to an OpenAI-compatible chat completions endpoint. Local endpoints require GPU admission. Cloud endpoints remain available during GPU Quiet Hours and can serve as configured fallbacks when a local endpoint is blocked. |
| `systemone` | The CLI sends the task and specialist criteria to the dedicated SystemOne decision server. Every SystemOne endpoint requires GPU admission. Enabled legacy configurations with a SystemOne endpoint continue to work without explicit mode or protocol fields. |

For HTTP routers, use `--router-api-key-env` with an environment variable name
such as `ROUTER_API_KEY`. Set its value in the environment from which the CLI
runs. Keep key values out of manifests, command arguments, and shared logs.
Choose an endpoint trusted to receive engineering task descriptions.

The CLI uses the deterministic baseline when no configured endpoint can be
reached or when confidence falls below the configured threshold. Applying a
manifest with a disabled CLI router preserves an enabled private router by
default. Pass `igniterail apply <manifest> --overwrite-router` to replace it.
