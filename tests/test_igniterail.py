"""Exercise IgniteRail against temporary configuration and skill trees."""

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from html import escape
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

from igniterail import __version__
from igniterail.adapters import BEGIN, END, MARKER, _sources, doctor, sync_skills
from igniterail.chart import render_chart_html
from igniterail.cli import _write_overlay
from igniterail.config import ConfigError, KIT_ROOT, _default_kit_root, load_config, local_config_path
from igniterail.license import activate_license
from igniterail.guardrails import check_review_eligibility, check_gpu_admission, identify_model
from igniterail.handoff import write_handoff
from igniterail.recommender import recommend_stack


class TempCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.manifest = self.root / "manifest.json"
        self.overlay = self.root / "local.json"
        license_env = patch.dict(os.environ, {"IGNITERAIL_LICENSE_FILE": str(self.root / "license.json")})
        license_env.start()
        self.addCleanup(license_env.stop)
        self.base = load_config(local_path=self.overlay)

    def write_manifest(self, config=None, encoding="utf-8"):
        value = self.base if config is None else config
        self.manifest.write_text(json.dumps(value), encoding=encoding)

    def load(self):
        return load_config(self.manifest, self.overlay)


class PackagingTests(TempCase):
    def test_kit_root_prefers_checkout_manifest(self):
        module_file = self.root / "igniterail" / "config.py"
        bundled_root = module_file.parent / "_kit"
        bundled_root.mkdir(parents=True)
        (bundled_root / "manifest.json").touch()
        self.manifest.touch()
        self.assertEqual(_default_kit_root(module_file), self.root.resolve())

    def test_kit_root_uses_bundled_manifest_in_site_packages(self):
        site_packages = self.root / "site-packages"
        module_file = site_packages / "igniterail" / "config.py"
        bundled_root = module_file.parent / "_kit"
        bundled_root.mkdir(parents=True)
        (bundled_root / "manifest.json").touch()
        (site_packages / "manifest.json").mkdir()
        self.assertEqual(_default_kit_root(module_file), bundled_root.resolve())

    def test_kit_root_falls_back_without_either_manifest(self):
        module_file = self.root / "igniterail" / "config.py"
        self.assertEqual(_default_kit_root(module_file), self.root.resolve())

    def test_packaging_version_matches_cli_and_manifest(self):
        project = tomllib.loads((KIT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        manifest = json.loads((KIT_ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(project["project"]["version"], __version__)
        self.assertEqual(manifest["version"], __version__)

    @unittest.skipUnless(find_spec("setuptools"), "setuptools is required to build the kit")
    def test_build_py_bundles_audit_and_design_skills(self):
        build_lib = self.root / "lib"
        result = subprocess.run(
            [sys.executable, "setup.py", "egg_info", "--egg-base", str(self.root),
             "build_py", "--build-lib", str(build_lib)],
            cwd=KIT_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        for name in ("ignite-audit", "ignite-design"):
            with self.subTest(skill=name):
                skill = Path("skills") / name / "SKILL.md"
                bundled = build_lib / "igniterail" / "_kit" / skill
                self.assertEqual(bundled.read_bytes(), (KIT_ROOT / skill).read_bytes())


class ConfigTests(TempCase):
    def test_bom_recursive_merge_and_replace(self):
        self.write_manifest(encoding="utf-8-sig")
        self.overlay.write_text(json.dumps({
            "lead": {"model": "alternate"},
            "routine_workers": [],
            "guardrails": {"protected_paths": ["example"]},
        }), encoding="utf-8-sig")
        result = self.load()
        self.assertEqual(result["lead"]["model"], "alternate")
        self.assertEqual(result["lead"]["provider"], self.base["lead"]["provider"])
        self.assertEqual(result["routine_workers"], [])
        self.assertEqual(result["guardrails"]["protected_paths"], ["example"])

    def test_legacy_minimum_and_optional_overlay(self):
        config = {key: self.base[key] for key in ("kit", "version", "lead", "model_families")}
        self.write_manifest(config)
        self.assertEqual(self.load(), config)
        result = check_gpu_admission(self.load(), datetime.fromisoformat("2026-01-05T22:00Z"))
        self.assertTrue(result["ok"])

    def test_nullable_optional_fields(self):
        self.write_manifest()
        self.overlay.write_text('{"lead":{"handoff_file":null},"harnesses":null}', encoding="utf-8")
        result = self.load()
        self.assertIsNone(result["lead"]["handoff_file"])
        self.assertIsNone(result["harnesses"])

    def test_environment_and_explicit_overlay_priority(self):
        self.write_manifest()
        self.overlay.write_text('{"stack_name":"environment"}', encoding="utf-8")
        explicit = self.root / "explicit.json"
        explicit.write_text('{"stack_name":"explicit"}', encoding="utf-8")
        with patch.dict(os.environ, {"IGNITERAIL_LOCAL_CONFIG": str(self.overlay)}):
            self.assertEqual(load_config(self.manifest)["stack_name"], "environment")
            self.assertEqual(load_config(self.manifest, explicit)["stack_name"], "explicit")

    def test_legacy_environment_overlay_only_when_new_path_is_missing(self):
        self.write_manifest()
        legacy = self.root / "legacy.json"
        legacy.write_text('{"stack_name":"legacy"}', encoding="utf-8")
        with patch.dict(os.environ, {
            "IGNITERAIL_LOCAL_CONFIG": str(self.overlay),
            "IGNITESTACK_LOCAL_CONFIG": str(self.root / "missing-stack.json"),
            "IGNITEKIT_LOCAL_CONFIG": str(legacy),
        }):
            self.assertEqual(load_config(self.manifest)["stack_name"], "legacy")
            self.overlay.write_text('{"stack_name":"current"}', encoding="utf-8")
            self.assertEqual(load_config(self.manifest)["stack_name"], "current")
            self.overlay.write_text('{', encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(self.manifest)

    def test_home_overlay_fallback_precedence(self):
        rail, stack, kit = (
            self.root / folder / "local.json" for folder in (".igniterail", ".ignitestack", ".ignitekit")
        )
        with patch.object(Path, "home", return_value=self.root), patch.dict(os.environ, {
            "HOME": str(self.root), "USERPROFILE": str(self.root),
            "IGNITERAIL_LOCAL_CONFIG": "", "IGNITESTACK_LOCAL_CONFIG": "", "IGNITEKIT_LOCAL_CONFIG": "",
        }):
            self.assertEqual(local_config_path(), rail)
            explicit = self.root / "explicit.json"
            for candidate in (kit, stack, rail):
                candidate.parent.mkdir()
                candidate.write_text("{}", encoding="utf-8")
                self.assertEqual(local_config_path(), candidate)
                self.assertEqual(local_config_path(explicit), explicit)

    def test_legacy_stack_environment_precedes_kit_environment(self):
        legacy_stack = self.root / "old-stack.json"
        legacy_kit = self.root / "old-kit.json"
        legacy_stack.touch()
        legacy_kit.touch()
        with patch.dict(os.environ, {
            "IGNITERAIL_LOCAL_CONFIG": str(self.overlay),
            "IGNITESTACK_LOCAL_CONFIG": str(legacy_stack),
            "IGNITEKIT_LOCAL_CONFIG": str(legacy_kit),
        }):
            self.assertEqual(local_config_path(), legacy_stack)
            legacy_stack.unlink()
            self.assertEqual(local_config_path(), legacy_kit)

    def test_doctor_reports_free_access_by_default(self):
        with patch("igniterail.license.POLAR_ENABLED", False), patch.dict(
            os.environ, {"IGNITERAIL_ENABLE_POLAR": ""}
        ):
            report = doctor({**self.base, "harnesses": {}}, KIT_ROOT, local_path=self.overlay)
        self.assertTrue(report["ok"])
        self.assertEqual(report["license"]["tier"], "free")
        self.assertIs(report["license"]["polar_enabled"], False)

    @patch("igniterail.license.POLAR_ENABLED", True)
    def test_doctor_checks_license_offline_and_handles_corrupt_receipt(self):
        key = "TEST-license-1234"
        activate_license(key, org_id="org-test-1234", label=key, _poster=lambda *_: {
            "id": "activation-id", "license_key": {"status": "granted"},
        })
        with patch("igniterail.license._post_json") as post:
            report = doctor({**self.base, "harnesses": {}}, KIT_ROOT, local_path=self.overlay)
            self.assertTrue(report["license"]["active"])
            self.assertEqual(report["license"]["display_key"], "TEST****1234")
            self.assertNotIn(key, json.dumps(report))
            (self.root / "license.json").write_text('{"key":"' + key, encoding="utf-8")
            report = doctor({**self.base, "harnesses": {}}, KIT_ROOT, local_path=self.overlay)
            self.assertTrue(report["ok"])
            self.assertFalse(report["license"]["ok"])
            self.assertFalse(report["license"]["active"])
            self.assertEqual(report["license"]["tier"], "unknown")
            self.assertNotIn(key, json.dumps(report))
            post.assert_not_called()

    def test_invalid_manifest_and_overlay(self):
        bad_inputs = {
            "invalid UTF-8": '{"x":"'.encode() + bytes([255]) + b'"}',
            "invalid JSON": b'{"x":}',
            "duplicate root key": b'{"x":1,"x":2}',
            "duplicate nested key": b'{"x":{"a":true,"a":false}}',
            "depth limit": b'{"x":' + b"[" * 65 + b"0" + b"]" * 65 + b"}",
            "recursion error": b'{"x":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
            "non-object": b'null',
            "array root": b'[]',
            "non-JSON constant": b'{"x":NaN}',
        }
        for label, invalid in bad_inputs.items():
            with self.subTest(label=label, file="manifest"):
                self.manifest.write_bytes(invalid)
                with self.assertRaises(ConfigError):
                    self.load()
            with self.subTest(label=label, file="overlay"):
                self.write_manifest()
                self.overlay.write_bytes(invalid)
                with self.assertRaises(ConfigError):
                    self.load()

    def test_required_manifest_keys_and_types(self):
        for key in ("kit", "version", "lead", "model_families"):
            with self.subTest(key=key):
                config = deepcopy(self.base)
                del config[key]
                self.write_manifest(config)
                self.overlay.write_text(json.dumps({key: self.base[key]}), encoding="utf-8")
                with self.assertRaisesRegex(ConfigError, key):
                    self.load()
        self.write_manifest()
        self.overlay.write_text('{"model_families":null}', encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "model_families"):
            self.load()


class GuardrailTests(TempCase):
    def test_eastern_weekday_boundaries_with_and_without_tzdata(self):
        cases = [
            ("2026-01-05T13:59:59Z", False, "-05:00"),
            ("2026-01-05T14:00:00Z", True, "-05:00"),
            ("2026-01-05T21:14:59Z", True, "-05:00"),
            ("2026-01-05T22:00:00Z", False, "-05:00"),
            ("2026-07-06T12:59:59Z", False, "-04:00"),
            ("2026-07-06T13:00:00Z", True, "-04:00"),
            ("2026-07-06T21:00:00Z", False, "-04:00"),
            ("2026-07-04T12:30:00Z", False, "-04:00"),
            ("2026-03-08T06:59:59Z", False, "-05:00"),
            ("2026-03-08T07:00:00Z", False, "-04:00"),
            ("2026-11-01T05:59:59Z", False, "-04:00"),
            ("2026-11-01T06:00:00Z", False, "-05:00"),
        ]
        self.base["guardrails"]["quiet_hours"]["enabled"] = True
        for timestamp, blocked, offset in cases:
            when = datetime.fromisoformat(timestamp)
            with self.subTest(timestamp=timestamp):
                regular = check_gpu_admission(self.base, when)
                with patch("igniterail.guardrails.ZoneInfo", side_effect=ZoneInfoNotFoundError):
                    fallback = check_gpu_admission(self.base, when)
                self.assertEqual(regular, fallback)
                self.assertEqual(regular["quiet_hours_active"], blocked)
                self.assertIs(regular["ok"], not blocked)
                self.assertTrue(regular["local_time"].endswith(offset))

    def test_naive_and_capacity_inputs(self):
        result = check_gpu_admission(self.base, datetime.fromisoformat("2026-07-06T00:00"))
        self.assertEqual(result["code"], "invalid_input")
        self.assertIsNone(result["quiet_hours_active"])
        when = datetime.fromisoformat("2026-07-06T20:15Z")
        for active, code in ((0, "allowed"), (1, "local_capacity"), (-1, "invalid_input"),
                             (True, "invalid_input")):
            with self.subTest(active=active):
                self.assertEqual(check_gpu_admission(self.base, when, active)["code"], code)

    def test_legacy_overlay_fallback_and_precedence(self):
        self.write_manifest()
        self.overlay.write_text(
            '{"guardrails":{"rth_blackout":{"enabled":true,"start_hhmm":"08:00",'
            '"end_hhmm":"08:30"}}}', encoding="utf-8",
        )
        config = self.load()
        rules = config["guardrails"]
        start = datetime.fromisoformat("2026-01-05T13:00Z")
        end = datetime.fromisoformat("2026-01-05T13:30Z")
        self.assertEqual(check_gpu_admission(config, start)["code"], "quiet_hours")
        self.assertEqual(check_gpu_admission(config, end)["code"], "allowed")
        rules["quiet_hours"]["enabled"] = True
        self.assertEqual(check_gpu_admission(config, start)["code"], "allowed")
        del rules["quiet_hours"]
        self.assertEqual(check_gpu_admission(config, start)["code"], "quiet_hours")
        rules["rth_blackout"]["enabled"] = False
        self.assertEqual(check_gpu_admission(config, start)["code"], "allowed")

    def test_bad_policy_fails_closed(self):
        config = deepcopy(self.base)
        config["guardrails"]["quiet_hours"] = None
        self.assertEqual(check_gpu_admission(config)["code"], "invalid_input")

    def test_normalized_models_and_mapping_failures(self):
        families = self.base["model_families"]
        self.assertEqual(identify_model(" OpenCode/OPENCODE-GO/MiniMax-M4 ", families),
                         ("minimax", True))
        self.assertEqual(identify_model("unknown-model", families), ("unknown", False))
        self.assertEqual(identify_model("minimax-m4", {"MINIMAX-M4": None}), ("unknown", False))
        self.assertEqual(identify_model("minimax-m4", {"MINIMAX-M4": "a", "minimax-m4": "b"}),
                         ("unknown", False))

    def test_identify_agnes_models(self):
        families = self.base["model_families"]
        for model in ("agnes-3.1-pro", "agnes-3.1-flash", "agnes-3.0-pro",
                      "agnes-3.0-flash", "agnes-2.5-pro", "agnes-2.5-flash"):
            with self.subTest(model=model):
                self.assertEqual(identify_model(model, families), ("agnes", True))

    def test_cross_family_checks_every_author_and_reviewer(self):
        authors = ["opencode-go/minimax-m4", "codex/gpt-6.2-sol"]
        carbon = "antigravity/gemini-4-carbon"
        self.assertTrue(check_review_eligibility(self.base, authors, [carbon],
                                                 safety_critical=True)["ok"])
        for same_family in ("minimax-m3", "gpt-6.3-astra"):
            result = check_review_eligibility(self.base, authors, [carbon, same_family],
                                              safety_critical=True)
            self.assertEqual(result["code"], "family_overlap")
            non_sc = check_review_eligibility(self.base, authors, [same_family])
            self.assertEqual(non_sc["code"], "family_overlap")
        # Qwen local and Qwen cloud share the unified "qwen" family.
        qwen_res = check_review_eligibility(
            self.base, ["local/qwen4-35b-a3b"], ["opencode-go/qwen4-max"],
            safety_critical=True,
        )
        self.assertEqual(qwen_res["code"], "family_overlap")
        # Designer family overlap is also blocked on safety-critical review.
        designer_res = check_review_eligibility(
            self.base, ["opencode-go/minimax-m4"], ["antigravity/gemini-4-carbon"],
            designers=["antigravity/gemini-4-neon"], safety_critical=True,
        )
        self.assertEqual(designer_res["code"], "family_overlap")

    def test_review_overlap_unknown_and_empty_lists(self):
        cases = [
            (["codex/GPT-6.2-sol"], ["gpt-6.2-sol"], [], "reviewer_overlap"),
            (["gpt-6.2-sol"], ["gemini-4-neon"], ["antigravity/gemini-4-neon"], "reviewer_overlap"),
            (["unknown"], ["gemini-4-carbon"], [], "unknown_model"),
            (["gpt-6.2-sol"], ["unknown"], [], "unknown_model"),
            (["gpt-6.2-sol"], ["gemini-4-carbon"], ["unknown"], "unknown_model"),
            ([], ["gemini-4-carbon"], [], "missing_models"),
            (["gpt-6.2-sol"], [], [], "missing_models"),
        ]
        for authors, reviewers, designers, code in cases:
            with self.subTest(code=code, authors=authors, reviewers=reviewers):
                result = check_review_eligibility(self.base, authors, reviewers, designers)
                self.assertEqual(result["code"], code)


class ArtifactTests(TempCase):
    def test_sync_preview_repeat_drift_repair_and_unrelated_skill(self):
        self.write_manifest()
        source = self.root / "skills" / "ignite-lead" / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"sample skill\n")
        harness_root = self.root / "harness"
        disabled_root = self.root / "disabled"
        self.base["harnesses"] = {
            "enabled": {"enabled": True, "skills_dir": str(harness_root)},
            "unset": {"enabled": True, "skills_dir": ""},
            "disabled": {"enabled": False, "skills_dir": str(disabled_root)},
        }
        preview = sync_skills(self.base, self.root, dry_run=True)
        self.assertEqual(preview["harnesses"]["enabled"]["changed_skills"], ["ignite-lead"])
        self.assertTrue(preview["warnings"])
        self.assertFalse(harness_root.exists())
        unrelated = harness_root / "user-skill" / "SKILL.md"
        unrelated.parent.mkdir(parents=True)
        unrelated.write_bytes(b"user data")
        target = harness_root / "ignite-lead" / "SKILL.md"
        sync_skills(self.base, self.root, only_harnesses=["enabled"])
        self.assertEqual(target.read_bytes(), source.read_bytes())
        marker = harness_root / MARKER
        entry = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(entry["version"], self.base["version"])
        self.assertEqual(entry["skills"], {"ignite-lead": sha256(source.read_bytes()).hexdigest()})
        times = [path.stat().st_mtime_ns for path in (target, marker)]
        for dry_run in (True, False):
            result = sync_skills(self.base, self.root, dry_run=dry_run)
            self.assertFalse(result["harnesses"]["enabled"]["changed_skills"])
            self.assertFalse(result["harnesses"]["enabled"]["marker_changed"])
        self.assertEqual([path.stat().st_mtime_ns for path in (target, marker)], times)
        self.assertFalse(disabled_root.exists())
        clean = doctor(self.base, self.root, local_path=self.overlay)
        self.assertTrue(clean["ok"])
        self.assertFalse(clean["overlay"]["present"])
        self.assertEqual(clean["harnesses"]["unset"]["status"], "skipped")
        target.write_bytes(b"drift")
        self.assertFalse(doctor(self.base, self.root, local_path=self.overlay)["ok"])
        marker.write_bytes(b"{}")
        result = doctor(self.base, self.root, local_path=self.overlay)
        self.assertFalse(result["harnesses"]["enabled"]["marker_ok"])
        sync_skills(self.base, self.root)
        self.assertTrue(doctor(self.base, self.root, local_path=self.overlay)["ok"])
        self.assertEqual(unrelated.read_bytes(), b"user data")

    def test_sync_agent_documents_and_detect_drift(self):
        self.write_manifest()
        source = self.root / "agents" / "conductor.md"
        source.parent.mkdir()
        source.write_bytes(b"Agent definition")
        harness = self.root / "harness"
        self.base["harnesses"] = {"test": {"enabled": True, "skills_dir": str(harness)}}
        relative_path = "ignite-agents/conductor.md"
        preview = sync_skills(self.base, self.root, dry_run=True)
        self.assertEqual(preview["harnesses"]["test"]["changed_skills"], [relative_path])
        self.assertFalse(harness.exists())
        sync_skills(self.base, self.root)
        target = harness / relative_path
        self.assertEqual(target.read_bytes(), source.read_bytes())
        marker = json.loads((harness / MARKER).read_text(encoding="utf-8"))
        self.assertEqual(marker["skills"][relative_path], sha256(source.read_bytes()).hexdigest())
        target.write_bytes(b"drift")
        self.assertEqual(doctor(self.base, self.root)["harnesses"]["test"]["changed_skills"],
                         [relative_path])
        sync_skills(self.base, self.root)
        self.assertTrue(doctor(self.base, self.root)["ok"])

    def test_handoff_sections_limits_and_encoding(self):
        out = self.root / "STATE.md"
        write_handoff(out, "Project", "Goal\nstatus", sha="abc123",
                      done=(f"done {i}\ncontinued" for i in range(90)),
                      decisions=[f"decision {i}" for i in range(10)],
                      blockers=[f"blocker {i}" for i in range(10)],
                      next_step="Run tests")
        raw = out.read_bytes()
        self.assertFalse(raw.startswith(bytes([239, 187, 191])))
        text = raw.decode("utf-8")
        self.assertLess(len(text.splitlines()), 40)
        for heading in ("Goal & Current Status", "Verified Done", "Locked Decisions & Constraints",
                        "Open Blockers / Unknowns", "Exact Next Step"):
            self.assertIn(f"## {heading}", text)
        self.assertIn("abc123", text)
        self.assertIn("Run tests", text)
        self.assertIn("done 4 continued", text)
        self.assertNotIn("done 5", text)
        self.assertNotIn("decision 5", text)
        self.assertNotIn("blocker 3", text)

    def test_chart_substitution_escaping_and_fallback(self):
        payload = '<script title="x">a&b</script>'
        self.base["stack_name"] = payload
        self.base["lead"]["model"] = "{{VERSION}}" + payload
        self.base["routine_workers"][0]["use"] = payload
        self.base["specialists"]["heavy_reserve"]["role"] = payload
        self.base["verification"]["independent_review"]["matrix"][0]["reviewer"] = payload
        self.base["guardrails"]["protected_paths"] = [payload]
        template = self.root / "chart.html"
        out = self.root / "out.html"
        render_chart_html(self.base, template, out)
        fallback = out.read_text(encoding="utf-8")
        self.assertIn("<!doctype html>", fallback)
        self.assertIn('class="pill pill-gold">Reserve</span>', fallback)
        self.assertIn('class="pill pill-blue">', fallback)
        self.assertIn('class="pill pill-emerald">', fallback)
        self.assertIn('class="m-r">→ ' + escape(payload), fallback)
        self.assertEqual(fallback.count(escape(payload)), 7)
        self.assertNotIn(payload, fallback)
        template.write_text("<h1>{{STACK_NAME}}</h1>{{LEAD_MODEL}}", encoding="utf-8-sig")
        render_chart_html(self.base, template, out)
        self.assertEqual(out.read_text(encoding="utf-8"),
                         f"<h1>{escape(payload)}</h1>{{{{VERSION}}}}{escape(payload)}")
        # Empty protected_paths renders explicit fallback label.
        self.base["guardrails"]["protected_paths"] = []
        template.write_text("<div>{{PROTECTED_PATHS}}</div>", encoding="utf-8")
        render_chart_html(self.base, template, out)
        self.assertEqual(out.read_text(encoding="utf-8"), "<div>None configured</div>")

    def test_sync_rejects_windows_ntfs_junction(self):
        if os.name != "nt":
            self.skipTest("Windows NTFS junction test")
        self.write_manifest()
        source = self.root / "skills" / "ignite-lead" / "SKILL.md"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"managed skill\n")
        outside = self.root / "outside-target"
        outside.mkdir()
        sentinel = outside / "SKILL.md"
        sentinel.write_bytes(b"do not overwrite")
        harness_root = self.root / "harness-junc"
        harness_root.mkdir()
        junction = harness_root / "ignite-lead"
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.base["harnesses"] = {"enabled": {"enabled": True, "skills_dir": str(harness_root)}}
        with self.assertRaises(ConfigError):
            sync_skills(self.base, self.root)
        self.assertEqual(sentinel.read_bytes(), b"do not overwrite")


class NativeArtifactTests(TempCase):
    def harness(self, name, **overrides):
        root = self.root / name
        self.base["harnesses"] = {name: {
            "enabled": True, "skills_dir": str(root / "skills"), **overrides,
        }}
        return root

    def test_packaged_sources(self):
        sources = _sources(KIT_ROOT)
        self.assertEqual(set(sources), {
            "igniterail", "ignite-agents", "ignite-memory", "ignite-lead", "ignite-plan",
            "ignite-build", "ignite-verify", "ignite-handoff", "ignite-audit", "ignite-design",
            *(f"ignite-agents/{path.name}" for path in (KIT_ROOT / "agents").glob("*.md")),
        })
        self.assertEqual(sum(key.startswith("ignite-agents/") for key in sources), 11)

    def test_audit_skill_frontmatter(self):
        raw = _sources(KIT_ROOT)["ignite-audit"]
        self.assertNotIn(b"\r", raw)
        self.assertEqual(raw.splitlines()[:4], [
            b"---",
            b"name: ignite-audit",
            b"description: Run an adversarial codebase speed, slop, test-quality, and CI audit "
            b"with cross-family Finder-vs-Defender verification, measured before/after metrics, "
            b"and human approval gates.",
            b"---",
        ])

    def test_native_preview_install_idempotency_drift_and_repair(self):
        for name, instructions in (("claude", "CLAUDE.md"), ("opencode", "AGENTS.md"),
                                   ("codex", "AGENTS.md"), ("antigravity", "GEMINI.md")):
            with self.subTest(name=name):
                root = self.harness(name)
                preview = sync_skills(self.base, KIT_ROOT, dry_run=True)["harnesses"][name]
                self.assertFalse(root.exists())
                result = sync_skills(self.base, KIT_ROOT)["harnesses"][name]
                self.assertEqual(preview, result)
                skill = Path("skills/ignite-design/SKILL.md")
                expected = (KIT_ROOT / skill).read_bytes()
                self.assertTrue(expected.startswith(b"---\nname: ignite-design\n"))
                self.assertNotIn(b"\r", expected)
                expected.decode("utf-8")
                self.assertEqual((root / skill).read_bytes(), expected)
                files = [path for path in root.rglob("*") if path.is_file()]
                times = {path: path.stat().st_mtime_ns for path in files}
                self.assertFalse(sync_skills(self.base, KIT_ROOT)["harnesses"][name]["changed_native"])
                self.assertEqual(times, {path: path.stat().st_mtime_ns for path in files})
                self.assertTrue(doctor(self.base, KIT_ROOT)["ok"])
                marker = root / "skills" / MARKER
                native = json.loads(marker.read_bytes())["native"]
                agent_files = list((root / "agents").glob("igniterail__*"))
                self.assertEqual(len(agent_files), 0 if name == "antigravity" else 11)
                for path in agent_files:
                    text = path.read_text(encoding="utf-8")
                    if name == "codex":
                        agent = tomllib.loads(text)
                        self.assertEqual(agent["name"], path.stem)
                        read_only = path.stem in {"igniterail__context-engineer",
                                                  "igniterail__code-reviewer",
                                                  "igniterail__security-engineer"}
                        self.assertEqual(agent["sandbox_mode"], "read-only" if read_only else "workspace-write")
                        self.assertIn("## Mission", agent["developer_instructions"])
                    else:
                        self.assertIn("model: inherit" if name == "claude" else "mode: subagent", text)
                command = root / "commands" / "igniterail.md"
                self.assertEqual(command.exists(), name in {"claude", "opencode"})
                if command.exists():
                    self.assertEqual("subtask: true" in command.read_text(encoding="utf-8"),
                                     name == "opencode")
                    command.write_bytes(b"changed")
                    self.assertIn("commands/igniterail.md",
                                  doctor(self.base, KIT_ROOT)["harnesses"][name]["changed_native"])
                if agent_files:
                    agent_files[0].unlink()
                    self.assertIn(f"agents/{agent_files[0].name}",
                                  doctor(self.base, KIT_ROOT)["harnesses"][name]["changed_native"])
                instruction = root / instructions
                raw = instruction.read_bytes()
                if name == "antigravity":
                    self.assertIn(b"ignite-handoff, ignite-audit, and ignite-design skills.", raw)
                managed = raw[raw.index(BEGIN):raw.index(END) + len(END)]
                self.assertEqual(native[f"instructions/{instructions}"], sha256(managed).hexdigest())
                instruction.write_bytes(raw.replace(b"approvals", b"drifted approvals"))
                report = doctor(self.base, KIT_ROOT)
                self.assertFalse(report["ok"])
                self.assertTrue(report["harnesses"][name]["marker_ok"])
                self.assertIn(f"instructions/{instructions}", report["harnesses"][name]["changed_native"])
                sync_skills(self.base, KIT_ROOT)
                self.assertEqual(instruction.read_bytes(), raw)
                self.assertTrue(doctor(self.base, KIT_ROOT)["ok"])

    def test_sync_migrates_legacy_instruction_block_in_place(self):
        root = self.harness("claude")
        root.mkdir()
        instruction = root / "CLAUDE.md"
        instruction.write_bytes(b"before\r\n<!-- BEGIN ignitestack-managed -->\r\n"
                                b"/ignitestack\r\n<!-- END ignitestack-managed -->\r\nafter\r\n")
        sync_skills(self.base, KIT_ROOT)
        updated = instruction.read_bytes()
        self.assertTrue(updated.startswith(b"before\r\n" + BEGIN))
        self.assertTrue(updated.endswith(END + b"\r\nafter\r\n"))
        self.assertNotIn(b"ignitestack", updated)
        self.assertIn(b"/igniterail", updated)

    def test_managed_block_preserves_other_bytes_and_rejects_bad_boundaries(self):
        root = self.harness("claude")
        root.mkdir()
        instruction = root / "CLAUDE.md"
        prefix = b"\xef\xbb\xbf# Custom notes\r\n" + b"".join(
            f"<!-- BEGIN {name} -->\r\nExample\r\n<!-- END {name} -->\r\n".encode()
            for name in ("shared-work-knowledge", "agenkit-engineering-managed", "garry-engineering-charter")
        )
        suffix = b"\r\n\r\n# Custom tail\r\nEnd"
        instruction.write_bytes(prefix + BEGIN + b"\r\nold instructions\r\n" + END + suffix)
        sync_skills(self.base, KIT_ROOT)
        raw = instruction.read_bytes()
        self.assertTrue(raw.startswith(prefix + BEGIN))
        self.assertTrue(raw.endswith(END + suffix))
        instruction.write_bytes(raw + b"\r\nNew user notes")
        self.assertTrue(doctor(self.base, KIT_ROOT)["ok"])
        when = instruction.stat().st_mtime_ns
        sync_skills(self.base, KIT_ROOT)
        self.assertEqual(when, instruction.stat().st_mtime_ns)
        for malformed in (BEGIN, END, END + b"\n" + BEGIN, raw + b"\n" + BEGIN,
                          b"x" + BEGIN + b"\n" + END):
            instruction.write_bytes(malformed)
            with self.assertRaises(ConfigError):
                sync_skills(self.base, KIT_ROOT)
            self.assertEqual(instruction.read_bytes(), malformed)
            report = doctor(self.base, KIT_ROOT)
            self.assertFalse(report["ok"])
            self.assertEqual(report["harnesses"]["claude"]["changed_native"], ["instructions/CLAUDE.md"])

    def test_frontmatter_escaping_and_explicit_paths(self):
        kit = self.root / "kit"
        kit.mkdir()
        (kit / "agents").mkdir()
        (kit / "commands").mkdir()
        body = 'Quotes """ and backslash \\\nEscapes \t\0\x7f\n'
        source = '---\nname: weird\nrole: "Role \\"x\\""\nphase: Early\ndefault_slot: lead\n---\n\n'
        (kit / "agents" / "weird.md").write_bytes((source + body).replace("\n", "\r\n").encode("utf-8-sig"))
        (kit / "commands" / "igniterail.md").write_bytes(b"---\r\nother: value\r\n---\r\nExecute.\r\n")
        custom = self.root / "outside-defaults"
        root = self.harness("codex", agents_dir=str(custom), instructions_file="manual/guide.md")
        sync_skills(self.base, kit)
        agent = tomllib.loads((custom / "igniterail__weird.toml").read_text(encoding="utf-8"))
        self.assertEqual(agent["description"], 'Role "x" (Early)')
        self.assertEqual(agent["developer_instructions"], body)
        self.assertTrue((root / "manual" / "guide.md").exists())
        root = self.harness("opencode", commands_dir="custom-commands")
        sync_skills(self.base, kit)
        command = (root / "custom-commands" / "igniterail.md").read_text(encoding="utf-8")
        self.assertTrue(command.endswith("---\n\nExecute.\n"))
        self.assertNotIn("other:", command)

    def test_native_rejects_symlinks_and_junctions(self):
        root = self.harness("claude")
        root.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel"
        sentinel.write_bytes(b"user data")
        if os.name == "nt":
            for directory in ("agents", "commands", "instructions"):
                if directory == "instructions":
                    self.base["harnesses"]["claude"]["instructions_file"] = "instructions/CLAUDE.md"
                path = root / directory
                proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(outside)],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                with self.assertRaises(ConfigError):
                    sync_skills(self.base, KIT_ROOT)
                path.rmdir()
            del self.base["harnesses"]["claude"]["instructions_file"]
        for relative in ("agents/igniterail__conductor.md", "commands/igniterail.md", "CLAUDE.md"):
            with self.subTest(relative=relative):
                path = root / relative
                path.parent.mkdir(exist_ok=True)
                try:
                    path.symlink_to(sentinel)
                except OSError as exc:
                    self.skipTest(f"file symlinks unavailable: {exc}")
                with self.assertRaises(ConfigError):
                    sync_skills(self.base, KIT_ROOT, dry_run=True)
                self.assertFalse(doctor(self.base, KIT_ROOT)["ok"])
                path.unlink()
        self.assertEqual(sentinel.read_bytes(), b"user data")


class CLITests(TempCase):
    def setUp(self):
        super().setUp()
        self.base["harnesses"] = {
            "test": {"enabled": True, "skills_dir": str(self.root / "skills-out")},
        }
        self.write_manifest()
        self.overlay.write_text("{}", encoding="utf-8")

    def run_cli(self, *arguments, module="igniterail"):
        env = {**os.environ, "PYTHONPATH": str(KIT_ROOT),
               "IGNITERAIL_LOCAL_CONFIG": str(self.overlay), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(
            [sys.executable, "-m", module, "--manifest", str(self.manifest), *arguments],
            cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", check=False,
        )

    def test_gpu_exit_codes_and_json(self):
        result = self.run_cli("check-gpu", "--at", "2026-01-05T21:14Z", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["quiet_hours_active"])
        self.base["guardrails"]["quiet_hours"]["enabled"] = True
        self.write_manifest()
        for stamp, code in (("2026-01-05T22:00Z", 0), ("2026-01-05T21:14Z", 2),
                            ("2026-01-05T21:14", 2), ("bad", 2)):
            with self.subTest(stamp=stamp):
                result = self.run_cli("check-gpu", "--at", stamp, "--json")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["ok"], code == 0)
        result = self.run_cli("check-gpu", "--active", "-1", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["code"], "invalid_input")

    def test_review_exit_codes(self):
        for model, code in (("gemini-4-carbon", 0), ("gpt-6.3-astra", 2), ("unknown", 2)):
            with self.subTest(model=model):
                result = self.run_cli("check-review", "--authors", "minimax-m4,gpt-6.2-sol",
                                      "--reviewers", model, "--safety-critical", "--json")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["ok"], code == 0)

    def test_review_rejects_agnes_family_overlap(self):
        models = ("agnes-3.1-pro", "agnes-3.1-flash", "agnes-3.0-pro")
        for model in models:
            with self.subTest(model=model):
                result = self.run_cli("check-review", "--authors", "agnes-3.0-flash",
                                      "--reviewers", f"agnes/{model}", "--json")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(json.loads(result.stdout)["code"], "family_overlap")

    def test_install_alias_doctor_and_manifest_error(self):
        check = self.run_cli("doctor", "--json")
        self.assertEqual(check.returncode, 2, check.stderr)
        self.assertEqual(json.loads(check.stdout)["harnesses"]["test"]["status"], "drift")
        preview = self.run_cli("install", "--dry-run", "--harness", "test")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertFalse((self.root / "skills-out").exists())
        sync = self.run_cli("install", "--harness", "test")
        self.assertEqual(sync.returncode, 0, sync.stderr)
        self.assertEqual(self.run_cli("doctor", "--json").returncode, 0)
        self.manifest.write_text('{"kit":"igniterail"}', encoding="utf-8")
        error = self.run_cli("doctor", "--json")
        self.assertEqual(error.returncode, 2)
        self.assertIn("missing required keys", json.loads(error.stdout)["reason"])

    def test_init_preserves_handoff_and_chart_is_written(self):
        project = self.root / "project"
        init = self.run_cli("init", "--dir", str(project))
        self.assertEqual(init.returncode, 0, init.stderr)
        state = project / "STATE.md"
        handoff = self.run_cli("handoff", "--project", "Example", "--goal", "Verify",
                               "--sha", "abc123", "--out", str(state))
        self.assertEqual(handoff.returncode, 0, handoff.stderr)
        original = state.read_bytes()
        self.assertIn(b"abc123", original)
        self.assertEqual(self.run_cli("init", "--dir", str(project)).returncode, 0)
        self.assertEqual(state.read_bytes(), original)
        chart = self.root / "chart.html"
        result = self.run_cli("chart", "--out", str(chart), module="igniterail.cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gemini-4-neon", chart.read_text(encoding="utf-8"))


class ApplyTests(TempCase):
    run_cli = CLITests.run_cli

    def setUp(self):
        super().setUp()
        self.base = recommend_stack(["custom"], {"codex": 20},
                                    custom_harnesses={"custom": str(self.root / "skills-out")})["manifest"]
        self.write_manifest()

    def apply(self, *flags, target=None):
        target = self.overlay if target is None else target
        result = self.run_cli("apply", str(self.manifest), "--local-config", str(target), "--json", *flags)
        return result.returncode, json.loads(result.stdout)

    def test_apply_preserves_private_settings_and_clears_stale_fields(self):
        private_path = str(self.root / "private-skills")
        private_router = {"enabled": True, "endpoint": "http://localhost:8000"}
        private_quiet = {**self.base["guardrails"]["quiet_hours"], "enabled": True, "start_hhmm": "08:00"}
        self.overlay.write_text(json.dumps({
            "private_setting": {"value": True}, "paused_pools": ["opencode_go"],
            "decision_model": {"router": private_router},
            "guardrails": {"quiet_hours": private_quiet, "protected_paths": ["private/**"], "local_runtime": "mlx"},
            "harnesses": {
                "codex": {"enabled": True, "skills_dir": private_path},
                "antigravity": {"enabled": True, "skills_dir": private_path},
            },
        }), encoding="utf-8")
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["lead"], "gpt-6.2-sol")
        self.assertIsNone(result["sync"])
        self.assertIsNone(result["doctor"])
        self.assertFalse((self.root / "skills-out").exists())
        saved = json.loads(self.overlay.read_bytes())
        self.assertTrue(self.overlay.read_bytes().endswith(b"\n"))
        self.assertNotIn(b"\r\n", self.overlay.read_bytes())
        self.assertEqual(saved["private_setting"], {"value": True})
        self.assertEqual(saved["decision_model"]["router"], private_router)
        self.assertEqual(saved["guardrails"]["protected_paths"], ["private/**"])
        self.assertEqual(saved["guardrails"]["quiet_hours"], private_quiet)
        self.assertNotIn("paused_pools", saved)
        self.assertNotIn("local_runtime", saved["guardrails"])
        for name in ("codex", "antigravity"):
            self.assertEqual(saved["harnesses"][name], {"enabled": False, "skills_dir": private_path})
        self.assertEqual(saved["harnesses"]["custom"], self.base["harnesses"]["custom"])
        code, result = self.apply("--no-sync", "--overwrite-quiet-hours")
        self.assertEqual(code, 0, result)
        saved = json.loads(self.overlay.read_bytes())
        self.assertFalse(saved["guardrails"]["quiet_hours"]["enabled"])

    def test_apply_replaces_private_router_only_when_requested_for_disabled_router(self):
        private_router = {
            "enabled": True, "model": "private-router",
            "endpoint": "http://localhost:8000", "api_key_env": "ROUTER_API_KEY",
        }
        self.overlay.write_text(json.dumps({"decision_model": {"router": private_router}}),
                                encoding="utf-8")
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 0, result)
        self.assertEqual(json.loads(self.overlay.read_bytes())["decision_model"]["router"], private_router)

        code, result = self.apply("--no-sync", "--overwrite-router")
        self.assertEqual(code, 0, result)
        saved = json.loads(self.overlay.read_bytes())["decision_model"]["router"]
        self.assertEqual(saved, self.base["decision_model"]["router"])
        self.assertFalse(saved["enabled"])

    def test_apply_preserved_legacy_router_reports_consistent_decision_model(self):
        legacy_router = {"enabled": True, "endpoint": "http://localhost:8000"}
        self.overlay.write_text(json.dumps({"decision_model": {"router": legacy_router}}),
                                encoding="utf-8")
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 0, result)
        dm = self.run_cli("decision-model", "--json")
        self.assertEqual(dm.returncode, 0, dm.stderr)
        router = json.loads(dm.stdout)["router"]
        self.assertTrue(router["enabled"])
        self.assertEqual(router["mode"], "systemone")
        self.assertEqual(router["protocol"], "systemone")
        self.assertEqual(router["model"], "nemotron-3.5-decision-8b")
        self.assertEqual(router["pool"], "Dedicated Decision Server")
        self.assertEqual(router["endpoint"], "http://localhost:8000")

    def test_apply_previews_sync_without_writing_then_syncs(self):
        self.base["paused_pools"] = ["gemini"]
        self.write_manifest()
        target = self.root / "new-parent" / "local.json"
        before = set(self.root.rglob("*"))
        code, result = self.apply("--dry-run", target=target)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["sync"]["dry_run"])
        self.assertIsNone(result["doctor"])
        self.assertEqual(result["paused_pools"], ["gemini"])
        self.assertEqual(set(self.root.rglob("*")), before)
        code, result = self.apply(target=target)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["doctor"]["ok"])
        self.assertTrue(target.is_file())
        self.assertTrue((self.root / "skills-out" / MARKER).is_file())
        self.assertEqual(set(target.parent.iterdir()), {target})

    def test_apply_replace_failure_leaves_original_and_cleans_up(self):
        self.overlay.write_bytes(b'{"existing": true}')
        before = set(self.root.iterdir())
        with patch.object(Path, "replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                _write_overlay(self.overlay, {"replacement": True})
        self.assertEqual(self.overlay.read_bytes(), b'{"existing": true}')
        self.assertEqual(set(self.root.iterdir()), before)

    def test_apply_rejects_corrupt_manifest_and_overlay(self):
        self.overlay.write_bytes(b'{"existing": true}')
        for raw in (b"{broken", b'{"kit": "igniterail"}'):
            self.manifest.write_bytes(raw)
            code, result = self.apply("--no-sync")
            self.assertEqual(code, 2, result)
            self.assertEqual(self.overlay.read_bytes(), b'{"existing": true}')
        self.write_manifest()
        self.overlay.write_bytes(b'{"duplicate": 1, "duplicate": 2}')
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 2, result)
        self.assertEqual(self.overlay.read_bytes(), b'{"duplicate": 1, "duplicate": 2}')

    def test_apply_legacy_minimum_uses_packaged_defaults(self):
        minimal = {key: self.base[key] for key in ("kit", "version", "lead", "model_families")}
        self.write_manifest(minimal)
        self.overlay.write_text('{"paused_pools": ["codex"]}', encoding="utf-8")
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["lead"], minimal["lead"]["model"])
        self.assertEqual(json.loads(self.overlay.read_bytes()), {"lead": minimal["lead"]})

    def test_apply_rejects_directory_target(self):
        self.overlay.mkdir()
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 2, result)
        self.assertIn("directory", result["reason"])

    def test_apply_rejects_file_symlink(self):
        outside = self.root / "outside.json"
        outside.write_bytes(b"{}")
        try:
            self.overlay.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"file symlinks unavailable: {exc}")
        code, result = self.apply("--no-sync")
        self.assertEqual(code, 2, result)
        self.assertIn("symlink or reparse point", result["reason"])
        self.assertEqual(outside.read_bytes(), b"{}")

    def test_apply_rejects_junction_ancestors(self):
        if os.name != "nt":
            self.skipTest("Windows NTFS junction test")
        outside = self.root / "outside"
        outside.mkdir()
        junction = self.root / "junction"
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        try:
            for target in (junction / "local.json", junction / "subdir" / "local.json"):
                with self.subTest(target=target):
                    code, result = self.apply("--no-sync", target=target)
                    self.assertEqual(code, 2, result)
                    self.assertIn("symlink or reparse point", result["reason"])
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            junction.rmdir()
