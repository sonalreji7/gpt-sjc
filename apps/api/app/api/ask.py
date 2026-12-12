"""Ask endpoint — grounded Q&A over approved knowledge.

Public, read-only. Answers are generated only from approved+current
document excerpts (retrieval enforces this) and always carry citations;
when evidence is absent the service abstains instead of guessing.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from ingestion.embeddings.provider import EmbeddingProvider
from pydantic import BaseModel, Field

from app.api.deps import get_app_settings, get_embedding_dep, get_llm_dep, get_repository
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


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationOut] = []
    abstained: bool = False
    evidence_used: int = 0
    # Detected question language: "en" | "ml" | "manglish".
    language: str = "en"


@router.post("", response_model=AskResponse)
def ask(
    payload: AskRequest,
    repo: Repository = Depends(get_repository),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
    llm: LLMProvider = Depends(get_llm_dep),
    settings: Settings = Depends(get_app_settings),
) -> AskResponse:
    retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
    service = AnswerService(
        retrieval=retrieval, llm=llm, min_semantic_score=settings.min_semantic_score
    )
    result = service.ask(
        payload.question, top_k=payload.top_k, category=payload.category
    )
    return _to_out(result)


def _to_out(result) -> AskResponse:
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
            )
            for c in result.citations
        ],
        abstained=result.abstained,
        evidence_used=result.evidence_used,
        language=result.language,
    )


@router.post("/stream")
def ask_stream(
    payload: AskRequest,
    repo: Repository = Depends(get_repository),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
    llm: LLMProvider = Depends(get_llm_dep),
    settings: Settings = Depends(get_app_settings),
) -> StreamingResponse:
    """SSE twin of POST /api/ask. Same grounding/abstention rules; the
    answer text is delivered incrementally as ``data: {...}`` events
    (AskResponse JSON), ending with a ``done`` event carrying done=true.
    """
    retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
    service = AnswerService(
        retrieval=retrieval, llm=llm, min_semantic_score=settings.min_semantic_score
    )

    def events() -> Iterator[str]:
        last = None
        for partial in service.ask_stream(
            payload.question, top_k=payload.top_k, category=payload.category
        ):
            out = _to_out(partial)
            last = out
            yield f"data: {out.model_dump_json()}\n\n"
        if last is not None:
            done = last.model_copy(update={"answer": last.answer})
            yield (
                "event: done\n"
                f"data: {json.dumps({'done': True, 'abstained': done.abstained})}\n\n"
            )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
