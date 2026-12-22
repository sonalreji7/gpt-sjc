"""Ask endpoints — grounded Q&A over approved knowledge + answer feedback.

Public. Answers are generated only from approved+current document
excerpts (retrieval enforces this) and always carry citations; when
evidence is absent the service abstains instead of guessing.

Feedback (``POST /api/ask/feedback``) is anonymous thumbs up/down on a
finished answer. It shares the ask rate limiter (same path prefix) and
collects no identity/IP. Free-text comments are optional, sanitized,
and capped — students are asked not to include personal details.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from ingestion.embeddings.provider import EmbeddingProvider
from pydantic import BaseModel, Field

from app.api.deps import get_app_settings, get_embedding_dep, get_llm_dep, get_repository
from app.core.config import Settings
from app.db.models import AnswerFeedback, FeedbackRating
from app.db.repositories import Repository
from app.services.answer import AnswerService, HistoryTurn
from app.services.llm import LLMProvider
from app.services.retrieval import RetrievalService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ask", tags=["ask"])


class HistoryTurnIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=600)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    category: str | None = None
    history: list[HistoryTurnIn] = Field(default_factory=list, max_length=12)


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
    retrieval = RetrievalService(
        repository=repo,
        embedding_provider=embedder,
        cache_ttl_seconds=settings.retrieval_cache_ttl_seconds,
        cache_max_entries=settings.retrieval_cache_max_entries,
    )
    service = AnswerService(
        retrieval=retrieval,
        llm=llm,
        min_semantic_score=settings.min_semantic_score,
        cache_ttl_seconds=settings.answer_cache_ttl_seconds,
        cache_max_entries=settings.answer_cache_max_entries,
    )
    history = [HistoryTurn(role=t.role, content=t.content) for t in payload.history]
    result = service.ask(
        payload.question, top_k=payload.top_k, category=payload.category, history=history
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
    retrieval = RetrievalService(
        repository=repo,
        embedding_provider=embedder,
        cache_ttl_seconds=settings.retrieval_cache_ttl_seconds,
        cache_max_entries=settings.retrieval_cache_max_entries,
    )
    service = AnswerService(
        retrieval=retrieval,
        llm=llm,
        min_semantic_score=settings.min_semantic_score,
        cache_ttl_seconds=settings.answer_cache_ttl_seconds,
        cache_max_entries=settings.answer_cache_max_entries,
    )
    history = [HistoryTurn(role=t.role, content=t.content) for t in payload.history]

    def events() -> Iterator[str]:
        yield f"event: status\ndata: {json.dumps({'status': 'Checking college notices…'})}\n\n"
        last = None
        sent_writing = False
        for partial in service.ask_stream(
            payload.question, top_k=payload.top_k, category=payload.category, history=history
        ):
            if not sent_writing and partial.answer:
                sent_writing = True
                yield f"event: status\ndata: {json.dumps({'status': 'Writing reply…'})}\n\n"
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


# ----------------------------------------------------------------------
# Answer feedback
# ----------------------------------------------------------------------

MAX_FEEDBACK_QUESTION_CHARS = 1000
MAX_FEEDBACK_ANSWER_CHARS = 4000
MAX_FEEDBACK_COMMENT_CHARS = 300
MAX_CITED_DOCS = 20


class FeedbackRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_FEEDBACK_QUESTION_CHARS)
    answer: str = Field(min_length=1, max_length=MAX_FEEDBACK_ANSWER_CHARS)
    rating: Literal["up", "down"]
    language: Literal["en", "ml", "manglish"] = "en"
    abstained: bool = False
    cited_document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_CITED_DOCS)
    comment: str | None = Field(default=None, max_length=MAX_FEEDBACK_COMMENT_CHARS)


class FeedbackResponse(BaseModel):
    id: uuid.UUID
    received: bool = True


def _clean_feedback_text(text: str, *, limit: int) -> str:
    """Strip control chars (same policy as question sanitizing), collapse
    whitespace, cap length. Returns '' for whitespace-only input."""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()[:limit]


@router.post("/feedback", response_model=FeedbackResponse, status_code=201)
def submit_feedback(
    payload: FeedbackRequest,
    repo: Repository = Depends(get_repository),
) -> FeedbackResponse:
    """Store one anonymous thumbs-up/down rating for a finished answer.

    The question/answer pair is stored so maintainers can audit *why*
    an answer was rated poorly. No identity or IP is recorded.
    """
    question = _clean_feedback_text(payload.question, limit=MAX_FEEDBACK_QUESTION_CHARS)
    answer = _clean_feedback_text(payload.answer, limit=MAX_FEEDBACK_ANSWER_CHARS)
    if not question or not answer:
        raise HTTPException(status_code=422, detail="question and answer are required")

    comment = None
    if payload.comment is not None:
        cleaned_comment = _clean_feedback_text(
            payload.comment, limit=MAX_FEEDBACK_COMMENT_CHARS
        )
        comment = cleaned_comment or None

    # Dedupe while preserving order; cap defensively (schema also caps).
    cited = list(dict.fromkeys(payload.cited_document_ids))[:MAX_CITED_DOCS]

    feedback = AnswerFeedback(
        question=question,
        answer=answer,
        rating=FeedbackRating(payload.rating),
        language=payload.language,
        abstained=payload.abstained,
        cited_document_ids=cited,
        comment=comment,
    )
    try:
        saved = repo.add_answer_feedback(feedback)
    except Exception as exc:  # noqa: BLE001 - never leak storage internals
        logger.warning("feedback storage failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="feedback unavailable right now") from exc
    return FeedbackResponse(id=saved.id)
