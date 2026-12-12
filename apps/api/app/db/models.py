"""Domain models for documents, chunks, audit records, and ingestion jobs.

These mirror ``database/migrations/001_initial_schema.sql``. Field names are
snake_case to match the schema, so rows can move between the database and
these models without translation layers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DocumentStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class SourceType(StrEnum):
    CRAWL = "crawl"
    UPLOAD = "upload"
    ADMIN = "admin"


class JobType(StrEnum):
    CRAWL = "crawl"
    PDF_PARSE = "pdf_parse"
    HTML_PARSE = "html_parse"
    EMBED = "embed"
    LIVE_CHECK = "live_check"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Document(_Base):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    title: str
    source_url: str | None = None
    file_path: str | None = None
    source_type: SourceType
    category: str | None = None
    published_at: datetime | None = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: DocumentStatus = DocumentStatus.PENDING
    content_hash: str | None = None
    ingested_by: uuid.UUID | None = None
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None
    version: int = 1
    is_current: bool = True
    # Versioning / freshness (migration 004): stable URL identity, supersede
    # chain, last-crawled / last-live-verified stamps. Dates are only ever
    # set when the source actually provides them — never invented.
    source_url_key: str | None = None
    department: str | None = None
    last_checked_at: datetime | None = None
    last_verified_at: datetime | None = None
    last_modified_at: datetime | None = None
    supersedes_id: uuid.UUID | None = None
    superseded_by_id: uuid.UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentContent(_Base):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    document_id: uuid.UUID
    page_number: int | None = None
    section_title: str | None = None
    section_path: str | None = None
    content: str
    chunk_index: int
    embedding: list[float] | None = None

    @field_validator("embedding", mode="before")
    @classmethod
    def _parse_pgvector(cls, value: object) -> object:
        # Supabase/PostgREST serializes pgvector as a string "[-0.01,0.02,…]".
        if isinstance(value, str):
            text = value.strip().strip("[]")
            if not text:
                return None
            return [float(part) for part in text.split(",")]
        return value
    chunk_size: int | None = None
    chunk_overlap: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AuditLog(_Base):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    actor_id: uuid.UUID | None = None
    action: str
    document_id: uuid.UUID | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RetrievedChunk(_Base):
    """One evidence chunk returned by hybrid retrieval.

    Carries everything grounded generation needs for a citation:
    document identity, source URL/file, category, and page number.
    """

    content_id: uuid.UUID | None = None
    document_id: uuid.UUID
    document_title: str | None = None
    source_url: str | None = None
    file_path: str | None = None
    category: str | None = None
    page_number: int | None = None
    section_title: str | None = None
    section_path: str | None = None
    published_at: datetime | None = None
    last_verified_at: datetime | None = None
    content: str
    chunk_index: int = 0
    semantic_score: float | None = None
    keyword_score: float | None = None
    fusion_score: float = 0.0
    sources: tuple[str, ...] = ()


class FeedbackRating(StrEnum):
    UP = "up"
    DOWN = "down"


class AnswerFeedback(_Base):
    """Anonymous student feedback on one grounded answer (migration 006).

    Stores the question/answer pair that was rated so maintainers can
    audit failures. No user identity is collected. ``comment`` is
    optional, sanitized server-side, and capped; students are asked not
    to include personal details.
    """

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    question: str
    answer: str
    rating: FeedbackRating
    language: str = "en"
    abstained: bool = False
    cited_document_ids: list[uuid.UUID] = Field(default_factory=list)
    comment: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class IngestionJob(_Base):
    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    job_type: JobType
    status: JobStatus = JobStatus.QUEUED
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_message: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
