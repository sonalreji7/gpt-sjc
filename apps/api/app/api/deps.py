"""FastAPI dependencies: settings, repository, storage, admin auth.

Admin authentication (M8): `Authorization: Bearer …` accepts either the
``ADMIN_API_TOKEN`` shared secret or a Supabase Auth user JWT, both
verified server-side (see ``app.services.auth``). Behaviour:

- ``APP_ENV=local`` and nothing configured → admin routes are open
  (local development convenience; a warning is logged).
- Any credential configured → a valid one is required (401 otherwise).
- ``APP_ENV=production`` and nothing configured → 503 (fail closed).
"""

from __future__ import annotations

import logging
from functools import lru_cache

from fastapi import Depends, Header, HTTPException, Request
from ingestion.embeddings.provider import EmbeddingProvider, build_embedding_provider

from app.core.config import Settings, get_settings
from app.db.repositories import Repository, build_repository
from app.services.auth import AdminIdentity, admin_auth_configured, verify_admin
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
) -> AdminIdentity | None:
    """Gate admin routes. Returns the verified identity (or None in open local mode)."""
    identity = verify_admin(settings, authorization)
    if identity is not None:
        request.state.admin_identity = identity
        return identity
    if admin_auth_configured(settings):
        raise HTTPException(status_code=401, detail="Administrator authentication required.")
    if settings.app_env == "production":
        raise HTTPException(
            status_code=503,
            detail="Administrator authentication is not configured.",
        )
    logger.warning(
        "Admin route accessed without any credential configured in local mode — "
        "set ADMIN_API_TOKEN or Supabase keys before any non-local use."
    )
    return None
