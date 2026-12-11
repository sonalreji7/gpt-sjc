"""FastAPI dependencies: settings, repository, storage, admin auth.

Admin authentication: `Authorization: Bearer …` accepts either the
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


def get_live_checker():
    """Bounded live-verification callable for /api/ask, or None.

    Returns None unless live checks are enabled AND a crawl allowlist is
    configured — the checker may only ever fetch allowlisted official
    URLs of already-approved documents (§7). Disabled by default.
    """
    settings = get_settings()
    if not settings.live_check_enabled:
        return None
    hosts = [h.strip().lower() for h in settings.crawl_allowed_hosts.split(",") if h.strip()]
    if not hosts:
        return None

    from datetime import UTC, datetime

    from ingestion.crawler.allowlist import CrawlPolicy
    from ingestion.crawler.fetcher import Fetcher
    from ingestion.crawler.robots import RobotsCache
    from app.services.ingestion import IngestionService
    from app.services.live_check import live_check_documents, stamp_verified

    policy = CrawlPolicy(allowed_hosts=frozenset(hosts))
    fetcher = Fetcher(
        policy,
        timeout=settings.crawl_timeout_seconds,
        retries=settings.crawl_retries,
    )

    def _http_get_text(url: str) -> str | None:
        import httpx

        try:
            with httpx.Client(timeout=settings.crawl_timeout_seconds) as client:
                response = client.get(url, headers={"User-Agent": "GPT-Sjc-Crawler/0.1"})
                return response.text if response.status_code < 400 else None
        except Exception:  # noqa: BLE001 - strict robots handles failure
            return None

    robots = RobotsCache(
        fetch_text=_http_get_text,
        user_agent="GPT-Sjc-Crawler/0.1",
        strict=True,
    )
    repo = get_repository()
    storage = get_storage()
    embedder = get_embedding_provider()
    ingestion = IngestionService(
        settings=settings,
        repository=repo,
        storage=storage,
        embedding_provider=embedder,
    )

    def _ingest_html(*, data: bytes, url: str) -> None:
        # Changed live content enters as a NEW pending version only;
        # approval remains an explicit admin decision.
        ingestion.ingest_html(data=data, url=url)

    def _ingest_pdf(*, data: bytes, filename: str, title: str, source_url: str) -> None:
        from app.db.models import SourceType

        ingestion.ingest_pdf(
            data=data,
            filename=filename,
            title=title,
            source_type=SourceType.CRAWL,
            source_url=source_url,
        )

    def _on_verified(doc, _outcome) -> None:
        stamp_verified(doc, repo)

    def _checker(evidence):
        now = datetime.now(UTC)
        max_age = settings.live_check_max_age_seconds
        docs = []
        seen: set = set()
        for hit in evidence:
            if hit.source_url and hit.document_id not in seen:
                seen.add(hit.document_id)
                doc = repo.get_document(hit.document_id)
                if doc is None:
                    continue
                # Freshness gate: a document verified within the window
                # is treated as already verified-fresh for THIS check —
                # still reported honestly via the checked outcome below
                # only when an actual fetch happens; stale docs are
                # collected for a real bounded fetch.
                verified_at = getattr(doc, "last_verified_at", None)
                if (
                    max_age > 0
                    and verified_at is not None
                    and (now - verified_at).total_seconds() < max_age
                ):
                    continue
                docs.append(doc)
        if not docs:
            # Everything already verified inside the freshness window;
            # report that without pretending a fetch occurred.
            from app.services.live_check import LiveCheckOutcome

            return LiveCheckOutcome(
                status="verified_unchanged",
                checked_urls=[
                    u for u in (getattr(repo.get_document(i), "source_url", None) for i in seen) if u
                ],
                detail="source(s) verified unchanged within the freshness window",
                checked_at=now,
            )
        return live_check_documents(
            docs,
            fetcher=fetcher,
            robots=robots,
            ingest_html=_ingest_html,
            ingest_pdf=_ingest_pdf,
            on_verified=_on_verified,
            max_checks=3,
        )

    return _checker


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
