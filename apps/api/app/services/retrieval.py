"""Hybrid retrieval service.

Combines semantic (pgvector cosine) and keyword (Postgres FTS) retrieval
over **approved + current** documents only, then merges with Reciprocal
Rank Fusion (RRF) so neither signal dominates. This is the retrieval half
of RAG; grounded generation consumes :class:`RetrievedChunk` results
and must cite them.

Design notes:
- The repository layer owns storage-specific search (Supabase RPCs vs
  in-memory cosine/token-overlap). This service owns provider embedding,
  fusion, and the public contract.
- Pending/rejected/archived documents are filtered at the SQL/RPC layer
  *and* re-checked here against the parent document — defence in depth.
- Scores are fusion scores, not probabilities. Callers decide
  abstention thresholds; retrieval returns ranked evidence only.
"""

from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import TYPE_CHECKING

from ingestion.embeddings.provider import EmbeddingProvider

from app.core.exceptions import RetrievalDatabaseError  # noqa: F401 - re-exported contract
from app.db.models import RetrievedChunk
from app.services.query import (
    build_group_fts_query,
    group_coverage,
    plan_search_groups,
)

if TYPE_CHECKING:
    from app.db.repositories import Repository

logger = logging.getLogger(__name__)

# Reciprocal Rank Fusion constant (standard k=60).
RRF_K = 60

# Process-local TTL cache for repeated campus queries (e.g. admission dates,
# document checklists). Bumping _CACHE_EPOCH invalidates every entry at once
# when an admin approves, rejects, archives, or deletes a document.
_CACHE_LOCK = Lock()
_CACHE_EPOCH = 0
_RETRIEVAL_CACHE: dict[
    tuple[int, int, str, int, str | None], tuple[float, list[RetrievedChunk], bool]
] = {}
_CACHE_MAX_DEFAULT = 512

# Process-local LRU cache for query embeddings (saves ~700 ms on repeat text).
_EMBED_CACHE_LOCK = Lock()
_EMBED_CACHE: dict[tuple[int, str], list[float]] = {}
_EMBED_CACHE_MAX = 256


def get_cache_epoch() -> int:
    """Current corpus cache epoch (bumped on every document mutation)."""
    return _CACHE_EPOCH


def invalidate_retrieval_cache() -> None:
    """Drop all cached retrieval results (called after corpus mutations)."""
    global _CACHE_EPOCH
    with _CACHE_LOCK:
        _CACHE_EPOCH += 1
        _RETRIEVAL_CACHE.clear()
    with _EMBED_CACHE_LOCK:
        _EMBED_CACHE.clear()


def _embed_query(embedder: EmbeddingProvider, query: str) -> list[float]:
    """Call embed_texts with RETRIEVAL_QUERY when supported, with LRU caching."""
    norm_q = " ".join(query.lower().split())
    cache_key = (id(embedder), norm_q)
    with _EMBED_CACHE_LOCK:
        cached = _EMBED_CACHE.get(cache_key)
        if cached is not None:
            return cached
    try:
        vec = embedder.embed_texts([query], task_type="RETRIEVAL_QUERY")[0]  # type: ignore[call-arg]
    except TypeError:
        vec = embedder.embed_texts([query])[0]
    with _EMBED_CACHE_LOCK:
        if len(_EMBED_CACHE) >= _EMBED_CACHE_MAX:
            _EMBED_CACHE.pop(next(iter(_EMBED_CACHE)), None)
        _EMBED_CACHE[cache_key] = vec
    return vec


_IMAGE_PLACEHOLDER_PREFIX = "[Image] This page's main content is presented as an image"

# A candidate chunk must contain at least this fraction of the question's
# content terms to be considered relevant. Calibrated against the live
# corpus: 0.34 keeps genuine on-topic chunks while dropping the loose
# single-term matches that OR-expansion inevitably produces.
MIN_KEYWORD_COVERAGE = 0.34

# ...and must contain at least this many distinct terms, so a question
# with many terms cannot be "answered" by a chunk matching only one of
# them. When the question has only 2-3 content terms, a chunk matching
# just one is legitimately on-topic, so this floor is not applied below
# 4 terms (applies via ``min(MIN_KEYWORD_TERMS, len(terms))`` only when
# len(terms) >= 4 — see _keyword_search).
MIN_KEYWORD_TERMS = 2

__all__ = [
    "RetrievalService",
    "RetrievedChunk",
    "RRF_K",
    "MIN_KEYWORD_COVERAGE",
    "MIN_KEYWORD_TERMS",
    "get_cache_epoch",
    "invalidate_retrieval_cache",
]


def _fuse(
    semantic: list[RetrievedChunk],
    keyword: list[RetrievedChunk],
) -> list[RetrievedChunk]:
    """Merge two ranked lists with Reciprocal Rank Fusion."""
    merged: dict[uuid.UUID, RetrievedChunk] = {}
    order: dict[uuid.UUID, int] = {}

    for rank, chunk in enumerate(semantic, start=1):
        key = chunk.content_id or chunk.document_id  # content_id normally set
        existing = merged.get(key)  # type: ignore[arg-type]
        if existing is None:
            merged[key] = chunk  # type: ignore[assignment]
            order[key] = len(order)  # type: ignore[arg-type]
            chunkfusion = 0.0
        else:
            chunkfusion = existing.fusion_score
            chunk = existing
        chunk.fusion_score = chunkfusion + 1.0 / (RRF_K + rank)
        chunk.semantic_score = chunk.semantic_score
        src = set(chunk.sources) | {"semantic"}
        chunk.sources = tuple(sorted(src))

    for rank, chunk in enumerate(keyword, start=1):
        key = chunk.content_id or chunk.document_id  # type: ignore[assignment]
        existing = merged.get(key)  # type: ignore[arg-type]
        if existing is None:
            chunk.fusion_score = chunk.fusion_score + 1.0 / (RRF_K + rank)
            chunk.sources = tuple(sorted(set(chunk.sources) | {"keyword"}))
            merged[key] = chunk  # type: ignore[assignment]
            order[key] = len(order)  # type: ignore[arg-type]
        else:
            existing.fusion_score += 1.0 / (RRF_K + rank)
            existing.keyword_score = chunk.keyword_score
            existing.sources = tuple(sorted(set(existing.sources) | {"keyword"}))

    # Slightly down-rank non-machine-readable [Image] placeholder chunks so
    # real text evidence wins whenever both exist.
    for c in merged.values():
        if c.content.lstrip().startswith(_IMAGE_PLACEHOLDER_PREFIX):
            c.fusion_score *= 0.85

    results = sorted(merged.values(), key=lambda c: c.fusion_score, reverse=True)
    return results


class RetrievalService:
    def __init__(
        self,
        *,
        repository: Repository,
        embedding_provider: EmbeddingProvider,
        cache_ttl_seconds: int = 0,
        cache_max_entries: int = _CACHE_MAX_DEFAULT,
    ) -> None:
        self._repo = repository
        self._embedder = embedding_provider
        self._cache_ttl = max(0, cache_ttl_seconds)
        self._cache_max = max(0, cache_max_entries)
        # Set True by search() when query embedding failed (keyword-only degrade).
        self.last_embedding_failed = False

    # -- lane-isolated search (evaluation) ----------------------------------
    # Each lane applies the same approved+current defence-in-depth check as
    # the hybrid path. DB failures propagate as RetrievalDatabaseError;
    # embedding failures degrade the semantic lane to [] and set
    # ``last_embedding_failed`` (never silently masquerade as zero results).

    def _approved_only(self, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        if not chunks:
            return []
        if getattr(self._repo, "rpc_enforces_approved", False):
            return chunks
        unique_ids = list(dict.fromkeys(c.document_id for c in chunks))
        docs_by_id: dict[uuid.UUID, object | None] = {}
        batch_fn = getattr(self._repo, "get_documents_by_ids", None)
        if callable(batch_fn):
            fetched = batch_fn(unique_ids)
            if isinstance(fetched, dict):
                docs_by_id = fetched
        for doc_id in unique_ids:
            if doc_id not in docs_by_id:
                docs_by_id[doc_id] = self._repo.get_document(doc_id)

        approved: list[RetrievedChunk] = []
        for chunk in chunks:
            doc = docs_by_id.get(chunk.document_id)
            status = getattr(getattr(doc, "status", None), "value", getattr(doc, "status", None))
            if doc is not None and status == "approved" and bool(getattr(doc, "is_current", False)):
                approved.append(chunk)
        return approved

    def search_semantic(
        self, query: str, *, top_k: int = 5, category: str | None = None
    ) -> list[RetrievedChunk]:
        """Semantic lane only (for per-lane evaluation)."""
        query = (query or "").strip()
        if not query:
            return []
        self.last_embedding_failed = False
        try:
            query_vector = _embed_query(self._embedder, query)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "embedding_provider_failure lane=semantic_only: %s: %s",
                type(exc).__name__,
                exc,
            )
            self.last_embedding_failed = True
            return []
        semantic = self._repo.search_similar(
            query_vector, top_k=top_k, category=category
        )
        return self._approved_only(semantic)[:top_k]

    def search_keyword_only(
        self, query: str, *, top_k: int = 5, category: str | None = None
    ) -> list[RetrievedChunk]:
        """Keyword lane only (for per-lane evaluation)."""
        query = (query or "").strip()
        if not query:
            return []
        keyword = self._keyword_search(query, top_k=top_k, category=category)
        return self._approved_only(keyword)[:top_k]

    def _keyword_search(
        self, query: str, *, top_k: int, category: str | None
    ) -> list[RetrievedChunk]:
        """Plan the query, run the OR-expanded FTS search, rerank by coverage.

        The raw question is never forwarded to ``websearch_to_tsquery``:
        a bare sentence is ANDed, which matches almost nothing. Instead we
        plan content terms (see :mod:`app.services.query`), OR them so any
        substantial overlap is a candidate, then rerank by how much of the
        question each candidate actually covers.
        """
        groups = plan_search_groups(query)
        if not groups:
            return []

        fts_query = build_group_fts_query(groups)
        if not fts_query:
            return []

        # Over-fetch: OR-expansion returns many loosely-matching rows, so we
        # pull more than we need and let coverage reranking choose.
        candidates = self._repo.search_keyword(
            fts_query, top_k=max(top_k * 4, 20), category=category
        )
        if not candidates:
            return []

        scored: list[tuple[float, int, float, RetrievedChunk]] = []
        for chunk in candidates:
            # Include document_title and section_path because notices often
            # carry the topic ("Admission Interview") only in the title while
            # the chunk body describes the procedure ("bring required documents").
            text = (
                f"{chunk.document_title or ''} {chunk.section_path or ''} "
                f"{chunk.section_title or ''} {chunk.content}"
            )
            matched, coverage = group_coverage(text, groups)
            if coverage < MIN_KEYWORD_COVERAGE:
                continue
            if len(groups) >= 4 and len(matched) < min(MIN_KEYWORD_TERMS, len(groups)):
                continue
            scored.append(
                (coverage, len(matched), chunk.keyword_score or 0.0, chunk)
            )

        # Highest coverage first; ties broken by number of terms matched,
        # then by the database's own ts_rank.
        scored.sort(key=lambda item: (-item[0], -item[1], -item[2]))
        return [item[3] for item in scored[:top_k]]

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        category: str | None = None,
    ) -> list[RetrievedChunk]:
        """Hybrid search over approved knowledge. Returns at most ``top_k``."""
        query = (query or "").strip()
        if not query:
            return []

        cache_key = None
        if self._cache_ttl > 0 and self._cache_max > 0:
            norm_q = " ".join(query.lower().split())
            with _CACHE_LOCK:
                cache_key = (_CACHE_EPOCH, id(self._repo), norm_q, top_k, category)
                cached = _RETRIEVAL_CACHE.get(cache_key)
                if cached is not None:
                    expires_at, cached_hits, emb_failed = cached
                    if time.monotonic() < expires_at:
                        self.last_embedding_failed = emb_failed
                        return [h.model_copy(deep=True) for h in cached_hits]
                    _RETRIEVAL_CACHE.pop(cache_key, None)

        # Run semantic (embed -> vector RPC) and keyword (FTS + rerank)
        # lanes concurrently so total retrieval latency is max(sem, kw)
        # instead of sem + kw.
        self.last_embedding_failed = False

        def _run_semantic() -> tuple[list[RetrievedChunk], bool]:
            try:
                query_vector = _embed_query(self._embedder, query)
            except Exception as exc:  # noqa: BLE001 - provider failure must not break keyword lane
                logger.warning(
                    "embedding_provider_failure lane=semantic: %s: %s",
                    type(exc).__name__,
                    exc,
                )
                return [], True
            return (
                self._repo.search_similar(
                    query_vector, top_k=top_k * 2, category=category
                ),
                False,
            )

        def _run_keyword() -> list[RetrievedChunk]:
            return self._keyword_search(query, top_k=top_k, category=category)

        with ThreadPoolExecutor(max_workers=2) as pool:
            sem_future = pool.submit(_run_semantic)
            kw_future = pool.submit(_run_keyword)
            keyword = kw_future.result()
            semantic, emb_failed = sem_future.result()
        self.last_embedding_failed = emb_failed

        fused = _fuse(semantic, keyword)

        # Defence in depth: never return chunks whose parent is not
        # approved+current (repos already filter; this guards future impls).
        results = self._approved_only(fused)[:top_k]

        if cache_key is not None and not self.last_embedding_failed:
            with _CACHE_LOCK:
                if cache_key[0] == _CACHE_EPOCH:
                    if len(_RETRIEVAL_CACHE) >= self._cache_max:
                        # Evict oldest entry (dict preserves insertion order).
                        oldest = next(iter(_RETRIEVAL_CACHE))
                        _RETRIEVAL_CACHE.pop(oldest, None)
                    _RETRIEVAL_CACHE[cache_key] = (
                        time.monotonic() + self._cache_ttl,
                        [h.model_copy(deep=True) for h in results],
                        self.last_embedding_failed,
                    )
        return results
