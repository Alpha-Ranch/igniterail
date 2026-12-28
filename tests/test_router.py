"""Tests for IgniteRail task routing with local Nemotron decision model and GPU admission fallback."""

from datetime import datetime, timezone
import http.client
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from igniterail.cli import main
from igniterail.config import ConfigError, KIT_ROOT, _merge, load_config, read_json_object
from igniterail.router import _call_openai, _call_systemone, _is_local_endpoint, _post_json, route_task


CLOUD_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
LOCAL_ENDPOINT = "http://localhost:11434/v1/chat/completions"
QUIET_TIME = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)


def completion(content):
    return BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.base = read_json_object(KIT_ROOT / "manifest.json")

    def _enabled_config(self):
        cfg = read_json_object(KIT_ROOT / "manifest.json")
        cfg["decision_model"]["router"] = {
            "enabled": True,
            "model": "nemotron-3.5-decision-8b",
            "endpoint": "http://127.0.0.1:8085/v1/systemone",
            "fallback_endpoints": [],
            "api_key_env": "",
            "timeout_seconds": 3.0,
            "min_confidence": 0.55,
        }
        return cfg

    def test_outside_quiet_hours_uses_decision_model_when_confident(self):
        called = []

        def fake_caller(endpoint, model, task, criteria, api_key, timeout):
            called.append((endpoint, model, task))
            self.assertIn("frontend_engineer", criteria)
            return ("frontend_engineer", 0.91, 42.5)

        # Saturday 18:00 UTC -> off-hours
        res = route_task(
            self._enabled_config(),
            "Build a responsive pricing section",
            when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc),
            _caller=fake_caller,
        )
        self.assertEqual(len(called), 1)
        self.assertEqual(res["agent_key"], "frontend_engineer")
        self.assertEqual(res["model"], "opencode-go/minimax-m4")
        self.assertEqual(res["router"]["source"], "decision_model")
        self.assertEqual(res["router"]["model"], "nemotron-3.5-decision-8b")

    def test_quiet_hours_skips_local_gpu_and_uses_deterministic_fallback(self):
        def must_not_call(*args, **kwargs):
            raise AssertionError("local decision model must not be called during GPU Quiet Hours")

        config = self._enabled_config()
        config["guardrails"]["quiet_hours"]["enabled"] = True
        # Thursday 15:00 UTC = 10:00 ET (inside GPU Quiet Hours)
        res = route_task(
            config,
            "Fix failing SQL migration index",
            when=datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc),
            _caller=must_not_call,
        )
        self.assertEqual(res["router"]["source"], "deterministic")
        self.assertFalse(res["router"]["gpu_gate"]["ok"])
        self.assertIn(res["agent_key"], ("debugger", "data_engineer"))

    def test_low_confidence_or_network_error_falls_back_cleanly(self):
        def low_conf(*args, **kwargs):
            return ("conductor", 0.30, 12.0)

        res = route_task(
            self._enabled_config(),
            "Add Playwright E2E regression test",
            when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc),
            _caller=low_conf,
        )
        self.assertEqual(res["router"]["source"], "deterministic")
        self.assertEqual(res["agent_key"], "test_engineer")

        def broken(*args, **kwargs):
            raise TimeoutError("timed out")

        res2 = route_task(
            self._enabled_config(),
            "Audit auth threat model and OWASP secrets",
            when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc),
            _caller=broken,
        )
        self.assertEqual(res2["router"]["source"], "deterministic")
        self.assertEqual(res2["agent_key"], "security_engineer")

    def test_empty_task_fails_closed(self):
        with self.assertRaises(ConfigError):
            route_task(self.base, "   ")

    @patch("igniterail.router.urllib.request.urlopen")
    def test_openai_request_and_clean_or_fenced_response(self, urlopen):
        answer = '{"choice":"debugger","confidence":0.9}'
        for content in (answer, f"```json\n{answer}\n```"):
            with self.subTest(content=content):
                urlopen.return_value = completion(content)
                choice, confidence, elapsed = _call_openai(
                    CLOUD_ENDPOINT, "decision-test", "Fix a crash", {"debugger": "Debug bugs"}, "", 2.0,
                )
                self.assertEqual((choice, confidence), ("debugger", 0.9))
                self.assertGreaterEqual(elapsed, 0)
                request = urlopen.call_args.args[0]
                payload = json.loads(request.data)
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.full_url, CLOUD_ENDPOINT)
                self.assertEqual(urlopen.call_args.kwargs["timeout"], 2.0)
                self.assertEqual(payload["model"], "decision-test")
                self.assertEqual(payload["temperature"], 0)
                self.assertIn("debugger", payload["messages"][0]["content"])
                self.assertEqual(payload["messages"][1], {"role": "user", "content": "Fix a crash"})

    @patch("igniterail.router.urllib.request.urlopen")
    def test_openai_rejects_invalid_answers(self, urlopen):
        for answer in (
            '{"choice":"unknown","confidence":0.9}',
            '{"choice":[],"confidence":0.9}',
            '{"choice":"debugger","confidence":-0.01}',
            '{"choice":"debugger","confidence":1.01}',
            '{"choice":"debugger","confidence":true}',
            '{"choice":"debugger","confidence":NaN}',
            '{"choice":"debugger","confidence":1e1000}',
            '{"choice":"debugger","confidence":"0.9"}',
            '{"choice":"debugger","confidence":0.9} trailing',
            'null',
        ):
            with self.subTest(answer=answer):
                urlopen.return_value = completion(answer)
                with self.assertRaises(ValueError):
                    _call_openai(CLOUD_ENDPOINT, "test", "task", {"debugger": "Debug"}, "", 2.0)

    @patch("igniterail.router.urllib.request.urlopen")
    def test_http_clients_reject_non_http_schemes(self, urlopen):
        for client in (_call_openai, _call_systemone):
            with self.subTest(client=client), self.assertRaises(ValueError):
                client("file:///router.json", "test", "task", {}, "", 2.0)
        urlopen.assert_not_called()

    def test_local_endpoint_classification(self):
        for host in ("localhost", "infer.localhost", "infer.local", "127.0.0.1",
                     "192.168.2.3", "169.254.2.3", "100.64.0.1", "[::1]", "[fc00::1]",
                     "[fe80::1]", "[::ffff:100.64.0.1]", "[malformed", ""):
            with self.subTest(host=host):
                self.assertTrue(_is_local_endpoint(f"http://{host}/path"))
        for host in ("openrouter.ai", "api.openai.com", "8.8.8.8", "[2001:4860::8888]"):
            with self.subTest(host=host):
                self.assertFalse(_is_local_endpoint(f"https://{host}/path"))

    @patch("igniterail.router._call_openai", return_value=("frontend_engineer", 0.9, 10.0))
    def test_openai_quiet_hours_with_local_cloud_and_fallback_endpoints(self, caller):
        cfg = self._enabled_config()
        cfg["guardrails"]["quiet_hours"]["enabled"] = True
        router = cfg["decision_model"]["router"]
        router.update(mode="openai", protocol="openai", model="decision-test",
                      pool="OpenAI-Compatible Router", endpoint=LOCAL_ENDPOINT)
        result = route_task(cfg, "Fix a crash", when=QUIET_TIME)
        self.assertEqual(result["router"]["source"], "deterministic")
        self.assertIn("quiet_hours", result["router"]["note"])
        caller.assert_not_called()

        router["fallback_endpoints"] = ["http://100.64.0.1/v1/chat/completions", CLOUD_ENDPOINT]
        result = route_task(cfg, "Fix a crash", when=QUIET_TIME)
        self.assertEqual(result["router"]["source"], "decision_model")
        self.assertIn("quiet_hours", result["router"]["note"])
        self.assertEqual(caller.call_count, 1)
        self.assertEqual(caller.call_args.args[0], CLOUD_ENDPOINT)

        caller.reset_mock()
        router.update(endpoint=CLOUD_ENDPOINT, fallback_endpoints=[])
        with patch("igniterail.router.check_gpu_admission") as gpu_gate:
            result = route_task(cfg, "Fix a crash", when=QUIET_TIME)
            gpu_gate.assert_not_called()
        self.assertEqual(result["agent_key"], "frontend_engineer")
        self.assertEqual(result["router"]["configured_mode"], "openai")
        self.assertEqual(result["router"]["configured_protocol"], "openai")
        self.assertEqual(result["router"]["configured_model"], "decision-test")
        self.assertEqual(result["router"]["configured_pool"], "OpenAI-Compatible Router")
        self.assertEqual(caller.call_args.args[0], CLOUD_ENDPOINT)

    def test_subscription_uses_deterministic_baseline_and_reports_harness_router(self):
        self.base["decision_model"]["router"].update(
            mode="subscription", protocol="harness", model="decision-test", pool="Test Subscription",
        )
        with patch("igniterail.router._call_systemone") as caller:
            result = route_task(self.base, "Add Playwright E2E coverage")
        self.assertEqual(result["agent_key"], "test_engineer")
        self.assertEqual(result["router"]["source"], "deterministic")
        self.assertEqual(result["router"]["model"], "deterministic")
        self.assertIn("decision-test via Test Subscription", result["router"]["note"])
        self.assertIn("Phase 01", result["router"]["note"])
        self.assertIn("CLI used the deterministic baseline", result["router"]["note"])
        caller.assert_not_called()

    @patch("igniterail.router.urllib.request.urlopen")
    def test_legacy_systemone_overlay_uses_systemone_protocol(self, urlopen):
        cfg = _merge(self.base, {"decision_model": self._enabled_config()["decision_model"]})
        urlopen.return_value = BytesIO(
            b'{"answers":{"specialist_agent":{"choice":"frontend_engineer","confidence":0.9}}}'
        )
        result = route_task(cfg, "Fix a crash")
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertIn("specialist_agent", payload["questions"])
        self.assertEqual(result["router"]["source"], "decision_model")
        self.assertEqual(result["router"]["configured_mode"], "systemone")
        self.assertEqual(result["router"]["configured_protocol"], "systemone")

    @patch("igniterail.router._call_openai", return_value=("frontend_engineer", 0.9, 10.0))
    def test_legacy_chat_completions_endpoint_infers_openai(self, caller):
        cfg = self._enabled_config()
        cfg["decision_model"]["router"]["endpoint"] = CLOUD_ENDPOINT
        result = route_task(cfg, "Fix a crash", when=QUIET_TIME)
        caller.assert_called_once()
        self.assertEqual(result["router"]["configured_protocol"], "openai")

    def test_malformed_router_or_response_uses_deterministic_fallback(self):
        for invalid in ([], "router", {"enabled": "true"}, {"enabled": True, "protocol": "invalid"},
                        {"enabled": True, "endpoint": LOCAL_ENDPOINT, "timeout_seconds": []}):
            with self.subTest(invalid=invalid):
                self.base["decision_model"]["router"] = invalid
                self.assertEqual(route_task(self.base, "Fix a crash")["router"]["source"], "deterministic")
        cfg = self._enabled_config()
        cfg["decision_model"]["router"]["endpoint"] = CLOUD_ENDPOINT
        for raw in (b"\xff", b'{"choices":[]}', b'{"choices":[{"message":{"content":null}}]}',
                    b"[" * 2000):
            with self.subTest(raw=raw[:80]), patch("igniterail.router.urllib.request.urlopen") as urlopen:
                urlopen.return_value = BytesIO(raw)
                self.assertEqual(route_task(cfg, "Fix a crash")["router"]["source"], "deterministic")

    @patch("igniterail.router.urllib.request.urlopen")
    def test_malformed_urls_and_http_exceptions_degrade_safely(self, urlopen):
        for bad_url in (
            "http://127.0.0.1:11434/v1/chat completions",
            "http://127.0.0.1:11434/v1/\tchat",
            "http://127.0.0.1:11434/v1/chat\x7f",
            "http://127.0.0.1:99999/v1/chat/completions",
        ):
            with self.subTest(bad_url=bad_url), self.assertRaises(ValueError):
                _post_json(bad_url, {"model": "x"}, "", 2.0)
        urlopen.assert_not_called()

        cfg = self._enabled_config()
        cfg["decision_model"]["router"].update(
            mode="openai", protocol="openai",
            endpoint="http://127.0.0.1:11434/v1/chat completions",
            fallback_endpoints=[CLOUD_ENDPOINT],
        )
        urlopen.return_value = completion('{"choice":"data_engineer","confidence":0.9}')
        res = route_task(cfg, "Fix a crash", when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc))
        self.assertEqual(res["router"]["source"], "decision_model")
        self.assertEqual(res["agent_key"], "data_engineer")
        self.assertEqual(urlopen.call_args.args[0].full_url, CLOUD_ENDPOINT)

        for exc in (http.client.BadStatusLine("NOT_HTTP"), http.client.IncompleteRead(b"{")):
            with self.subTest(exc=type(exc).__name__), patch(
                "igniterail.router.urllib.request.urlopen", side_effect=exc,
            ):
                res = route_task(self._enabled_config(), "Fix a crash",
                                 when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc))
                self.assertEqual(res["router"]["source"], "deterministic")
                self.assertEqual(res["router"]["configured_mode"], "systemone")
                self.assertIn(type(exc).__name__, res["router"]["note"])

        with tempfile.TemporaryDirectory() as tmp:
            overlay = Path(tmp) / "local.json"
            overlay.write_text(json.dumps({"decision_model": {"router": {
                "enabled": True, "endpoint": "http://127.0.0.1:8085/v1/systemone",
            }}}), encoding="utf-8")
            with patch("igniterail.router.urllib.request.urlopen",
                       side_effect=http.client.BadStatusLine("GARBAGE")), \
                 patch("builtins.print") as out:
                code = main(["route", "Fix a crash", "--local-config", str(overlay), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.call_args.args[0])
            self.assertEqual(payload["router"]["source"], "deterministic")
            self.assertIn("BadStatusLine", payload["router"]["note"])

    def test_load_config_normalizes_legacy_and_partial_overlays_preserving_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifest.json"
            overlay = root / "local.json"
            sub_base = read_json_object(KIT_ROOT / "manifest.json")
            sub_base["decision_model"]["router"].update(
                mode="subscription", protocol="harness", enabled=False,
                model="gpt-6.1-terra", provider="codex", pool="Codex $20",
            )
            manifest.write_text(json.dumps(sub_base), encoding="utf-8")
            overlay.write_text(json.dumps({"decision_model": {"router": {
                "enabled": True, "endpoint": "http://127.0.0.1:8085/v1/systemone",
            }}}), encoding="utf-8")
            cfg = load_config(manifest, overlay)
            r = cfg["decision_model"]["router"]
            self.assertEqual((r["mode"], r["protocol"], r["model"], r["provider"], r["pool"]),
                             ("systemone", "systemone", "nemotron-3.5-decision-8b", "systemone",
                              "Dedicated Decision Server"))
            with patch("igniterail.router._call_systemone",
                       return_value=("frontend_engineer", 0.9, 5.0)) as caller:
                res = route_task(cfg, "Fix a crash",
                                 when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc))
            self.assertEqual(res["router"]["source"], "decision_model")
            caller.assert_called_once()

            for partial_mode, ep in (("openai", LOCAL_ENDPOINT),
                                     ("systemone", "http://127.0.0.1:8085/v1/systemone")):
                with self.subTest(partial_mode=partial_mode):
                    overlay.write_text(json.dumps({"decision_model": {"router": {
                        "enabled": True, "mode": partial_mode, "endpoint": ep,
                    }}}), encoding="utf-8")
                    loaded = load_config(KIT_ROOT / "manifest.json", overlay)
                    self.assertEqual(loaded["decision_model"]["router"]["protocol"], partial_mode)
                    target = f"igniterail.router._call_{partial_mode}"
                    with patch(target, return_value=("frontend_engineer", 0.9, 5.0)) as mcaller:
                        res = route_task(loaded, "Fix a crash",
                                         when=datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc))
                    self.assertEqual(res["router"]["source"], "decision_model")
                    mcaller.assert_called_once()

            overlay.write_text(json.dumps({"decision_model": {"router": {
                "enabled": True, "mode": "openai", "protocol": "systemone", "endpoint": CLOUD_ENDPOINT,
            }}}), encoding="utf-8")
            conflict = load_config(KIT_ROOT / "manifest.json", overlay)
            self.assertEqual(conflict["decision_model"]["router"]["mode"], "openai")
            self.assertEqual(conflict["decision_model"]["router"]["protocol"], "systemone")
            self.assertEqual(route_task(conflict, "Fix a crash")["router"]["source"], "deterministic")


if __name__ == "__main__":
    unittest.main()
