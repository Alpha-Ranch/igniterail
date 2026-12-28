"""Route tasks to specialist agents using the configured Decision Model."""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.parse import urlparse
import urllib.request

from .config import ConfigError, normalize_router_config
from .guardrails import check_gpu_admission

DEFAULT_MODEL = "nemotron-3.5-decision-8b"
DEFAULT_TIMEOUT = 6.0
DEFAULT_MIN_CONFIDENCE = 0.55
CGNAT = ipaddress.ip_network("100.64.0.0/10")

AGENT_CRITERIA = {
    "conductor": "Multi-phase planning, specification, parallel dispatch, or final integration.",
    "context_engineer": "Locate code, map repository dependencies, summarize context, or write STATE.md.",
    "backend_architect": "APIs, service boundaries, business logic, adapters, or distributed resilience.",
    "frontend_engineer": "UI screens, responsive layouts, CSS, accessibility, or interactive web components.",
    "data_engineer": "Database schemas, migrations, SQL query tuning, indexes, or data pipelines.",
    "test_engineer": "Unit tests, Playwright E2E, browser QA, regression suites, or acceptance checks.",
    "infra_devops_engineer": "CI/CD, containers, deploy scripts, scheduled jobs, or harness sync automation.",
    "security_engineer": "Threat modeling, auth, OWASP mitigations, secrets hygiene, or release-wall security.",
    "code_reviewer": "Independent cross-family code review, spec compliance, or release GO/HOLD gate.",
    "debugger": "Root-cause investigation for bugs, failing tests, stack traces, or production incidents.",
    "perf_observability_engineer": "Profiling, load testing, metrics, traces, logs, SLOs, or tail-latency work.",
}

FALLBACK_KEYWORDS = (
    ("security_engineer", ("security", "auth", "owasp", "secret", "xss", "csrf", "vuln", "threat", "permission")),
    ("code_reviewer", ("review", "audit", "go/hold", "pr ", "pull request", "diff check")),
    ("debugger", ("bug", "fix", "crash", "traceback", "stack trace", "failing", "broken", "flaky", "incident", "error")),
    ("test_engineer", ("test", "pytest", "unittest", "playwright", "e2e", "qa", "regression", "coverage")),
    ("frontend_engineer", ("ui", "ux", "css", "html", "react", "button", "layout", "responsive", "mobile", "page", "chart", "modal", "website")),
    ("data_engineer", ("sql", "schema", "migration", "database", "postgres", "sqlite", "index", "query", "etl", "pipeline")),
    ("infra_devops_engineer", ("deploy", "docker", "ci/cd", "github actions", "cron", "schedule", "terraform", "kubernetes", "hostinger", "sync")),
    ("perf_observability_engineer", ("perf", "latency", "profile", "benchmark", "metrics", "telemetry", "trace", "slo", "slow", "memory leak")),
    ("context_engineer", ("locate", "find", "map repo", "codebase", "context", "state.md", "handoff", "summarize")),
    ("backend_architect", ("api", "endpoint", "service", "backend", "webhook", "idempot", "retry", "adapter", "cli", "python")),
)


def _read_env_key(env_file: Path, key_name: str) -> str:
    try:
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key_name:
                return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def _resolve_api_key(router_cfg: dict) -> str:
    key_env = str(router_cfg.get("api_key_env") or "").strip()
    if not key_env:
        return ""
    val = os.environ.get(key_env, "").strip()
    if val:
        return val
    env_file = str(router_cfg.get("env_file") or "").strip()
    if env_file:
        return _read_env_key(Path(env_file).expanduser(), key_env)
    return ""


def _deterministic_agent(task: str, available_agents: set[str]) -> tuple[str, str]:
    lowered = f" {task.lower()} "
    for agent, keywords in FALLBACK_KEYWORDS:
        if agent not in available_agents:
            continue
        for kw in keywords:
            if kw in lowered:
                return agent, f"matched keyword {kw!r}"
    default = "conductor" if "conductor" in available_agents else sorted(available_agents)[0]
    return default, "defaulted to conductor"


def _is_local_endpoint(endpoint: str) -> bool:
    if not isinstance(endpoint, str):
        return True
    try:
        parsed = urlparse(endpoint)
        host = parsed.hostname
        parsed.port  # Validate the port along with the hostname.
    except (TypeError, ValueError):
        return True
    if not host:
        return True
    host = host.rstrip(".")
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Treat alternate numeric IPv4 spellings and invalid hostnames as local.
        return (not re.fullmatch(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*", host)
                or all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", part) for part in host.split(".")))
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_private or address.is_link_local or address in CGNAT


def _post_json(endpoint: str, payload: dict, api_key: str, timeout: float) -> tuple[dict, float]:
    if not isinstance(endpoint, str) or re.search(r"[\s\x00-\x1f\x7f]", endpoint):
        raise ValueError("decision router endpoint must be an http:// or https:// URL")
    url = urlparse(endpoint)
    _ = url.port  # Raise ValueError on malformed ports.
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("decision router endpoint must be an http:// or https:// URL")
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return json.loads(raw), elapsed_ms


def _call_systemone(endpoint: str, model: str, task: str, criteria: dict,
                    api_key: str, timeout: float) -> tuple[str, float, float]:
    payload = {
        "model": model,
        "state": f"Engineering task to route: {task}",
        "questions": {
            "specialist_agent": {
                "type": "choice",
                "instructions": "Which single specialist agent should own this engineering task?",
                "criteria": criteria,
            }
        },
    }
    data, elapsed_ms = _post_json(endpoint, payload, api_key, timeout)
    ans = (data.get("answers") or {}).get("specialist_agent") or {}
    choice = ans.get("choice")
    conf = ans.get("confidence", 0.0)
    if not isinstance(choice, str) or choice not in criteria:
        raise ValueError(f"invalid decision choice: {choice!r}")
    return choice, float(conf), elapsed_ms


def _reject_json_constant(value: str):
    raise ValueError(f"invalid JSON constant: {value}")


def _valid_confidence(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0.0 <= value <= 1.0 and math.isfinite(value))


def _call_openai(endpoint: str, model: str, task: str, criteria: dict,
                 api_key: str, timeout: float) -> tuple[str, float, float]:
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": (
                "Choose one specialist agent for the engineering task using these criteria: "
                f"{json.dumps(criteria, ensure_ascii=False)}. "
                'Return only a JSON object {"choice":"<agent_key>","confidence":0.0} '
                "with a listed agent key and a numeric confidence between 0.0 and 1.0."
            )},
            {"role": "user", "content": task},
        ],
    }
    data, elapsed_ms = _post_json(endpoint, payload, api_key, timeout)
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("invalid chat completion response") from exc
    if not isinstance(content, str):
        raise ValueError("chat completion content must be a string")
    content = content.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.IGNORECASE | re.DOTALL)
    answer = json.loads(fence[1] if fence else content, parse_constant=_reject_json_constant)
    if not isinstance(answer, dict):
        raise ValueError("decision model response must be a JSON object")
    choice, confidence = answer.get("choice"), answer.get("confidence")
    if not isinstance(choice, str) or choice not in criteria:
        raise ValueError("invalid decision choice")
    if not _valid_confidence(confidence):
        raise ValueError("invalid decision confidence")
    return choice, float(confidence), elapsed_ms


def _router_text(router_cfg: dict, key: str, default: str = "") -> str:
    value = router_cfg.get(key)
    return (value.strip() or default) if isinstance(value, str) else default


def route_task(config: dict, task: str, *, when=None, active_local: int = 0,
               _caller=None) -> dict:
    """Route a task using the configured model or the deterministic baseline."""
    if not isinstance(task, str) or not task.strip():
        raise ConfigError("task must be a nonempty string")
    task = task.strip()
    agents = config.get("agents") or {}
    if not isinstance(agents, dict) or not agents:
        raise ConfigError("manifest has no agents configured")

    decision = config.get("decision_model") or {}
    decision = decision if isinstance(decision, dict) else {}
    raw_router = decision.get("router")
    router_cfg = normalize_router_config(raw_router) if isinstance(raw_router, dict) else {}
    enabled = router_cfg.get("enabled", False)
    mode = _router_text(router_cfg, "mode")
    protocol = _router_text(router_cfg, "protocol")
    model = _router_text(router_cfg, "model")
    pool = _router_text(router_cfg, "pool")

    endpoints = []
    primary = _router_text(router_cfg, "endpoint")
    if primary:
        endpoints.append(primary)
    fallbacks = router_cfg.get("fallback_endpoints")
    for extra in fallbacks if isinstance(fallbacks, (list, tuple)) else ():
        if isinstance(extra, str) and extra.strip() and extra.strip() not in endpoints:
            endpoints.append(extra.strip())

    mode = mode or "deterministic"
    protocol = protocol or ("harness" if mode == "subscription" else mode)
    model = model or "deterministic"
    pool = pool or "Deterministic tools"

    gpu_gate = None if protocol == "openai" else check_gpu_admission(config, when, active_local)
    criteria = {k: AGENT_CRITERIA.get(k, v.get("role", k)) for k, v in agents.items()}

    chosen_agent = None
    source = "deterministic"
    confidence = None
    elapsed_ms = None
    note = ""

    if (raw_router is not None and not isinstance(raw_router, dict)
            or type(enabled) is not bool):
        note = "Invalid decision router configuration; used deterministic fallback."
    elif mode == "subscription" and not enabled:
        note = (f"Subscription router ({model} via {pool}) runs inside the harness on Phase 01; "
                "CLI used the deterministic baseline.")
    elif enabled and protocol in ("openai", "systemone") and mode == protocol and endpoints:
        try:
            timeout = float(router_cfg.get("timeout_seconds", DEFAULT_TIMEOUT))
            min_conf = float(router_cfg.get("min_confidence", DEFAULT_MIN_CONFIDENCE))
            if not math.isfinite(timeout) or timeout <= 0 or not _valid_confidence(min_conf):
                raise ValueError
            api_key = _resolve_api_key(router_cfg)
        except (TypeError, ValueError, OverflowError):
            note = "Invalid decision router configuration; used deterministic fallback."
        else:
            caller = _caller if _caller is not None else (
                _call_openai if protocol == "openai" else _call_systemone
            )
            blocked = False
            last_err = None
            for ep in endpoints:
                if protocol == "systemone" or _is_local_endpoint(ep):
                    if gpu_gate is None:
                        gpu_gate = check_gpu_admission(config, when, active_local)
                    if not gpu_gate["ok"]:
                        blocked = True
                        continue
                try:
                    choice, conf, ms = caller(ep, model, task, criteria, api_key, timeout)
                    if not isinstance(choice, str) or choice not in criteria or not _valid_confidence(conf):
                        raise ValueError("invalid decision model response")
                except (OSError, http.client.HTTPException, ValueError, TypeError, LookupError,
                        RecursionError, OverflowError, AttributeError) as exc:
                    last_err = type(exc).__name__
                    continue
                elapsed_ms = ms
                confidence = round(conf, 4)
                if conf >= min_conf:
                    chosen_agent = choice
                    source = "decision_model"
                    note = f"Routed by {model} (confidence {confidence:.2f}, {elapsed_ms} ms)."
                else:
                    note = (f"{model} confidence {confidence:.2f} below {min_conf:.2f}; "
                            "used deterministic fallback.")
                break
            if not note:
                note = (f"Decision model request failed ({last_err}); used deterministic fallback."
                        if last_err else "Used deterministic fallback.")
            if blocked:
                note = f"GPU admission check blocked local decision model ({gpu_gate['code']}). {note}"
    elif enabled:
        note = "Invalid decision router configuration or missing endpoint; used deterministic fallback."
    else:
        note = "Decision router disabled in config; used deterministic fallback."

    if chosen_agent is None:
        chosen_agent, kw_note = _deterministic_agent(task, set(agents))
        note = f"{note} ({kw_note})" if note else kw_note

    binding = agents[chosen_agent]
    escalation = (decision.get("escalation") or {}).get("target_model")
    return {
        "ok": True,
        "task": task,
        "agent_key": chosen_agent,
        "agent_name": binding.get("name", chosen_agent),
        "phase": binding.get("phase"),
        "role": binding.get("role"),
        "provider": binding.get("provider"),
        "model": binding.get("model"),
        "family": binding.get("family"),
        "pool": binding.get("pool"),
        "escalation_model": binding.get("escalation_model") or escalation,
        "router": {
            "source": source,
            "model": model if source == "decision_model" else "deterministic",
            "confidence": confidence,
            "elapsed_ms": elapsed_ms,
            "gpu_gate": gpu_gate,
            "note": note,
            "configured_mode": mode,
            "configured_protocol": protocol,
            "configured_model": model,
            "configured_pool": pool,
        },
    }
