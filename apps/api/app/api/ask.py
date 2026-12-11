"""Ask endpoint — grounded Q&A over approved knowledge.

Public, read-only. Answers are generated only from approved+current
document excerpts (retrieval enforces this) and always carry citations;
when evidence is absent the service abstains instead of guessing.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends
from ingestion.embeddings.provider import EmbeddingProvider
from pydantic import BaseModel, Field

from app.api.deps import (
    get_app_settings,
    get_embedding_dep,
    get_live_checker,
    get_llm_dep,
    get_repository,
)
from app.core.config import Settings
from app.db.repositories import Repository
from app.services.answer import AnswerService
from app.services.llm import LLMProvider
from app.services.retrieval import RetrievalService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ask", tags=["ask"])


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    category: str | None = None


class CitationOut(BaseModel):
    index: int
    document_id: uuid.UUID
    document_title: str | None = None
    source_url: str | None = None
    file_path: str | None = None
    category: str | None = None
    page_number: int | None = None
    section_title: str | None = None
    section_path: str | None = None
    published_at: str | None = None
    last_verified_at: str | None = None


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationOut] = []
    abstained: bool = False
    evidence_used: int = 0
    # Detected question language: "en" | "ml" | "manglish".
    language: str = "en"
    # Query routing transparency: classification + live verification status.
    query_category: str | None = None
    requires_live_check: bool = False
    live_check_status: str | None = None
    is_general_knowledge: bool = False


@router.post("", response_model=AskResponse)
def ask(
    payload: AskRequest,
    repo: Repository = Depends(get_repository),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
    llm: LLMProvider = Depends(get_llm_dep),
    settings: Settings = Depends(get_app_settings),
    live_checker=Depends(get_live_checker),
) -> AskResponse:
    retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
    service = AnswerService(
        retrieval=retrieval,
        llm=llm,
        min_semantic_score=settings.min_semantic_score,
        live_check=live_checker,
        live_check_enabled=settings.live_check_enabled,
    )
    result = service.ask(
        payload.question, top_k=payload.top_k, category=payload.category
    )
    return AskResponse(
        answer=result.answer,
        citations=[
            CitationOut(
                index=c.index,
                document_id=c.document_id,
                document_title=c.document_title,
                source_url=c.source_url,
                file_path=c.file_path,
                category=c.category,
                page_number=c.page_number,
                section_title=c.section_title,
                section_path=c.section_path,
                published_at=c.published_at,
                last_verified_at=c.last_verified_at,
            )
            for c in result.citations
        ],
        abstained=result.abstained,
        evidence_used=result.evidence_used,
        language=result.language,
        query_category=result.query_category,
        requires_live_check=result.requires_live_check,
        live_check_status=result.live_check_status,
        is_general_knowledge=result.is_general_knowledge,
    )
