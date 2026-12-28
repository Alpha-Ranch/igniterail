"""Write the five-section IgniteRail handoff."""

from itertools import islice
from pathlib import Path


def _line(value):
    return " ".join(str(value).splitlines()).strip()


def _bullets(values, limit):
    lines = [f"- {_line(value)}" for value in islice(values, limit)]
    return lines or ["- None recorded."]


def _handoff_text(project, goal, sha="", done=(), decisions=(), blockers=(), next_step=""):
    return "\n".join([
        f"# {_line(project)}", "",
        "## Goal & Current Status",
        _line(goal),
        f"Revision: {_line(sha) or 'Unavailable'}", "",
        "## Verified Done",
        *_bullets(done, 5), "",
        "## Locked Decisions & Constraints",
        *_bullets(decisions, 5), "",
        "## Open Blockers / Unknowns",
        *_bullets(blockers, 3), "",
        "## Exact Next Step",
        _line(next_step) or "Specify the next action before handing off.", "",
    ])


def write_handoff(out_path, project, goal, sha="", done=(), decisions=(), blockers=(), next_step=""):
    path = Path(out_path)
    path.write_text(
        _handoff_text(project, goal, sha, done, decisions, blockers, next_step),
        encoding="utf-8", newline="\n",
    )
    return path
