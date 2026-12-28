"""Build and query a local repository navigation index."""

import ast
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess

from .adapters import _check_managed_path, _is_link_or_reparse, _replace
from .config import ConfigError, read_json_object

VERSION = 1
MAX_BYTES = 512 * 1024
MAX_REFERENCES = 40
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv",
        ".pytest_cache", "dist", "build", ".igniterail", ".ignitestack", ".agenkit"}
INDEX = "index.json"
DIGEST = "MEMORY.md"
LESSONS = "lessons.md"
LESSON_PATH = f".igniterail/memory/{LESSONS}"
LESSON_HEADER = "# Repository decisions and lessons\n"
PY_DECL = re.compile(r"^([ \t]*)(async\s+def|def|class)\s+([A-Za-z_]\w*)")
JS_DECL = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:async\s+)?"
    r"(?:(class|function)(?:\s*\*\s*|\s+)([\w$]+)|"
    r"(?:const|let|var)\s+([\w$]+)(?:\s*:\s*[^=]+?)?\s*=\s*(?:async\s+)?"
    r"(?:function\b|(?:\([^)]*\)(?:\s*:\s*[^=]+)?|[\w$]+)\s*=>))"
)
MD_HEADING = re.compile(r"^[ \t]{0,3}#{1,4}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
HEX_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _paths(directory):
    root = Path(directory).expanduser().absolute()
    _check_managed_path(root)
    root = root.resolve(strict=False)
    if not root.is_dir():
        raise ConfigError("memory --dir must be an existing directory")
    store = root / ".igniterail" / "memory"
    _check_managed_path(store)
    for parent in (store.parent, store):
        if parent.exists() and not parent.is_dir():
            raise ConfigError(f"memory directory is not a directory: {parent.name}")
    for filename in (INDEX, DIGEST, LESSONS):
        path = store / filename
        _check_managed_path(path)
        if path.exists() and not path.is_file():
            raise ConfigError(f"memory artifact is not a regular file: {filename}")
    return root, store


def _git_sha(root):
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_NAMESPACE"}}
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=root, env=env,
            capture_output=True, text=True, encoding="ascii", errors="replace", timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    candidate = result.stdout.strip()
    return candidate if result.returncode == 0 and HEX_SHA.fullmatch(candidate) else ""


def _symbol(name, line, kind, doc="", qualified=None):
    return {"name": name, "line": line, "kind": kind, "doc": doc,
            "qualified": qualified or name}


class _PythonSymbols(ast.NodeVisitor):
    def __init__(self):
        self.symbols = []
        self.parents = []

    def _declaration(self, node, kind):
        doc = (ast.get_docstring(node) or "").split("\n", 1)[0]
        qualified = ".".join([*(parent.name for parent in self.parents), node.name])
        self.symbols.append(_symbol(node.name, node.lineno, kind, doc, qualified))
        self.parents.append(node)
        self.generic_visit(node)
        self.parents.pop()

    def visit_ClassDef(self, node):
        self._declaration(node, "class")

    def visit_FunctionDef(self, node):
        self._declaration(node, "method" if self._in_class() else "function")

    def visit_AsyncFunctionDef(self, node):
        self._declaration(node, "async method" if self._in_class() else "async function")

    def _in_class(self):
        return bool(self.parents and isinstance(self.parents[-1], ast.ClassDef))


def _python_fallback(text):
    scopes = []
    symbols = []
    for line, source in enumerate(text.splitlines(), 1):
        match = PY_DECL.match(source)
        if not match:
            continue
        indent, declaration, name = match.groups()
        width = len(indent.expandtabs(8))
        while scopes and width <= scopes[-1][0]:
            scopes.pop()
        if declaration == "class":
            kind = "class"
        else:
            kind = "method" if scopes and scopes[-1][2] == "class" else "function"
            if declaration.startswith("async"):
                kind = "async " + kind
        qualified = ".".join([*(scope[1] for scope in scopes), name])
        symbols.append(_symbol(name, line, kind, qualified=qualified))
        scopes.append((width, name, kind))
    return symbols


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.symbols = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id" and value:
                self.symbols.append(_symbol(value, self.getpos()[0], "anchor"))


def _symbols(path, text):
    suffix = Path(path).suffix.lower()
    if suffix == ".py":
        visitor = _PythonSymbols()
        try:
            visitor.visit(ast.parse(text))
        except (SyntaxError, RecursionError):
            return _python_fallback(text)
        return visitor.symbols
    if suffix in {".html", ".htm"}:
        parser = _Anchors()
        parser.feed(text)
        parser.close()
        return parser.symbols
    symbols = []
    if suffix in {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}:
        for line, source in enumerate(text.splitlines(), 1):
            if match := JS_DECL.match(source):
                kind, name, variable = match.groups()
                symbols.append(_symbol(name or variable, line, kind or "function"))
    elif suffix == ".md":
        for line, source in enumerate(text.splitlines(), 1):
            if match := MD_HEADING.fullmatch(source):
                symbols.append(_symbol(match[1], line, "heading"))
    return symbols


def _read_source(root, path):
    if not path.is_relative_to(root):
        raise ConfigError("source path escapes the repository")
    relative = path.relative_to(root)
    if any(_is_link_or_reparse(root / part) for part in (*relative.parents, relative)):
        return None
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_BYTES:
            return None
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            raw = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
    except FileNotFoundError:
        return None
    if len(raw) > MAX_BYTES or b"\0" in raw:
        return None
    if (before.st_size != len(raw) or before.st_mtime_ns != after.st_mtime_ns
            or metadata.st_ino != after.st_ino):
        raise ConfigError(f"source changed while reading: {relative.as_posix()}")
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return {"sha256": sha256(raw).hexdigest(), "size": len(raw),
            "mtime_ns": after.st_mtime_ns}, decoded


def _raise_walk_error(error):
    raise error


def _scan(root, previous=None, *, index_symbols=False, detect_tests=False):
    files = {}
    tests = set()
    for directory, dirs, names in os.walk(root, onerror=_raise_walk_error):
        parent = Path(directory)
        dirs[:] = sorted(name for name in dirs
                         if name.casefold() not in SKIP and not _is_link_or_reparse(parent / name))
        for name in sorted(names):
            path = parent / name
            relative = path.relative_to(root).as_posix()
            if not _valid_relative(relative):
                continue
            source = _read_source(root, path)
            if source is None:
                continue
            metadata, decoded = source
            if index_symbols:
                old = (previous or {}).get(relative)
                metadata["symbols"] = (old["symbols"] if old and old["sha256"] == metadata["sha256"]
                                       else _symbols(relative, decoded))
            if detect_tests:
                _test_commands(relative, decoded, tests)
            files[relative] = metadata
    return files, sorted(tests)


def _valid_relative(value):
    path = PurePosixPath(value)
    return (bool(path.parts) and not path.is_absolute() and path.as_posix() == value
            and all(part != ".." and part.casefold() not in SKIP for part in path.parts)
            and not any(char in value for char in "\\:\0\n\r"))


def _valid_symbol(symbol):
    return (
        isinstance(symbol, dict) and type(symbol.get("line")) is int and symbol["line"] > 0
        and all(isinstance(symbol.get(key), str) for key in ("name", "kind", "doc", "qualified"))
        and all(symbol[key] for key in ("name", "kind", "qualified"))
    )


def _load_index(store, *, required=False):
    try:
        index = read_json_object(store / INDEX)
    except FileNotFoundError:
        if required:
            raise ConfigError("memory index is missing; run igniterail memory build") from None
        return None
    indexed_sha = index.get("git_sha")
    if (type(index.get("version")) is not int or index["version"] != VERSION
            or not isinstance(indexed_sha, str) or (indexed_sha and not HEX_SHA.fullmatch(indexed_sha))
            or not isinstance(index.get("generated_at"), str) or not isinstance(index.get("files"), dict)):
        raise ConfigError("invalid memory index header")
    try:
        if datetime.fromisoformat(index["generated_at"]).tzinfo is None:
            raise ValueError("missing offset")
    except ValueError as exc:
        raise ConfigError("invalid memory index timestamp") from exc
    for path, entry in index["files"].items():
        if (not _valid_relative(path) or not isinstance(entry, dict)
                or not isinstance(entry.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                or type(entry.get("size")) is not int or not 0 <= entry["size"] <= MAX_BYTES
                or type(entry.get("mtime_ns")) is not int or not isinstance(entry.get("symbols"), list)
                or not all(map(_valid_symbol, entry["symbols"]))):
            raise ConfigError("invalid memory index file entry")
    return index


def _test_commands(path, text, commands):
    name = PurePosixPath(path).name
    if name in {"pytest.ini", "conftest.py"} or (
        name in {"pyproject.toml", "setup.cfg"} and re.search(r"\[(?:tool\.)?pytest[.\]]", text)
    ) or (name.endswith(".py") and re.search(r"^\s*(?:from pytest\b|import pytest\b)", text, re.M)):
        commands.add("python -m pytest")
    if name.endswith(".py") and re.search(r"^\s*(?:from unittest\b|import unittest\b)", text, re.M):
        commands.add("python -m unittest discover -s tests" if path.startswith("tests/")
                     else "python -m unittest discover")
    if name == "package.json":
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if isinstance(scripts, dict) and isinstance(scripts.get("test"), str):
            commands.add("npm test")


def _lessons(store):
    try:
        return (store / LESSONS).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def _utc_now():
    return datetime.now(timezone.utc)


def _write_digest(store, files, git_sha, commands):
    top = sorted(files, key=lambda path: (-len(files[path].get("symbols", [])), path))[:10]
    count = sum(len(entry.get("symbols", [])) for entry in files.values())
    notes = [line for line in _lessons(store).splitlines() if line.startswith("- ")][-10:]
    lines = [
        "# Repository memory", "", f"Git SHA: {git_sha or 'unavailable'}",
        f"Indexed files: {len(files)}", f"Indexed symbols: {count}", "", "## Top files", "",
        *[f"- {path} ({len(files[path].get('symbols', []))} symbols)" for path in top],
        "", "## Detected test commands", "",
        *([f"- {command}" for command in commands] or ["- None detected"]),
        "", "## Recent decisions and lessons", "", *(notes or ["- None recorded"]), "",
    ]
    _replace(store / DIGEST, "\n".join(lines).encode("utf-8"))


def build(directory, *, incremental=False):
    root, store = _paths(directory)
    previous = _load_index(store)
    indexed_sha = _git_sha(root)
    files, commands = _scan(root, previous["files"] if incremental and previous else None,
                            index_symbols=True, detect_tests=True)
    if indexed_sha != _git_sha(root):
        raise ConfigError("git HEAD changed during indexing; retry memory build")
    index = {"version": VERSION, "git_sha": indexed_sha, "generated_at": _utc_now().isoformat(),
             "files": files}
    store.mkdir(parents=True, exist_ok=True)
    try:
        with (store / LESSONS).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(LESSON_HEADER)
    except FileExistsError:
        pass
    _write_digest(store, files, indexed_sha, commands)
    _replace(store / INDEX, (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return {"ok": True, "git_sha": indexed_sha, "files": len(files),
            "symbols": sum(len(entry["symbols"]) for entry in files.values())}


def status(directory):
    root, store = _paths(directory)
    index = _load_index(store)
    current_sha = _git_sha(root)
    if index is None:
        return {"ok": False, "state": "missing", "git_sha": current_sha, "indexed_sha": "",
                "changed": [], "added": [], "removed": []}
    current, _ = _scan(root)
    old = index["files"]
    changed = sorted(path for path in current.keys() & old.keys()
                     if any(old[path][key] != value for key, value in current[path].items()))
    added = sorted(current.keys() - old.keys())
    removed = sorted(old.keys() - current.keys())
    fresh = current_sha == index["git_sha"] and not (changed or added or removed)
    return {"ok": fresh, "state": "fresh" if fresh else "stale", "git_sha": current_sha,
            "indexed_sha": index["git_sha"], "changed": changed, "added": added, "removed": removed}


def query(directory, question, *, limit=12):
    if type(limit) is not int or limit < 1:
        raise ConfigError("query limit must be a positive integer")
    phrase = question.strip().casefold()
    terms = set(re.findall(r"[\w$]+", phrase))
    if not terms:
        raise ConfigError("query must contain a search term")
    _, store = _paths(directory)
    files = _load_index(store, required=True)["files"]
    results = []

    def add(path, line, kind, name, snippet, label):
        label = label.casefold()
        display_name = name.casefold()
        snippet_lower = snippet.casefold()
        location = path.casefold()
        score = 24 * (phrase in {label, display_name}) + 12 * (phrase in label)
        score += sum(8 for term in terms if term in label)
        score += sum(3 for term in terms if term in location)
        score += sum(2 for term in terms if term in snippet_lower)
        if score:
            results.append({"path": path, "line": line, "kind": kind, "name": name,
                            "snippet": snippet[:240], "score": score})

    for path, entry in files.items():
        add(path, 1, "file", path, "", path)
        for symbol in entry["symbols"]:
            add(path, symbol["line"], symbol["kind"], symbol["name"],
                symbol["doc"] or symbol["qualified"], symbol["qualified"])
    for line, text in enumerate(_lessons(store).splitlines(), 1):
        if text.startswith("- "):
            kind = "decision" if " Decision: " in text else "lesson"
            add(LESSON_PATH, line, kind, kind.title(), text[2:], text[2:])
    results.sort(key=lambda result: (-result["score"], result["path"], result["line"], result["name"]))
    return {"ok": True, "query": question, "results": results[:limit]}


def explain(directory, symbol):
    term = symbol.strip()
    if not term:
        raise ConfigError("symbol must be nonempty")
    root, store = _paths(directory)
    files = _load_index(store, required=True)["files"]
    definitions = []
    for path, entry in sorted(files.items()):
        for item in entry["symbols"]:
            if term.casefold() in {item["name"].casefold(), item["qualified"].casefold()}:
                definitions.append({"path": path, "line": item["line"], "kind": item["kind"],
                                    "doc": item["doc"]})
    definition_paths = {item["path"] for item in definitions}
    pattern = re.compile(r"(?<![\w$])" + re.escape(term.rsplit(".", 1)[-1]) + r"(?![\w$])", re.I)
    references = []
    for path in sorted(files.keys() - definition_paths):
        source = _read_source(root, root / path)
        if source is None:
            continue
        for line, snippet in enumerate(source[1].splitlines(), 1):
            if pattern.search(snippet):
                references.append({"path": path, "line": line, "snippet": snippet.strip()[:240]})
                if len(references) == MAX_REFERENCES:
                    return {"ok": True, "symbol": symbol, "definitions": definitions,
                            "references": references}
    return {"ok": True, "symbol": symbol, "definitions": definitions, "references": references}


def note(directory, *, decision=None, lesson=None):
    stamp = _utc_now().date().isoformat()
    entries = [f"- {stamp} {label}: {' '.join(value.split())}"
               for label, value in (("Decision", decision), ("Lesson", lesson))
               if value and value.strip()]
    if not entries:
        raise ConfigError("memory note requires a nonempty --decision or --lesson")
    root, store = _paths(directory)
    index = _load_index(store)
    files, commands = _scan(root, index_symbols=index is None, detect_tests=True)
    store.mkdir(parents=True, exist_ok=True)
    with (store / LESSONS).open("ab+") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            prefix = "" if stream.read(1) == b"\n" else "\n"
        else:
            prefix = LESSON_HEADER + "\n"
        stream.write((prefix + "\n".join(entries) + "\n").encode("utf-8"))
    _write_digest(store, index["files"] if index else files,
                  index["git_sha"] if index else _git_sha(root), commands)
    return {"ok": True, "entries": entries, "path": LESSON_PATH}
