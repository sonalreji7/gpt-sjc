"""FastAPI dependencies: settings, repository, storage, admin auth.

Admin authentication is an interim bearer-token seam (``ADMIN_API_TOKEN``).
It exists so every admin route already requires a credential; the real
Supabase Auth + server-side authorization checks land with the admin
dashboard (M8) and are hardened in M11. Behaviour:

- ``APP_ENV=local`` and no token configured → admin routes are open
  (local development convenience; a warning is logged).
- Token configured → ``Authorization: Bearer <token>`` required (constant
  -time comparison).
- ``APP_ENV=production`` and no token configured → 503 (fail closed).
"""

from __future__ import annotations

import hmac
import logging
from functools import lru_cache

from fastapi import Depends, Header, HTTPException, Request
from ingestion.embeddings.provider import EmbeddingProvider, build_embedding_provider

from app.core.config import Settings, get_settings
from app.db.repositories import Repository, build_repository
from app.services.llm import LLMProvider, build_llm_provider
from app.services.storage import Storage, build_storage

logger = logging.getLogger(__name__)


@lru_cache
def get_repository() -> Repository:
    return build_repository(get_settings())


@lru_cache
def get_storage() -> Storage:
    return build_storage(get_settings())


def get_storage_dep() -> Storage:
    """Non-cached accessor used by routers (keeps tests able to rebind)."""
    return get_storage()


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    return build_embedding_provider(get_settings())


def get_embedding_dep() -> EmbeddingProvider:
    return get_embedding_provider()


@lru_cache
def get_llm_provider() -> LLMProvider:
    return build_llm_provider(get_settings())


def get_llm_dep() -> LLMProvider:
    return get_llm_provider()


def get_app_settings() -> Settings:
    return get_settings()


async def require_admin(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    token = settings.admin_api_token
    if not token:
        if settings.app_env == "production":
            raise HTTPException(
                status_code=503,
                detail="Administrator authentication is not configured.",
            )
        logger.warning(
            "Admin route accessed without ADMIN_API_TOKEN in local mode — "
            "set ADMIN_API_TOKEN before any non-local use."
        )
        return
    expected = f"Bearer {token}"
    if authorization is None or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Administrator authentication required.")
