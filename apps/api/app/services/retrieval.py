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
import uuid
from typing import TYPE_CHECKING

from ingestion.embeddings.provider import EmbeddingProvider

from app.core.exceptions import RetrievalDatabaseError
from app.db.models import RetrievedChunk
from app.services.query import (
    build_fts_query,
    plan_terms,
    term_coverage,
)

if TYPE_CHECKING:
    from app.db.repositories import Repository

logger = logging.getLogger(__name__)

# Reciprocal Rank Fusion constant (standard k=60).
RRF_K = 60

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
            merged[key] = chunk  # type: ignore[assignment]
            order[key] = len(order)  # type: ignore[arg-type]
            chunk.keyword_score = chunk.keyword_score
            chunk.sources = tuple(sorted(set(chunk.sources) | {"keyword"}))
        else:
            existing.fusion_score += 1.0 / (RRF_K + rank)
            existing.keyword_score = chunk.keyword_score
            existing.sources = tuple(sorted(set(existing.sources) | {"keyword"}))

    results = sorted(merged.values(), key=lambda c: c.fusion_score, reverse=True)
    return results


class RetrievalService:
    def __init__(
        self,
        *,
        repository: Repository,
        embedding_provider: EmbeddingProvider,
    ) -> None:
        self._repo = repository
        self._embedder = embedding_provider
        # Set True by search() when query embedding failed (keyword-only degrade).
        self.last_embedding_failed = False

    # -- lane-isolated search (evaluation) ----------------------------------
    # Each lane applies the same approved+current defence-in-depth check as
    # the hybrid path. DB failures propagate as RetrievalDatabaseError;
    # embedding failures degrade the semantic lane to [] and set
    # ``last_embedding_failed`` (never silently masquerade as zero results).

    def _approved_only(self, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        approved: list[RetrievedChunk] = []
        for chunk in chunks:
            doc = self._repo.get_document(chunk.document_id)
            status = getattr(doc.status, "value", doc.status) if doc else None
            if doc is not None and status == "approved" and doc.is_current:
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
            query_vector = self._embedder.embed_texts([query])[0]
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
        return keyword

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
        terms = plan_terms(query)
        if not terms:
            return []

        fts_query = build_fts_query(terms)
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
            text = f"{chunk.section_title or ''} {chunk.content}"
            matched, coverage = term_coverage(text, terms)
            if coverage < MIN_KEYWORD_COVERAGE:
                continue
            if len(terms) >= 4 and len(matched) < min(MIN_KEYWORD_TERMS, len(terms)):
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

        # Semantic lane -----------------------------------------------------
        # Embedding-provider failure degrades to keyword-only (recorded on
        # self.last_embedding_failed for the answer taxonomy). A database
        # failure on either lane is fatal to retrieval and propagates as
        # RetrievalDatabaseError — never confused with zero results.
        semantic: list[RetrievedChunk] = []
        self.last_embedding_failed = False
        try:
            query_vector = self._embedder.embed_texts([query])[0]
        except Exception as exc:  # noqa: BLE001 - provider failure must not break keyword lane
            logger.warning(
                "embedding_provider_failure lane=semantic: %s: %s",
                type(exc).__name__,
                exc,
            )
            query_vector = None
            self.last_embedding_failed = True

        if query_vector is not None:
            semantic = self._repo.search_similar(
                query_vector, top_k=top_k * 2, category=category
            )

        # Keyword lane ------------------------------------------------------
        keyword = self._keyword_search(query, top_k=top_k, category=category)

        fused = _fuse(semantic, keyword)

        # Defence in depth: never return chunks whose parent is not
        # approved+current (repos already filter; this guards future impls).
        return self._approved_only(fused)[:top_k]
