"""Exercise Polar activation and receipt handling without a network or real keys."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError

from igniterail import __version__, license
from igniterail.cli import main
from igniterail.config import ConfigError

KEY = "TEST-license-1234"
ORG = "test_org-1234"
ACTIVATION = "activation-1234"


class LicenseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(license, "POLAR_ENABLED", True))
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "nested" / "license.json"
        env = patch.dict(os.environ, {"IGNITERAIL_LICENSE_FILE": str(self.path),
                                      "IGNITERAIL_POLAR_ORG_ID": ORG,
                                      "IGNITERAIL_LOCAL_CONFIG": str(self.root / "rail.json"),
                                      "IGNITESTACK_LOCAL_CONFIG": str(self.root / "stack.json"),
                                      "IGNITEKIT_LOCAL_CONFIG": str(self.root / "kit.json")})
        env.start()
        self.addCleanup(env.stop)
        self.grant = {
            "id": ACTIVATION,
            "license_key": {"status": "granted", "id": "license-id", "benefit_id": "benefit-id",
                            "expires_at": None, "limit_activations": 3},
        }

    def activate(self, **kwargs):
        kwargs.setdefault("_poster", Mock(return_value=self.grant))
        return license.activate_license(KEY, **kwargs)

    def receipt(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write_receipt(self, **changes):
        self.path.write_text(json.dumps({**self.receipt(), **changes}), encoding="utf-8")

    def assert_safe(self, value):
        self.assertNotIn(KEY, str(value))

    def test_activation_writes_full_receipt_and_returns_masked_summary(self):
        poster = Mock(return_value=self.grant)
        with patch.object(license.socket, "gethostname", return_value="test-host"):
            summary = self.activate(sandbox=True, _poster=poster)
        poster.assert_called_once_with(f"{license.POLAR_SANDBOX_API_BASE}/activate", {
            "key": KEY, "organization_id": ORG, "label": "test-host",
            "meta": {"product": "igniterail", "version": __version__},
        })
        receipt = self.receipt()
        self.assertEqual(receipt, {
            "schema_version": 1, "provider": "polar", "tier": "pro", "status": "granted",
            "offline_forever": True, "key": KEY, "display_key": "TEST****1234",
            "organization_id": ORG, "license_key_id": "license-id", "benefit_id": "benefit-id",
            "activation_id": ACTIVATION, "label": "test-host",
            "activated_at": summary["activated_at"], "last_validated_at": summary["activated_at"],
            "expires_at": None, "limit_activations": 3,
        })
        self.assertEqual(summary["display_key"], "TEST****1234")
        self.assertEqual(Path(summary["license_file"]), self.path)
        self.assertTrue(summary["active"])
        self.assert_safe(summary)

    def test_organization_precedence_and_missing_org(self):
        poster = Mock(return_value=self.grant)
        config = {"license": {"polar_org_id": "configured-org"}}
        for options, org in (({"org_id": "explicit-org"}, "explicit-org"), ({}, ORG)):
            self.activate(config=config, _poster=poster, **options)
            self.assertEqual(poster.call_args.args[1]["organization_id"], org)
        with patch.dict(os.environ, {"IGNITERAIL_POLAR_ORG_ID": ""}):
            self.activate(config=config, _poster=poster)
            self.assertEqual(poster.call_args.args[1]["organization_id"], "configured-org")
            with self.assertRaisesRegex(ConfigError, "IGNITERAIL_POLAR_ORG_ID.*--org-id"):
                self.activate(_poster=poster)

    def test_explicit_path_overrides_env_and_default(self):
        chosen = self.root / "chosen.json"
        self.activate(license_file=chosen)
        self.assertTrue(chosen.is_file())
        self.assertFalse(self.path.exists())
        self.assertEqual(license.license_path(), self.path)
        with patch.dict(os.environ, {"IGNITERAIL_LICENSE_FILE": ""}):
            self.assertEqual(license.license_path(), Path.home() / ".igniterail" / "license.json")

    def test_invalid_key_org_and_base_stop_before_network(self):
        poster = Mock()
        for key in ("", "x" * 7, "x" * 201, "contains a space", "with-tab\t", "nonascii-\u00e9", "bad\x7f-key"):
            with self.subTest(key=key), self.assertRaises(ConfigError):
                license.activate_license(key, _poster=poster)
        for org in ("", "short", "bad/org-id", "x" * 65):
            with self.subTest(org=org), self.assertRaises(ConfigError) as error:
                self.activate(org_id=org, _poster=poster)
            self.assert_safe(error.exception)
        for base in ("http://polar.sh", "https://", "https://polar.sh\n",
                     "https://host name", "https://polar.sh:bad", "https://user@polar.sh"):
            with self.subTest(base=base), patch.object(license, "POLAR_API_BASE", base):
                with self.assertRaisesRegex(ConfigError, "HTTPS"):
                    self.activate(_poster=poster)
        poster.assert_not_called()

    def test_http_and_transport_errors_hide_key_and_preserve_receipt(self):
        self.activate()
        saved = self.path.read_bytes()
        responses = (
            (HTTPError(f"https://example.test/{KEY}", 403, KEY, {}, None), "denied"),
            (HTTPError(f"https://example.test/{KEY}", 404, KEY, {}, None), "eligible"),
            (HTTPError(f"https://example.test/{KEY}", 422, KEY, {}, None), "rejected"),
            (http.client.BadStatusLine(KEY), "Unable to reach"),
            (OSError(KEY), "Unable to reach"),
            (ValueError(KEY), "invalid license data"),
        )
        for failure, message in responses:
            with self.subTest(message=message), self.assertRaisesRegex(ConfigError, message) as error:
                self.activate(_poster=Mock(side_effect=failure))
            self.assert_safe(error.exception)
            self.assertEqual(saved, self.path.read_bytes())

    def test_production_poster_bounds_response_and_rejects_malformed_json(self):
        for raw in (b'[]', b'{broken', b'{"x":"\xff"}', b'{"number":NaN}',
                    b'{"number":1e999}', b'{"x":1,"x":2}', b" " * (license.MAX_BYTES + 1)):
            with self.subTest(sample=raw[:30]):
                opener = MagicMock()
                response = opener.open.return_value.__enter__.return_value
                response.read.return_value = raw
                with patch.object(license.urllib.request, "build_opener", return_value=opener):
                    with self.assertRaisesRegex(ConfigError, "invalid license data") as error:
                        license.activate_license(KEY)
                request = opener.open.call_args.args[0]
                self.assertEqual(request.full_url, f"{license.POLAR_API_BASE}/activate")
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(json.loads(request.data)["key"], KEY)
                self.assertEqual(opener.open.call_args.kwargs["timeout"], 15.0)
                response.read.assert_called_once_with(65537)
                self.assert_safe(error.exception)
        self.assertFalse(self.path.exists())

    def test_malformed_or_revoked_activation_leaves_no_receipt(self):
        for data in (None, [], {"id": " "}, {"id": ACTIVATION, "license_key": []},
                     {"id": ACTIVATION, "license_key": {"status": "revoked"}},
                     {"id": ACTIVATION, "license_key": {"status": "granted", "expires_at": KEY}}):
            with self.subTest(data=data), self.assertRaises(ConfigError) as error:
                self.activate(_poster=Mock(return_value=data))
            self.assert_safe(error.exception)
            self.assertFalse(self.path.exists())

    def test_licensing_output_redacts_echoes_from_metadata(self):
        self.grant["id"] = f"id-{KEY}"
        self.path = self.root / f"{KEY}.json"
        result = self.activate(label=KEY, license_file=self.path)
        self.assert_safe(result)
        self.assert_safe(license.license_status(license_file=self.path))
        self.assert_safe(license.deactivate_license(license_file=self.path, local_only=True))
        self.assertNotEqual(license.mask_key("12345678"), "12345678")
        self.assertEqual(license.mask_key("123"), "****")

    def test_status_is_offline_and_expiry_only_stops_updates(self):
        poster = Mock()
        self.assertEqual(license.license_status(_poster=poster), {
            "ok": True, "active": False, "tier": "free", "offline_forever": True,
            "reason": "Free tier active (no Pro license installed).",
        })
        license.license_status(online=True, _poster=poster)
        self.activate()
        for expiry, updates in ((None, True), ((datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), True),
                                ("2001-01-01T00:00:00Z", False)):
            with self.subTest(expiry=expiry):
                self.write_receipt(expires_at=expiry, display_key=KEY)
                result = license.license_status(_poster=poster)
                self.assertTrue(result["active"])
                self.assertTrue(result["offline_forever"])
                self.assertEqual(result["updates_active"], updates)
                self.assert_safe(result)
        poster.assert_not_called()

    def test_receipt_parser_accepts_minimal_legacy_grant(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"status": "granted", "key": KEY, "activation_id": ACTIVATION,
                                         "organization_id": ORG}), encoding="utf-8")
        self.assertTrue(license.license_status()["active"])

    def test_corrupt_and_revoked_receipts_fail_closed(self):
        self.activate()
        good = self.receipt()
        raw_cases = [b'{broken', b'[]', b'\xff', b' ' * (license.MAX_BYTES + 1),
                     ('{"' + KEY + '":1,"' + KEY + '":2}').encode()]
        raw_cases.extend(json.dumps({**good, **change}).encode() for change in (
            {"activation_id": ""}, {"organization_id": None}, {"key": ""},
            {"expires_at": "2026-12-28"}, {"schema_version": True}, {"label": [KEY]},
            {"status": "revoked"},
        ))
        poster = Mock()
        for raw in raw_cases:
            self.path.write_bytes(raw)
            with self.subTest(sample=raw[:20]), self.assertRaises(ConfigError) as error:
                license.license_status(online=True, _poster=poster)
            self.assert_safe(error.exception)
        poster.assert_not_called()

    def test_online_validation_updates_receipt(self):
        self.activate()
        self.write_receipt(last_validated_at="before")
        expiry = "2001-01-01T00:00:00Z"
        poster = Mock(return_value={"status": "granted", "expires_at": expiry})
        result = license.license_status(online=True, _poster=poster)
        poster.assert_called_once_with(f"{license.POLAR_API_BASE}/validate", {
            "key": KEY, "organization_id": ORG, "activation_id": ACTIVATION,
        })
        self.assertTrue(result["online_checked"])
        self.assertTrue(result["active"])
        self.assertFalse(result["updates_active"])
        self.assertEqual(self.receipt()["expires_at"], expiry)
        self.assertNotEqual(self.receipt()["last_validated_at"], "before")
        self.assert_safe(result)

    def test_online_network_failure_preserves_local_receipt(self):
        self.activate()
        saved = self.path.read_bytes()
        poster = Mock(side_effect=OSError(KEY))
        result = license.license_status(online=True, sandbox=True, _poster=poster)
        self.assertEqual(poster.call_args.args[0], f"{license.POLAR_SANDBOX_API_BASE}/validate")
        self.assertFalse(result["online_checked"])
        self.assertIn("Unable to reach", result["online_note"])
        self.assertTrue(result["active"])
        self.assertEqual(self.path.read_bytes(), saved)
        self.assert_safe(result)

    def test_online_revoked_response_persists_and_fails_closed(self):
        self.activate()
        with self.assertRaisesRegex(ConfigError, "no longer granted"):
            license.license_status(online=True, _poster=Mock(return_value={"status": "revoked"}))
        self.assertEqual(self.receipt()["status"], "revoked")
        with self.assertRaises(ConfigError):
            license.license_status()

    def test_remote_deactivation_handles_204_no_body(self):
        self.activate()
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.status = 204
        with patch.object(license.urllib.request, "build_opener", return_value=opener):
            result = license.deactivate_license()
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, f"{license.POLAR_API_BASE}/deactivate")
        self.assertEqual(json.loads(request.data),
                         {"key": KEY, "organization_id": ORG, "activation_id": ACTIVATION})
        response.read.assert_not_called()
        self.assertTrue(result["deactivated"])
        self.assertFalse(result["local_only"])
        self.assertFalse(self.path.exists())
        self.assert_safe(result)

    def test_remote_failure_leaves_receipt_and_local_only_skips_network(self):
        self.activate()
        original = self.path.read_bytes()
        with self.assertRaises(ConfigError):
            license.deactivate_license(_poster=Mock(side_effect=OSError(KEY)))
        self.assertEqual(self.path.read_bytes(), original)
        poster = Mock()
        self.assertTrue(license.deactivate_license(local_only=True, _poster=poster)["local_only"])
        self.assertFalse(self.path.exists())
        poster.assert_not_called()
        with self.assertRaisesRegex(ConfigError, "No local license"):
            license.deactivate_license(local_only=True)

    def test_path_rejects_directory_and_link_or_reparse_components(self):
        poster = Mock()
        self.path.mkdir(parents=True)
        with self.assertRaisesRegex(ConfigError, "regular file"):
            self.activate(_poster=poster)
        self.path.rmdir()
        for path in (self.path, self.path.parent):
            with self.subTest(path=path):
                with patch.object(license, "_is_link_or_reparse", side_effect=lambda item: item == path):
                    with self.assertRaisesRegex(ConfigError, "links, junctions"):
                        self.activate(_poster=poster)
                    with self.assertRaises(ConfigError):
                        license.license_status()
        poster.assert_not_called()

    def test_adapter_detects_windows_reparse_points_and_symlinks(self):
        with patch.object(license.os, "lstat", return_value=SimpleNamespace(
                st_file_attributes=0x400, st_mode=0)):
            self.assertTrue(license._is_link_or_reparse(self.path))
        with patch.object(Path, "is_symlink", return_value=True):
            self.assertTrue(license._is_link_or_reparse(self.path))

    def test_atomic_write_cleans_up_failed_replacement(self):
        self.activate()
        saved = self.path.read_bytes()
        with patch.object(Path, "replace", side_effect=OSError(KEY)):
            with self.assertRaisesRegex(ConfigError, "Could not write") as error:
                self.activate(label="next")
        self.assert_safe(error.exception)
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def run_cli(self, *argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(argv)
        self.assert_safe(stdout.getvalue() + stderr.getvalue())
        self.assertFalse(stderr.getvalue())
        return code, json.loads(stdout.getvalue())

    def test_cli_status_activate_and_deactivate_outputs(self):
        code, result = self.run_cli("license", "status", "--json")
        self.assertEqual((code, result["tier"]), (0, "free"))
        with patch.object(license, "_post_json", return_value=self.grant):
            code, result = self.run_cli("activate", KEY, "--org-id", ORG, "--label", "my-device",
                                        "--license-file", str(self.path), "--sandbox", "--json")
        self.assertEqual((code, result["label"]), (0, "my-device"))
        with patch.object(license, "_post_json", return_value={"status": "granted"}):
            code, result = self.run_cli("license", "status", "--online", "--json")
        self.assertEqual((code, result["online_checked"]), (0, True))
        code, result = self.run_cli("license", "deactivate", "--local-only", "--json")
        self.assertEqual((code, result["deactivated"]), (0, True))
        code, result = self.run_cli("license", "deactivate", "--json")
        self.assertEqual((code, result["code"]), (2, "command_error"))
        with patch.object(license, "_post_json", side_effect=OSError(KEY)):
            code, result = self.run_cli("activate", KEY, "--json")
        self.assertEqual((code, result["ok"]), (2, False))


class FreeLicenseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(license, "POLAR_ENABLED", False))
        self.enterContext(patch.dict(os.environ, {"IGNITERAIL_ENABLE_POLAR": ""}))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "license.json"
        self.poster = Mock()

    def test_online_status_is_free_without_receipt_access(self):
        with patch.object(license, "_target") as target:
            result = license.license_status(online=True, _poster=self.poster)
        self.assertEqual(result, {
            "ok": True, "active": True, "tier": "free", "polar_enabled": False,
            "all_features_unlocked": True, "offline_forever": True,
            "reason": "IgniteRail is 100% free with all features unlocked (Polar licensing disabled).",
        })
        target.assert_not_called()
        self.poster.assert_not_called()

    def test_activation_is_disabled_and_cli_hides_key(self):
        with self.assertRaisesRegex(ConfigError, "currently disabled"):
            license.activate_license(KEY, license_file=self.path, _poster=self.poster)
        output = io.StringIO()
        with patch("igniterail.cli.load_config", return_value={}), redirect_stdout(output):
            with patch.object(license, "_post_json") as post:
                code = main(["activate", KEY, "--license-file", str(self.path), "--json"])
        self.assertEqual(code, 2)
        self.assertIn("currently disabled", json.loads(output.getvalue())["reason"])
        self.assertNotIn(KEY, output.getvalue())
        self.assertFalse(self.path.exists())
        self.poster.assert_not_called()
        post.assert_not_called()

    def test_deactivation_requires_local_only(self):
        license.activate_license(KEY, org_id=ORG, license_file=self.path,
                                 config={"license": {"polar_enabled": True}},
                                 _poster=Mock(return_value={
                                     "id": ACTIVATION, "license_key": {"status": "granted"},
                                 }))
        with self.assertRaisesRegex(ConfigError, "--local-only"):
            license.deactivate_license(license_file=self.path, _poster=self.poster)
        self.assertTrue(self.path.is_file())
        result = license.deactivate_license(license_file=self.path, local_only=True, _poster=self.poster)
        self.assertTrue(result["deactivated"])
        self.assertFalse(self.path.exists())
        self.poster.assert_not_called()

    def test_polar_opt_in_requires_exact_values(self):
        with patch.dict(os.environ, {"IGNITERAIL_ENABLE_POLAR": " 1 "}):
            self.assertTrue(license.is_polar_enabled())
        for value in ("true", "0"):
            with self.subTest(environment=value), patch.dict(os.environ, {"IGNITERAIL_ENABLE_POLAR": value}):
                self.assertFalse(license.is_polar_enabled())
        self.assertTrue(license.is_polar_enabled({"license": {"polar_enabled": True}}))
        for section in ({"polar_enabled": "true"}, {"polar_enabled": 0}, {"polar_enabled": 1}, True):
            with self.subTest(section=section):
                self.assertFalse(license.is_polar_enabled({"license": section}))

    def test_public_help_hides_licensing_commands(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as result:
            main(["--help"])
        self.assertEqual(result.exception.code, 0)
        for term in ("Polar", "activate", "license"):
            self.assertNotIn(term, output.getvalue())
