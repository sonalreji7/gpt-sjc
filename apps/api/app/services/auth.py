"""Admin authentication — server-side verification, never frontend-trusted.

Two accepted credentials on `Authorization: Bearer …` for admin routes:

1. ``ADMIN_API_TOKEN`` — shared secret for server-to-server / CLI use
   (constant-time comparison).
2. A **Supabase Auth user access token** (JWT) issued to an admin who
   signed in via the dashboard. Verified here, server-side, by asking
   Supabase Auth (`get_user`) — the token is never trusted on sight, and
   no JWT secret handling is needed in this codebase.

Behaviour (fail-closed):
- Production + neither credential configured → 503.
- Local + no token configured + no Supabase configured → open with a
  warning (local dev convenience only).
- Any presented credential that fails verification → 401.

The service-role key is used only inside the Supabase client constructor
here (server-side); it never leaves this process.
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from threading import Lock
from typing import Any

from app.core.config import Settings

logger = logging.getLogger(__name__)

_client_cache: dict[tuple[str, str, int], Any] = {}
_client_lock = Lock()


@dataclass(frozen=True)
class AdminIdentity:
    """Who authorized an admin action (recorded in audit trails)."""

    kind: str  # "api_token" | "supabase_user"
    identifier: str  # "api-token" | user email / id


def _get_supabase_client(url: str, service_role_key: str) -> Any:
    """Reuse one Supabase client per (url, key, factory) instead of per request."""
    from supabase import create_client

    cache_key = (url, service_role_key, id(create_client))
    with _client_lock:
        client = _client_cache.get(cache_key)
        if client is None:
            client = create_client(url, service_role_key)
            _client_cache[cache_key] = client
        return client


def _is_authorized_admin_user(settings: Settings, user: Any) -> bool:
    """Enforce optional allowlist / admin role claim on Supabase users."""
    email = (getattr(user, "email", None) or "").strip().lower()
    allowlist = settings.admin_email_allowlist_set
    app_meta = getattr(user, "app_metadata", None) or {}
    role = app_meta.get("role") if isinstance(app_meta, dict) else None
    is_role_admin = role == "admin"

    if allowlist:
        return email in allowlist or is_role_admin
    if settings.admin_require_role:
        return is_role_admin
    return True


def _supabase_admin_user(settings: Settings, access_token: str) -> AdminIdentity | None:
    """Verify a Supabase user JWT against Supabase Auth. None if invalid/unauthorized."""
    if not (settings.supabase_url and settings.supabase_service_role_key):
        return None
    try:
        client = _get_supabase_client(
            settings.supabase_url, settings.supabase_service_role_key
        )
        response = client.auth.get_user(access_token)
        user = response.user if response is not None else None
    except Exception as exc:  # noqa: BLE001 - any auth failure == invalid token
        logger.info("Supabase admin token verification failed: %s", type(exc).__name__)
        return None
    if user is None:
        return None
    if not _is_authorized_admin_user(settings, user):
        logger.warning(
            "Authenticated Supabase user denied admin access (missing role/allowlist)"
        )
        return None
    return AdminIdentity(kind="supabase_user", identifier=user.email or str(user.id))


def verify_admin(settings: Settings, authorization: str | None) -> AdminIdentity | None:
    """Return the verified admin identity, or None (caller decides 401/503/open)."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    presented = authorization.removeprefix("Bearer ").strip()
    if not presented:
        return None

    if settings.admin_api_token and hmac.compare_digest(
        presented, settings.admin_api_token
    ):
        return AdminIdentity(kind="api_token", identifier="api-token")

    return _supabase_admin_user(settings, presented)


def admin_auth_configured(settings: Settings) -> bool:
    """True when at least one admin credential path is configured."""
    return bool(
        settings.admin_api_token
        or (settings.supabase_url and settings.supabase_service_role_key)
    )
