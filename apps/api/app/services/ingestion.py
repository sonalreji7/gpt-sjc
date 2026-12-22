"""Ingestion service — the single pipeline both sources and formats flow through.

Pipeline (PDF and HTML share every step after parsing):

1. Validate bytes (PDF: size/extension/magic; HTML: size/markup sanity) and
   hash the normalized content (SHA-256) for duplicate/change detection.
2. Versioning/changes (crawled resources with a stable URL identity):
   unchanged hash → refresh `last_checked_at` only, no new version;
   changed hash → new **pending** version linked via `supersedes_id`,
   previous version preserved untouched (never silently overwritten).
   Exact duplicates of *uploads* (no URL identity) still 409.
3. Parse (PDF page-by-page / HTML heading-aware sections).
4. Chunk; create the document as ``pending`` (never searchable).
5. Embed every chunk via the configured provider; store raw file + chunks.
6. Record an audit entry and a completed ingestion job.

Only the review workflow (admin dashboard) can move a document to
``approved``, which is what makes it searchable. This service never
approves anything itself.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse, urlunparse

from ingestion.chunking.chunker import Chunk, chunk_pages, chunk_sections
from ingestion.embeddings.provider import (
    EmbeddingProvider,
    build_embedding_text,
    embedding_input_hash,
    validate_embedding,
)
from ingestion.parsers.html_parser import (
    HtmlValidationError,
    parse_html_bytes,
    validate_html_bytes,
)
from ingestion.parsers.pdf_parser import ParsedPdf, parse_pdf_bytes
from ingestion.parsers.validation import PdfValidationError, sha256_hex, validate_pdf_bytes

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


def source_url_key(url: str | None) -> str | None:
    """Stable identity for a crawled resource: scheme+host+path, no fragment/query noise."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    if not parsed.netloc:
        return None
    path = parsed.path or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, ""))


@dataclass
class IngestionResult:
    document: Document
    job: IngestionJob
    chunk_count: int
    outcome: str = "ingested"  # ingested | unchanged (checked, no new version)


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
        department: str | None = None,
        published_at: datetime | None = None,
        actor_id: uuid.UUID | None = None,
        source_type: SourceType = SourceType.UPLOAD,
        source_url: str | None = None,
    ) -> IngestionResult:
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

        parsed = parse_pdf_bytes(data)
        url_key = source_url_key(source_url)
        chunks_fn = lambda doc_id: chunk_pages(parsed.pages, doc_id)  # noqa: E731
        return self._ingest_parsed(
            job=job,
            data=data,
            content_hash=content_hash,
            title=title or parsed.metadata.get("title") or "Untitled document",
            category=category,
            department=department,
            published_at=published_at or _pdf_published_at(parsed),
            actor_id=actor_id,
            source_type=source_type,
            source_url=source_url,
            url_key=url_key,
            chunks_fn=chunks_fn,
            extra_metadata={
                "original_filename": filename,
                "page_count": parsed.page_count,
                "pdf_metadata": parsed.metadata,
            },
        )

    def ingest_html(
        self,
        *,
        data: bytes,
        title: str | None = None,
        url: str,
        category: str | None = None,
        department: str | None = None,
        actor_id: uuid.UUID | None = None,
        source_type: SourceType = SourceType.CRAWL,
    ) -> IngestionResult:
        """Ingest one crawled/admin-supplied HTML page through the shared pipeline."""
        job = self._repo.create_job(
            IngestionJob(job_type=JobType.HTML_PARSE, status=JobStatus.RUNNING)
        )
        try:
            validate_html_bytes(data, max_bytes=self._settings.max_upload_bytes)
        except HtmlValidationError as exc:
            self._fail_job(job, f"validation failed ({exc.kind}): {exc}")
            raise IngestionError(str(exc)) from exc

        parsed = parse_html_bytes(data, base_url=url)
        # Change detection keys on the extracted text, so cosmetic HTML
        # churn (whitespace, ads) does not mint spurious versions.
        content_hash = sha256_hex(parsed.full_text.encode("utf-8"))
        url_key = source_url_key(url)
        doc_title = title or parsed.title or url
        chunks_fn = lambda doc_id: chunk_sections(parsed.sections, doc_id)  # noqa: E731
        return self._ingest_parsed(
            job=job,
            data=data,
            content_hash=content_hash,
            title=doc_title,
            category=category,
            department=department,
            published_at=parsed.published_at,
            last_modified_at=parsed.modified_at,
            actor_id=actor_id,
            source_type=source_type,
            source_url=url,
            url_key=url_key,
            chunks_fn=chunks_fn,
            extra_metadata={
                "page_title": parsed.title,
                "section_count": len(parsed.sections),
                "html_lang": parsed.lang,
            },
        )

    # ------------------------------------------------------------------
    def _ingest_parsed(
        self,
        *,
        job: IngestionJob,
        data: bytes,
        content_hash: str,
        title: str,
        category: str | None,
        department: str | None,
        published_at: datetime | None,
        last_modified_at: datetime | None = None,
        actor_id: uuid.UUID | None,
        source_type: SourceType,
        source_url: str | None,
        url_key: str | None,
        chunks_fn,
        extra_metadata: dict,
    ) -> IngestionResult:
        now = datetime.now(UTC)
        try:
            # -- versioning / duplicate handling ---------------------------
            prior: Document | None = None
            if url_key:
                prior = self._repo.get_document_by_url_key(url_key)
            if prior is not None:
                if prior.content_hash == content_hash:
                    # Unchanged: refresh check stamp only; reuse embeddings.
                    prior.last_checked_at = now
                    self._repo.update_document(prior)
                    job.status = JobStatus.SUCCEEDED
                    job.details = {
                        "document_id": str(prior.id),
                        "outcome": "unchanged",
                        "chunks": len(self._repo.list_contents(prior.id)),
                    }
                    job = self._repo.update_job(job)
                    logger.info(
                        "Unchanged resource %s (document %s) — checked only",
                        url_key, prior.id,
                    )
                    return IngestionResult(
                        document=prior, job=job,
                        chunk_count=job.details["chunks"], outcome="unchanged",
                    )
                # Changed: will create a new pending version below; the
                # prior version stays exactly as approved/archived as-is.
            else:
                existing = self._repo.get_document_by_hash(content_hash)
                if existing is not None:
                    # Same bytes under a different/no URL identity: an exact
                    # duplicate (uploads keep the hard 409 from day one).
                    if not url_key:
                        self._fail_job(job, "duplicate content_hash")
                        raise ConflictError(
                            "This exact document has already been ingested "
                            f"(document {existing.id}); duplicates are rejected."
                        )
                    # Crawled bytes already known under another URL: treat as
                    # unchanged for that document, no new version.
                    existing.last_checked_at = now
                    self._repo.update_document(existing)
                    job.status = JobStatus.SUCCEEDED
                    job.details = {"document_id": str(existing.id), "outcome": "unchanged"}
                    job = self._repo.update_job(job)
                    return IngestionResult(
                        document=existing, job=job, chunk_count=0, outcome="unchanged"
                    )

            # -- create pending version -------------------------------------
            document = Document(
                title=title,
                source_type=source_type,
                category=category,
                department=department,
                source_url=source_url,
                source_url_key=url_key,
                published_at=published_at,
                last_modified_at=last_modified_at,
                last_checked_at=now,
                status=DocumentStatus.PENDING,
                content_hash=content_hash,
                ingested_by=actor_id,
                version=(prior.version + 1) if prior else 1,
                supersedes_id=prior.id if prior else None,
                # A superseding version is not live until an admin approves
                # it (review sets is_current=True and demotes the prior).
                # Creating it current would collide with the still-current
                # prior under documents_source_url_key_live_idx.
                is_current=prior is None,
                metadata=dict(extra_metadata),
            )
            document = self._repo.create_document(document)

            chunks: list[Chunk] = chunks_fn(document.id)
            if not chunks:
                raise IngestionError("document produced no text chunks")

            try:
                # Contextual embedding (canonical helper): title + section
                # breadcrumb prefix so chunks whose body text is thin (dates,
                # "[Image] evidence") still match queries about their
                # document/heading. Stored content stays verbatim for
                # citations; only the vector sees the prefix.
                embed_texts = [
                    build_embedding_text(title, c.section_path, c.content)
                    for c in chunks
                ]
                try:
                    vectors = self._embedder.embed_texts(
                        embed_texts, task_type="RETRIEVAL_DOCUMENT"  # type: ignore[call-arg]
                    )
                except TypeError:
                    vectors = self._embedder.embed_texts(embed_texts)
            except Exception as exc:  # noqa: BLE001
                raise IngestionError(
                    "Embedding provider failed; check EMBEDDING_PROVIDER / GEMINI_API_KEY."
                ) from exc
            if len(vectors) != len(chunks):
                raise IngestionError("embedding provider returned a mismatched count")
            for vector in vectors:
                try:
                    validate_embedding(vector, self._embedder.dim)
                except ValueError as exc:
                    raise IngestionError(f"invalid embedding returned: {exc}") from exc

            model_name = getattr(self._settings, "gemini_embedding_model", None)
            contents = [
                DocumentContent(
                    document_id=document.id,
                    page_number=chunk.page_number,
                    section_title=chunk.section_title,
                    section_path=chunk.section_path,
                    content=chunk.content,
                    chunk_index=chunk.chunk_index,
                    chunk_size=chunk.chunk_size,
                    chunk_overlap=chunk.chunk_overlap,
                    embedding=vector,
                    # Provenance (Phase 3): lets an audit detect cohort
                    # divergence (provider/model/dim/input drift) without
                    # re-embedding. Input itself is NOT stored.
                    metadata={
                        "embedding_provider": self._settings.embedding_provider,
                        "embedding_model": model_name,
                        "embedding_dim": self._embedder.dim,
                        "embedding_input_hash": embedding_input_hash(text),
                    },
                )
                for chunk, vector, text in zip(chunks, vectors, embed_texts, strict=True)
            ]

            # Persist raw bytes for PDFs (uploads/crawls). HTML pages are
            # re-fetchable from source_url; storing them too keeps the
            # evidence auditable offline.
            suffix = "pdf" if data[:5] == b"%PDF-" else "html"
            storage_path = f"uploads/{document.id}.{suffix}"
            self._storage.put(storage_path, data)
            document.file_path = storage_path
            document = self._repo.update_document(document)
            self._repo.add_contents(contents)

            if prior is not None:
                prior.superseded_by_id = document.id
                self._repo.update_document(prior)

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
                        "version": document.version,
                        "supersedes_id": str(prior.id) if prior else None,
                    },
                )
            )
            job.status = JobStatus.SUCCEEDED
            job.details = {"document_id": str(document.id), "chunks": len(contents)}
            job = self._repo.update_job(job)
            logger.info(
                "Ingested document %s (%s) v%d — %d chunks, status=pending",
                document.id, title, document.version, len(contents),
            )
            return IngestionResult(document=document, job=job, chunk_count=len(contents))

        except (IngestionError, PdfValidationError, ConflictError):
            raise
        except ValueError as exc:
            # Repository uniqueness races (duplicate hash / chunk index).
            message = str(exc)
            if "duplicate" in message.lower():
                self._fail_job(job, f"duplicate: {message}")
                raise ConflictError(message) from exc
            self._fail_job(job, f"{type(exc).__name__}: {exc}")
            raise IngestionError("The document could not be processed.") from exc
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


def _pdf_published_at(parsed: ParsedPdf) -> datetime | None:
    """Best-effort PDF publication date from metadata — never invented."""
    raw = (parsed.metadata.get("creationDate") or parsed.metadata.get("modDate") or "").strip()
    if raw.startswith("D:") and len(raw) >= 10:
        try:
            return datetime.strptime(raw[2:10], "%Y%m%d").replace(tzinfo=UTC)
        except ValueError:
            return None
    return None
