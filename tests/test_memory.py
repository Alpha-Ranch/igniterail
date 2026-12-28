"""Verify local repository memory with isolated source trees."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

from igniterail import memory
from igniterail.cli import main
from igniterail.config import ConfigError


class MemoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = self.root / ".igniterail" / "memory"

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def index(self):
        return json.loads((self.store / "index.json").read_bytes())

    def test_build_extracts_symbols_and_test_commands(self):
        self.write("code/engine.py", b'class Worker:\n    async def run(self):\n'
                   b'        """Schedules a job.\n        More details.\n        """\n')
        self.write("broken.py", b"class Legacy:\n    def partial(\n")
        self.write("web/a.js", b"export default class Widget {}\nexport function* parts() {}\n")
        self.write("web/b.ts", b"export const load = async (x: number): Promise<number> => x;\n")
        self.write("web/index.html", b'<section\n  id="chart"><span id=\'legend\' /></section>')
        self.write("README.md", b"# Release Guide\n#### Recovery Steps ###\n##### Ignored\n")
        self.write("tests/test_basic.py", b"import unittest\n")
        self.write("pytest.ini", b"[pytest]\n")
        self.write("package.json", b'{"scripts":{"test":"node --test"}}')
        self.write("notes.txt", b"generic")
        report = memory.build(self.root)
        self.assertEqual(report["files"], 10)
        index = self.index()
        self.assertEqual(index["version"], 1)
        self.assertEqual(index["git_sha"], "")
        files = index["files"]
        self.assertEqual(files["notes.txt"]["sha256"], sha256(b"generic").hexdigest())
        self.assertEqual(files["notes.txt"]["size"], 7)
        self.assertIsInstance(files["notes.txt"]["mtime_ns"], int)
        self.assertEqual(files["notes.txt"]["symbols"], [])
        expected = {
            "code/engine.py": ["Worker", "run"],
            "broken.py": ["Legacy", "partial"],
            "web/a.js": ["Widget", "parts"],
            "web/b.ts": ["load"],
            "web/index.html": ["chart", "legend"],
            "README.md": ["Release Guide", "Recovery Steps"],
        }
        for path, names in expected.items():
            self.assertEqual([item["name"] for item in files[path]["symbols"]], names)
        run = files["code/engine.py"]["symbols"][1]
        self.assertEqual((run["line"], run["kind"], run["qualified"], run["doc"]),
                         (2, "async method", "Worker.run", "Schedules a job."))
        digest = (self.store / "MEMORY.md").read_text(encoding="utf-8")
        for entry in ("npm test", "python -m pytest", "python -m unittest", "code/engine.py"):
            self.assertIn(entry, digest)
        self.assertTrue((self.store / "lessons.md").is_file())

    def test_status_update_and_git_revision(self):
        self.assertEqual(memory.status(self.root)["state"], "missing")
        self.assertFalse(self.store.exists())
        changed = self.write("changed.py", b"def initial(): pass\n")
        removed = self.write("old.txt", b"old")
        self.write("stable.py", b"def remain(): pass\n")
        with patch("igniterail.memory._git_sha", return_value="a" * 40):
            memory.build(self.root)
            self.assertTrue(memory.status(self.root)["ok"])
        with patch("igniterail.memory._git_sha", return_value="b" * 40):
            state = memory.status(self.root)
            self.assertEqual((state["state"], state["git_sha"], state["indexed_sha"]),
                             ("stale", "b" * 40, "a" * 40))
            changed.write_bytes(b"def updated(): pass\n")
            removed.unlink()
            self.write("new.txt", b"new")
            state = memory.status(self.root)
            self.assertEqual((state["changed"], state["added"], state["removed"]),
                             (["changed.py"], ["new.txt"], ["old.txt"]))
            with patch("igniterail.memory._symbols", wraps=memory._symbols) as parse:
                memory.build(self.root, incremental=True)
                self.assertEqual({call.args[0] for call in parse.call_args_list},
                                 {"new.txt", "changed.py"})
            self.assertEqual(memory.status(self.root)["state"], "fresh")

    def test_query_explain_and_note(self):
        self.write("app.py", b'def worker():\n    """Unlocks the scheduler."""\n')
        self.write("use.py", b"worker()\n" * 80)
        self.write("paths/unique-target.txt", b"some text")
        result = memory.note(self.root, lesson="Record scheduler lessons")
        self.assertTrue(result["ok"])
        self.assertTrue((self.store / "MEMORY.md").exists())
        memory.build(self.root)
        lessons = self.store / "lessons.md"
        before = lessons.read_bytes()
        memory.note(self.root, decision="Atomic scheduler writes", lesson="Retry after failure")
        self.assertTrue(lessons.read_bytes().startswith(before))
        self.assertIn("Retry after failure", (self.store / "MEMORY.md").read_text(encoding="utf-8"))
        after = lessons.read_bytes()
        with self.assertRaises(ConfigError):
            memory.note(self.root, decision=" ", lesson="")
        memory.build(self.root, incremental=True)
        self.assertEqual(lessons.read_bytes(), after)
        self.assertEqual(memory.query(self.root, "worker", limit=1)["results"][0]["name"], "worker")
        self.assertEqual(memory.query(self.root, "unlocks")["results"][0]["path"], "app.py")
        self.assertEqual(memory.query(self.root, "unique-target")["results"][0]["kind"], "file")
        self.assertEqual(memory.query(self.root, "Atomic scheduler")["results"][0]["kind"], "decision")
        self.assertEqual(memory.query(self.root, "Retry after failure")["results"][0]["kind"], "lesson")
        answer = memory.explain(self.root, "WORKER")
        self.assertEqual(answer["definitions"], [{"path": "app.py", "line": 1, "kind": "function",
                                                   "doc": "Unlocks the scheduler."}])
        self.assertEqual(len(answer["references"]), memory.MAX_REFERENCES)
        self.assertEqual(answer["references"][0], {"path": "use.py", "line": 1, "snippet": "worker()"})
        with self.assertRaises(ConfigError):
            memory.query(self.root, "worker", limit=0)

    def test_excluded_directories_binary_large_and_bad_encoding(self):
        for name in memory.SKIP:
            self.write(f"{name}/ignored.txt", b"ignored")
        self.write("binary.txt", b"x\0x")
        self.write("invalid.txt", b"\xff")
        self.write("large.txt", b"a" * (memory.MAX_BYTES + 1))
        self.write("limit.txt", b"a" * memory.MAX_BYTES)
        self.write("small.txt", b"indexed")
        memory.build(self.root)
        self.assertEqual(set(self.index()["files"]), {"limit.txt", "small.txt"})

    def test_symlinks_skipped_and_managed_links_refused(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        outside = Path(directory.name)
        secret = outside / "external.txt"
        secret.write_bytes(b"reference")
        pathname = self.root / "linked.txt"
        try:
            pathname.symlink_to(secret)
            (self.root / "linked-dir").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlinks unavailable: {exc}")
        memory.build(self.root)
        self.assertEqual(self.index()["files"], {})
        index_path = self.store / "index.json"
        index_path.unlink()
        index_path.symlink_to(secret)
        with self.assertRaises(ConfigError):
            memory.status(self.root)
        self.assertEqual(secret.read_bytes(), b"reference")

    def test_invalid_index_and_directory_fail_closed(self):
        memory.build(self.root)
        original = self.index()
        cases = [
            b"not JSON", b"\xff", b"[]", b'{"version":1,"version":1}', b'{"nested":' + b"[" * 70
            + b"0" + b"]" * 70 + b"}",
            json.dumps({**original, "files": {"../outside.py": {}}}).encode(),
            json.dumps({**original, "generated_at": "unknown"}).encode(),
            json.dumps({**original, "files": {"valid.py": {"symbols": [None]}}}).encode(),
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                index = self.store / "index.json"
                index.write_bytes(raw)
                for operation in (memory.build, memory.status, lambda root: memory.explain(root, "x")):
                    with self.assertRaises(ConfigError):
                        operation(self.root)
                self.assertEqual(index.read_bytes(), raw)
        with self.assertRaises(ConfigError):
            memory.status(self.root / "absent")

    def test_cli_json_round_trip(self):
        self.write("app.py", b"def locate(): pass")
        cases = [
            (("status",), 2, "state", "missing"),
            (("build",), 0, "files", 1),
            (("status",), 0, "state", "fresh"),
            (("query", "locate", "--limit", "1"), 0, "query", "locate"),
            (("explain", "locate"), 0, "symbol", "locate"),
            (("note", "--decision", "Keep this"), 0, "path", memory.LESSON_PATH),
            (("note",), 2, "code", "command_error"),
            (("update",), 0, "files", 1),
            (("query", "locate", "--limit", "-1"), 2, "code", "command_error"),
        ]
        for args, expected_code, key, value in cases:
            with self.subTest(args=args):
                stdout = StringIO()
                with redirect_stdout(stdout):
                    code = main(["memory", *args, "--dir", str(self.root), "--json"])
                self.assertEqual(code, expected_code)
                self.assertEqual(json.loads(stdout.getvalue())[key], value)


if __name__ == "__main__":
    unittest.main()
