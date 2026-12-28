"""Command-line entry point for IgniteRail."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from . import memory
from .adapters import _is_link_or_reparse, doctor, sync_skills
from .chart import render_chart_html
from .config import (
    ConfigError, KIT_ROOT, _merge, load_config, local_config_path, read_json_object, validate_manifest,
)
from .guardrails import check_review_eligibility, check_gpu_admission
from .handoff import _handoff_text, write_handoff
from .recommender import (
    DESIGN_SYSTEMS, GATEWAY_POOLS, HARNESS_NAMES, LOCAL_RUNTIMES, POOL_LABELS, SUBSCRIPTION_TIERS,
    ROUTER_MODES, recommend_stack,
)
from .license import activate_license, deactivate_license, license_status
from .router import route_task


def _config_options(parser):
    parser.add_argument("--manifest", type=Path, default=argparse.SUPPRESS)
    parser.add_argument("--local-config", type=Path, default=argparse.SUPPRESS)


def _parser():
    parser = argparse.ArgumentParser(prog="igniterail")
    _config_options(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", aliases=["install"], help="sync managed skills")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--harness", action="append")
    diagnostics = commands.add_parser("doctor", help="check installed kit and sync drift")
    activate = commands.add_parser("activate", help=argparse.SUPPRESS)
    activate.add_argument("key", metavar="KEY")
    activate.add_argument("--org-id")
    activate.add_argument("--label")
    _config_options(activate)
    license_parser = commands.add_parser("license", help=argparse.SUPPRESS)
    license_commands = license_parser.add_subparsers(dest="license_command", required=True)
    status = license_commands.add_parser("status", help="show the license status")
    status.add_argument("--online", action="store_true")
    deactivate = license_commands.add_parser("deactivate", help="remove this activation")
    deactivate.add_argument("--local-only", action="store_true")
    for command in (activate, status, deactivate):
        command.add_argument("--license-file", type=Path)
        command.add_argument("--sandbox", action="store_true")
        command.add_argument("--json", action="store_true")
    init = commands.add_parser("init", help="create a project STATE.md")
    init.add_argument("--dir", type=Path, default=Path("."))
    gpu = commands.add_parser("check-gpu", help="check admission for one local worker")
    gpu.add_argument("--at", help="ISO timestamp with an explicit UTC offset")
    gpu.add_argument("--active", type=int, default=0)
    review = commands.add_parser("check-review", help="check reviewer independence")
    review.add_argument("--authors", nargs="+", required=True)
    review.add_argument("--reviewers", nargs="+", required=True)
    review.add_argument("--designers", nargs="+", default=[])
    review.add_argument("--safety-critical", action="store_true")
    handoff = commands.add_parser("handoff", help="write a project handoff")
    handoff.add_argument("--project", required=True)
    handoff.add_argument("--goal", required=True)
    handoff.add_argument("--sha", default="")
    handoff.add_argument("--out", type=Path, default=Path("STATE.md"))
    chart = commands.add_parser("chart", help="render the HTML role chart")
    chart.add_argument("--out", type=Path, default=Path("igniterail-chart.html"))
    recommend = commands.add_parser("recommend", help="recommend an engineering stack")
    recommend.add_argument("--harnesses", default="", help="comma-separated harness names")
    for name, tiers in SUBSCRIPTION_TIERS.items():
        if name not in ("grok", "opencode_go"):
            recommend.add_argument(f"--{name}", type=int, choices=tiers, default=0)
    recommend.add_argument(
        "--grok", type=int, choices=SUBSCRIPTION_TIERS["grok"], default=0,
        help="xAI Grok / X Subscription tier: 0, 8 (Plus), 30 (Premium), 100 (Super), 200 (Ultra), or 300 (legacy Heavy)",
    )
    recommend.add_argument(
        "--opencode-go", nargs="?", const=10, default=0, type=int, choices=SUBSCRIPTION_TIERS["opencode_go"],
        help="OpenCode Go plan tier: 0, 10 (Go), 20 (Teams), or 40 (Go Plus)",
    )
    for name, label in GATEWAY_POOLS.items():
        recommend.add_argument("--" + name.replace("_", "-"), action="store_true", help=f"enable {label}")
    recommend.add_argument("--local-runtime", choices=LOCAL_RUNTIMES, default="ollama")
    recommend.add_argument("--custom-harness", metavar="NAME=PATH", action="append", default=[])
    recommend.add_argument("--local-gpu", action="store_true")
    recommend.add_argument("--quiet-hours", action="store_true", help="enable GPU Quiet Hours")
    recommend.add_argument("--quiet-start", default="09:00", help="GPU Quiet Hours start in HH:MM")
    recommend.add_argument("--quiet-end", default="17:00", help="GPU Quiet Hours end in HH:MM")
    recommend.add_argument("--quiet-tz", default="America/New_York", help="IANA timezone for GPU Quiet Hours")
    recommend.add_argument("--quiet-days", default="0,1,2,3,4",
                           help="comma-separated weekday numbers 0=Mon..6=Sun or mon..sun")
    recommend.add_argument("--owner", default="Human approval")
    recommend.add_argument("--design-system", choices=tuple(DESIGN_SYSTEMS), default="apple-hig")
    recommend.add_argument("--lead", default="auto", help="preferred Lead Architect model or auto")
    recommend.add_argument("--pause-pool", action="append", default=[], help="temporarily pause a rate-limited pool")
    recommend.add_argument("--override", metavar="AGENT=MODEL", action="append", default=[],
                           help="override a specialist agent model")
    recommend.add_argument("--router-mode", choices=ROUTER_MODES, default="deterministic")
    recommend.add_argument("--router-model", default="auto")
    recommend.add_argument("--router-endpoint", default="")
    recommend.add_argument("--router-api-key-env", default="")
    recommend.add_argument("--router-min-confidence", type=float, default=0.55)
    recommend.add_argument("--router-timeout", type=float, default=6.0)
    recommend.add_argument("--out", type=Path, help="write the recommended manifest")
    recommend.add_argument("--json", action="store_true")
    apply = commands.add_parser("apply", help="apply a manifest to the local configuration")
    apply.add_argument("manifest_file", type=Path)
    apply.add_argument("--local-config", type=Path, default=argparse.SUPPRESS)
    apply.add_argument("--dry-run", action="store_true")
    apply.add_argument("--no-sync", action="store_true")
    apply.add_argument("--overwrite-quiet-hours", action="store_true")
    apply.add_argument("--overwrite-router", action="store_true")
    apply.add_argument("--json", action="store_true")
    commands.add_parser("wizard", help="recommend a stack with interactive prompts")
    agents = commands.add_parser("agents", help="show the active agent roster")
    decision = commands.add_parser("decision-model", help="show the active decision model")
    route = commands.add_parser("route", help="route a task via the configured Decision Model")
    route.add_argument("task", help="task description to route")
    route.add_argument("--at", help="ISO timestamp with an explicit UTC offset")
    route.add_argument("--active", type=int, default=0)
    memory_parser = commands.add_parser("memory", help="index and search the local codebase")
    memory_commands = memory_parser.add_subparsers(dest="memory_command", required=True)
    for action in ("build", "update", "status", "query", "explain", "note"):
        command = memory_commands.add_parser(action)
        command.add_argument("--dir", type=Path, default=Path("."))
        command.add_argument("--json", action="store_true")
        if action == "query":
            command.add_argument("question")
            command.add_argument("--limit", type=int, default=12)
        elif action == "explain":
            command.add_argument("symbol")
        elif action == "note":
            command.add_argument("--decision")
            command.add_argument("--lesson")
    for command in (sync, diagnostics, init, gpu, review, handoff, chart, agents, decision, route):
        _config_options(command)
    for command in (diagnostics, gpu, review, agents, decision, route):
        command.add_argument("--json", action="store_true")
    # Python 3.11 lists suppressed subcommands in both usage and the help table.
    hidden = {"activate", "license"}
    commands.metavar = "{" + ",".join(name for name in commands.choices if name not in hidden) + "}"
    commands._choices_actions[:] = [
        action for action in commands._choices_actions if action.dest not in hidden
    ]
    return parser


def _models(values):
    return [model.strip() for value in values for model in value.split(",")]


def _quiet_days(value):
    days = dict(zip(("mon", "tue", "wed", "thu", "fri", "sat", "sun"), range(7)))
    days.update({str(day): day for day in range(7)})
    try:
        return [days[token.strip().lower()] for token in value.split(",")]
    except KeyError as exc:
        raise ConfigError("quiet_days must be a nonempty collection of weekday numbers 0..6") from exc


def _run_memory(args):
    action = args.memory_command
    if action in ("build", "update"):
        return memory.build(args.dir, incremental=action == "update")
    if action == "status":
        return memory.status(args.dir)
    if action == "query":
        return memory.query(args.dir, args.question, limit=args.limit)
    if action == "explain":
        return memory.explain(args.dir, args.symbol)
    return memory.note(args.dir, decision=args.decision, lesson=args.lesson)


def _report(result, as_json=False):
    if as_json:
        print(json.dumps(result, indent=2))
    elif "reason" in result:
        status = "OK" if result["ok"] else "BLOCKED"
        suffix = f" ({result['local_time']})" if result.get("local_time") else ""
        print(f"{status}: {result['reason']}{suffix}")
    else:
        print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 2


def _show_recommendation(result, as_json=False):
    if as_json:
        print(json.dumps(result, indent=2))
        return
    print(result["manifest"]["stack_name"])
    for line in result["rationale"]:
        print(f"- {line}")
    for line in result["warnings"]:
        print(f"Warning: {line}")


def _write_recommendation(result, path):
    path = path.expanduser()
    path.write_text(json.dumps(result["manifest"], indent=2) + "\n", encoding="utf-8")
    return path


def _prompt_choice(prompt, choices, default):
    while True:
        answer = input(prompt).strip().lower() or default
        if answer in choices:
            return answer
        print(f"Choose one of {', '.join(choices)}.")


def _custom_harnesses(entries):
    custom = {}
    for entry in entries:
        name, separator, path = entry.partition("=")
        if not separator or not name.strip() or name in custom:
            raise ConfigError("custom harnesses require unique NAME=PATH entries")
        custom[name] = path
    return custom


def _agent_overrides(entries):
    overrides = {}
    for entry in entries:
        name, separator, model = entry.partition("=")
        name, model = name.strip(), model.strip()
        if not separator or not name or not model or name in overrides:
            raise ConfigError("overrides require unique AGENT=MODEL entries")
        overrides[name] = model
    return overrides


def _object_section(config, key):
    value = config.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{key} must be an object")
    return value


def _stack_overlay(existing, incoming, *, overwrite_quiet_hours, overwrite_router=False):
    overlay = existing.copy()
    for key in ("stack_name", "owner", "design_system", "lead", "sparring", "specialists",
                "routine_workers", "verification", "scheduled_ops", "agents", "decision_model"):
        if key in incoming:
            overlay[key] = incoming[key]
    if "decision_model" in incoming:
        decision = _object_section(incoming, "decision_model")
        previous_router = _object_section(existing, "decision_model").get("router")
        router = decision.get("router") or {}
        if not isinstance(router, dict):
            raise ConfigError("decision_model.router must be an object")
        if (not overwrite_router and isinstance(previous_router, dict)
                and previous_router.get("enabled") is True and not router.get("enabled")):
            overlay["decision_model"] = {**decision, "router": previous_router}
    if "paused_pools" in incoming:
        overlay["paused_pools"] = incoming["paused_pools"]
    else:
        overlay.pop("paused_pools", None)

    guardrails = _object_section(existing, "guardrails").copy()
    new_guardrails = _object_section(incoming, "guardrails")
    if "concurrency" in new_guardrails:
        guardrails["concurrency"] = _object_section(new_guardrails, "concurrency")
    if "local_runtime" in new_guardrails:
        guardrails["local_runtime"] = new_guardrails["local_runtime"]
    else:
        guardrails.pop("local_runtime", None)
    if "protected_paths" in new_guardrails:
        if new_guardrails["protected_paths"] or not guardrails.get("protected_paths"):
            guardrails["protected_paths"] = new_guardrails["protected_paths"]
    if "quiet_hours" in new_guardrails:
        quiet = _object_section(new_guardrails, "quiet_hours")
        previous = _object_section(guardrails, "quiet_hours")
        preserve = not overwrite_quiet_hours and previous.get("enabled") is True and quiet.get("enabled") is False
        if not preserve:
            guardrails["quiet_hours"] = quiet
    if guardrails or "guardrails" in existing or "guardrails" in incoming:
        overlay["guardrails"] = guardrails

    if "harnesses" in incoming:
        harnesses = _object_section(existing, "harnesses").copy()
        new_harnesses = _object_section(incoming, "harnesses")
        for name in new_harnesses:
            harness = _object_section(new_harnesses, name)
            enabled, skills_dir = harness.get("enabled"), harness.get("skills_dir")
            if type(enabled) is not bool or not isinstance(skills_dir, str):
                raise ConfigError(f"harness {name!r} requires boolean enabled and string skills_dir")
            previous = _object_section(harnesses, name)
            previous_dir = previous.get("skills_dir")
            if (isinstance(previous_dir, str) and previous_dir.strip()
                    and (not skills_dir.strip() or name in HARNESS_NAMES)):
                skills_dir = previous_dir
            harnesses[name] = {**previous, "enabled": enabled, "skills_dir": skills_dir}
        overlay["harnesses"] = harnesses
    return overlay


def _check_overlay_path(target):
    for path in (target, *target.parents):
        if _is_link_or_reparse(path):
            raise ConfigError(f"local config path must not traverse a symlink or reparse point: {path}")
    if target.is_dir():
        raise ConfigError(f"local config path is a directory: {target}")


def _write_overlay(target, overlay):
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_overlay_path(target)
    temp_path = None
    try:
        with NamedTemporaryFile(dir=target.parent, delete=False, mode="w",
                                encoding="utf-8", newline="\n") as stream:
            temp_path = Path(stream.name)
            json.dump(overlay, stream, indent=2)
            stream.write("\n")
        _check_overlay_path(target)
        temp_path.replace(target)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _apply_stack(args, local):
    incoming = read_json_object(args.manifest_file.expanduser())
    validate_manifest(incoming)
    target = local_config_path(local).absolute()
    _check_overlay_path(target)
    try:
        existing = read_json_object(target)
    except FileNotFoundError:
        existing = {}
    overlay = _stack_overlay(existing, incoming, overwrite_quiet_hours=args.overwrite_quiet_hours,
                             overwrite_router=args.overwrite_router)
    effective = _merge(read_json_object(KIT_ROOT / "manifest.json"), overlay)
    validate_manifest(effective)
    if not args.dry_run:
        _write_overlay(target, overlay)
        effective = load_config(local_path=target)
    sync_result = doctor_result = None
    if not args.no_sync:
        sync_result = sync_skills(effective, KIT_ROOT, dry_run=args.dry_run)
        if not args.dry_run:
            doctor_result = doctor(effective, KIT_ROOT, local_path=target)
    return {
        "ok": all(result is None or result["ok"] for result in (sync_result, doctor_result)),
        "dry_run": args.dry_run,
        "local_config": str(target),
        "lead": effective["lead"].get("model"),
        "paused_pools": effective.get("paused_pools", []),
        "sync": sync_result,
        "doctor": doctor_result,
    }


def _wizard():
    print(f"Available harnesses: {', '.join(HARNESS_NAMES)}")
    names = input("Harnesses (comma-separated): ").strip()
    subscriptions = {}
    for name, tiers in SUBSCRIPTION_TIERS.items():
        choices = tuple(map(str, tiers))
        label = POOL_LABELS.get(name, name.capitalize())
        subscriptions[name] = int(_prompt_choice(
            f"{label} tier ({'/'.join(choices)}) [0]: ", choices, "0",
        ))
    for name, label in GATEWAY_POOLS.items():
        subscriptions[name] = _prompt_choice(f"{label}? [y/N]: ", ("y", "n"), "n") == "y"
    local_gpu = _prompt_choice("Local GPU? [y/N]: ", ("y", "n"), "n") == "y"
    runtime = _prompt_choice(
        f"Local runtime ({'/'.join(LOCAL_RUNTIMES)}) [ollama]: ", LOCAL_RUNTIMES, "ollama",
    ) if local_gpu else "ollama"
    custom_entries = []
    while entry := input("Custom harness NAME=PATH (blank to finish): ").strip():
        custom_entries.append(entry)
    quiet_hours = _prompt_choice("Enable GPU Quiet Hours (pause local GPU during daytime work)? [y/N]: ", ("y", "n"), "n") == "y"
    quiet_settings = {}
    if quiet_hours:
        quiet_settings = {
            "quiet_start": input("Quiet Hours start HH:MM [09:00]: ").strip() or "09:00",
            "quiet_end": input("Quiet Hours end HH:MM [17:00]: ").strip() or "17:00",
            "quiet_timezone": input("Quiet Hours timezone [America/New_York]: ").strip() or "America/New_York",
            "quiet_days": _quiet_days(input("Quiet Hours days 0=Mon..6=Sun [0,1,2,3,4]: ").strip() or "0,1,2,3,4"),
        }
    result = recommend_stack(_models([names]) if names else [], subscriptions,
                             local_gpu=local_gpu, quiet_hours=quiet_hours, local_runtime=runtime,
                             custom_harnesses=_custom_harnesses(custom_entries), **quiet_settings)
    _show_recommendation(result)
    destination = input("Manifest path (e.g. manifest.json, blank to skip): ").strip()
    if destination:
        print(_write_recommendation(result, Path(destination)))
    return 0


def _show_active_section(config, command, as_json):
    data = config.get(command.replace("-", "_")) or {}
    if as_json:
        print(json.dumps(data, indent=2))
    elif not data:
        print(f"No {command} configured.")
    elif command == "agents":
        for agent in data.values():
            print(f"{agent['name']} ({agent['phase']}) - {agent['model']} via {agent['pool']}")
            print(f"  {agent['role']}. Triggers: {', '.join(agent['triggers'])}")
    else:
        print("Lifecycle: " + " -> ".join(data["lifecycle"]))
        for route in data["routing_rules"]:
            print(f"{route['task']} ({route['agent']}) - {route['model']}")
            print(f"  {route['rule']} Fallback: {route['fallback']}.")
        print(json.dumps({key: value for key, value in data.items()
                          if key not in ("lifecycle", "routing_rules")}, indent=2))


def main(argv=None):
    args = _parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    manifest = getattr(args, "manifest", None)
    local = getattr(args, "local_config", None)
    try:
        if args.command == "activate":
            config = load_config(manifest, local)
            return _report(activate_license(
                args.key, org_id=args.org_id, label=args.label, license_file=args.license_file,
                sandbox=args.sandbox, config=config,
            ), as_json)
        if args.command == "license":
            config = load_config(manifest, local)
            options = {"license_file": args.license_file, "sandbox": args.sandbox, "config": config}
            if args.license_command == "status":
                return _report(license_status(online=args.online, **options), as_json)
            return _report(deactivate_license(local_only=args.local_only, **options), as_json)
        if args.command == "memory":
            return _report(_run_memory(args), as_json)
        if args.command == "recommend":
            subscriptions = {name: getattr(args, name) for name in SUBSCRIPTION_TIERS}
            subscriptions.update({name: getattr(args, name) for name in GATEWAY_POOLS})
            result = recommend_stack(
                _models([args.harnesses]) if args.harnesses else [], subscriptions,
                local_gpu=args.local_gpu, local_runtime=args.local_runtime,
                custom_harnesses=_custom_harnesses(args.custom_harness),
                quiet_hours=args.quiet_hours, quiet_start=args.quiet_start,
                quiet_end=args.quiet_end, quiet_timezone=args.quiet_tz,
                quiet_days=_quiet_days(args.quiet_days), owner=args.owner,
                design_system=args.design_system, preferred_lead=args.lead,
                paused_pools=args.pause_pool, agent_overrides=_agent_overrides(args.override),
                router_mode=args.router_mode, router_model=args.router_model,
                router_endpoint=args.router_endpoint, router_api_key_env=args.router_api_key_env,
                router_min_confidence=args.router_min_confidence, router_timeout=args.router_timeout,
            )
            if args.out is not None:
                destination = _write_recommendation(result, args.out)
            _show_recommendation(result, as_json)
            if args.out is not None and not as_json:
                print(destination)
            return 0
        if args.command == "apply":
            result = _apply_stack(args, local)
            if not as_json:
                action = "Would apply" if result["dry_run"] else "Applied"
                print(f"{action} to {result['local_config']} (lead: {result['lead']}).")
                if not result["ok"]:
                    print("Skill sync or diagnostics reported a problem.")
                return 0 if result["ok"] else 2
            return _report(result, True)
        if args.command == "wizard":
            try:
                return _wizard()
            except EOFError as exc:
                raise ConfigError("wizard input ended before completion") from exc
        if args.command == "init":
            directory = args.dir.expanduser().resolve()
            directory.mkdir(parents=True, exist_ok=True)
            state = directory / "STATE.md"
            try:
                with state.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(_handoff_text(directory.name, "Record the project goal and status."))
            except FileExistsError:
                if not state.is_file():
                    raise
                print(f"Already exists: {state}")
                return 0
            print(state)
            return 0
        if args.command == "handoff":
            print(write_handoff(args.out, args.project, args.goal, args.sha))
            return 0
        config = load_config(manifest, local)
        if args.command in ("agents", "decision-model"):
            _show_active_section(config, args.command, args.json)
            return 0
        if args.command == "route":
            when = datetime.fromisoformat(args.at) if args.at is not None else None
            result = route_task(config, args.task, when=when, active_local=args.active)
            if as_json:
                print(json.dumps(result, indent=2))
            else:
                print(f"{result['agent_name']} ({result['agent_key']}) -> {result['model']} via {result['pool']}")
                print(f"  Phase: {result['phase']} | Escalation: {result['escalation_model']}")
                print(f"  Router: {result['router']['source']} ({result['router']['model']}) - {result['router']['note']}")
            return 0
        if args.command in ("sync", "install"):
            return _report(sync_skills(config, KIT_ROOT, args.dry_run, args.harness))
        if args.command == "doctor":
            return _report(doctor(config, KIT_ROOT, manifest_path=manifest, local_path=local), as_json)
        if args.command == "check-gpu":
            try:
                when = datetime.fromisoformat(args.at) if args.at is not None else None
            except ValueError as exc:
                return _report({"ok": False, "code": "invalid_input", "reason": str(exc),
                                "local_time": None, "quiet_hours_active": None}, as_json)
            return _report(check_gpu_admission(config, when, args.active), as_json)
        if args.command == "check-review":
            return _report(check_review_eligibility(
                config, _models(args.authors), _models(args.reviewers),
                _models(args.designers), args.safety_critical,
            ), as_json)
        print(render_chart_html(config, KIT_ROOT / "templates" / "chart_template.html", args.out))
        return 0
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError) as exc:
        reason = str(exc)
        if args.command == "activate" and args.key:
            reason = reason.replace(args.key, "[redacted]")
        if as_json:
            return _report({"ok": False, "code": "command_error", "reason": reason}, True)
        print(f"igniterail: {reason}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
