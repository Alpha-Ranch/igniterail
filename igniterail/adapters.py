"""Compile managed skills and native harness artifacts and report drift."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile

from .config import ConfigError, local_config_path, read_json_object, validate_manifest
from .guardrails import check_gpu_admission

MARKER = ".igniterail-sync.json"
BEGIN = b"<!-- BEGIN igniterail-managed -->"
END = b"<!-- END igniterail-managed -->"
LEGACY_MARKERS = (b"<!-- BEGIN ignitestack-managed -->", b"<!-- END ignitestack-managed -->")
INSTRUCTIONS = {
    "claude": "CLAUDE.md", "opencode": "AGENTS.md",
    "codex": "AGENTS.md", "antigravity": "GEMINI.md",
}
READ_ONLY = {"context-engineer", "code-reviewer", "security-engineer"}
COMMAND_DESCRIPTION = (
    "Start the IgniteRail guided multi-agent engineering workflow — orient, spec, "
    "architecture, parallel build, cross-family review, human release"
)


def _sources(kit_root):
    sources = {
        path.parent.name: path.read_bytes()
        for path in sorted(Path(kit_root).glob("skills/*/SKILL.md"))
        if path.is_file()
    }
    sources.update({
        f"ignite-agents/{path.name}": path.read_bytes()
        for path in sorted(Path(kit_root).glob("agents/*.md"))
        if path.is_file()
    })
    return sources


def _target(harness):
    path = harness.get("skills_dir")
    if path is None or path == "":
        return None
    if not isinstance(path, str):
        raise ConfigError("harness skills_dir must be a path string")
    return Path(path).expanduser() if path.strip() else None


def _enabled_targets(config, selection=None):
    harnesses = config.get("harnesses") or {}
    if not isinstance(harnesses, dict):
        raise ConfigError("harnesses must be an object")
    selected = set(harnesses if selection is None else selection)
    missing = selected.difference(harnesses)
    if missing:
        raise ConfigError(f"unknown harnesses: {', '.join(sorted(missing))}")
    for name, harness in harnesses.items():
        if name not in selected or harness is None:
            continue
        if not isinstance(harness, dict) or type(harness.get("enabled", False)) is not bool:
            raise ConfigError(f"invalid harness configuration for {name}")
        if harness.get("enabled", False):
            yield name, _target(harness), harness


def _marker(config, sources, native):
    marker = {"version": config["version"],
              "skills": {name: sha256(data).hexdigest() for name, data in sources.items()}}
    if native:
        marker["native"] = {key: sha256(data).hexdigest() for key, _, data in native}
    return marker


def _is_link_or_reparse(path):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & reparse_flag)


def _check_managed_path(path):
    for component in (*reversed(path.parents), path):
        if _is_link_or_reparse(component):
            raise ConfigError(f"managed path is a link or junction: {component}")


def _parse_frontmatter(raw_bytes):
    lines = raw_bytes.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
    if lines[0].strip() != "---":
        return {}, "\n".join(lines)
    fields = {}
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() in {"---", "..."}:
            return fields, "\n".join(lines[index + 1:]).lstrip("\n")
        key, sep, value = line.partition(":")
        if not sep or key not in {"name", "role", "phase", "default_slot"}:
            continue
        if key in fields:
            raise ConfigError(f"duplicate frontmatter field: {key}")
        value = value.strip()
        if value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
        if not isinstance(value, str):
            raise ConfigError(f"frontmatter field must be text: {key}")
        fields[key] = value
    raise ConfigError("unclosed frontmatter")


def _yaml_string(value):
    return re.sub(r"[\x7f-\x9f\u2028\u2029]", lambda match: f"\\u{ord(match[0]):04x}",
                  json.dumps(value, ensure_ascii=False))


def _native_agent(harness, slug, source):
    fields, body = _parse_frontmatter(source)
    agent = f"igniterail__{slug}"
    role = fields.get("role", fields.get("name", slug))
    phase = fields.get("phase", "Any phase")
    description = f"{role} ({phase})"
    if harness == "codex":
        sandbox = "read-only" if slug in READ_ONLY else "workspace-write"
        # JSON basic-string escapes are a subset of TOML's for these characters.
        # Preserve actual newlines in the multiline body and escape TOML's DEL.
        def quoted(value):
            return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")

        escaped_body = "\n".join(quoted(line)[1:-1] for line in body.split("\n"))
        return (
            f'name = {quoted(agent)}\ndescription = {quoted(description)}\n'
            f'sandbox_mode = "{sandbox}"\ndeveloper_instructions = """\n{escaped_body}"""\n'
        ).encode("utf-8")
    settings = "model: inherit" if harness == "claude" else "mode: subagent"
    return (
        f"---\nname: {agent}\ndescription: {_yaml_string(description)}\n"
        f"{settings}\n---\n\n{body}"
    ).encode("utf-8")


def _instructions(harness):
    if harness == "antigravity":
        lines = (
            "Use the igniterail and ignite-agents skills to run the engineering workflow.",
            "Use ignite-memory and the igniterail CLI to orient before reading source.",
            "Follow the ignite-lead, ignite-plan, ignite-build, ignite-verify, ignite-handoff, ignite-audit, and ignite-design skills.",
        )
    else:
        entry = "the igniterail skill" if harness == "codex" else "the /igniterail command"
        lines = (
            f"Start the IgniteRail workflow with {entry}.",
            "Use igniterail__* agents and the igniterail and ignite-* skills.",
            "Run igniterail memory to orient before reading source.",
        )
    return b"\n".join((
        BEGIN, *(line.encode("utf-8") for line in lines),
        b"Explicit user instructions and approvals take precedence.", END,
    ))


def _block_span(raw):
    families = [(begin, end) for begin, end in ((BEGIN, END), LEGACY_MARKERS)
                if begin in raw or end in raw]
    if not families:
        return None
    begin, end = families[0]
    if len(families) != 1 or raw.count(begin) != 1 or raw.count(end) != 1:
        raise ConfigError("duplicate or unmatched IgniteRail instruction markers")
    start = raw.index(begin)
    end_start = raw.index(end)
    for offset, marker in ((start, begin), (end_start, end)):
        prefix = raw[:offset]
        suffix = raw[offset + len(marker):]
        if ((prefix not in (b"", b"\xef\xbb\xbf") and not prefix.endswith(b"\n"))
                or (suffix and not suffix.startswith((b"\n", b"\r\n")))):
            raise ConfigError("IgniteRail instruction markers must be on their own lines")
    if end_start < start:
        raise ConfigError("unmatched IgniteRail instruction markers")
    return start, end_start + len(end)


def _native_paths(name, target, harness, kit_root, sources):
    if name not in INSTRUCTIONS:
        return []
    root = target.resolve(strict=False).parent

    def destination(key, default):
        override = harness.get(key)
        if isinstance(override, str) and override.strip():
            path = Path(override).expanduser()
            return path if path.is_absolute() else root / path
        # Defaults are fixed children of the checked root. All destination
        # components are checked for links before the artifact is accessed.
        return root / default

    path = destination("instructions_file", INSTRUCTIONS[name])
    paths = [(f"instructions/{path.name}", path, _instructions(name))]
    if name in {"claude", "opencode", "codex"}:
        directory = destination("agents_dir", "agents")
        for source, raw in sources.items():
            if source.startswith("ignite-agents/"):
                slug = Path(source).stem
                suffix = "toml" if name == "codex" else "md"
                filename = f"igniterail__{slug}.{suffix}"
                paths.append((f"agents/{filename}", directory / filename, _native_agent(name, slug, raw)))
    command = Path(kit_root) / "commands" / "igniterail.md"
    if name in {"claude", "opencode"} and command.is_file():
        directory = destination("commands_dir", "commands")
        _, body = _parse_frontmatter(command.read_bytes())
        subtask = "subtask: true\n" if name == "opencode" else ""
        content = f"---\ndescription: {_yaml_string(COMMAND_DESCRIPTION)}\n{subtask}---\n\n{body}"
        paths.append(("commands/igniterail.md", directory / command.name, content.encode("utf-8")))
    return paths


def _native_change(key, path, data):
    _check_managed_path(path)
    if not key.startswith("instructions/"):
        return None if _matches(path, data) else data
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b""
    span = _block_span(raw)
    if span is not None:
        start, end = span
        return None if raw[start:end] == data else raw[:start] + data + raw[end:]
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    separator = newline if raw and raw != b"\xef\xbb\xbf" and not raw.endswith(b"\n") else b""
    return raw + separator + data + newline


def _matches(path, data):
    try:
        return not _is_link_or_reparse(path) and path.read_bytes() == data
    except FileNotFoundError:
        return False


def _replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def _skill_paths(target, sources):
    resolved_target = target.resolve(strict=False)
    for name, data in sources.items():
        directory, separator, filename = name.partition("/")
        skill_dir = target / directory
        if _is_link_or_reparse(skill_dir):
            raise ConfigError(f"managed skill directory is a link or junction: {name}")
        if skill_dir.exists() and not skill_dir.resolve().is_relative_to(resolved_target):
            raise ConfigError(f"managed skill directory escapes target root: {name}")
        skill_file = skill_dir / (filename if separator else "SKILL.md")
        if _is_link_or_reparse(skill_file):
            raise ConfigError(f"managed skill file is a link: {name}")
        yield name, skill_file, data


def sync_skills(config, kit_root, dry_run=False, only_harnesses=None):
    sources = _sources(kit_root)
    if not sources:
        raise ConfigError("no IgniteRail skill sources found")
    targets = list(_enabled_targets(config, only_harnesses))
    results = {}
    warnings = []
    writes = []
    claimed = {}
    for name, target, harness in targets:
        if target is None:
            warnings.append(f"{name}: no skills_dir configured")
            continue
        _check_managed_path(target)
        skills = list(_skill_paths(target, sources))
        native = _native_paths(name, target, harness, kit_root, sources)
        marker_path = target / MARKER
        _check_managed_path(marker_path)
        changes = [(key, path, data) for key, path, data in skills
                   if not _matches(path, data)]
        native_changes = []
        for key, path, data in native:
            change = _native_change(key, path, data)
            if change is not None:
                native_changes.append((key, path, change))
        marker = _marker(config, sources, native)
        marker_data = (json.dumps(marker, indent=2, sort_keys=True) + "\n").encode("utf-8")
        marker_changed = not _matches(marker_path, marker_data)
        for key, path, data in [*skills, *native, (MARKER, marker_path, marker_data)]:
            resolved = path.resolve(strict=False)
            previous = claimed.setdefault(resolved, (key, data))
            if previous != (key, data):
                raise ConfigError(f"managed artifacts share a destination: {path}")
        writes.extend((path, data) for _, path, data in changes + native_changes)
        if marker_changed:
            writes.append((marker_path, marker_data))
        results[name] = {"changed_skills": [key for key, _, _ in changes],
                         "marker_changed": marker_changed}
        if native:
            results[name]["changed_native"] = [key for key, _, _ in native_changes]
    if not dry_run:
        for path, data in dict(writes).items():
            _check_managed_path(path)
            _replace(path, data)
    return {"ok": True, "dry_run": dry_run, "harnesses": results, "warnings": warnings}


def doctor(config, kit_root, *, manifest_path=None, local_path=None):
    from .license import license_status

    try:
        license_summary = license_status(config=config)
    except ConfigError as exc:
        license_summary = {"ok": False, "active": False, "tier": "unknown", "reason": str(exc)}
    manifest = {"ok": True}
    try:
        validate_manifest(read_json_object(manifest_path or Path(kit_root) / "manifest.json"))
        validate_manifest(config)
    except (ConfigError, OSError) as exc:
        manifest = {"ok": False, "reason": str(exc)}
    sources = _sources(kit_root)
    targets = {}
    for name, target, harness in _enabled_targets(config):
        if target is None:
            targets[name] = {"status": "skipped", "warning": "no skills_dir configured"}
            continue
        marker_ok = False
        try:
            _check_managed_path(target)
            native = _native_paths(name, target, harness, kit_root, sources)
            marker_path = target / MARKER
            try:
                marker_ok = (not _is_link_or_reparse(marker_path)
                             and read_json_object(marker_path) == _marker(config, sources, native))
            except (ConfigError, OSError):
                pass
            drift = [skill for skill, path, data in _skill_paths(target, sources)
                     if not _matches(path, data)]
        except (ValueError, OSError) as exc:
            targets[name] = {"status": "drift", "reason": str(exc), "marker_ok": marker_ok}
            continue
        changed_native = []
        reasons = {}
        for key, path, data in native:
            try:
                if _native_change(key, path, data) is not None:
                    changed_native.append(key)
            except (ConfigError, OSError) as exc:
                changed_native.append(key)
                reasons[key] = str(exc)
        status = "synced" if marker_ok and not drift and not changed_native and sources else "drift"
        targets[name] = {"status": status, "changed_skills": drift, "marker_ok": marker_ok}
        if native:
            targets[name]["changed_native"] = changed_native
        if reasons:
            targets[name]["native_errors"] = reasons
    python_ok = sys.version_info >= (3, 11)
    gpu = check_gpu_admission(config)
    return {
        "ok": (manifest["ok"] and python_ok and bool(sources)
               and gpu["code"] != "invalid_input"
               and all(target["status"] != "drift" for target in targets.values())),
        "manifest": manifest,
        "license": license_summary,
        "overlay": {"present": local_config_path(local_path).is_file()},
        "python": {"ok": python_ok, "version": sys.version.split()[0]},
        "gpu": gpu,
        "skill_count": len(sources),
        "harnesses": targets,
    }
