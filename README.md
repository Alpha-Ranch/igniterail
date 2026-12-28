# IgniteRail 1.3

IgniteRail maps **any** AI subscriptions, multi-model gateways (OpenRouter, GitHub Copilot, Cursor, OpenCode Go, DevPass/ClinePass, direct APIs, Bedrock/Vertex/Azure), and optional local GPU runtimes (Ollama, LM Studio, llama.cpp, vLLM, Apple MLX) onto **11 specialist engineering agents** and an explicit **Decision Model**. Syncs skills and agent definitions across **31 harnesses + custom paths** with SHA-256 drift detection, enforces cross-family review and optional GPU Quiet Hours, and writes 1-page `STATE.md` handoffs. Requires Python 3.11+ (standard library only).

## Quickstart

Install on Windows, macOS, or Linux with Python 3.11+ and Git:

```sh
pip install git+https://github.com/Alpha-Ranch/igniterail.git
```

For an isolated CLI install, use `pipx install git+https://github.com/Alpha-Ranch/igniterail.git`
or `uv tool install git+https://github.com/Alpha-Ranch/igniterail.git`.

Download a `manifest.json` from the [IgniteRail configurator](https://alpharanchai.com/igniterail/)
and apply it from the directory where you saved it:

```sh
igniterail apply ./manifest.json
```

Or use the interactive wizard and save its output as `manifest.json` when prompted.
Use that file to preview and check your configuration:

```sh
igniterail wizard
igniterail sync --manifest ./manifest.json --dry-run
igniterail doctor --manifest ./manifest.json --json
```

From a local checkout, use `.\bin\igniterail.cmd` on Windows, `./bin/igniterail`
on macOS or Linux, or `python -m igniterail --help` with Python 3.11+.

| Command | Usage |
| --- | --- |
| `wizard` | Interactive stack recommender (harnesses, subscriptions, local GPU & optional GPU Quiet Hours) that writes a custom `manifest.json`. |
| `recommend` | Non-interactive stack recommender (`--harnesses`, `--custom-harness`, `--gemini`, `--codex`, `--claude`, `--grok`, `--openrouter`, `--copilot`, `--cursor-pro`, `--opencode-go`, `--flat-gateway`, `--direct-open-apis`, `--enterprise-cloud`, `--local-gpu`, `--local-runtime`, `--quiet-hours`, `--design-system`, `--out`, `--json`). |
| `agents` | Print all 11 specialist agent bindings (`conductor` through `perf_observability_engineer`). Supports `--json`. |
| `decision-model` | Print the 6-phase lifecycle, task-to-agent routing rules, 2-strike escalation, GPU Quiet Hours policy, and cross-family review rules. Supports `--json`. |
| `route` | Route a task description to one of the 11 specialist agents using an optional local decision model (e.g. `nemotron-3.5-decision-8b` outside quiet hours) with deterministic fallback. Supports `--at ISO` and `--json`. |
| `sync` / `install` | Copy IgniteRail skills and `agents/*.md` to enabled harnesses with SHA-256 verification. Preview with `--dry-run`. |
| `doctor` | Check the manifest, overlay presence, Python, GPU admission, and installed skill/agent drift. Supports `--json`. |
| `init` | Create an initial `STATE.md` with `--dir DIRECTORY`. Re-running preserves an existing handoff. |
| `check-gpu` | Check admission for one extra local worker. Use `--at ISO`, `--active N`, and optionally `--json`. |
| `check-review` | Supply `--authors MODEL ...` and `--reviewers MODEL ...`, with optional `--designers MODEL ...`, `--safety-critical`, and `--json`. |
| `handoff` | Write `STATE.md` with `--project NAME --goal TEXT`, plus optional `--sha REVISION` and `--out FILE`. |
| `chart` | Render the engineering roles, 11 agents, and Decision Model as standalone HTML with optional `--out FILE`. |

See [DECISION_MODEL.md](DECISION_MODEL.md) for the full routing specification and `agents/` for all 11 specialist agent definitions. Static web frontend lives in `web/index.html`.

The optional GPU Quiet Hours gate is **disabled by default** in the shipped manifest. When enabled (e.g. `09:00`–`17:00` local time to keep your GPU free during work calls, gaming, or rendering), local workers redirect to cloud workers during that window. Use an explicit UTC offset or `Z` when supplying `--at`. Checks return 0 for success and 2 for blocked or invalid inputs.

## Local overrides

The kit reads its bundled `manifest.json` and merges the optional `~/.igniterail/local.json`. Objects merge recursively. Lists, scalars, and nulls replace the original value. Select a different overlay using `--local-config FILE` or `IGNITERAIL_LOCAL_CONFIG`. The command-line option takes precedence. If the IgniteRail overlay is missing, the kit checks the legacy IgniteStack overlay (`IGNITESTACK_LOCAL_CONFIG` or `~/.ignitestack/local.json`), then the IgniteKit overlay (`IGNITEKIT_LOCAL_CONFIG` or `~/.ignitekit/local.json`). Use `--manifest FILE` to select another manifest. Each JSON file accepts UTF-8 with an optional byte-order mark.

To enable a harness and set its destination, add an entry such as:

```json
{
  "harnesses": {
    "claude": {"enabled": true, "skills_dir": "~/.claude/skills"}
  }
}
```

Sync skips enabled harnesses with an empty destination and records SHA-256 digests in a `.igniterail-sync.json` marker. Doctor compares the marker and installed skill files with the packaged sources. A skill that needs updating can be refreshed by running sync again.

## Pricing & Access

IgniteRail is 100% free during launch, with all features unlocked. The core kit runs locally on Python 3.11+ using only the standard library, with zero accounts and zero network calls required for access.

## Tests

```powershell
py -3.11 -m unittest discover -s tests -v
```
