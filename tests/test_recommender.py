"""Test stack recommendations and their CLI and chart integration."""

from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from igniterail.chart import render_chart_html
from igniterail.cli import main
from igniterail.config import ConfigError, KIT_ROOT, validate_manifest
from igniterail.guardrails import check_gpu_admission, check_review_eligibility
from igniterail.recommender import (
    ASTRA, CARBON, FABLE, HAIKU, HARNESS_NAMES, HELIUM, HYDROGEN, NEON, OPUS, SOL, TERRA,
    eligible_models, recommend_stack,
)


LOCAL = "local/Qwen4-35B-A3B"
FLASH = "opencode-go/deepseek-v4.1-flash"


class RecommenderTests(unittest.TestCase):
    def recommend(self, subscriptions, **kwargs):
        result = recommend_stack(["t3", "codex", "opencode"], subscriptions, **kwargs)
        validate_manifest(result["manifest"])
        return result

    def test_deterministic_router_defaults(self):
        result = self.recommend({"codex": 20})
        self.assertEqual(result["manifest"]["decision_model"]["router"], {
            "mode": "deterministic", "protocol": "deterministic", "enabled": False,
            "model": "deterministic", "provider": "local", "pool": "Deterministic tools",
            "endpoint": "", "fallback_endpoints": [], "api_key_env": "",
            "timeout_seconds": 6.0, "min_confidence": 0.55,
        })
        self.assertIn("Decision Router: deterministic", "\n".join(result["rationale"]))

    def test_subscription_router_priority_and_override(self):
        cases = (
            ({"opencode_go": 10, "gemini": 20, "codex": 20}, False, FLASH),
            ({"gemini": 20, "codex": 20}, False, HELIUM),
            ({"codex": 20, "enterprise_cloud": True}, False, TERRA),
            ({"enterprise_cloud": True, "copilot": True}, False, TERRA),
            ({"copilot": True, "claude": 20}, False, HELIUM),
            ({"claude": 20, "grok": 30}, False, HAIKU),
            ({"grok": 30}, True, "grok-4.7"),
            ({}, True, LOCAL),
        )
        for pools, local, model in cases:
            with self.subTest(pools=pools, local=local):
                result = self.recommend(pools, local_gpu=local, router_mode="subscription")
                router = result["manifest"]["decision_model"]["router"]
                self.assertEqual(router["model"], model)
                self.assertEqual(router["protocol"], "harness")
                self.assertFalse(router["enabled"])
                self.assertEqual((router["endpoint"], router["api_key_env"]), ("", ""))
                pick = next(pick for pick in eligible_models(pools, local_gpu=local) if pick["model"] == model)
                self.assertEqual((router["provider"], router["pool"]), (pick["provider"], pick["pool"]))
        result = self.recommend({"opencode_go": 10, "codex": 20}, router_mode="subscription",
                                router_model=f" {SOL} ", router_endpoint="https://example.test/route",
                                router_api_key_env="ROUTER_API_KEY")
        router = result["manifest"]["decision_model"]["router"]
        self.assertEqual(router["model"], SOL)
        self.assertEqual(router["mode"], "subscription")
        self.assertEqual((router["endpoint"], router["api_key_env"]), ("", ""))
        with self.assertRaisesRegex(ConfigError, "router_model is not available in active pools"):
            self.recommend({"codex": 20, "opencode_go": 10}, router_mode="subscription",
                           router_model=FLASH, paused_pools=["opencode_go"])

    def test_http_router_defaults_and_custom_fields(self):
        for mode, model, endpoint, provider, pool in (
            ("openai", "qwen3:8b", "http://127.0.0.1:11434/v1/chat/completions",
             "openai-compat", "OpenAI-Compatible Router"),
            ("systemone", "nemotron-3.5-decision-8b", "http://127.0.0.1:8085/v1/systemone",
             "systemone", "Dedicated Decision Server"),
        ):
            with self.subTest(mode=mode):
                result = self.recommend({"codex": 20}, router_mode=mode)
                router = result["manifest"]["decision_model"]["router"]
                self.assertEqual(router, {
                    "mode": mode, "protocol": mode, "enabled": True, "model": model,
                    "provider": provider, "pool": pool, "endpoint": endpoint, "fallback_endpoints": [],
                    "api_key_env": "", "timeout_seconds": 6.0, "min_confidence": 0.55,
                })
                result = self.recommend({"codex": 20}, router_mode=mode, router_model=" custom-router ",
                                        router_endpoint=" https://example.test/api ",
                                        router_api_key_env=" ROUTER_API_KEY ",
                                        router_min_confidence=1, router_timeout=60)
                router = result["manifest"]["decision_model"]["router"]
                self.assertEqual(router["model"], "custom-router")
                self.assertEqual(router["endpoint"], "https://example.test/api")
                self.assertEqual(router["api_key_env"], "ROUTER_API_KEY")
                self.assertIs(type(router["min_confidence"]), float)
                self.assertIs(type(router["timeout_seconds"]), float)
                self.assertEqual((router["min_confidence"], router["timeout_seconds"]), (1.0, 60.0))
        for mode, expected in (("openai", LOCAL), ("systemone", "nemotron-3.5-decision-8b")):
            result = self.recommend({}, local_gpu=True, router_mode=mode,
                                    router_min_confidence=0, router_timeout=0.5)
            router = result["manifest"]["decision_model"]["router"]
            self.assertEqual(router["model"], expected)
            self.assertEqual((router["min_confidence"], router["timeout_seconds"]), (0.0, 0.5))

    def test_invalid_router_options_fail_closed(self):
        cases = (
            ("router_mode", ["unknown", []], "unknown router_mode"),
            ("router_model", [" ", None, "m" * 121], "router_model must be a nonempty string"),
            ("router_model", [" model-FREE "], "rate-limited -free models are not allowed"),
            ("router_endpoint", [None, "file:///router.json", "https://example.test/a b",
                                 "https://example.test/a\x00b", "https://" + "a" * 249],
             "router_endpoint must be an http:// or https:// URL"),
            ("router_api_key_env", [None, "sk-" + "example", "MY KEY", "K" * 65],
             "router_api_key_env must be an environment variable name, never a raw secret"),
            ("router_min_confidence", [-0.01, 1.01, True, "0.5", float("inf"), float("nan"), 10**400],
             "router_min_confidence must be between 0.0 and 1.0"),
            ("router_timeout", [0.49, 60.01, False, "6", float("inf"), float("nan"), 10**400],
             "router_timeout must be between 0.5 and 60.0 seconds"),
        )
        for key, values, message in cases:
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ConfigError) as error:
                    self.recommend({"codex": 20}, **{key: value})
                self.assertIn(message, str(error.exception))

    def test_cli_router_flags(self):
        output = StringIO()
        with redirect_stdout(output):
            status = main([
                "recommend", "--codex", "20", "--json", "--router-mode", "openai",
                "--router-model", "custom-router", "--router-endpoint", "https://example.test/v1/chat/completions",
                "--router-api-key-env", "ROUTER_API_KEY", "--router-min-confidence", "0.8",
                "--router-timeout", "4.5",
            ])
        self.assertEqual(status, 0)
        router = json.loads(output.getvalue())["manifest"]["decision_model"]["router"]
        self.assertEqual(router["mode"], "openai")
        self.assertEqual(router["model"], "custom-router")
        self.assertEqual(router["endpoint"], "https://example.test/v1/chat/completions")
        self.assertEqual(router["api_key_env"], "ROUTER_API_KEY")
        self.assertEqual((router["min_confidence"], router["timeout_seconds"]), (0.8, 4.5))

    def test_full_hybrid_profile(self):
        result = self.recommend(
            {"gemini": 200, "codex": 20, "claude": 20, "opencode_go": True}, local_gpu=True,
        )
        manifest = result["manifest"]
        self.assertEqual(manifest["lead"]["model"], "gemini-4-neon")
        self.assertEqual(manifest["sparring"]["model"], "gpt-6.3-astra")
        self.assertEqual(manifest["lead"]["max_turns_per_thread"], 25)
        specialties = manifest["specialists"]
        self.assertEqual(specialties["frontend"]["model"], "opencode-go/minimax-m4")
        self.assertEqual(specialties["frontend"]["fast_model"], "opencode-go/minimax-m3.1-flash")
        self.assertEqual(specialties["backend"]["model"], SOL)
        self.assertEqual(manifest["agents"]["backend_architect"]["model"], ASTRA)
        self.assertEqual(specialties["discovery"]["model"], HELIUM)
        self.assertNotIn("effort", specialties["discovery"])
        self.assertEqual(manifest["agents"]["context_engineer"]["model"], HELIUM)
        reserve = specialties["heavy_reserve"]
        self.assertEqual(reserve["model"], FABLE)
        self.assertEqual(reserve["pool"], "Big-Work Reserve")
        self.assertFalse(reserve["enabled_by_default"])
        verification = manifest["verification"]
        self.assertEqual(verification["qa"]["model"], "gemini-helium")
        reviewer = verification["independent_review"]["default_reviewer"]
        self.assertEqual(reviewer["model"], "gemini-4-carbon")
        self.assertTrue(check_review_eligibility(
            manifest, [specialties["frontend"]["model"], specialties["backend"]["model"]],
            [reviewer["model"]], safety_critical=True,
        )["ok"])
        self.assertEqual(manifest["scheduled_ops"], {
            "strategy": "hybrid_flat_rate", "cloud_and_parent": FLASH,
            "local_worker": LOCAL, "allow_lead_crons": False,
        })
        self.assertFalse(manifest["lead"]["allow_scheduled_crons"])
        self.assertEqual(len(HARNESS_NAMES), 31)
        self.assertEqual(set(manifest["harnesses"]), set(HARNESS_NAMES))
        self.assertEqual({name for name, info in manifest["harnesses"].items() if info["enabled"]},
                         {"t3", "codex", "opencode"})
        self.assertEqual(result["warnings"], [])
        self.assertNotIn("$0", " ".join(result["rationale"]))
        self.assertNotIn("-free", json.dumps(manifest))
        self.assertEqual(manifest["agents"]["infra_devops_engineer"]["pool"], "OpenCode Go $10")
        self.assertEqual(manifest["agents"]["perf_observability_engineer"]["pool"], "Local GPU")

    def test_paid_go_and_local(self):
        result = self.recommend({"opencode_go": True}, local_gpu=True)
        manifest = result["manifest"]
        self.assertEqual(manifest["lead"]["model"], "opencode-go/deepseek-v4-pro")
        self.assertIsNone(manifest["sparring"])
        specialties = manifest["specialists"]
        self.assertEqual(specialties["backend"]["model"], manifest["lead"]["model"])
        self.assertEqual(specialties["discovery"]["model"], FLASH)
        self.assertNotIn("heavy_reserve", specialties)
        self.assertEqual(manifest["verification"]["qa"]["model"], FLASH)
        reviewer = manifest["verification"]["independent_review"]["default_reviewer"]
        self.assertEqual(reviewer["model"], "opencode-go/qwen4-max")
        self.assertEqual(reviewer["family"], "qwen")
        self.assertEqual(manifest["routine_workers"][-1]["family"], "qwen")
        self.assertEqual(manifest["scheduled_ops"]["local_worker"], LOCAL)
        self.assertFalse(manifest["guardrails"]["quiet_hours"]["enabled"])

    def test_opencode_go_tiers_and_legacy_flags(self):
        for tier, label in ((10, "OpenCode Go $10"), (20, "OpenCode Go Teams $20"),
                            (40, "OpenCode Go Plus $40"), (True, "OpenCode Go $10")):
            with self.subTest(tier=tier):
                result = self.recommend({"opencode_go": tier})
                manifest = result["manifest"]
                self.assertEqual(manifest["lead"]["pool"], label)
                self.assertEqual(manifest["specialists"]["frontend"]["pool"], label)
                self.assertEqual(manifest["routine_workers"][-1]["pool"], label)
                self.assertEqual(manifest["scheduled_ops"]["cloud_and_parent"], FLASH)
                self.assertEqual(result["warnings"], [])
        for tier in (False, 0):
            with self.subTest(tier=tier):
                self.assertEqual(eligible_models({"opencode_go": tier}), [])
                result = self.recommend({"opencode_go": tier, "codex": 20})
                self.assertTrue(any("Cloud scheduled-job routing" in warning for warning in result["warnings"]))
        for tier in (1, 15, 50, "40", 40.0, None):
            with self.subTest(tier=tier), self.assertRaisesRegex(ConfigError, "opencode_go tier"):
                self.recommend({"opencode_go": tier, "openrouter": True})

    def test_cline_openrouter_and_ollama(self):
        result = recommend_stack(["cline"], {"openrouter": True}, local_gpu=True)
        manifest = result["manifest"]
        self.assertEqual(manifest["harnesses"]["cline"], {"enabled": True, "skills_dir": "~/.cline/skills"})
        self.assertEqual(manifest["lead"]["provider"], "openrouter")
        self.assertEqual(manifest["lead"]["model"], "deepseek-v4-pro")
        self.assertEqual(manifest["guardrails"]["local_runtime"], "ollama")
        self.assertEqual(manifest["scheduled_ops"]["cloud_and_parent"], "deepseek-v4.1-flash")
        self.assertNotIn("opencode-go", json.dumps(result))
        self.assertNotIn("OpenCode Go", json.dumps(result))
        self.assertEqual(result["warnings"], [])

    def test_cursor_and_copilot(self):
        for subscriptions, frontend in [
            ({"copilot": True}, "copilot"),
            ({"copilot": True, "cursor_pro": True}, "cursor"),
        ]:
            result = recommend_stack(["cursor"], subscriptions)
            manifest = result["manifest"]
            self.assertEqual(manifest["specialists"]["frontend"]["provider"], frontend)
            self.assertEqual(manifest["specialists"]["backend"]["provider"], "copilot")
            self.assertEqual(manifest["verification"]["qa"]["pool"], "GitHub Copilot")
            self.assertEqual(result["warnings"], [])

    def test_aider_direct_apis_and_grok_review(self):
        result = recommend_stack(["aider"], {"direct_open_apis": True, "grok": 30})
        manifest = result["manifest"]
        self.assertEqual(manifest["lead"]["provider"], "api")
        self.assertEqual(manifest["lead"]["pool"], "Direct APIs")
        self.assertEqual(manifest["verification"]["independent_review"]["default_reviewer"], {
            "provider": "grok", "pool": "xAI Grok Premium $30", "model": "grok-4.7", "family": "grok",
        })
        self.assertEqual(result["warnings"], [])

    def test_paid_grok_tiers_in_recommendation_and_cli(self):
        for tier, label in (
            (8, "xAI Grok Plus $8"),
            (30, "xAI Grok Premium $30"),
            (100, "xAI Grok Super $100"),
            (200, "xAI Grok Ultra $200"),
            (300, "xAI Grok Heavy $300"),
        ):
            with self.subTest(tier=tier):
                manifest = recommend_stack([], {"grok": tier})["manifest"]
                self.assertEqual(manifest["lead"]["pool"], label)
                self.assertEqual(manifest["lead"]["model"], "grok-4.7")
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(main(["recommend", "--grok", str(tier), "--json"]), 0)
                cli_manifest = json.loads(output.getvalue())["manifest"]
                self.assertEqual(cli_manifest["lead"]["pool"], label)
                self.assertEqual(cli_manifest["lead"]["model"], "grok-4.7")

    def test_invalid_grok_tiers(self):
        for tier in (15, 50, True):
            with self.subTest(tier=tier), self.assertRaisesRegex(ConfigError, "grok"):
                recommend_stack([], {"codex": 20, "grok": tier})

    def test_new_builtin_harness_defaults(self):
        expected = {
            "cloudroom": "",
            "capy": "",
            "openhands": "~/.openhands/skills",
            "pi": "~/.pi/agent/skills",
            "droid": "~/.factory/skills",
            "warp": "~/.warp/skills",
            "vibe": "~/.vibe/skills",
            "goose": "~/.config/goose/skills",
            "traycer": "",
        }
        result = recommend_stack(list(expected), {"enterprise_cloud": True})
        harnesses = result["manifest"]["harnesses"]
        self.assertEqual(result["warnings"], [])
        for name, skills_dir in expected.items():
            with self.subTest(name=name):
                self.assertEqual(harnesses[name], {"enabled": True, "skills_dir": skills_dir})

    def test_builtin_goose_cannot_be_custom(self):
        with self.assertRaises(ConfigError):
            recommend_stack([], {}, custom_harnesses={"goose": "custom/skills"})

    def test_grok_build_builtin_harness(self):
        self.assertEqual(HARNESS_NAMES[-1], "grok-build")
        manifest = recommend_stack([], {"grok": 8})["manifest"]
        self.assertEqual(manifest["harnesses"]["grok-build"], {
            "enabled": False, "skills_dir": "~/.grok/skills",
        })
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main([
                "recommend", "--grok", "8", "--harnesses", "grok-build", "--json",
            ]), 0)
        cli_manifest = json.loads(output.getvalue())["manifest"]
        self.assertEqual(cli_manifest["harnesses"]["grok-build"], {
            "enabled": True, "skills_dir": "~/.grok/skills",
        })
        with self.assertRaisesRegex(ConfigError, "custom_harnesses"):
            recommend_stack([], {"grok": 8}, custom_harnesses={"grok-build": "custom/skills"})

    def test_enterprise_and_custom_harness(self):
        result = recommend_stack(["continue"], {"enterprise_cloud": True},
                                 custom_harnesses={"continue": "~/.continue/skills"})
        manifest = result["manifest"]
        self.assertEqual(manifest["harnesses"]["continue"], {
            "enabled": True, "skills_dir": "~/.continue/skills",
        })
        self.assertEqual(manifest["lead"]["provider"], "enterprise")
        self.assertEqual(manifest["lead"]["pool"], "Bedrock / Vertex / Azure")
        self.assertEqual(manifest["verification"]["independent_review"]["default_reviewer"]["model"],
                         "gemini-4-carbon")
        self.assertNotIn("local_runtime", manifest["guardrails"])
        self.assertEqual(result["warnings"], [])

    def test_gateway_priority(self):
        pools = {"direct_open_apis": "api", "flat_gateway": "gateway",
                 "openrouter": "openrouter", "opencode_go": "opencode"}
        subscriptions = {}
        for flag, provider in pools.items():
            subscriptions[flag] = True
            with self.subTest(flag=flag):
                manifest = recommend_stack([], subscriptions)["manifest"]
                self.assertEqual(manifest["lead"]["provider"], provider)
                self.assertEqual(manifest["lead"]["model"].startswith("opencode-go/"),
                                 flag == "opencode_go")
                if flag != "opencode_go":
                    expected = [
                        "deepseek-v4-pro", "deepseek-v4.1-flash", "minimax-m4",
                        "minimax-m3.1-flash", "qwen4-max",
                    ]
                    if flag == "direct_open_apis":
                        expected += ["agnes-3.1-pro", "agnes-3.0-pro", "agnes-3.0-flash"]
                    self.assertEqual([pick["model"] for pick in eligible_models({flag: True})],
                                     expected)

    def test_invalid_universal_inputs(self):
        for kwargs in (
            {"local_runtime": "unsupported"}, {"local_runtime": None},
            {"custom_harnesses": []}, {"custom_harnesses": {" ": "skills"}},
            {"custom_harnesses": {1: "skills"}}, {"custom_harnesses": {"continue": None}},
            {"custom_harnesses": {"codex": "skills"}},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ConfigError):
                recommend_stack([], {"enterprise_cloud": True}, **kwargs)

    def test_cli_universal_flags(self):
        stdout = StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main([
                "recommend", "--direct-open-apis", "--grok", "30", "--local-gpu",
                "--local-runtime", "mlx", "--custom-harness", "continue=~/.continue/skills",
                "--custom-harness", "other=relative/skills", "--json",
            ]), 0)
        manifest = json.loads(stdout.getvalue())["manifest"]
        self.assertEqual(manifest["guardrails"]["local_runtime"], "mlx")
        for name in ("continue", "other"):
            self.assertTrue(manifest["harnesses"][name]["enabled"])

    def test_claude_100_and_codex_20(self):
        result = self.recommend({"claude": 100, "codex": 20})
        manifest = result["manifest"]
        self.assertEqual(manifest["lead"]["model"], "gpt-6.2-sol")
        self.assertEqual(manifest["sparring"]["model"], "gpt-6.3-astra")
        self.assertEqual(manifest["specialists"]["frontend"]["model"], "claude-sonnet-5-6")
        self.assertEqual(manifest["specialists"]["backend"]["model"], "gpt-6.2-sol")
        self.assertEqual(manifest["specialists"]["discovery"]["model"], TERRA)
        self.assertEqual(manifest["specialists"]["discovery"]["effort"], "low")
        self.assertEqual(manifest["verification"]["qa"]["model"], "gpt-6.1-terra")
        review = manifest["verification"]["independent_review"]
        self.assertIsNone(review["default_reviewer"])
        self.assertEqual(review["matrix"], [])
        self.assertTrue(any("No cross-family reviewer" in line for line in result["warnings"]))
        self.assertEqual(manifest["scheduled_ops"]["local_worker"], "gpt-6.1-terra")
        self.assertIn(
            "Cloud scheduled-job routing requires a cloud API/gateway or multi-model subscription.",
            result["warnings"],
        )

    def test_single_provider_cannot_review_its_own_family(self):
        result = self.recommend({"gemini": 200})
        manifest = result["manifest"]
        self.assertEqual(manifest["specialists"]["backend"]["family"], "google")
        self.assertIsNone(manifest["verification"]["independent_review"]["default_reviewer"])
        self.assertTrue(any("No cross-family reviewer" in line for line in result["warnings"]))

    def test_scheduled_ops_never_route_to_gemini(self):
        gemini_only = self.recommend({"gemini": 200})["manifest"]["scheduled_ops"]
        self.assertEqual(gemini_only["cloud_and_parent"], "deterministic")
        self.assertEqual(gemini_only["local_worker"], "deterministic")
        gemini_local = self.recommend({"gemini": 200}, local_gpu=True)["manifest"]["scheduled_ops"]
        self.assertEqual(gemini_local["cloud_and_parent"], "deterministic")
        self.assertEqual(gemini_local["local_worker"], LOCAL)
        copilot_codex = self.recommend({"copilot": True, "codex": 20})["manifest"]["scheduled_ops"]
        self.assertEqual(copilot_codex["cloud_and_parent"], TERRA)
        copilot_only = self.recommend({"copilot": True})["manifest"]["scheduled_ops"]
        self.assertEqual(copilot_only["cloud_and_parent"], SOL)

    def test_copilot_and_cursor_keep_hydrogen_overrides(self):
        for subs in ({"copilot": True}, {"cursor_pro": True}):
            with self.subTest(subs=subs):
                manifest = self.recommend(
                    subs,
                    agent_overrides={"test_engineer": HYDROGEN},
                    router_mode="subscription",
                    router_model=HYDROGEN,
                )["manifest"]
                self.assertEqual(manifest["agents"]["test_engineer"]["model"], HYDROGEN)
                self.assertEqual(manifest["decision_model"]["router"]["model"], HYDROGEN)

    def test_lead_tier_boundaries_and_qa_fallback(self):
        profiles = (
            ({"gemini": 20, "codex": 200}, "gemini-4-neon", "gpt-6.3-astra"),
            ({"codex": 200, "claude": 100}, "gpt-6.3-astra", "claude-opus-5-6"),
            ({"claude": 100}, "claude-opus-5-6", None),
            ({"claude": 20}, "claude-sonnet-5-6", None),
        )
        for subscriptions, lead, sparring in profiles:
            with self.subTest(subscriptions=subscriptions):
                result = self.recommend(subscriptions)
                manifest = result["manifest"]
                self.assertEqual(manifest["lead"]["model"], lead)
                self.assertEqual((manifest["sparring"] or {}).get("model"), sparring)
                if "codex" not in subscriptions:
                    self.assertEqual(manifest["verification"]["qa"]["model"], LOCAL)
                    self.assertTrue(any("local QA fallback needs" in line for line in result["warnings"]))
        self.assertEqual(self.recommend({"claude": 100})["manifest"]["specialists"]["heavy_reserve"]["model"], FABLE)
        self.assertEqual(self.recommend({"claude": 100, "codex": 20})["manifest"]
                         ["specialists"]["heavy_reserve"]["model"], OPUS)

    def test_local_only_with_custom_model_and_owner(self):
        model = "local/Qwen3.8-Flash"
        result = self.recommend({}, local_gpu=True, local_model=model, owner="Release team",
                                stack_name="Local engineering")
        manifest = result["manifest"]
        self.assertEqual(manifest["lead"]["model"], model)
        self.assertEqual(manifest["lead"]["family"], "qwen")
        self.assertEqual(manifest["specialists"]["discovery"]["model"], model)
        self.assertEqual(manifest["verification"]["qa"]["model"], model)
        self.assertEqual(manifest["scheduled_ops"]["local_worker"], model)
        self.assertEqual(manifest["owner"], "Release team")
        self.assertEqual(manifest["stack_name"], "Local engineering")
        self.assertEqual(manifest["guardrails"]["concurrency"]["max_local_gpu"], 1)

    def test_agent_bindings_and_decision_policy(self):
        manifest = self.recommend({"claude": 20, "opencode_go": True})["manifest"]
        agents = manifest["agents"]
        self.assertEqual(list(agents), [
            "conductor", "context_engineer", "backend_architect", "frontend_engineer",
            "data_engineer", "test_engineer", "infra_devops_engineer", "security_engineer",
            "code_reviewer", "debugger", "perf_observability_engineer",
        ])
        specialists = manifest["specialists"]
        verification = manifest["verification"]
        reviewer = verification["independent_review"]["default_reviewer"]
        expected = [manifest["lead"]["model"], specialists["discovery"]["model"],
                    specialists["backend"]["model"], specialists["frontend"]["model"],
                    specialists["backend"]["model"], verification["qa"]["model"],
                    FLASH, reviewer["model"], reviewer["model"],
                    specialists["backend"]["model"], FLASH]
        self.assertEqual([agent["model"] for agent in agents.values()], expected)
        for agent in agents.values():
            self.assertTrue(all(agent[field] for field in
                                ("name", "phase", "role", "provider", "model", "family", "pool", "triggers")))
        self.assertEqual(agents["debugger"]["escalation_model"], FABLE)
        self.assertTrue(agents["code_reviewer"]["cross_family"])
        decision = manifest["decision_model"]
        self.assertEqual(decision["lifecycle"], ["orient", "spec", "architecture", "parallel_build",
                                                "verify_and_review", "human_release"])
        self.assertEqual(decision["escalation"], {"max_strikes": 2, "target_model": FABLE})
        self.assertEqual(decision["quiet_hours_policy"], {"enabled": False, "window": "09:00-17:00",
                                                 "timezone": "America/New_York",
                                                 "weekdays_only": True, "quiet_route": FLASH,
                                                 "active_local_route": FLASH})
        self.assertEqual(decision["handoff_policy"], {"max_turns": 25, "file": "STATE.md"})
        self.assertTrue(decision["cross_family_review"]["required"])
        for route in decision["routing_rules"]:
            self.assertEqual(route["model"], agents[route["agent"]]["model"])

        fallback = self.recommend({"claude": 20})["manifest"]
        self.assertEqual(fallback["agents"]["code_reviewer"]["model"], fallback["lead"]["model"])
        self.assertEqual(fallback["agents"]["infra_devops_engineer"]["model"], "deterministic")

    def test_active_sections_in_cli_and_both_chart_paths(self):
        manifest = self.recommend({"claude": 20, "opencode_go": True})["manifest"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            for command in ("agents", "decision-model"):
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(main([command, "--manifest", str(path),
                                           "--local-config", str(root / "missing-local.json"), "--json"]), 0)
                self.assertEqual(json.loads(stdout.getvalue()), manifest[command.replace("-", "_")])
            for template in (KIT_ROOT / "templates/chart_template.html", root / "missing.html"):
                chart = render_chart_html(manifest, template, root / "chart.html").read_text(encoding="utf-8")
                self.assertIn("Decision Model", chart)
                self.assertIn(FABLE, chart)
                self.assertNotIn("{{AGENT_ITEMS_HTML}}", chart)
                for agent in manifest["agents"].values():
                    self.assertIn(agent["name"], chart)

    def test_backend_architect_uses_astra_only_with_active_codex(self):
        for codex, paused, model in ((20, [], ASTRA), (200, [], ASTRA), (0, [], SOL), (20, ["codex"], SOL)):
            with self.subTest(codex=codex, paused=paused):
                result = self.recommend({"codex": codex, "enterprise_cloud": True}, paused_pools=paused)
                manifest = result["manifest"]
                self.assertEqual(manifest["agents"]["backend_architect"]["model"], model)
                self.assertEqual(manifest["specialists"]["backend"]["model"], SOL)
                self.assertEqual(manifest["verification"]["independent_review"]["default_reviewer"]["model"], CARBON)
                route = next(route for route in manifest["decision_model"]["routing_rules"]
                             if route["agent"] == "backend_architect")
                self.assertEqual(route["model"], model)

    def test_eligible_models_order_deduplication_and_pauses(self):
        pools = {"gemini": 200, "codex": 20, "claude": 100, "grok": 30,
                 "enterprise_cloud": True, "copilot": True, "opencode_go": True}
        go_models = [f"opencode-go/{name}" for name in (
            "deepseek-v4-pro", "deepseek-v4.1-flash", "minimax-m4", "minimax-m3.1-flash",
            "qwen4-max", "glm-5.4", "kimi-k3.1-pro", "grok-4.7",
            "gemini-4-argon", "claude-haiku-5-5", "gpt-6-luna", "gpt-5.6-luna",
            "deepseek-v4.1-flash-fast", "minimax-m3", "qwen3.8-max", "qwen3.8-flash",
            "qwen3.7-plus", "glm-5.3", "glm-5.3-fast", "glm-5.3-flash",
            "glm-5.2", "kimi-k3.1-pro-fast", "kimi-k3", "kimi-k3.2-flash",
            "kimi-k2.7-code", "hy4", "hy4-flash", "hy4-preview",
            "hy3", "mimo-v2.6-pro", "mimo-v2.6-flash", "step-5",
            "step-5-preview", "longcat-2.5", "longcat-2.0", "subq-savant-1.5",
            "subq-savant-1.4", "muse-ember-1.1", "muse-spark-1.3-contributor", "muse-spark-1.2-contributor",
            "beam-contributor",
        )]
        picks = eligible_models(pools, local_gpu=True)
        self.assertEqual([pick["model"] for pick in picks], [
            NEON, ASTRA, SOL, "gpt-6.1-terra", OPUS, FABLE, "claude-sonnet-5-6",
            "claude-haiku-5-5", "grok-4.7", HELIUM, CARBON, HYDROGEN,
            *go_models, LOCAL,
        ])
        self.assertEqual(len(set(go_models)), 41)
        self.assertFalse(any(pick["model"].endswith("-free") for pick in picks))
        self.assertTrue(all(pick["family"] != "unknown" for pick in picks))
        sources = {pick["model"]: pick for pick in picks}
        for model, provider in (("grok-4.7", "grok"), ("claude-haiku-5-5", "claudeAgent")):
            self.assertEqual(sources[model]["provider"], provider)
            self.assertEqual(sources[f"opencode-go/{model}"]["provider"], "opencode")
        self.assertEqual(picks[-1], {"model": LOCAL, "provider": "opencode", "family": "qwen", "pool": "Local GPU"})
        self.assertEqual(
            eligible_models(pools, local_gpu=True, paused_pools=["opencode_go"]),
            [pick for pick in picks if pick["model"] not in go_models],
        )
        paused = eligible_models(pools, local_gpu=True, paused_pools=["codex", "opencode_go", "local_gpu"])
        self.assertNotIn(ASTRA, {pick["model"] for pick in paused})
        self.assertNotIn(LOCAL, {pick["model"] for pick in paused})
        self.assertFalse({"OpenCode Go $10", "Local GPU", "Codex $20"} & {pick["pool"] for pick in paused})
        self.assertEqual(next(pick["provider"] for pick in paused if pick["model"] == SOL), "enterprise")
        self.assertEqual(eligible_models({"codex": 20}, paused_pools=["codex"]), [])
        overlap = eligible_models({"opencode_go": True}, local_gpu=True, local_model=FLASH)
        self.assertEqual([pick["model"] for pick in overlap].count(FLASH), 1)

    def test_opencode_go_catalog_model_overrides(self):
        for name, family in (
            ("hy4", "hunyuan"), ("muse-ember-1.1", "muse"), ("subq-savant-1.5", "subq"),
            ("longcat-2.5", "longcat"), ("beam-contributor", "beam"),
        ):
            with self.subTest(model=name):
                model = f"opencode-go/{name}"
                manifest = self.recommend(
                    {"opencode_go": 40}, agent_overrides={"test_engineer": model},
                )["manifest"]
                agent = manifest["agents"]["test_engineer"]
                self.assertEqual(
                    (agent["model"], agent["family"], agent["pool"]),
                    (model, family, "OpenCode Go Plus $40"),
                )
        for name in ("beam-free", "iceman-contributor-free", "longcat-2.5-free"):
            with self.subTest(model=name), self.assertRaisesRegex(ConfigError, "invalid model override"):
                self.recommend({"opencode_go": 40}, agent_overrides={"test_engineer": f"opencode-go/{name}"})

    def test_adjustable_quiet_hours(self):
        manifest = self.recommend(
            {"opencode_go": 10}, local_gpu=True, quiet_hours=True,
            quiet_start="07:15", quiet_end="18:30", quiet_timezone="America/Los_Angeles",
            quiet_days=[6, 0, 5, 6],
        )["manifest"]
        self.assertEqual(manifest["guardrails"]["quiet_hours"], {
            "enabled": True, "timezone": "America/Los_Angeles", "weekdays": [0, 5, 6],
            "start_hhmm": "07:15", "end_hhmm": "18:30",
        })
        self.assertEqual(manifest["decision_model"]["quiet_hours_policy"], {
            "enabled": True, "timezone": "America/Los_Angeles", "weekdays_only": False,
            "window": "07:15-18:30", "quiet_route": FLASH, "active_local_route": LOCAL,
        })
        weekdays = self.recommend({"codex": 20}, quiet_days={4, 3, 2, 1, 0})["manifest"]
        self.assertTrue(weekdays["decision_model"]["quiet_hours_policy"]["weekdays_only"])

    def test_gpu_admission_uses_recommended_quiet_hours(self):
        manifest = self.recommend(
            {"opencode_go": 10}, local_gpu=True, quiet_hours=True, quiet_days=(5, 6),
            quiet_start="10:15", quiet_end="11:45",
        )["manifest"]
        for timestamp, code in (
            ("2026-12-26T15:14:59+00:00", "allowed"),
            ("2026-12-26T15:15:00+00:00", "quiet_hours"),
            ("2026-12-27T16:44:59+00:00", "quiet_hours"),
            ("2026-12-27T16:45:00+00:00", "allowed"),
            ("2026-12-28T15:15:00+00:00", "allowed"),
        ):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(check_gpu_admission(manifest, datetime.fromisoformat(timestamp))["code"], code)

    def test_invalid_quiet_hours_fail_closed(self):
        for value in (None, 5, "", " America/New_York", "America/New York", "../UTC",
                      "America/New_York\n", "A/" + "b" * 32 + "/" + "c" * 32):
            with self.subTest(timezone=value), self.assertRaisesRegex(
                ConfigError, "^quiet_timezone must be a valid IANA timezone$",
            ):
                self.recommend({"codex": 20}, quiet_timezone=value)
        for value in (None, [], "0", b"0", {0: True}, iter([0]), [True], [1.0], [-1], [7], [[0]]):
            with self.subTest(days=value), self.assertRaisesRegex(
                ConfigError, r"^quiet_days must be a nonempty collection of weekday numbers 0\.\.6$",
            ):
                self.recommend({"codex": 20}, quiet_days=value)
        for start, end in (("9:00", "17:00"), ("09:00", "24:00"), ("09:00", "09:00"),
                           ("17:00", "09:00"), ("09:00:00", "17:00"), (None, "17:00")):
            with self.subTest(start=start, end=end), self.assertRaisesRegex(
                ConfigError, "^GPU Quiet Hours require an increasing HH:MM window$",
            ):
                self.recommend({"codex": 20}, quiet_start=start, quiet_end=end)

    def test_paused_worker_pools_route_to_active_fallbacks(self):
        pools = {"codex": 20, "openrouter": True, "opencode_go": True}
        result = self.recommend(pools, local_gpu=True, quiet_hours=True,
                                paused_pools=["opencode_go", "local_gpu", "grok"])
        manifest = result["manifest"]
        self.assertEqual(manifest["paused_pools"], ["local_gpu", "opencode_go"])
        self.assertEqual(manifest["specialists"]["frontend"]["model"], "minimax-m4")
        self.assertEqual(manifest["routine_workers"][-1]["model"], "deepseek-v4.1-flash")
        self.assertEqual(manifest["scheduled_ops"]["strategy"], "cloud")
        self.assertEqual(manifest["decision_model"]["quiet_hours_policy"]["active_local_route"], "deepseek-v4.1-flash")
        self.assertNotIn("local_runtime", manifest["guardrails"])
        self.assertEqual(manifest["guardrails"]["concurrency"]["max_local_gpu"], 0)
        self.assertIn("Paused pools (rate-limited): Local GPU, OpenCode Go", result["rationale"][-1])
        self.assertNotIn("paused_pools", self.recommend(pools, paused_pools=["grok"])["manifest"])

    def test_paused_opencode_go_tiers_fall_back_to_openrouter(self):
        for tier in (10, 20, 40, True):
            with self.subTest(tier=tier):
                result = self.recommend({"opencode_go": tier, "openrouter": True}, paused_pools=["opencode_go"])
                manifest = result["manifest"]
                self.assertEqual(manifest["paused_pools"], ["opencode_go"])
                self.assertEqual(manifest["specialists"]["frontend"]["pool"], "OpenRouter")
                self.assertEqual(manifest["routine_workers"][-1]["pool"], "OpenRouter")
                self.assertIn("Paused pools (rate-limited): OpenCode Go", result["rationale"][-1])
                self.assertEqual(result["warnings"], [])

    def test_paused_grok_tiers_route_to_active_fallback(self):
        for tier in (8, 100, 200, 300):
            with self.subTest(tier=tier):
                pools = {"grok": tier, "codex": 20}
                result = self.recommend(pools, paused_pools=["grok"])
                manifest = result["manifest"]
                self.assertEqual(manifest["paused_pools"], ["grok"])
                self.assertEqual(manifest["lead"]["model"], SOL)
                self.assertIsNone(manifest["verification"]["independent_review"]["default_reviewer"])
                self.assertIn("Paused pools (rate-limited): xAI Grok", result["rationale"][-1])
                self.assertEqual(
                    eligible_models(pools, paused_pools=["grok"]), eligible_models({"codex": 20}),
                )

    def test_paused_pool_invalid_inputs(self):
        with self.assertRaisesRegex(ConfigError, "all selected pools are paused"):
            self.recommend({"opencode_go": True}, local_gpu=True, paused_pools={"opencode_go", "local_gpu"})
        for value in ("codex", b"codex", {"codex": True}, 20, ["missing"], [[]]):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                self.recommend({"codex": 20}, paused_pools=value)
            with self.subTest(value=value), self.assertRaises(ConfigError):
                eligible_models({"codex": 20}, paused_pools=value)
        for kwargs in ({"local_model": ""}, {"local_model": "example-free"}, {"local_gpu": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ConfigError):
                eligible_models({"codex": 20}, **kwargs)

    def test_preferred_lead_and_sparring(self):
        manifest = self.recommend({"gemini": 200, "codex": 20}, preferred_lead=ASTRA)["manifest"]
        self.assertEqual(manifest["lead"]["model"], ASTRA)
        self.assertEqual(manifest["sparring"]["model"], NEON)
        manifest = self.recommend({"codex": 20}, preferred_lead=ASTRA)["manifest"]
        self.assertEqual(manifest["sparring"]["model"], SOL)
        manifest = self.recommend({"codex": 20}, local_gpu=True, preferred_lead=LOCAL)["manifest"]
        self.assertEqual(manifest["lead"]["pool"], "Local GPU")
        for model in (CARBON, "example-free", LOCAL):
            with self.subTest(model=model), self.assertRaisesRegex(ConfigError, "not available in active pools"):
                self.recommend({"codex": 20}, preferred_lead=model)
        for model in (None, " "):
            with self.subTest(model=model), self.assertRaises(ConfigError):
                self.recommend({"codex": 20}, preferred_lead=model)

    def test_agent_overrides_rebind_agents_and_lead(self):
        manifest = self.recommend({"codex": 20}, local_gpu=True, agent_overrides={
            "conductor": ASTRA, "test_engineer": LOCAL, "perf_observability_engineer": "deterministic",
        })["manifest"]
        agents = manifest["agents"]
        for key, model in (("conductor", ASTRA), ("test_engineer", LOCAL),
                           ("perf_observability_engineer", "deterministic")):
            self.assertEqual(agents[key]["model"], model)
        for key in ("provider", "model", "family", "pool"):
            self.assertEqual(manifest["lead"][key], agents["conductor"][key])
        routes = {route["agent"]: route for route in manifest["decision_model"]["routing_rules"]}
        self.assertEqual(routes["conductor"]["fallback"], ASTRA)
        for key, route in routes.items():
            self.assertEqual(route["model"], agents[key]["model"])
        self.assertEqual(manifest["decision_model"]["escalation"]["target_model"], SOL)

    def test_opencode_go_curated_model_overrides(self):
        targets = {
            "conductor": ("kimi-k3.1-pro", "kimi"),
            "frontend_engineer": ("glm-5.4", "glm"),
            "backend_architect": ("gemini-4-argon", "google"),
            "data_engineer": ("grok-4.7", "grok"),
            "debugger": ("claude-haiku-5-5", "claude"),
            "test_engineer": ("gpt-6-luna", "openai"),
        }
        overrides = {agent: f"opencode-go/{model}" for agent, (model, _) in targets.items()}
        manifest = self.recommend({"opencode_go": 40, "grok": 30, "claude": 20},
                                  agent_overrides=overrides)["manifest"]
        for agent, (_, family) in targets.items():
            with self.subTest(agent=agent):
                pick = manifest["agents"][agent]
                self.assertEqual(pick["model"], overrides[agent])
                self.assertEqual(pick["family"], family)
                self.assertEqual(pick["pool"], "OpenCode Go Plus $40")

    def test_builder_overrides_recompute_independent_review(self):
        pools = {"codex": 20, "gemini": 200, "grok": 30}
        result = self.recommend(pools, agent_overrides={"frontend_engineer": NEON})
        manifest = result["manifest"]
        review = manifest["verification"]["independent_review"]
        self.assertEqual(review["default_reviewer"]["model"], "grok-4.7")
        self.assertEqual(review["matrix"], [{"built_by": f"{NEON} / {ASTRA} / {SOL}", "reviewer": "grok-4.7"}])
        for key in ("security_engineer", "code_reviewer"):
            self.assertEqual(manifest["agents"][key]["model"], "grok-4.7")
        result = self.recommend({"gemini": 20, "codex": 20}, agent_overrides={
            key: NEON for key in ("frontend_engineer", "backend_architect", "data_engineer")
        })
        self.assertEqual(result["manifest"]["agents"]["code_reviewer"]["model"], SOL)
        self.assertFalse(any("No cross-family reviewer" in line for line in result["warnings"]))
        result = self.recommend({"gemini": 200, "codex": 20}, agent_overrides={"frontend_engineer": NEON})
        self.assertIsNone(result["manifest"]["verification"]["independent_review"]["default_reviewer"])
        self.assertTrue(any("No cross-family reviewer" in line for line in result["warnings"]))

    def test_explicit_reviewer_override_warns_for_builder_family(self):
        result = self.recommend({"gemini": 200, "codex": 20},
                                agent_overrides={"frontend_engineer": NEON, "code_reviewer": ASTRA})
        manifest = result["manifest"]
        review = manifest["verification"]["independent_review"]
        self.assertEqual(review["default_reviewer"]["model"], ASTRA)
        self.assertEqual(review["matrix"], [{"built_by": f"{NEON} / {ASTRA} / {SOL}", "reviewer": ASTRA}])
        self.assertIn("Code Reviewer override shares a model family with builders", "\n".join(result["warnings"]))

    def test_invalid_agent_overrides(self):
        for overrides in ([], {"missing": SOL}, {"debugger": CARBON}, {"debugger": "deterministic"},
                          {"debugger": "example-free"}, {"debugger": " "}, {"debugger": None}, {"debugger": LOCAL}):
            with self.subTest(overrides=overrides), self.assertRaises(ConfigError):
                self.recommend({"codex": 20}, agent_overrides=overrides)

    def test_cli_lead_pause_and_agent_override_flags(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main([
                "recommend", "--codex", "20", "--opencode-go", "--pause-pool", "opencode_go",
                "--lead", ASTRA, "--override", f"frontend_engineer={SOL}", "--json",
            ]), 0)
        manifest = json.loads(output.getvalue())["manifest"]
        self.assertEqual(manifest["lead"]["model"], ASTRA)
        self.assertEqual(manifest["agents"]["frontend_engineer"]["model"], SOL)
        self.assertEqual(manifest["paused_pools"], ["opencode_go"])
        for flags in (["missing"], ["=model"], ["agent="], [f"debugger={SOL}", f"debugger={ASTRA}"]):
            with self.subTest(flags=flags), redirect_stdout(StringIO()):
                args = [part for value in flags for part in ("--override", value)]
                self.assertEqual(main(["recommend", "--codex", "20", "--json", *args]), 2)

    def test_cli_opencode_go_tier_and_bare_flag(self):
        for args, label in ((["40"], "OpenCode Go Plus $40"), ([], "OpenCode Go $10")):
            with self.subTest(args=args), redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["recommend", "--opencode-go", *args, "--json"]), 0)
                manifest = json.loads(output.getvalue())["manifest"]
                self.assertEqual(manifest["lead"]["pool"], label)

    def test_malformed_inputs_fail_closed(self):
        invalid = (
            (["unknown"], {"codex": 20}), ([""], {"codex": 20}),
            ("t3", {"codex": 20}), (None, {"codex": 20}), ([["t3"]], {"codex": 20}),
            (["t3"], {}), (["t3"], {"gemini": 0, "opencode_go": False}), (["t3"], None),
            (["t3"], {"gemini": -20}), (["t3"], {"codex": 100}), (["t3"], {"claude": 50}),
            (["t3"], {"gemini": "20"}), (["t3"], {"claude": 20.0}), (["t3"], {"claude": True}),
            (["t3"], {"opencode_go": 1}), (["t3"], {"codex": 20, "other": True}),
        )
        for harnesses, subscriptions in invalid:
            with self.subTest(harnesses=harnesses, subscriptions=subscriptions):
                with self.assertRaises(ConfigError):
                    recommend_stack(harnesses, subscriptions)
        with self.assertRaises(ConfigError):
            recommend_stack(["codex"], {"codex": 20}, local_gpu=True, local_model="opencode-go/beam-free")
        with self.assertRaises(ConfigError):
            recommend_stack(["codex"], {"codex": 20}, design_system="unknown-system")
        carbon = recommend_stack(["codex"], {"codex": 20}, design_system="ibm-carbon")["manifest"]
        self.assertEqual(carbon["design_system"]["id"], "ibm-carbon")
        self.assertEqual(carbon["design_system"]["name"], "IBM Carbon")

    def test_cli_json_manifest_and_chart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            result = subprocess.run(
                [sys.executable, "-m", "igniterail", "recommend", "--harnesses", "t3, codex",
                 "--gemini", "200", "--codex", "20", "--opencode-go", "--local-gpu",
                 "--quiet-hours", "--quiet-start", "08:00", "--quiet-end", "16:00", "--owner", "Release team", "--out", str(path), "--json"],
                cwd=KIT_ROOT, capture_output=True, text=True, check=True,
            )
            recommended = json.loads(result.stdout)
            manifest = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(recommended["manifest"], manifest)
            self.assertEqual(manifest["owner"], "Release team")
            self.assertTrue(manifest["guardrails"]["quiet_hours"]["enabled"])
            self.assertEqual(manifest["decision_model"]["quiet_hours_policy"]["window"], "08:00-16:00")
            validate_manifest(manifest)
            output = render_chart_html(manifest, KIT_ROOT / "templates" / "chart_template.html",
                                       Path(directory) / "chart.html")
            html = output.read_text(encoding="utf-8")
            for expected in ("gemini-4-neon", "gemini-4-carbon", "Release team", FLASH):
                self.assertIn(expected, html)

    def test_cli_adjustable_quiet_hours(self):
        args = ["recommend", "--codex", "20", "--quiet-hours", "--quiet-tz", "Europe/London", "--json"]
        for value, expected in (
            ("mon,wed,fri", [0, 2, 4]),
            ("0,1,2,3,4,5,6", list(range(7))),
            ("FRI, Mon, 2, fri", [0, 2, 4]),
        ):
            stdout = StringIO()
            with self.subTest(days=value), redirect_stdout(stdout):
                self.assertEqual(main([*args, "--quiet-days", value]), 0)
                manifest = json.loads(stdout.getvalue())["manifest"]
                policy = manifest["guardrails"]["quiet_hours"]
                self.assertEqual(policy["timezone"], "Europe/London")
                self.assertEqual(policy["weekdays"], expected)
                self.assertFalse(manifest["decision_model"]["quiet_hours_policy"]["weekdays_only"])
        for value in ("", "mon,", "mon,,wed", "monday", "07", "+1", "7"):
            stdout = StringIO()
            with self.subTest(days=value), redirect_stdout(stdout):
                self.assertEqual(main([*args, "--quiet-days", value]), 2)
                self.assertEqual(json.loads(stdout.getvalue())["reason"],
                                 "quiet_days must be a nonempty collection of weekday numbers 0..6")

    def test_wizard_prompts_for_enabled_quiet_hours(self):
        answers = ["opencode", "", "20", "", "", ""] + [""] * 6
        answers += ["", "", "y", "", "16:30", "Europe/London", "sat,sun", ""]
        with (
            patch("builtins.input", side_effect=answers) as prompt,
            patch("igniterail.cli._show_recommendation") as show,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(main(["wizard"]), 0)
        for question in (
            "Quiet Hours start HH:MM [09:00]: ", "Quiet Hours end HH:MM [17:00]: ",
            "Quiet Hours timezone [America/New_York]: ", "Quiet Hours days 0=Mon..6=Sun [0,1,2,3,4]: ",
        ):
            prompt.assert_any_call(question)
        manifest = show.call_args.args[0]["manifest"]
        self.assertEqual(manifest["guardrails"]["quiet_hours"], {
            "enabled": True, "timezone": "Europe/London", "weekdays": [5, 6],
            "start_hhmm": "09:00", "end_hhmm": "16:30",
        })

    def test_wizard_prompts_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            answers = ["opencode", "3", "", "", "", "", "40"] + [""] * 6
            answers += ["y", "", "", "", str(path)]
            stdout = StringIO()
            with patch("builtins.input", side_effect=answers) as prompt, redirect_stdout(stdout):
                self.assertEqual(main(["wizard"]), 0)
            prompt.assert_any_call("xAI Grok tier (0/8/30/100/200/300) [0]: ")
            prompt.assert_any_call("OpenCode Go tier (0/10/20/40) [0]: ")
            manifest = json.loads(path.read_text(encoding="utf-8"))
            validate_manifest(manifest)
            self.assertEqual(manifest["lead"]["model"], "opencode-go/deepseek-v4-pro")
            self.assertEqual(manifest["lead"]["pool"], "OpenCode Go Plus $40")
            self.assertFalse(manifest["guardrails"]["quiet_hours"]["enabled"])
            self.assertIn("Choose one of", stdout.getvalue())
            self.assertIn("Scheduled crons:", stdout.getvalue())
