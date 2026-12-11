"""Ingestion service — the single pipeline both sources flow through.

Pipeline (M3 ingestion + M4 embeddings):

1. Validate bytes (size, extension, magic header) and hash the content.
2. Reject exact duplicates of a *live* document (409) — re-uploading the
   same bytes is a client error, not a new version.
3. Parse the PDF page-by-page (page numbers preserved for citations).
4. Chunk content; create the document as ``pending`` (never searchable).
5. Embed every chunk via the configured provider; store raw file + chunks.
6. Record an audit entry and a completed ingestion job.

Only the review workflow (admin dashboard, M8) can move a document to
``approved``, which is what makes it searchable. This service never
approves anything itself.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from ingestion.chunking.chunker import chunk_pages
from ingestion.embeddings.provider import EmbeddingProvider
from ingestion.parsers.pdf_parser import parse_pdf_bytes
from ingestion.parsers.validation import PdfValidationError, validate_pdf_bytes

from app.core.config import Settings
from app.core.exceptions import ConflictError, IngestionError
from app.db.models import (
    AuditLog,
    Document,
    DocumentContent,
    DocumentStatus,
    IngestionJob,
    JobStatus,
    JobType,
    SourceType,
)
from app.db.repositories import Repository
from app.services.storage import Storage

logger = logging.getLogger(__name__)


@dataclass
class IngestionResult:
    document: Document
    job: IngestionJob
    chunk_count: int


class IngestionService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: Repository,
        storage: Storage,
        embedding_provider: EmbeddingProvider,
    ) -> None:
        self._settings = settings
        self._repo = repository
        self._storage = storage
        self._embedder = embedding_provider

    # ------------------------------------------------------------------
    def ingest_pdf(
        self,
        *,
        data: bytes,
        filename: str | None,
        title: str,
        category: str | None = None,
        actor_id: uuid.UUID | None = None,
        source_type: SourceType = SourceType.UPLOAD,
        source_url: str | None = None,
    ) -> IngestionResult:
        # 1) Validate + hash -------------------------------------------------
        job = self._repo.create_job(
            IngestionJob(job_type=JobType.PDF_PARSE, status=JobStatus.RUNNING)
        )
        try:
            content_hash = validate_pdf_bytes(
                data,
                max_bytes=self._settings.max_upload_bytes,
                filename=filename,
            )
        except PdfValidationError as exc:
            self._fail_job(job, f"validation failed ({exc.kind}): {exc}")
            raise

        # 2) Duplicate detection ---------------------------------------------
        existing = self._repo.get_document_by_hash(content_hash)
        if existing is not None:
            self._fail_job(job, "duplicate content_hash", )
            raise ConflictError(
                "This exact document has already been ingested "
                f"(document {existing.id}); duplicates are rejected."
            )

        try:
            # 3) Parse (page numbers preserved) ------------------------------
            parsed = parse_pdf_bytes(data)

            # 4) Chunk + create pending document ---------------------------
            document = Document(
                title=title,
                source_type=source_type,
                category=category,
                source_url=source_url,
                status=DocumentStatus.PENDING,
                content_hash=content_hash,
                ingested_by=actor_id,
                metadata={
                    "original_filename": filename,
                    "page_count": parsed.page_count,
                    "pdf_metadata": parsed.metadata,
                },
            )
            document = self._repo.create_document(document)

            chunks = chunk_pages(parsed.pages, document.id)
            if not chunks:
                raise IngestionError("document produced no text chunks")

            # Embed every chunk (M4). Provider failure aborts ingestion
            # loudly — silently storing unembedded chunks would poison
            # retrieval; the operator can retry after fixing credentials.
            try:
                vectors = self._embedder.embed_texts([c.content for c in chunks])
            except Exception as exc:  # noqa: BLE001
                raise IngestionError(
                    "Embedding provider failed; check EMBEDDING_PROVIDER / GEMINI_API_KEY."
                ) from exc
            if len(vectors) != len(chunks):
                raise IngestionError("embedding provider returned a mismatched count")

            contents = [
                DocumentContent(
                    document_id=document.id,
                    page_number=chunk.page_number,
                    content=chunk.content,
                    chunk_index=chunk.chunk_index,
                    chunk_size=chunk.chunk_size,
                    chunk_overlap=chunk.chunk_overlap,
                    embedding=vector,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]

            # 5) Persist file + chunks ---------------------------------------
            storage_path = f"uploads/{document.id}.pdf"
            self._storage.put(storage_path, data)
            document.file_path = storage_path
            document = self._repo.update_document(document)
            self._repo.add_contents(contents)

            # 6) Audit + job completion --------------------------------------
            self._repo.add_audit_log(
                AuditLog(
                    actor_id=actor_id,
                    action="document.ingested",
                    document_id=document.id,
                    details={
                        "source_type": source_type.value,
                        "chunk_count": len(contents),
                        "embedding_provider": self._settings.embedding_provider,
                        "content_hash_prefix": content_hash[:12],
                        "job_id": str(job.id),
                    },
                )
            )
            job.status = JobStatus.SUCCEEDED
            job.details = {"document_id": str(document.id), "chunks": len(contents)}
            job = self._repo.update_job(job)
            logger.info(
                "Ingested document %s (%s) — %d chunks, status=pending",
                document.id,
                title,
                len(contents),
            )
            return IngestionResult(document=document, job=job, chunk_count=len(contents))

        except (IngestionError, PdfValidationError):
            raise
        except Exception as exc:  # noqa: BLE001 - surface as typed ingestion error
            self._fail_job(job, f"{type(exc).__name__}: {exc}")
            logger.exception("Ingestion failed for %r", title)
            raise IngestionError("The document could not be processed.") from exc

    # ------------------------------------------------------------------
    def _fail_job(self, job: IngestionJob, message: str) -> None:
        job.status = JobStatus.FAILED
        job.error_message = message
        try:
            self._repo.update_job(job)
        except Exception:  # noqa: BLE001 - best-effort job bookkeeping
            logger.warning("Failed to mark job %s as failed", job.id)
