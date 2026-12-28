"""Activate Polar licenses and report local Pro access independently of the network."""

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import socket
from tempfile import NamedTemporaryFile
import urllib.error
from urllib.parse import urlsplit
import urllib.request

from . import __version__
from .adapters import _is_link_or_reparse
from .config import ConfigError, _reject_constant, _unique_object

POLAR_API_BASE = "https://api.polar.sh/v1/customer-portal/license-keys"
POLAR_SANDBOX_API_BASE = "https://sandbox-api.polar.sh/v1/customer-portal/license-keys"
POLAR_ORG_ID = ""
POLAR_ENABLED = False
MAX_BYTES = 65536
TIMEOUT = 15.0


class _PolarRequestError(ConfigError):
    """Polar did not return a usable response."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def is_polar_enabled(config=None):
    if POLAR_ENABLED is True or os.environ.get("IGNITERAIL_ENABLE_POLAR", "").strip() == "1":
        return True
    license_config = (config or {}).get("license")
    return isinstance(license_config, dict) and license_config.get("polar_enabled") is True


def license_path(path=None):
    if path is None:
        path = os.environ.get("IGNITERAIL_LICENSE_FILE") or "~/.igniterail/license.json"
    return Path(path).expanduser()


def mask_key(key):
    if not isinstance(key, str) or len(key) < 8:
        return "****"
    return key[:min(4, len(key) - 5)] + "****" + key[-4:]


def _validate_key(key):
    if not isinstance(key, str) or re.fullmatch(r"[!-~]{8,200}", key) is None:
        raise ConfigError("License key must have 8–200 printable ASCII characters without spaces.")


def _validate_org(org_id):
    if not org_id:
        raise ConfigError("Set IGNITERAIL_POLAR_ORG_ID or pass --org-id to activate with Polar.")
    if not isinstance(org_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{8,64}", org_id) is None:
        raise ConfigError("Invalid Polar organization ID.")


def _check_path(path):
    try:
        for component in (*reversed(path.parents), path):
            if (component.is_reserved() or ":" in component.name or "\x00" in component.name
                    or _is_link_or_reparse(component)):
                raise ConfigError("License path must not traverse links, junctions or device paths.")
            if component != path and component.exists() and not component.is_dir():
                raise ConfigError("License receipt needs a directory for its parent path.")
        if path.exists() and not path.is_file():
            raise ConfigError("License path must be a regular file.")
    except OSError:
        raise ConfigError("Could not inspect the license path.") from None


def _target(path):
    try:
        target = license_path(path).absolute()
    except (ValueError, TypeError, OSError, RuntimeError):
        raise ConfigError("Invalid license file path.") from None
    _check_path(target)
    return target


def _json_object(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("JSON exceeds the size limit")
    data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant,
                      object_pairs_hook=_unique_object)
    if not isinstance(data, dict):
        raise ValueError("Expected an object")
    # This also rejects overflowing JSON numbers such as 1e999.
    json.dumps(data, allow_nan=False)
    return data


def _post_json(url, payload):
    req = urllib.request.Request(
        url, data=json.dumps(payload, allow_nan=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "Polar-Version": "2026-10"},
        method="POST",
    )
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=TIMEOUT) as response:
        if response.status == 204 and url.endswith("/deactivate"):
            return None
        return _json_object(response.read(MAX_BYTES + 1))


def _request(action, payload, sandbox, poster):
    base = POLAR_SANDBOX_API_BASE if sandbox else POLAR_API_BASE
    try:
        parsed = urlsplit(base)
        valid_base = (base.startswith("https://") and parsed.hostname and parsed.username is None
                      and parsed.port != 0 and not parsed.query and not parsed.fragment
                      and re.fullmatch(r"[\x21-\x7e]+", base) and "\\" not in base)
    except ValueError:
        valid_base = False
    if not valid_base:
        raise ConfigError("Invalid Polar API base URL. HTTPS is required.")
    try:
        return (poster or _post_json)(f"{base.rstrip('/')}/{action}", payload)
    except urllib.error.HTTPError as exc:
        message = {
            403: "Polar denied the request. Check the license and its activation limit.",
            404: "Polar could not find an eligible license or activation.",
            422: "Polar rejected the license request. Check the organization ID and activation details.",
        }.get(exc.code, "Polar returned an unexpected HTTP error.")
        raise _PolarRequestError(message) from None
    except (http.client.HTTPException, OSError):
        raise _PolarRequestError("Unable to reach Polar. Try again when connected.") from None
    except (ValueError, RecursionError):
        raise _PolarRequestError("Polar returned invalid license data.") from None


def _expires(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            expiry = datetime.fromisoformat(value)
            if expiry.utcoffset() is not None:
                return expiry
        except (ValueError, OverflowError):
            pass
    raise ConfigError("Invalid license expiration timestamp.")


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _read_receipt(path):
    try:
        with path.open("rb") as stream:
            receipt = _json_object(stream.read(MAX_BYTES + 1))
        _validate_key(receipt.get("key"))
        _validate_org(receipt.get("organization_id"))
        if (type(receipt.get("schema_version", 1)) is not int
                or receipt.get("schema_version", 1) != 1
                or receipt.get("provider", "polar") != "polar"
                or not _nonblank(receipt.get("activation_id"))
                or not _nonblank(receipt.get("status"))
                or any(receipt.get(field) is not None and not isinstance(receipt[field], str)
                       for field in ("label", "activated_at"))):
            raise ValueError("Invalid receipt fields")
        _expires(receipt.get("expires_at"))
        return receipt
    except FileNotFoundError:
        return None
    except (ValueError, OSError, RecursionError):
        raise ConfigError("Invalid or unreadable local license receipt.") from None


def _write_receipt(path, receipt):
    temporary = None
    try:
        data = (json.dumps(receipt, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(data) > MAX_BYTES:
            raise ConfigError("License receipt exceeds the size limit.")
        _check_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_path(path)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        _check_path(path)
        temporary.replace(path)
    except ConfigError:
        raise
    except (ValueError, OSError):
        raise ConfigError("Could not write the local license receipt.") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _redact(summary, key):
    # Polar metadata and user-supplied labels or paths can contain the key.
    placeholder = "****" if key in "[redacted]" else "[redacted]"
    return {field: placeholder if isinstance(value, str) and key in value else value
            for field, value in summary.items()}


def _summary(receipt, path):
    return _redact({
        "ok": True, "active": True, "tier": "pro", "offline_forever": True,
        "display_key": mask_key(receipt["key"]), "activation_id": receipt["activation_id"],
        "label": receipt.get("label"), "activated_at": receipt.get("activated_at"),
        "expires_at": receipt.get("expires_at"), "license_file": str(path),
    }, receipt["key"])


def _remote_payload(receipt):
    return {field: receipt[field] for field in ("key", "organization_id", "activation_id")}


def _now():
    return datetime.now(timezone.utc).isoformat()


def activate_license(key, *, org_id=None, label=None, license_file=None, sandbox=False,
                     config=None, _poster=None):
    if not is_polar_enabled(config):
        raise ConfigError("Polar licensing is currently disabled — IgniteRail is 100% free with all features unlocked.")
    _validate_key(key)
    license_config = (config or {}).get("license")
    configured_org = license_config.get("polar_org_id") if isinstance(license_config, dict) else None
    if org_id is None:
        org_id = os.environ.get("IGNITERAIL_POLAR_ORG_ID") or configured_org or POLAR_ORG_ID
    _validate_org(org_id)
    path = _target(license_file)
    label = label or socket.gethostname()
    if not isinstance(label, str):
        raise ConfigError("License activation label must be text.")
    data = _request("activate", {
        "key": key, "organization_id": org_id, "label": label,
        "meta": {"product": "igniterail", "version": __version__},
    }, sandbox, _poster)
    if not isinstance(data, dict) or not _nonblank(data.get("id")):
        raise ConfigError("Polar did not return an activation ID.")
    license_key = data.get("license_key")
    if not isinstance(license_key, dict) or license_key.get("status") != "granted":
        raise ConfigError("Polar did not grant this license.")
    expires_at = license_key.get("expires_at")
    _expires(expires_at)
    now = _now()
    receipt = {
        "schema_version": 1, "provider": "polar", "tier": "pro", "status": "granted",
        "offline_forever": True, "key": key, "display_key": mask_key(key),
        "organization_id": org_id, "license_key_id": license_key.get("id"),
        "benefit_id": license_key.get("benefit_id"), "activation_id": data["id"],
        "label": label, "activated_at": now, "last_validated_at": now,
        "expires_at": expires_at, "limit_activations": license_key.get("limit_activations"),
    }
    _write_receipt(path, receipt)
    return _summary(receipt, path)


def license_status(*, license_file=None, online=False, sandbox=False, config=None, _poster=None):
    if not is_polar_enabled(config):
        return {
            "ok": True, "active": True, "tier": "free", "polar_enabled": False,
            "all_features_unlocked": True, "offline_forever": True,
            "reason": "IgniteRail is 100% free with all features unlocked (Polar licensing disabled).",
        }
    path = _target(license_file)
    receipt = _read_receipt(path)
    if receipt is None:
        return {"ok": True, "active": False, "tier": "free", "offline_forever": True,
                "reason": "Free tier active (no Pro license installed)."}
    if receipt["status"] != "granted":
        raise ConfigError("Local license receipt is not granted.")
    online_result = {}
    if online:
        try:
            data = _request("validate", _remote_payload(receipt), sandbox, _poster)
            if not isinstance(data, dict) or data.get("status") not in ("granted", "revoked", "disabled"):
                raise _PolarRequestError("Polar returned an invalid license status.")
            expires_at = data.get("expires_at", receipt.get("expires_at"))
            try:
                _expires(expires_at)
            except ConfigError:
                raise _PolarRequestError("Polar returned an invalid license expiration.") from None
        except _PolarRequestError as exc:
            online_result = {"online_checked": False, "online_note": str(exc)}
        else:
            receipt.update(last_validated_at=_now(), status=data["status"], expires_at=expires_at)
            _write_receipt(path, receipt)
            if receipt["status"] != "granted":
                raise ConfigError("Polar reported that the license is no longer granted.")
            online_result = {"online_checked": True}
    expiry = _expires(receipt.get("expires_at"))
    return {**_summary(receipt, path), **online_result,
            "updates_active": expiry is None or expiry > datetime.now(timezone.utc)}


def deactivate_license(*, license_file=None, local_only=False, sandbox=False, config=None, _poster=None):
    if not is_polar_enabled(config) and not local_only:
        raise ConfigError("Polar licensing is currently disabled. Pass --local-only to remove a leftover local receipt.")
    path = _target(license_file)
    receipt = _read_receipt(path)
    if receipt is None:
        raise ConfigError("No local license receipt to deactivate.")
    if not local_only:
        _request("deactivate", _remote_payload(receipt), sandbox, _poster)
    try:
        _check_path(path)
        path.unlink(missing_ok=True)
    except OSError:
        raise ConfigError("Could not remove the local license receipt.") from None
    return _redact({
        "ok": True, "deactivated": True, "local_only": local_only,
        "display_key": mask_key(receipt["key"]), "activation_id": receipt["activation_id"],
    }, receipt["key"])
