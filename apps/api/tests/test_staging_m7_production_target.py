"""Tests for the explicit production-target opt-in (2026-12-13).

ADR-003 was revised: the owner uses the existing production project
directly (no third Supabase project), so the production-sensitive guard
became an **explicit opt-in** (``allow_production=True`` / the CLI's
``--production`` flag) rather than an absolute. The default path still
denies production.

These tests pin that behaviour:
- the default still refuses the production project (no regression);
- the opt-in allows production but **keeps every other check** —
  ``APP_ENV=local``, URL/key pairing, and a genuine service-role key;
- the opt-in is never inferred: it must be requested by the caller;
- new-style opaque keys (``sb_secret_…``, no ``ref`` claim) are paired
  by asking the target project itself, and a foreign key is rejected.

No network: the pairing probe is exercised through a stubbed ``httpx``.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from ingestion.staging import adapter as adapter_mod
from ingestion.staging.adapter import (
    PRODUCTION_SENSITIVE_REF,
    StagingTargetError,
    SupabaseStagingAdapter,
    decode_jwt_ref,
    is_legacy_jwt_key,
    probe_key_project_pairing,
    validate_staging_target,
)

STAGING_REF = "abcdefghijklmnopqrst"
PROD_URL = f"https://{PRODUCTION_SENSITIVE_REF}.supabase.co"
STAGING_URL = f"https://{STAGING_REF}.supabase.co"


def _jwt(payload: dict[str, Any]) -> str:
    def seg(obj: dict[str, Any]) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{seg({'alg': 'HS256', 'typ': 'JWT'})}.{seg(payload)}.fakesig"


def _service_jwt(ref: str) -> str:
    return _jwt({"ref": ref, "role": "service_role", "iat": 0, "exp": 4102444800})


class _FakeClient:
    """Client stub — construction must never reach the network."""

    def table(self, *_a, **_k):  # pragma: no cover - must not be called
        raise AssertionError("network access in test")


# -- the default is unchanged: production is still denied ---------------------
def test_production_denied_by_default():
    with pytest.raises(StagingTargetError) as exc:
        validate_staging_target(
            url=PROD_URL,
            service_role_key=_service_jwt(PRODUCTION_SENSITIVE_REF),
            app_env="local",
        )
    assert PRODUCTION_SENSITIVE_REF in str(exc.value)


def test_production_still_denied_without_opt_in_at_construction():
    with pytest.raises(StagingTargetError):
        SupabaseStagingAdapter(
            _FakeClient(),
            supabase_url=PROD_URL,
            service_role_key=_service_jwt(PRODUCTION_SENSITIVE_REF),
        )


# -- the opt-in allows production but keeps every other check ----------------
def test_production_allowed_with_explicit_opt_in():
    ref = validate_staging_target(
        url=PROD_URL,
        service_role_key=_service_jwt(PRODUCTION_SENSITIVE_REF),
        app_env="local",
        allow_production=True,
    )
    assert ref == PRODUCTION_SENSITIVE_REF


def test_opt_in_still_requires_local_app_env():
    with pytest.raises(StagingTargetError) as exc:
        validate_staging_target(
            url=PROD_URL,
            service_role_key=_service_jwt(PRODUCTION_SENSITIVE_REF),
            app_env="production",
            allow_production=True,
        )
    assert "APP_ENV" in str(exc.value)


def test_opt_in_still_rejects_a_key_from_another_project():
    """Production opt-in must not become a blanket bypass."""
    with pytest.raises(StagingTargetError) as exc:
        validate_staging_target(
            url=PROD_URL,
            service_role_key=_service_jwt(STAGING_REF),
            app_env="local",
            allow_production=True,
        )
    assert "mismatch" in str(exc.value)


def test_opt_in_still_requires_a_key():
    with pytest.raises(StagingTargetError):
        validate_staging_target(
            url=PROD_URL,
            service_role_key="",
            app_env="local",
            allow_production=True,
        )


# -- opaque (new-style) keys ---------------------------------------------------
def test_opaque_key_is_not_treated_as_a_jwt():
    assert is_legacy_jwt_key(_service_jwt(STAGING_REF)) is True
    assert is_legacy_jwt_key("sb_secret_abc") is False
    assert is_legacy_jwt_key("sb_publishable_abc") is False


def test_opaque_key_uses_the_live_probe_not_local_decoding():
    """An opaque key has no ref claim, so pairing is proved by the target."""
    calls: list[dict[str, str]] = []

    class _Resp:
        status_code = 200

    def _fake_get(url, headers=None, timeout=None):
        calls.append({"url": url, **(headers or {})})
        return _Resp()

    monkey = pytest.MonkeyPatch()
    monkey.setattr(httpx, "get", _fake_get)
    try:
        ref = validate_staging_target(
            url=PROD_URL,
            service_role_key="sb_secret_validkey",
            app_env="local",
            allow_production=True,
        )
    finally:
        monkey.undo()
    assert ref == PRODUCTION_SENSITIVE_REF
    assert calls, "the target project must be asked to prove the pairing"
    # The key must be sent to the named target, not somewhere else.
    assert calls[0]["url"].startswith(PROD_URL)


def test_opaque_key_from_a_foreign_project_is_rejected(monkeypatch):
    class _Resp:
        status_code = 401

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, headers=None, timeout=None: _Resp(),
        raising=False,
    )
    with pytest.raises(StagingTargetError) as exc:
        probe_key_project_pairing(PROD_URL, "sb_secret_foreignkey")
    assert "rejected by the target project" in str(exc.value)


def test_opaque_key_probe_does_not_leak_the_key(monkeypatch):
    """A failed probe must not echo the credential into the error."""
    class _Resp:
        status_code = 401

    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, headers=None, timeout=None: _Resp(),
        raising=False,
    )
    with pytest.raises(StagingTargetError) as exc:
        probe_key_project_pairing(PROD_URL, "sb_secret_SUPERSECRETVALUE")
    assert "SUPERSECRETVALUE" not in str(exc.value)


def test_malformed_jwt_still_rejected():
    for bad in ("", "not-a-jwt", "a.b"):
        with pytest.raises(StagingTargetError):
            decode_jwt_ref(bad)
