"""Build an IgniteRail manifest from selected harnesses and model access."""

from collections.abc import Collection
from datetime import time
import math
import re

from .config import ConfigError, KIT_ROOT, read_json_object, validate_manifest

from .guardrails import identify_model

HARNESS_NAMES = (
    "antigravity", "t3", "codex", "opencode", "claude", "cursor", "orca",
    "copilot", "windsurf", "hermes", "cline", "roo", "aider", "zed", "kiro", "amp",
    "cloudroom", "capy", "synara", "paseo", "openhands", "maestri", "devin",
    "paradev", "pi", "droid", "warp", "vibe", "goose", "traycer", "grok-build",
)
SUBSCRIPTION_TIERS = {
    "gemini": (0, 20, 200),
    "codex": (0, 20, 200),
    "claude": (0, 20, 100, 200),
    "grok": (0, 8, 30, 100, 200, 300),
    "opencode_go": (0, 10, 20, 40),
}
GATEWAY_POOLS = {
    "openrouter": "OpenRouter",
    "flat_gateway": "DevPass / ClinePass",
    "direct_open_apis": "Direct Open-Weight APIs",
    "enterprise_cloud": "Bedrock / Vertex / Azure",
    "cursor_pro": "Cursor",
    "copilot": "GitHub Copilot",
}
OPENCODE_GO_LABELS = {10: "OpenCode Go $10", 20: "OpenCode Go Teams $20", 40: "OpenCode Go Plus $40"}
GROK_LABELS = {
    8: "xAI Grok Plus $8",
    30: "xAI Grok Premium $30",
    100: "xAI Grok Super $100",
    200: "xAI Grok Ultra $200",
    300: "xAI Grok Heavy $300",
}
POOL_LABELS = {**GATEWAY_POOLS, "grok": "xAI Grok", "opencode_go": "OpenCode Go", "local_gpu": "Local GPU"}
LOCAL_RUNTIMES = ("ollama", "lm-studio", "llama.cpp", "vllm", "mlx")
ROUTER_MODES = ("deterministic", "subscription", "openai", "systemone")
ROUTER_DEFAULT_ENDPOINT = {
    "openai": "http://127.0.0.1:11434/v1/chat/completions",
    "systemone": "http://127.0.0.1:8085/v1/systemone",
}
ROUTER_DEFAULT_MODEL = {
    "openai": "qwen3:8b",
    "systemone": "nemotron-3.5-decision-8b",
}
OPEN_POOLS = {
    "opencode_go": ("opencode", POOL_LABELS["opencode_go"]),
    "openrouter": ("openrouter", GATEWAY_POOLS["openrouter"]),
    "flat_gateway": ("gateway", GATEWAY_POOLS["flat_gateway"]),
    "direct_open_apis": ("api", "Direct APIs"),
}
DESIGN_SYSTEMS = {
    "apple-hig": {
        "id": "apple-hig",
        "name": "Apple HIG",
        "spacing_scale": "4px/8px clarity rhythm",
        "focus": "Effortless navigation, crisp typography, accessibility",
    },
    "material-3": {
        "id": "material-3",
        "name": "Material Design 3",
        "spacing_scale": "4px/8px adaptive panes",
        "focus": "Adaptive layouts scaling cleanly across mobile, tablet, and desktop",
    },
    "fluent-2": {
        "id": "fluent-2",
        "name": "Microsoft Fluent 2",
        "spacing_scale": "Strict 4px ramp",
        "focus": "Tight 4px spacing rules and balanced component alignment",
    },
    "ibm-carbon": {
        "id": "ibm-carbon",
        "name": "IBM Carbon",
        "spacing_scale": "Structured 8px/16-col tokens",
        "focus": "Structured spacing tokens and clean enterprise grids",
    },
    "atlassian": {
        "id": "atlassian",
        "name": "Atlassian Design",
        "spacing_scale": "8px breathing rhythm",
        "focus": "Smart 8px rhythm and breathing room without cramped screens",
    },
    "ant-design": {
        "id": "ant-design",
        "name": "Ant Design",
        "spacing_scale": "8px dense 24-col grid",
        "focus": "Data-heavy dashboards and structured enterprise layouts",
    },
}

NEON = "gemini-4-neon"
HELIUM = "gemini-helium"
HYDROGEN = "gemini-4-hydrogen"
CARBON = "gemini-4-carbon"
ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"
TERRA = "gpt-6.1-terra"
FABLE = "claude-fable-5-2"
OPUS = "claude-opus-5-6"
SONNET = "claude-sonnet-5-6"
HAIKU = "claude-haiku-5-5"
DEEPSEEK_PRO = "opencode-go/deepseek-v4-pro"
DEEPSEEK_FLASH = "opencode-go/deepseek-v4.1-flash"
MINIMAX = "opencode-go/minimax-m4"
MINIMAX_FLASH = "opencode-go/minimax-m3.1-flash"
QWEN_MAX = "opencode-go/qwen4-max"
OPENCODE_GO_EXTRA_MODELS = (
    "opencode-go/glm-5.4",
    "opencode-go/kimi-k3.1-pro",
    "opencode-go/grok-4.7",
    "opencode-go/gemini-4-argon",
    "opencode-go/claude-haiku-5-5",
    "opencode-go/gpt-6-luna",
    "opencode-go/gpt-5.6-luna",
    "opencode-go/deepseek-v4.1-flash-fast",
    "opencode-go/minimax-m3",
    "opencode-go/qwen3.8-max",
    "opencode-go/qwen3.8-flash",
    "opencode-go/qwen3.7-plus",
    "opencode-go/glm-5.3",
    "opencode-go/glm-5.3-fast",
    "opencode-go/glm-5.3-flash",
    "opencode-go/glm-5.2",
    "opencode-go/kimi-k3.1-pro-fast",
    "opencode-go/kimi-k3",
    "opencode-go/kimi-k3.2-flash",
    "opencode-go/kimi-k2.7-code",
    "opencode-go/hy4",
    "opencode-go/hy4-flash",
    "opencode-go/hy4-preview",
    "opencode-go/hy3",
    "opencode-go/mimo-v2.6-pro",
    "opencode-go/mimo-v2.6-flash",
    "opencode-go/step-5",
    "opencode-go/step-5-preview",
    "opencode-go/longcat-2.5",
    "opencode-go/longcat-2.0",
    "opencode-go/subq-savant-1.5",
    "opencode-go/subq-savant-1.4",
    "opencode-go/muse-ember-1.1",
    "opencode-go/muse-spark-1.3-contributor",
    "opencode-go/muse-spark-1.2-contributor",
    "opencode-go/beam-contributor",
)
DIRECT_OPEN_API_EXTRA_MODELS = (
    "agnes-3.1-pro",
    "agnes-3.0-pro",
    "agnes-3.0-flash",
)
BUILDER_AGENTS = ("frontend_engineer", "backend_architect", "data_engineer")


def _selected_harnesses(harnesses, custom):
    if not isinstance(harnesses, Collection) or isinstance(harnesses, (str, bytes, dict)):
        raise ConfigError("harnesses must be a collection of harness names")
    selected = set()
    for name in harnesses:
        if not isinstance(name, str) or (name not in HARNESS_NAMES and name not in custom):
            raise ConfigError(f"unknown harness: {name!r}")
        selected.add(name)
    return selected


def _subscription_values(subscriptions):
    if not isinstance(subscriptions, dict):
        raise ConfigError("subscriptions must be a dict")
    values = {**dict.fromkeys(SUBSCRIPTION_TIERS, 0), **dict.fromkeys(GATEWAY_POOLS, False)}
    for name, value in subscriptions.items():
        if name == "opencode_go" and type(value) is bool:
            value = 10 if value else 0
        if name in GATEWAY_POOLS:
            if type(value) is not bool:
                raise ConfigError(f"{name} must be a boolean")
        elif name not in SUBSCRIPTION_TIERS:
            raise ConfigError(f"unknown subscription: {name!r}")
        elif type(value) is not int or value not in SUBSCRIPTION_TIERS[name]:
            choices = ", ".join(map(str, SUBSCRIPTION_TIERS[name]))
            raise ConfigError(f"{name} tier must be one of {choices}")
        values[name] = value
    return values


def _paused_pools(paused_pools):
    if paused_pools is None:
        return set()
    if not isinstance(paused_pools, Collection) or isinstance(paused_pools, (str, bytes, dict)):
        raise ConfigError("paused_pools must be a collection of pool names")
    names = set(SUBSCRIPTION_TIERS) | set(GATEWAY_POOLS) | {"local_gpu"}
    paused = set()
    for name in paused_pools:
        if not isinstance(name, str) or name not in names:
            raise ConfigError(f"unknown paused pool: {name!r}")
        paused.add(name)
    return paused


def _active_pools(subscriptions, local_gpu, local_model, paused_pools):
    values = _subscription_values(subscriptions)
    paused = _paused_pools(paused_pools)
    if type(local_gpu) is not bool:
        raise ConfigError("local_gpu must be a boolean")
    if not isinstance(local_model, str) or not local_model.strip():
        raise ConfigError("local_model must be a nonempty string")
    if local_model.strip().lower().endswith("-free"):
        raise ConfigError("rate-limited -free models are not allowed")
    active_paused = sorted(name for name in paused
                           if (local_gpu if name == "local_gpu" else values[name]))
    for name in paused - {"local_gpu"}:
        values[name] = False if name in GATEWAY_POOLS else 0
    return values, local_gpu and "local_gpu" not in paused, active_paused


def _open_models(pool):
    models = (DEEPSEEK_PRO, DEEPSEEK_FLASH, MINIMAX, MINIMAX_FLASH, QWEN_MAX)
    return models if pool == "opencode_go" else tuple(model.split("/", 1)[1] for model in models)


def _model_sources(pools):
    gemini, codex, claude, grok = (pools[name] for name in ("gemini", "codex", "claude", "grok"))
    enterprise, cursor, copilot = (pools[name] for name in ("enterprise_cloud", "cursor_pro", "copilot"))
    sources = {}
    for enabled, models, provider, pool in (
        (copilot, (SOL, SONNET, HELIUM, HYDROGEN), "copilot", GATEWAY_POOLS["copilot"]),
        (cursor, (SONNET,) if copilot else (SOL, SONNET, HELIUM, HYDROGEN),
         "cursor", GATEWAY_POOLS["cursor_pro"]),
        (enterprise, (OPUS, SONNET, NEON, CARBON, SOL, TERRA),
         "enterprise", GATEWAY_POOLS["enterprise_cloud"]),
        (gemini, (NEON, HELIUM, CARBON, HYDROGEN), "antigravity", f"Gemini ${gemini}"),
        (codex, (ASTRA, SOL, TERRA), "codex", f"Codex ${codex}"),
        (claude, (OPUS, FABLE, SONNET, HAIKU), "claudeAgent", f"Claude ${claude}"),
        (grok, ("grok-4.7",), "grok", GROK_LABELS[grok] if grok else ""),
    ):
        if enabled:
            sources.update(dict.fromkeys(models, (provider, pool)))
    for name, (provider, pool) in OPEN_POOLS.items():
        if pools[name]:
            models = _open_models(name)
            if name == "opencode_go":
                pool = OPENCODE_GO_LABELS[pools[name]]
                models += OPENCODE_GO_EXTRA_MODELS
            elif name == "direct_open_apis":
                models += DIRECT_OPEN_API_EXTRA_MODELS
            for model in models:
                sources.setdefault(model, (provider, pool))
    return sources


def _assignment(model, families, source):
    provider, pool = source
    family, _ = identify_model(model, families)
    return {"provider": provider, "model": model, "family": family, "pool": pool}


def eligible_models(subscriptions, *, local_gpu=False, local_model="local/Qwen4-35B-A3B",
                    paused_pools=None):
    """List models available from active pools in display order."""
    pools, local_gpu, _ = _active_pools(subscriptions, local_gpu, local_model, paused_pools)
    sources = _model_sources(pools)
    order = [NEON, ASTRA, SOL, TERRA, OPUS, FABLE, SONNET, HAIKU, "grok-4.7", HELIUM, CARBON, HYDROGEN]
    order.extend(sources)
    if local_gpu:
        sources.setdefault(local_model, ("opencode", "Local GPU"))
        order.append(local_model)
    families = read_json_object(KIT_ROOT / "manifest.json")["model_families"]
    return [_assignment(model, families, sources[model])
            for model in dict.fromkeys(order) if model in sources]


def _first_available(candidates, *, exclude=None):
    return next((model for available, model in candidates if available and model != exclude), None)


def _validate_router_options(mode, model, endpoint, key_env, min_confidence, timeout):
    if not isinstance(mode, str) or mode not in ROUTER_MODES:
        raise ConfigError(f"unknown router_mode: {mode!r}")
    if not isinstance(model, str) or not model.strip() or len(model.strip()) > 120:
        raise ConfigError("router_model must be a nonempty string")
    if model.strip().lower().endswith("-free"):
        raise ConfigError("rate-limited -free models are not allowed")
    if (not isinstance(min_confidence, (int, float)) or type(min_confidence) is bool
            or not 0.0 <= min_confidence <= 1.0 or not math.isfinite(min_confidence)):
        raise ConfigError("router_min_confidence must be between 0.0 and 1.0")
    if (not isinstance(timeout, (int, float)) or type(timeout) is bool
            or not 0.5 <= timeout <= 60.0 or not math.isfinite(timeout)):
        raise ConfigError("router_timeout must be between 0.5 and 60.0 seconds")
    if (not isinstance(key_env, str)
            or (key_env.strip() and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", key_env.strip()))):
        raise ConfigError("router_api_key_env must be an environment variable name, never a raw secret")
    if (not isinstance(endpoint, str) or len(endpoint.strip()) > 256
            or (endpoint.strip() and not re.fullmatch(r"https?://[^\s\x00-\x1f\x7f]+", endpoint.strip()))):
        raise ConfigError("router_endpoint must be an http:// or https:// URL")


def recommend_stack(
    harnesses, subscriptions, *, local_gpu=False, local_model="local/Qwen4-35B-A3B",
    quiet_hours=False, quiet_start="09:00", quiet_end="17:00",
    quiet_timezone="America/New_York", quiet_days=(0, 1, 2, 3, 4),
    owner="Human approval", stack_name="IgniteRail — Custom Engineering Stack",
    design_system="apple-hig", local_runtime="ollama", custom_harnesses=None,
    paused_pools=None, preferred_lead="auto", agent_overrides=None,
    router_mode="deterministic", router_model="auto", router_endpoint="",
    router_api_key_env="", router_min_confidence=0.55, router_timeout=6.0,
) -> dict:
    """Return a validated manifest and explain model choices and missing capacity."""
    _validate_router_options(router_mode, router_model, router_endpoint, router_api_key_env,
                             router_min_confidence, router_timeout)
    try:
        start, end = time.fromisoformat(quiet_start), time.fromisoformat(quiet_end)
        if (start.isoformat(timespec="minutes") != quiet_start
                or end.isoformat(timespec="minutes") != quiet_end or start >= end):
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ConfigError("GPU Quiet Hours require an increasing HH:MM window") from exc
    if (not isinstance(quiet_timezone, str) or len(quiet_timezone) > 64
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+-]{0,31}(?:/[A-Za-z0-9_+-]{1,32}){0,2}", quiet_timezone)):
        raise ConfigError("quiet_timezone must be a valid IANA timezone")
    if (not isinstance(quiet_days, Collection) or isinstance(quiet_days, (str, bytes, dict))
            or not quiet_days or any(type(day) is not int or not 0 <= day <= 6 for day in quiet_days)):
        raise ConfigError("quiet_days must be a nonempty collection of weekday numbers 0..6")
    days_list = sorted(set(quiet_days))
    if local_runtime not in LOCAL_RUNTIMES:
        raise ConfigError(f"unknown local_runtime: {local_runtime!r}")
    custom = {} if custom_harnesses is None else custom_harnesses
    if not isinstance(custom, dict) or any(
        not isinstance(name, str) or not name.strip() or name in HARNESS_NAMES
        or not isinstance(path, str) for name, path in custom.items()
    ):
        raise ConfigError("custom_harnesses must map new nonempty names to string paths")
    selected = _selected_harnesses(harnesses, custom)
    pools, local_gpu, active_paused = _active_pools(subscriptions, local_gpu, local_model, paused_pools)
    if not (any(pools.values()) or local_gpu):
        if active_paused:
            raise ConfigError("all selected pools are paused — resume at least one pool or enable a local GPU")
        raise ConfigError("at least one subscription or a local GPU is required")
    gemini, codex, claude, grok = (pools[name] for name in ("gemini", "codex", "claude", "grok"))
    open_pool = next((name for name in OPEN_POOLS if pools[name]), None)
    has_open_pool = open_pool is not None
    enterprise = pools["enterprise_cloud"]
    bundled = pools["cursor_pro"] or pools["copilot"]
    pro, flash, minimax, minimax_flash, qwen = _open_models(open_pool)
    grok_model = "grok-4.7"
    if type(quiet_hours) is not bool:
        raise ConfigError("quiet_hours must be a boolean")
    for name, value in (("owner", owner), ("stack_name", stack_name)):
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{name} must be a nonempty string")
    if not isinstance(design_system, str) or design_system not in DESIGN_SYSTEMS:
        raise ConfigError(f"unknown design_system: {design_system!r}")
    if not isinstance(preferred_lead, str) or not preferred_lead.strip():
        raise ConfigError("preferred_lead must be a nonempty string")

    manifest = read_json_object(KIT_ROOT / "manifest.json")
    families = manifest["model_families"]
    sources = _model_sources(pools)

    def assignment(model, *, local=False):
        source = ("opencode", "Local GPU") if local else sources[model]
        return _assignment(model, families, source)

    def active_pick(model):
        if model in sources:
            return assignment(model)
        if local_gpu and model == local_model:
            return assignment(model, local=True)
        return None

    lead_candidates = (
        (gemini >= 20, NEON), (codex >= 200, ASTRA), (codex >= 20, SOL),
        (claude >= 100, OPUS), (claude >= 20, SONNET), (enterprise, OPUS), (bundled, SONNET),
        (has_open_pool, pro), (grok, grok_model),
    )
    lead = _first_available(lead_candidates)
    if preferred_lead == "auto":
        lead_pick = assignment(lead) if lead else assignment(local_model, local=True)
    else:
        lead_pick = active_pick(preferred_lead)
        if lead_pick is None or preferred_lead.strip().lower().endswith("-free"):
            raise ConfigError(f"preferred_lead is not available in active pools: {preferred_lead!r}")
        lead = preferred_lead
    sparring = _first_available((
        (codex >= 20, ASTRA), (gemini >= 20, NEON), (claude >= 100, OPUS),
        (enterprise, NEON), (bundled, SOL), (grok, grok_model),
    ), exclude=lead_pick["model"])
    if sparring is None and preferred_lead != "auto":
        sparring = _first_available(lead_candidates, exclude=lead)
    frontend = _first_available((
        (has_open_pool, minimax), (claude >= 100, SONNET), (codex >= 20, SOL),
        (enterprise or bundled, SONNET),
    ))
    backend = _first_available((
        (codex >= 20, SOL), (has_open_pool, pro), (claude >= 100, SONNET),
        (enterprise or bundled, SOL), (grok, grok_model),
    ))
    discovery = _first_available((
        (gemini >= 20, HELIUM), (has_open_pool, flash), (codex >= 20, TERRA),
        (claude >= 20, HAIKU), (enterprise, TERRA), (bundled, HELIUM), (grok, grok_model),
    ))
    qa = _first_available((
        (gemini >= 200, HELIUM), (has_open_pool, flash), (codex >= 20, TERRA),
        (enterprise, TERRA), (bundled, HELIUM), (grok, grok_model),
    ))

    rationale = []
    warnings = []

    def explain(role, pick, detail=""):
        rationale.append(f"{role}: {pick['model']} via {pick['pool']}.{detail}")

    manifest.update(stack_name=stack_name, owner=owner, design_system=dict(DESIGN_SYSTEMS[design_system]))
    manifest["lead"].update(lead_pick, allow_scheduled_crons=False)
    if sparring:
        sparring_pick = assignment(sparring)
        manifest["sparring"].update(sparring_pick)
        explain("Sparring", sparring_pick, " On demand.")
    else:
        manifest["sparring"] = None
        rationale.append("Sparring: no eligible alternate lead on the selected tiers.")

    specialists = manifest["specialists"]
    frontend_pick = assignment(frontend) if frontend else lead_pick
    backend_pick = assignment(backend) if backend else lead_pick
    architect_pick = assignment(ASTRA) if codex >= 20 and ASTRA in sources else backend_pick
    fallback_pick = lead_pick if "local_gpu" in active_paused else assignment(local_model, local=True)
    discovery_pick = assignment(discovery) if discovery else fallback_pick
    specialists["frontend"].pop("fast_model", None)
    specialists["discovery"].pop("effort", None)
    specialists["frontend"].update(frontend_pick)
    specialists["backend"].update(backend_pick)
    specialists["discovery"].update(discovery_pick)
    if frontend == minimax:
        specialists["frontend"]["fast_model"] = minimax_flash
    if discovery == TERRA:
        specialists["discovery"]["effort"] = "low"
    explain("Frontend", frontend_pick, f" Fast option: {minimax_flash}." if frontend == minimax else "")
    explain("Backend", backend_pick)
    explain("Discovery", discovery_pick, " Low effort to conserve Codex quota." if discovery == TERRA else "")
    claude_reserve = OPUS if claude >= 100 and lead != OPUS else FABLE
    if claude >= 20:
        specialists["heavy_reserve"].update(assignment(claude_reserve), pool="Big-Work Reserve")
        explain("Heavy Reserve", specialists["heavy_reserve"], " Disabled by default.")
    else:
        del specialists["heavy_reserve"]
        rationale.append("Heavy Reserve: no Claude reserve under the selected tier.")

    verification = manifest["verification"]
    qa_pick = assignment(qa) if qa else (discovery_pick if "local_gpu" in active_paused else fallback_pick)
    verification["qa"].pop("overflow_model")
    verification["qa"].update(qa_pick)
    if qa == HELIUM and has_open_pool:
        verification["qa"]["overflow_model"] = flash
    explain("QA", qa_pick, " Run deterministic tests first.")
    if not qa and not local_gpu and "local_gpu" not in active_paused:
        warnings.append("The local QA fallback needs a configured GPU. Use deterministic QA tools until available.")

    review_candidates = (
        (gemini >= 200 or enterprise, CARBON), (codex >= 20, SOL),
        (grok, grok_model), (bundled, HELIUM), (has_open_pool, qwen), (claude >= 20, claude_reserve),
    )

    def pick_reviewer(builders):
        builder_families = {pick["family"] for pick in builders}
        if "unknown" not in builder_families:
            for available, model in review_candidates:
                family, known = identify_model(model, families)
                if available and known and family not in builder_families:
                    return assignment(model)
        return None

    review = verification["independent_review"]
    builders = (frontend_pick, architect_pick, backend_pick)
    reviewer = pick_reviewer(builders)
    _set_review(review, reviewer, builders)
    review_rationale_index = len(rationale)
    review_warning_index = len(warnings)

    workers = manifest["routine_workers"]
    manifest["routine_workers"] = workers[:1]
    if has_open_pool:
        workers[1].update(assignment(flash), pro_model=pro)
        manifest["routine_workers"].append(workers[1])
    if local_gpu:
        local_worker = workers[-1]
        local_worker.update(
            name="Local GPU", model=local_model, family=identify_model(local_model, families)[0],
            quiet_hours_safe=not quiet_hours, use="Mechanical coding and bulk scans within GPU limits",
        )
        local_worker.pop("aliases", None)
        manifest["routine_workers"].append(local_worker)
    rationale.append("Routine work: use deterministic tools first and reserve lead quota.")

    cloud_model = _first_available((
        (has_open_pool, flash), (enterprise, TERRA), (codex, TERRA),
        (bundled, SOL), (claude, HAIKU), (grok, grok_model),
    )) or "deterministic"
    worker_model = local_model if local_gpu else cloud_model
    manifest["scheduled_ops"].update(
        strategy="hybrid_flat_rate" if local_gpu else "cloud",
        cloud_and_parent=cloud_model, local_worker=worker_model, allow_lead_crons=False,
    )
    rationale.append(f"Scheduled crons: {cloud_model} for cloud and parent jobs, {worker_model} for worker jobs.")
    if not (has_open_pool or enterprise or bundled):
        warnings.append("Cloud scheduled-job routing requires a cloud API/gateway or multi-model subscription.")

    rules = manifest["guardrails"]
    rules["quiet_hours"].update(
        enabled=quiet_hours, timezone=quiet_timezone, weekdays=days_list,
        start_hhmm=quiet_start, end_hhmm=quiet_end,
    )
    if local_gpu:
        rules["local_runtime"] = local_runtime
    else:
        rules.pop("local_runtime", None)
    rules["concurrency"]["max_local_gpu"] = int(local_gpu)
    rationale.append(
        f"GPU quota: {int(local_gpu)} local slot(s), GPU Quiet Hours "
        f"{'enabled' if quiet_hours else 'disabled'}."
    )
    for name, config in manifest["harnesses"].items():
        config["enabled"] = name in selected
    manifest["harnesses"].update({
        name: {"enabled": True, "skills_dir": path} for name, path in custom.items()
    })
    routine = assignment(flash) if has_open_pool else workers[0]
    performance = assignment(local_model, local=True) if local_gpu else routine
    _bind_decision_model(manifest, routine, performance, architect_pick)
    overrides = _override_picks(agent_overrides, manifest["agents"], active_pick, workers[0])
    agents = manifest["agents"]
    if "conductor" in overrides:
        manifest["lead"].update(overrides["conductor"])
    for key in BUILDER_AGENTS:
        if key in overrides:
            agents[key].update(overrides[key])
    if overrides.keys() & set(BUILDER_AGENTS) or "code_reviewer" in overrides:
        builders = tuple(agents[key] for key in BUILDER_AGENTS)
        if "code_reviewer" in overrides:
            reviewer = overrides["code_reviewer"]
            if reviewer["family"] == "unknown" or reviewer["family"] in {pick["family"] for pick in builders}:
                warnings.append(
                    "Code Reviewer override shares a model family with builders — cross-family review gate will hold."
                )
        else:
            reviewer = pick_reviewer(builders)
            for key in ("code_reviewer", "security_engineer"):
                agents[key].update(reviewer or _pick_fields(manifest["lead"]))
        _set_review(review, reviewer, builders)
    for key, pick in overrides.items():
        agents[key].update(pick)
    for route in manifest["decision_model"]["routing_rules"]:
        key = route["agent"]
        if key in agents:
            route["model"] = agents[key]["model"]
        if key == "conductor":
            route["fallback"] = manifest["lead"]["model"]
    if reviewer:
        detail = " A different family from the builders." if "code_reviewer" not in overrides else ""
        rationale.insert(review_rationale_index,
                         f"Independent Review: {reviewer['model']} via {reviewer['pool']}.{detail}")
    else:
        warnings.insert(review_warning_index,
                        "No cross-family reviewer is available for the selected builders.")
    final_lead = manifest["lead"]
    router = manifest["decision_model"]["router"]
    router.update(timeout_seconds=float(router_timeout), min_confidence=float(router_min_confidence))
    model = router_model.strip()
    if router_mode == "subscription":
        if model == "auto":
            model = _first_available((
                (has_open_pool, flash), (gemini >= 20, HELIUM), (codex >= 20, TERRA),
                (enterprise, TERRA), (bundled, HELIUM), (claude >= 20, HAIKU),
                (grok, grok_model), (local_gpu, local_model),
            )) or final_lead["model"]
        pick = active_pick(model)
        if pick is None:
            raise ConfigError(f"router_model is not available in active pools: {router_model!r}")
        router.update(mode=router_mode, protocol="harness", model=pick["model"],
                      provider=pick["provider"], pool=pick["pool"])
    elif router_mode in ROUTER_DEFAULT_MODEL:
        if model == "auto":
            model = local_model if router_mode == "openai" and local_gpu else ROUTER_DEFAULT_MODEL[router_mode]
        provider, pool = (("openai-compat", "OpenAI-Compatible Router") if router_mode == "openai"
                          else ("systemone", "Dedicated Decision Server"))
        router.update(
            mode=router_mode, protocol=router_mode, enabled=True, model=model, provider=provider, pool=pool,
            endpoint=router_endpoint.strip() or ROUTER_DEFAULT_ENDPOINT[router_mode],
            api_key_env=router_api_key_env.strip(),
        )
    rationale.append(f"Decision Router: {router_mode}, {router['model']} via {router['pool']}.")
    rationale.insert(0, f"Lead Architect: {final_lead['model']} via {final_lead['pool']}. "
                     "Medium effort, up to 25 turns, and no scheduled crons.")
    if active_paused:
        manifest["paused_pools"] = active_paused
        labels = [POOL_LABELS.get(name, name.capitalize()) for name in active_paused]
        rationale.append("Paused pools (rate-limited): " + ", ".join(labels)
                         + " — routed to active fallback pools until resumed.")
    validate_manifest(manifest)
    return {"manifest": manifest, "rationale": rationale, "warnings": warnings}


def _pick_fields(pick):
    return {field: pick[field] for field in ("provider", "model", "family", "pool")}


def _set_review(review, reviewer, builders):
    review["default_reviewer"] = reviewer
    review["matrix"] = []
    if reviewer:
        models = dict.fromkeys(pick["model"] for pick in builders)
        review["matrix"].append({"built_by": " / ".join(models), "reviewer": reviewer["model"]})


def _override_picks(overrides, agents, active_pick, deterministic):
    if overrides is None:
        return {}
    if not isinstance(overrides, dict):
        raise ConfigError("agent_overrides must be a dict")
    picks = {}
    for key, model in overrides.items():
        if key not in agents:
            raise ConfigError(f"unknown agent override: {key!r}")
        if not isinstance(model, str) or not model.strip() or model.strip().lower().endswith("-free"):
            raise ConfigError(f"invalid model override for {key}: {model!r}")
        if model == "deterministic":
            pick = (_pick_fields(deterministic)
                    if key in ("infra_devops_engineer", "perf_observability_engineer") else None)
        else:
            pick = active_pick(model)
        if pick is None:
            raise ConfigError(f"model override for {key} is not available: {model!r}")
        picks[key] = pick
    return picks


def _bind_decision_model(manifest, routine, performance, architect):
    lead = manifest["lead"]
    specialists = manifest["specialists"]
    verification = manifest["verification"]
    reviewer = verification["independent_review"]["default_reviewer"]
    reserve = specialists.get("heavy_reserve")
    escalation = (reserve or lead)["model"]
    agents = manifest["agents"]
    assignments = (
        ("conductor", lead),
        ("context_engineer", specialists["discovery"]),
        ("backend_architect", architect),
        ("frontend_engineer", specialists["frontend"]),
        ("data_engineer", specialists["backend"]),
        ("test_engineer", verification["qa"]),
        ("infra_devops_engineer", routine),
        ("security_engineer", reviewer or lead),
        ("code_reviewer", reviewer or lead),
        ("debugger", specialists["backend"]),
        ("perf_observability_engineer", performance),
    )
    for key, pick in assignments:
        agents[key].update(_pick_fields(pick))
    if reserve:
        agents["debugger"]["escalation_model"] = escalation
    else:
        agents["debugger"].pop("escalation_model", None)

    decision = manifest["decision_model"]
    for route in decision["routing_rules"]:
        key = route["agent"]
        route["model"] = agents[key]["model"]
        route["fallback"] = lead["model"]
        if key in ("security_engineer", "code_reviewer"):
            route["fallback"] = "Hold for an eligible independent reviewer"
    ops = manifest["scheduled_ops"]
    routes = {route["agent"]: route for route in decision["routing_rules"]}
    routes["debugger"]["fallback"] = escalation
    routes["infra_devops_engineer"]["fallback"] = "deterministic"
    routes["perf_observability_engineer"]["fallback"] = routine["model"]
    guardrails = manifest["guardrails"]["quiet_hours"]
    decision["escalation"]["target_model"] = escalation
    decision["quiet_hours_policy"].update(
        enabled=guardrails["enabled"],
        timezone=guardrails["timezone"],
        weekdays_only=guardrails["weekdays"] == [0, 1, 2, 3, 4],
        window=f"{guardrails['start_hhmm']}-{guardrails['end_hhmm']}",
        quiet_route=ops["cloud_and_parent"],
        active_local_route=ops["local_worker"],
    )
    decision["handoff_policy"].update(
        max_turns=lead["max_turns_per_thread"], file=lead["handoff_file"],
    )
