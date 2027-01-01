# IgniteRail

Map your existing AI subscriptions, gateways, and local GPUs onto 11 specialist engineering agents, 10 skills, and one explicit Decision Model.

**v1.3.0** · **MIT License** · **Python 3.11+** · **Zero Third-Party Dependencies** · **11 Specialists** · **10 Skills** · **31+ Harnesses**

**[Interactive Stack Configurator](https://alpharanchai.com/igniterail/)** · **[Full Documentation](https://alpharanchai.com/igniterail/docs.html)** · **[Decision Model Spec](DECISION_MODEL.md)** · **[Follow @Alpha_RanchAI on X](https://x.com/Alpha_RanchAI)**

![IgniteRail Hero and Live Pipeline](docs/images/hero.png)

## Why IgniteRail?

- **Bring your own stack.** Use the subscriptions, model gateways, and local GPU runtimes you already have.
- **Route work explicitly.** The Decision Model maps tasks to 11 specialist agents and resolves their model slots against your manifest.
- **Sync across 31+ harnesses.** Install the same skills and agent definitions across tools and detect drift with SHA-256 checks.
- **Require independent review and human release approval.** Check reviewer eligibility across model families and verify the exact revision before a human approves release.

## One-command install and quickstart

Install with Python 3.11+ and Git on Windows, macOS, or Linux.

```sh
pip install git+https://github.com/Alpha-Ranch/igniterail.git
```

For an isolated CLI install, choose either command.

```sh
pipx install git+https://github.com/Alpha-Ranch/igniterail.git
uv tool install git+https://github.com/Alpha-Ranch/igniterail.git
```

1. Download `manifest.json` from the [Interactive Stack Configurator](https://alpharanchai.com/igniterail/).
2. From the download directory, apply your stack and check the installation.

   ```sh
   igniterail apply ./manifest.json
   igniterail doctor --json
   ```

3. Run `/igniterail` in a configured harness.

**CLI wizard.** Save the wizard output as `manifest.json` when prompted. Preview sync and check the candidate configuration before applying it with the command above.

```sh
igniterail wizard
igniterail sync --manifest ./manifest.json --dry-run
igniterail doctor --manifest ./manifest.json --json
```

From a local checkout, use `.\bin\igniterail.cmd` on Windows, `./bin/igniterail` on macOS/Linux, or `python -m igniterail --help` on any of these platforms.

## Interactive Stack Configurator

Configure your stack in five browser steps. Choose **Harnesses**, select **Plans** and gateways, set up your **Local GPU**, choose a **Decision Router**, and review the **Playbook**. The configurator runs in your browser with zero telemetry and requires no account. Download `manifest.json`, copy the generated CLI command, or export a shareable link immediately. [Open the configurator](https://alpharanchai.com/igniterail/)

![IgniteRail Interactive Stack Configurator](docs/images/wizard.png)

## 6-phase lifecycle and architecture

```text
Task → specialist agent → model slot → concrete model from your manifest
```

The ten slots are **Lead**, **Sparring**, **Frontend**, **Backend**, **Discovery**, **Routine**, **QA**, **Review**, **Reserve**, and **Local**. The slots give you a stable workflow when your provider mix changes. The four router modes are `deterministic` (default built-in rules), `subscription` (routing inside your harness), `openai` (an OpenAI-compatible endpoint), and `systemone` (a dedicated decision server). HTTP routing falls back to deterministic rules when endpoints are unavailable or confidence is too low.

| Phase | Owner | Exit gate |
| --- | --- | --- |
| 01 Orient | Context engineer | SHA-stamped repository map and a brief of 40 lines or fewer. |
| 02 Spec | Conductor + test engineer | Executable acceptance criteria and human approval. |
| 03 Architecture | Conductor + relevant architects | File boundaries, interfaces, failure strategy, and human approval. |
| 04 Parallel Build | Specialists dispatched by the conductor | Each slice returns its files, exact SHA, and a passing test command. |
| 05 Verify & Cross-Family Review | Test engineer → security engineer → code reviewer | QA `PASS`, security `PASS`, and review `GO` on the same SHA. |
| 06 Human Release | Human release owner | Explicit human approval. |

The workflow starts with deterministic tools when they can answer the question. Independent cross-family review is required for UI work, safety-critical work, and release candidates. If nobody qualifies, the workflow holds. A candidate change triggers a fresh Phase 05 on the new revision. Two failed attempts on a stuck debugging or refactoring task trigger escalation. Around 25 turns, capture the state in a one-page `STATE.md`. [Decision Model Spec](DECISION_MODEL.md)

![IgniteRail Architecture Chart](docs/images/architecture-chart.png)

## 11 specialist agents and 10 built-in skills

Phase coverage and default slots come from the shipped agent definitions. Model IDs show the shipped manifest bindings, which your configured stack can replace.

| Agent | Phase coverage | Default slot | Shipped model | Role |
| --- | --- | --- | --- | --- |
| `igniterail__conductor` | 01–06 | `lead` | `gemini-4-neon` | Own specs, architecture, dispatch, and integration. |
| `igniterail__context-engineer` | 01, on demand throughout | `specialists.discovery` | `gemini-helium` | Map the repository and trace dependencies. |
| `igniterail__backend-architect` | 03, 04 | `specialists.backend` | `gpt-6.3-astra` | Design APIs, service boundaries, and distributed flows. |
| `igniterail__frontend-engineer` | 03, 04 | `specialists.frontend` | `opencode-go/minimax-m4` | Build accessible, responsive interfaces. |
| `igniterail__data-engineer` | 03, 04 | `specialists.backend` | `gpt-6.2-sol` | Design schemas, migrations, queries, and data pipelines. |
| `igniterail__test-engineer` | 02, 04, 05 | `verification.qa` | `gemini-helium` | Define acceptance tests and run functional and browser QA. |
| `igniterail__infra-devops-engineer` | 04, 05, 06 preparation | `routine_workers` | `opencode-go/deepseek-v4.1-flash` | Build CI/CD, containers, and deploy or sync automation. |
| `igniterail__security-engineer` | 03, 05 | `review` | `gemini-4-carbon` | Threat-model changes and verify the release security gate. |
| `igniterail__code-reviewer` | 05 | `verification.independent_review` | `gemini-4-carbon` | Independently review requirements and code quality. |
| `igniterail__debugger` | Any phase, on interrupt | `specialists.backend` | `gpt-6.2-sol` | Reproduce failures and diagnose root causes. |
| `igniterail__perf-observability-engineer` | 03, 05, post-release | `routine_workers` | `local/Qwen4-35B-A3B` | Profile systems and verify load, telemetry, and SLOs. |

| Skill | Use it to |
| --- | --- |
| `igniterail` | Run all six phases with specialist routing and release gates. |
| `ignite-lead` | Lead architecture, dispatch, and integration. |
| `ignite-plan` | Set scope, file ownership, interfaces, and acceptance tests. |
| `ignite-build` | Run bounded implementation slices in parallel. |
| `ignite-verify` | Run tests, QA, and independent review on the exact candidate revision. |
| `ignite-agents` | Match a task and phase to a specialist. |
| `ignite-memory` | Build and query the local codebase index. |
| `ignite-handoff` | Carry work forward in a one-page `STATE.md`. |
| **`ignite-audit`** | Audit performance, cost, code, tests, and CI with measured evidence. |
| **`ignite-design`** | Explore three visual directions, then design screens, brand marks, motion, and copy with visual QA. |

> [!IMPORTANT]
> **`ignite-audit` · No number, no theory.** Performance, cost, test, and CI changes need reproducible before-and-after measurements. A Defender from a different model family challenges each Finder candidate. Stop after two consecutive rounds with zero verified wins. Get explicit human approval before deleting code, tests, or data, closing PRs or issues, or merging changes to authentication, billing, or migrations.

| Mode | What it does |
| --- | --- |
| 01 Agent History Retention | Check transcript retention against a 180-day target and propose configuration edits for approval. |
| 02 Compute Bottlenecks | Reproduce CPU and memory stalls and rank measured improvements by impact and risk. |
| 03 Slow Tool Calls | Rank tool delays by cumulative time and frequency, targeting 10× faster tooling where measured. |
| 04 Measured 10x Perf Hunt | Baseline application performance, repeat under degraded conditions, and open one PR per verified win. |
| 05 History to Evals | Turn recurring agent failures into reproducible evals and measure improvements against the same baseline. |
| 06 Report-Only Slop Audit | Report ranked, Defender-checked findings with file and line references. Makes zero code edits. |
| 07 Cost & Wait-Time Trim | Measure and reduce repeated work, oversized payloads, and idle jobs. |
| 08 Approval-Gated PR & Issue Triage | Skip items touched by maintainers in the last seven days and present proposed comments and closures for approval. |
| 09 Test Suite Purge & Faster CI | Run the suite ten times for flake detection, retain tests that caught regressions in the last 30 days as `PROTECTED`. Require Defender review and human approval before removing any remaining tests, then measure CI gains. |

Audit changes use branches or worktrees and go through PRs. Start with `igniterail memory status`, route scans and profiling to the relevant specialists, and check GPU admission before assigning a local worker. [Audit skill and all six ground rules](skills/ignite-audit/SKILL.md)

> **Design engineering (`ignite-design` + 8 community design skills)**
>
> Explore three visual directions, record the chosen design in `DESIGN.md`, and verify it across viewports. [Built-in design skill](skills/ignite-design/SKILL.md)
>
> Community references include [Huashu Design](https://github.com/alchaincyf/huashu-design), [Stitch Skills](https://github.com/google-labs-code/stitch-skills), [Logo Design Skill](https://github.com/kaankiziltug/logo-design-skill), [transitions.dev](https://github.com/Jakubantalik/transitions.dev), [Oil UI](https://github.com/oil-oil/oil-ui), [Reanimate](https://github.com/NiazMorshed2007/reanimate), [Motion Graphics Skills](https://github.com/charlie947/motion-graphics-skills), and [Better Microcopy](https://github.com/rileycx/better-microcopy).

## Providers, gateways, local GPU, and 31+ harnesses

| Direct plan | Paid tier options in the configurator |
| --- | --- |
| Gemini | $20 / $200 |
| Codex | $20 / $200 |
| Claude | $20 / $100 / $200 |
| xAI Grok / X Subscription | Plus $8 · Premium $30 · Super $100 · Ultra $200 · legacy Heavy $300. [Grok plans](https://grok.com/plans) · [Grok Build](https://grok.com/build) |

**Gateways.** **OpenCode Go** is a paid flat-rate pool with 41 paid models and three plan options in the configurator. Choose from $10 Go, $20 Teams, and $40 Go Plus. IgniteRail also supports OpenRouter, GitHub Copilot, Cursor, DevPass/ClinePass, direct open-weight APIs, and Bedrock/Vertex/Azure.

**Direct Open-Weight APIs.** The direct API pool includes Agnes 3.1 Pro (`agnes-3.1-pro`), Agnes 3.0 Pro (`agnes-3.0-pro`), and Agnes 3.0 Flash (`agnes-3.0-flash`).

**Local GPU.** Agnes 3.1 Flash open weights are identified by `Agnes-AI/Agnes-3.1-Flash`. Use Ollama, LM Studio, llama.cpp, vLLM, or Apple MLX. Local workers consume power and share an exclusive slot. **GPU Quiet Hours** are off by default. When enabled, the gate uses a daylight-saving-aware IANA timezone to block local dispatch during the configured window. Run `igniterail check-gpu --active N` before dispatch. Exit `0` admits another worker and `2` blocks it.

| Built-in harnesses | Names accepted by the CLI |
| --- | --- |
| 22 with a default sync directory | `antigravity`, `codex`, `opencode`, `claude`, `cursor`, `orca`, `copilot`, `windsurf`, `cline`, `roo`, `aider`, `zed`, `kiro`, `amp`, `hermes`, `openhands`, `pi`, `droid`, `warp`, `vibe`, `goose`, `grok-build` |
| 9 path-optional or cloud harnesses | `t3`, `cloudroom`, `capy`, `synara`, `paseo`, `maestri`, `devin`, `paradev`, `traycer` |

Grok Build is the 31st built-in harness. Its default sync path is `~/.grok/skills`. Add another harness with the repeatable `igniterail recommend --custom-harness NAME=PATH` option.

## Full documentation hub

![IgniteRail Documentation Hub](docs/images/docs.png)

[Full Documentation](https://alpharanchai.com/igniterail/docs.html) · [Decision Model Spec](DECISION_MODEL.md)

## CLI reference

Use `igniterail COMMAND --help` for defaults and accepted values. Put `--manifest FILE` and `--local-config FILE` before the command as global options. Commands marked **config** also accept both options after the command. The `apply` command takes the source manifest as a positional argument and accepts `--local-config FILE` after the command.

| Command | Purpose and arguments |
| --- | --- |
| `apply` | Apply `MANIFEST_FILE` as an overlay and sync. `--local-config FILE`, `--dry-run`, `--no-sync`, `--overwrite-quiet-hours`, `--overwrite-router`, `--json`. |
| `wizard` | Interactively recommend and save a stack. |
| `recommend` | Recommend a stack from flags. See the option groups below. |
| `sync` / `install` | Sync managed skills and agents. **Config** · `--dry-run`, repeatable `--harness NAME`. |
| `doctor` | Check configuration, GPU admission, and sync drift. **Config** · `--json`. |
| `agents` | Show active agent bindings. **Config** · `--json`. |
| `decision-model` | Show the active Decision Model. **Config** · `--json`. |
| `route` | Route a `TASK`. **Config** · `--at ISO`, `--active N`, `--json`. |
| `memory` | Index and search the repository. Actions are `build`, `update`, `status`, `query QUESTION [--limit N]`, `explain SYMBOL`, and `note [--decision TEXT] [--lesson TEXT]`. The note action requires at least one of those two options. Each action accepts `--dir DIRECTORY` and `--json`. |
| `init` | Create a starter `STATE.md`. **Config** · `--dir DIRECTORY`. |
| `handoff` | Write a project handoff. **Config** · required `--project NAME` and `--goal TEXT`, optional `--sha REVISION`, `--out FILE`. |
| `check-gpu` | Check admission for another local worker. **Config** · `--at ISO`, `--active N`, `--json`. |
| `check-review` | Check model-family independence. **Config** · required `--authors MODEL ...` and `--reviewers MODEL ...`, optional `--designers MODEL ...`, `--safety-critical`, `--json`. |
| `chart` | Write a standalone HTML architecture chart. **Config** · `--out FILE`. |

For `route` and `check-gpu`, supply an explicit offset or `Z` when using `--at`.

| `recommend option group` | Flags |
| --- | --- |
| Harnesses | `--harnesses NAME,NAME`, `--custom-harness NAME=PATH` |
| Direct plans | `--gemini TIER`, `--codex TIER`, `--claude TIER`, `--grok TIER` |
| Gateways | `--opencode-go [TIER]`, `--openrouter`, `--flat-gateway`, `--direct-open-apis`, `--enterprise-cloud`, `--cursor-pro`, `--copilot` |
| Local GPU | `--local-gpu`, `--local-runtime RUNTIME`, `--quiet-hours`, `--quiet-start HH:MM`, `--quiet-end HH:MM`, `--quiet-tz IANA_ZONE`, `--quiet-days DAYS` |
| Playbook | `--owner NAME`, `--design-system SYSTEM`, `--lead MODEL`, `--pause-pool POOL`, `--override AGENT=MODEL` |
| Router | `--router-mode MODE`, `--router-model MODEL`, `--router-endpoint URL`, `--router-api-key-env ENV_VAR`, `--router-min-confidence NUMBER`, `--router-timeout SECONDS` |
| Output | `--out FILE`, `--json` |

## Local overrides (`~/.igniterail/local.json`)

IgniteRail loads the bundled `manifest.json` by default. Use `--manifest FILE` to choose a different base. One local overlay then merges into it. Objects merge recursively. Lists, scalars, and nulls replace the base value. JSON accepts UTF-8 with an optional byte-order mark.

1. An explicit `--local-config FILE` selects the overlay.
2. Otherwise, IgniteRail checks `IGNITERAIL_LOCAL_CONFIG` if set, or `~/.igniterail/local.json`.
3. If that path is missing, it checks `IGNITESTACK_LOCAL_CONFIG` or `~/.ignitestack/local.json`, then `IGNITEKIT_LOCAL_CONFIG` or `~/.ignitekit/local.json`.

For example, this overlay enables sync to Claude's skills directory.

```json
{
  "harnesses": {
    "claude": {
      "enabled": true,
      "skills_dir": "~/.claude/skills"
    }
  }
}
```

Sync skips enabled harnesses with an empty destination and records SHA-256 digests for installed files in `.igniterail-sync.json`. `doctor` compares the marker and installed files with the packaged sources. Run `sync` again to refresh drifted files.

## Pricing and access

IgniteRail is free and open during launch, with all features available. The core kit runs locally using the Python standard library and requires no IgniteRail account. Provider subscriptions, API usage, and local power are separate costs.

## Tests

```powershell
py -3.11 -m unittest discover -s tests -v
```

## License and community

Released under the [MIT License](LICENSE).

[Star IgniteRail on GitHub](https://github.com/Alpha-Ranch/igniterail) · [Follow @Alpha_RanchAI on X](https://x.com/Alpha_RanchAI)
