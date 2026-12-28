"""Render the engineering role chart as standalone HTML."""

from datetime import date
from html import escape
from pathlib import Path
import re

FALLBACK = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{{STACK_NAME}}</title></head>
<body><h1>{{STACK_NAME}}</h1><p>Version {{VERSION}} · {{GENERATED_DATE}}</p>
<h2>Lead and sparring</h2>
<p>{{LEAD_MODEL}} · {{LEAD_PROVIDER}} · {{LEAD_EFFORT}} · {{MAX_TURNS}} turns</p>
<p>Handoff {{HANDOFF_FILE}} · Sparring {{SPARRING_MODEL}}</p>
<h2>Routine workers</h2>{{ROUTINE_ITEMS_HTML}}
<h2>Specialists</h2>{{SPECIALIST_ITEMS_HTML}}
<h2>QA and review</h2><p>{{QA_MODEL}} · Overflow {{QA_OVERFLOW}}</p>{{REVIEW_MATRIX_HTML}}
<h2>Scheduled operations</h2><p>Cloud and parent {{OPS_CLOUD_MODEL}} · Local worker {{OPS_LOCAL_MODEL}}</p>
<h2>Agent roster</h2>{{AGENT_ITEMS_HTML}}
<h2>Decision Model</h2>{{DECISION_MODEL_HTML}}
<h2>Release</h2><p>{{RELEASE_OWNER}}</p><p>{{PROTECTED_PATHS}}</p></body></html>
"""


def _text(value):
    return escape("" if value is None else str(value), quote=True)


def _item(name, tag, description, title_style, pill_style):
    return (
        f'<div class="item"><div class="item-top"><span class="item-title {title_style}">'
        f'{_text(name)}</span><span class="pill pill-{pill_style}">{_text(tag)}</span>'
        f'</div><div class="desc-sm">{_text(description)}</div></div>'
    )


def render_chart_html(config, template_path, out_path):
    try:
        template = Path(template_path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        template = FALLBACK
    lead = config["lead"]
    verification = config.get("verification") or {}
    qa = verification.get("qa") or {}
    review = verification.get("independent_review") or {}
    ops = config.get("scheduled_ops") or {}
    rules = config.get("guardrails") or {}
    values = {
        "STACK_NAME": config.get("stack_name") or config["kit"],
        "VERSION": config["version"],
        "GENERATED_DATE": date.today().isoformat(),
        "LEAD_MODEL": lead.get("model"),
        "LEAD_PROVIDER": lead.get("provider"),
        "LEAD_EFFORT": lead.get("default_effort"),
        "MAX_TURNS": lead.get("max_turns_per_thread"),
        "HANDOFF_FILE": lead.get("handoff_file"),
        "SPARRING_MODEL": (config.get("sparring") or {}).get("model"),
        "QA_MODEL": qa.get("model"),
        "QA_OVERFLOW": qa.get("overflow_model"),
        "OPS_CLOUD_MODEL": ops.get("cloud_and_parent"),
        "OPS_LOCAL_MODEL": ops.get("local_worker"),
        "RELEASE_OWNER": rules.get("release_owner") or config.get("release_owner") or config.get("owner") or "Human approval",
        "PROTECTED_PATHS": ", ".join(map(str, rules.get("protected_paths") or [])) or "None configured",
    }
    replacements = {key: _text(value) for key, value in values.items()}
    replacements["ROUTINE_ITEMS_HTML"] = "\n".join(
        _item(worker.get("name"), worker.get("tag") or (
            "Quiet-hours safe" if worker.get("quiet_hours_safe") else "Quiet-hours gated"
        ), worker.get("use"), "em", "emerald")
        for worker in config.get("routine_workers") or []
    )
    replacements["SPECIALIST_ITEMS_HTML"] = "\n".join(
        _item(specialist.get("model"), "Reserve" if reserve else specialist.get("pool"),
              specialist.get("role"), "bl", "gold" if reserve else "blue")
        for specialist in (config.get("specialists") or {}).values()
        if specialist is not None
        for reserve in [specialist.get("enabled_by_default") is False]
    )
    replacements["REVIEW_MATRIX_HTML"] = "\n".join(
        f'<div class="m-row"><span class="m-l">{_text(entry.get("built_by"))}</span>'
        f'<span class="m-r">→ {_text(entry.get("reviewer"))}</span></div>'
        for entry in review.get("matrix") or []
    )
    replacements["AGENT_ITEMS_HTML"] = "\n".join(
        _item(agent["name"], agent["phase"], f"{agent['model']} · {agent['pool']}", "bl", "blue")
        for agent in (config.get("agents") or {}).values()
    )
    decision = config.get("decision_model")
    replacements["DECISION_MODEL_HTML"] = ""
    if decision:
        escalation = decision["escalation"]
        quiet = decision.get("quiet_hours_policy")
        handoff = decision["handoff_policy"]
        summary = [
            " → ".join(phase.replace("_", " ") for phase in decision["lifecycle"]),
            f"Escalate after {escalation['max_strikes']} strikes → {escalation['target_model']}",
            decision["cross_family_review"]["rule"],
            f"Handoff after {handoff['max_turns']} turns in {handoff['file']}.",
        ]
        if quiet:
            summary.insert(2, (
                f"GPU Quiet Hours {'enabled' if quiet['enabled'] else 'disabled'} "
                f"({quiet['window']} {quiet['timezone']}). "
                f"Cloud route: {quiet['quiet_route']}. Local route: {quiet['active_local_route']}."
            ))
        replacements["DECISION_MODEL_HTML"] = "\n".join(f"<p>{_text(line)}</p>" for line in summary)
    html = re.sub(r"\{\{([A-Z_]+)\}\}",
                  lambda match: replacements.get(match[1], match[0]), template)
    path = Path(out_path)
    path.write_text(html, encoding="utf-8")
    return path
