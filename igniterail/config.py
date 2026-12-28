"""Load and validate the packaged manifest and optional local overrides."""

import json
import os
from pathlib import Path

def _default_kit_root(module_file=__file__):
    package_root = Path(module_file).resolve().parent
    repo_root = package_root.parent
    if (repo_root / "manifest.json").is_file():
        return repo_root
    bundled_root = package_root / "_kit"
    if (bundled_root / "manifest.json").is_file():
        return bundled_root
    return repo_root


KIT_ROOT = _default_kit_root()
REQUIRED_KEYS = ("kit", "version", "lead", "model_families")


class ConfigError(ValueError):
    """A configuration file cannot be safely used."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(value):
    raise ConfigError(f"invalid JSON constant {value}")


def read_json_object(path):
    path = Path(path)
    try:
        data = json.loads(
            path.read_text(encoding="utf-8-sig"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        if not isinstance(data, dict):
            raise ConfigError("JSON root must be an object")
        pending = [(data, 1)]
        while pending:
            value, depth = pending.pop()
            if isinstance(value, (dict, list)):
                if depth > 64:
                    raise ConfigError("JSON nesting exceeds 64 levels")
                children = value.values() if isinstance(value, dict) else value
                pending.extend((child, depth + 1) for child in children)
    except (ValueError, RecursionError) as exc:
        raise ConfigError(f"{path.name}: {exc}") from exc
    return data


def validate_manifest(data):
    if not isinstance(data, dict):
        raise ConfigError("manifest must be an object")
    missing = [key for key in REQUIRED_KEYS if key not in data]
    if missing:
        raise ConfigError(f"missing required keys: {', '.join(missing)}")
    for key in ("kit", "version"):
        if not isinstance(data[key], str) or not data[key].strip():
            raise ConfigError(f"{key} must be a nonempty string")
    for key in ("lead", "model_families"):
        if not isinstance(data[key], dict):
            raise ConfigError(f"{key} must be an object")


def _merge(base, overlay):
    result = base.copy()
    for key, value in overlay.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            value = _merge(result[key], value)
        result[key] = value
    return result


def local_config_path(local_path=None):
    if local_path is not None:
        return Path(local_path).expanduser()

    current = Path(os.environ.get("IGNITERAIL_LOCAL_CONFIG") or "~/.igniterail/local.json").expanduser()
    if current.exists():
        return current

    for env_var, default in (
        ("IGNITESTACK_LOCAL_CONFIG", "~/.ignitestack/local.json"),
        ("IGNITEKIT_LOCAL_CONFIG", "~/.ignitekit/local.json"),
    ):
        legacy = Path(os.environ.get(env_var) or default).expanduser()
        if legacy.exists():
            return legacy
    return current


def normalize_router_config(router_cfg):
    """Normalize legacy or partial enabled router configs without masking conflicts."""
    if not isinstance(router_cfg, dict):
        return router_cfg
    out = router_cfg.copy()
    if out.get("enabled", False) is not True:
        return out

    def text(key):
        value = out.get(key)
        return value.strip() if isinstance(value, str) else ""

    mode = text("mode")
    protocol = text("protocol")
    model = text("model")
    provider = text("provider")
    pool = text("pool")
    first_ep = text("endpoint")
    if not first_ep:
        fallbacks = out.get("fallback_endpoints")
        if isinstance(fallbacks, (list, tuple)):
            first_ep = next((item.strip() for item in fallbacks
                             if isinstance(item, str) and item.strip()), "")

    if mode in ("openai", "systemone") and protocol in ("", "deterministic", "harness"):
        protocol = mode
    elif protocol in ("openai", "systemone") and mode in ("", "deterministic", "subscription"):
        mode = protocol
    elif mode in ("", "deterministic", "subscription") and protocol in ("", "deterministic", "harness"):
        inferred = "openai" if first_ep.rstrip("/").endswith("/chat/completions") else "systemone"
        mode = protocol = inferred

    if mode == protocol and mode in ("openai", "systemone"):
        out["mode"] = mode
        out["protocol"] = protocol
        if not model or model == "deterministic":
            out["model"] = "qwen3:8b" if protocol == "openai" else "nemotron-3.5-decision-8b"
        if not provider or provider == "local":
            out["provider"] = "openai-compat" if protocol == "openai" else "systemone"
        if not pool or pool == "Deterministic tools":
            out["pool"] = "OpenAI-Compatible Router" if protocol == "openai" else "Dedicated Decision Server"
        out.setdefault("fallback_endpoints", [])
        out.setdefault("api_key_env", "")
        out.setdefault("timeout_seconds", 6.0)
        out.setdefault("min_confidence", 0.55)
    return out


def load_config(manifest_path=None, local_path=None):
    manifest = Path(manifest_path or KIT_ROOT / "manifest.json").expanduser()
    config = read_json_object(manifest)
    validate_manifest(config)
    try:
        overlay = read_json_object(local_config_path(local_path))
    except FileNotFoundError:
        return config
    base_decision = config.get("decision_model")
    base_router = base_decision.get("router") if isinstance(base_decision, dict) else None
    overlay_decision = overlay.get("decision_model")
    overlay_router = overlay_decision.get("router") if isinstance(overlay_decision, dict) else None
    config = _merge(config, overlay)
    if (isinstance(overlay_router, dict) and overlay_router.get("enabled") is True
            and isinstance(base_router, dict) and base_router.get("enabled") is not True):
        neutral = {k: v for k, v in base_router.items()
                   if k not in ("mode", "protocol", "model", "provider", "pool")}
        config["decision_model"]["router"] = normalize_router_config({**neutral, **overlay_router})
    elif isinstance(config.get("decision_model"), dict) and isinstance(config["decision_model"].get("router"), dict):
        config["decision_model"]["router"] = normalize_router_config(config["decision_model"]["router"])
    validate_manifest(config)
    return config
