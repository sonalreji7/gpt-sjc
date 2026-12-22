"""Retrieval endpoint — evidence search over approved knowledge.

This is the retrieval half of RAG exposed directly so it can be evaluated
before grounded generation lands. It is public (read-only, approved
documents only, enforced by RLS + RPC filters) but still rate-limited by
deployment configuration.

Response chunks carry full citation material: document title, source URL
or file path, category, and page number.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Query
from ingestion.embeddings.provider import EmbeddingProvider
from pydantic import BaseModel

from app.api.deps import get_app_settings, get_embedding_dep, get_repository
from app.core.config import Settings
from app.db.repositories import Repository
from app.services.retrieval import RetrievalService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/search", tags=["search"])


class SearchHit(BaseModel):
    document_id: uuid.UUID
    document_title: str | None = None
    source_url: str | None = None
    file_path: str | None = None
    category: str | None = None
    page_number: int | None = None
    section_title: str | None = None
    content: str
    chunk_index: int
    semantic_score: float | None = None
    keyword_score: float | None = None
    fusion_score: float = 0.0
    sources: list[str] = []


class SearchResponse(BaseModel):
    query: str
    hits: list[SearchHit]


@router.get("", response_model=SearchResponse)
def search(
    q: str = Query(..., min_length=1, description="Natural-language query"),
    top_k: int = Query(default=5, ge=1, le=20),
    category: str | None = Query(default=None),
    repo: Repository = Depends(get_repository),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
    settings: Settings = Depends(get_app_settings),
) -> SearchResponse:
    service = RetrievalService(
        repository=repo,
        embedding_provider=embedder,
        cache_ttl_seconds=settings.retrieval_cache_ttl_seconds,
        cache_max_entries=settings.retrieval_cache_max_entries,
    )
    hits = service.search(q, top_k=top_k, category=category)
    return SearchResponse(
        query=q,
        hits=[
            SearchHit(
                document_id=h.document_id,
                document_title=h.document_title,
                source_url=h.source_url,
                file_path=h.file_path,
                category=h.category,
                page_number=h.page_number,
                section_title=h.section_title,
                content=h.content,
                chunk_index=h.chunk_index,
                semantic_score=h.semantic_score,
                keyword_score=h.keyword_score,
                fusion_score=h.fusion_score,
                sources=list(h.sources),
            )
            for h in hits
        ],
    )
