"""Document endpoints (admin-facing).

All write/review routes require administrator authentication
(:func:`app.api.deps.require_admin`). Uploads are PDF-only; validation
failures map to typed HTTP errors from the ingestion service.

Review workflow (approve/reject) is intentionally minimal here — the full
admin dashboard — but approving is the *only* path that makes a
document searchable, so it lives with the data layer from day one.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from ingestion.embeddings.provider import EmbeddingProvider
from ingestion.parsers.validation import PdfValidationError
from pydantic import BaseModel, Field

from app.api.deps import (
    get_embedding_dep,
    get_repository,
    get_settings,
    get_storage_dep,
    require_admin,
)
from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError
from app.db.models import AuditLog, Document, DocumentStatus, SourceType
from app.db.repositories import Repository
from app.services.ingestion import IngestionService
from app.services.storage import Storage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/documents", tags=["documents"])


# ----------------------------------------------------------------------
# Schemas
# ----------------------------------------------------------------------
class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    source_url: str | None = None
    file_path: str | None = None
    source_type: SourceType
    category: str | None = None
    department: str | None = None
    published_at: datetime | None = None
    ingested_at: datetime
    status: DocumentStatus
    content_hash: str | None = None
    version: int
    is_current: bool
    supersedes_id: uuid.UUID | None = None
    superseded_by_id: uuid.UUID | None = None
    last_checked_at: datetime | None = None
    last_verified_at: datetime | None = None
    last_modified_at: datetime | None = None


class ChunkOut(BaseModel):
    chunk_index: int
    page_number: int | None = None
    section_title: str | None = None
    section_path: str | None = None
    content: str
    has_embedding: bool


class ReviewRequest(BaseModel):
    action: str = Field(
        description="'approve' | 'reject' | 'archive' | 'supersede'"
    )
    category: str | None = None
    published_at: datetime | None = None
    # Metadata editing — applied on ANY review action.
    title: str | None = None
    department: str | None = None
    source_url: str | None = None
    # Version linking: on approve/supersede, the referenced older version is
    # archived + marked not-current and this document supersedes it.
    supersedes_id: uuid.UUID | None = None


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _to_out(document: Document) -> DocumentOut:
    return DocumentOut(**document.model_dump())


def _ingestion(
    settings: Settings,
    repo: Repository,
    storage: Storage,
    embedder: EmbeddingProvider,
) -> IngestionService:
    return IngestionService(
        settings=settings,
        repository=repo,
        storage=storage,
        embedding_provider=embedder,
    )


# ----------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------
@router.post("", response_model=DocumentOut, status_code=201, dependencies=[Depends(require_admin)])
async def upload_document(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    category: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
    repo: Repository = Depends(get_repository),
    storage: Storage = Depends(get_storage_dep),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
) -> DocumentOut:
    data = await file.read()
    service = _ingestion(settings, repo, storage, embedder)
    try:
        result = service.ingest_pdf(
            data=data,
            filename=file.filename,
            title=title or (file.filename or "Untitled document"),
            category=category,
            source_type=SourceType.UPLOAD,
        )
    except PdfValidationError as exc:
        status = {
            "empty": 422,
            "too_large": 413,
            "not_pdf": 415,
            "bad_extension": 415,
        }.get(exc.kind, 422)
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.message) from exc
    except AppError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return _to_out(result.document)


@router.get("", response_model=list[DocumentOut])
def list_documents(
    status: DocumentStatus | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    repo: Repository = Depends(get_repository),
) -> list[DocumentOut]:
    docs = repo.list_documents(status=status, category=category, limit=limit, offset=offset)
    return [_to_out(d) for d in docs]


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
) -> DocumentOut:
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return _to_out(doc)


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
def list_chunks(
    document_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
) -> list[ChunkOut]:
    if repo.get_document(document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return [
        ChunkOut(
            chunk_index=c.chunk_index,
            page_number=c.page_number,
            section_title=c.section_title,
            section_path=c.section_path,
            content=c.content,
            has_embedding=c.embedding is not None,
        )
        for c in repo.list_contents(document_id)
    ]


@router.post(
    "/{document_id}/review",
    response_model=DocumentOut,
    dependencies=[Depends(require_admin)],
)
def review_document(
    document_id: uuid.UUID,
    payload: ReviewRequest,
    request: Request,
    repo: Repository = Depends(get_repository),
) -> DocumentOut:
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    action = payload.action.lower()

    # Metadata editing applies on ANY action (before the status transition).
    metadata_changed = False
    if payload.title is not None:
        doc.title = payload.title
        metadata_changed = True
    if payload.department is not None:
        doc.department = payload.department
        metadata_changed = True
    if payload.source_url is not None:
        doc.source_url = payload.source_url
        metadata_changed = True
    if payload.category is not None:
        doc.category = payload.category
        metadata_changed = True
    if payload.published_at is not None:
        doc.published_at = payload.published_at
        metadata_changed = True

    prior: Document | None = None
    if payload.supersedes_id is not None and action in ("approve", "supersede"):
        prior = repo.get_document(payload.supersedes_id)
        if prior is None:
            raise HTTPException(
                status_code=422,
                detail=f"supersedes document {payload.supersedes_id} not found.",
            )
        if prior.id == doc.id:
            raise HTTPException(
                status_code=422, detail="A document cannot supersede itself."
            )

    if action == "approve":
        if doc.status == DocumentStatus.ARCHIVED:
            raise HTTPException(
                status_code=409,
                detail="Archived documents cannot be approved; ingest a new version instead.",
            )
        doc.status = DocumentStatus.APPROVED
        doc.is_current = True
    elif action == "supersede":
        # Explicit supersede: this (approved) version replaces the linked
        # older one. If this doc is not approved yet, approving it now is
        # what "supersede" means — visibility changes are always explicit.
        if doc.status == DocumentStatus.ARCHIVED:
            raise HTTPException(
                status_code=409,
                detail="Archived documents cannot supersede; ingest a new version instead.",
            )
        doc.status = DocumentStatus.APPROVED
        doc.is_current = True
    elif action == "reject":
        doc.status = DocumentStatus.REJECTED
    elif action == "archive":
        doc.status = DocumentStatus.ARCHIVED
        doc.is_current = False
    else:
        raise HTTPException(
            status_code=422,
            detail="action must be approve, reject, archive, or supersede.",
        )

    if prior is not None:
        # Link the chain: this version supersedes the prior; prior leaves
        # the searchable set (archived + not-current) but is preserved.
        doc.supersedes_id = prior.id
        doc.version = max(doc.version, prior.version + 1)
        doc.is_current = True
        prior.status = DocumentStatus.ARCHIVED
        prior.is_current = False
        prior.superseded_by_id = doc.id
        repo.update_document(prior)

    doc.reviewed_at = datetime.now(UTC)
    updated = repo.update_document(doc)
    if metadata_changed:
        _audit(repo, request, "document.metadata_updated", updated)
    # Audit every administrative review decision with the verified actor.
    _audit(repo, request, f"document.{action}", updated)
    logger.info("Document %s reviewed: action=%s -> status=%s", document_id, action, updated.status)
    return _to_out(updated)


def _audit(repo: Repository, request: Request, action: str, doc: Document) -> None:
    """Write an audit entry with the verified actor; never break the action."""
    identity = getattr(request.state, "admin_identity", None)
    actor_kind = getattr(identity, "kind", "unconfigured-local")
    actor_label = getattr(identity, "identifier", "local-dev")
    try:
        repo.add_audit_log(
            AuditLog(
                action=action,
                document_id=doc.id,
                details={
                    "actor_kind": actor_kind,
                    "actor": actor_label,
                    "new_status": str(getattr(doc.status, "value", doc.status)),
                    "category": doc.category,
                    "version": doc.version,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001 - audit must never break the action
        logger.warning("Audit log write failed for document %s: %s", doc.id, exc)


@router.get(
    "/{document_id}/versions",
    response_model=list[DocumentOut],
    dependencies=[Depends(require_admin)],
)
def list_document_versions(
    document_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
) -> list[DocumentOut]:
    """Version chain containing this document, oldest first (§4/§5)."""
    if repo.get_document(document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    chain = repo.list_document_versions(document_id)
    return [_to_out(d) for d in chain]


@router.post(
    "/{document_id}/retry",
    response_model=DocumentOut,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def retry_document(
    document_id: uuid.UUID,
    request: Request,
    settings: Settings = Depends(get_settings),
    repo: Repository = Depends(get_repository),
    storage: Storage = Depends(get_storage_dep),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
) -> DocumentOut:
    """Re-ingest the stored bytes as a fresh pending version (§5 retry).

    The new version goes through the unified pipeline (validation →
    chunk → embed → pending) with the original's metadata; approval is
    still a separate, explicit admin decision.
    """
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if not doc.file_path:
        raise HTTPException(
            status_code=422,
            detail="Document has no stored file to retry from.",
        )
    try:
        data = storage.get(doc.file_path)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=422, detail=f"Stored file unavailable: {exc}"
        ) from exc
    if not data:
        raise HTTPException(status_code=422, detail="Stored file is empty.")

    service = _ingestion(settings, repo, storage, embedder)
    try:
        if data[:5] == b"%PDF-":
            result = service.ingest_pdf(
                data=data,
                filename=doc.file_path.rsplit("/", 1)[-1],
                title=doc.title,
                category=doc.category,
                department=doc.department,
                published_at=doc.published_at,
                source_type=doc.source_type,
                source_url=doc.source_url,
                force_new_version=True,
            )
        elif doc.source_url:
            result = service.ingest_html(
                data=data,
                url=doc.source_url,
                title=doc.title,
                category=doc.category,
                department=doc.department,
                force_new_version=True,
            )
        else:
            raise HTTPException(
                status_code=422,
                detail="Stored content is neither PDF nor URL-backed HTML.",
            )
    except PdfValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.message) from exc
    except AppError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    created = result.document
    # Link the chain explicitly when the pipeline treated this as unchanged
    # (same URL identity): point the retry at the original as its successor
    # only when a genuinely new version was created.
    if result.outcome == "ingested" and doc.id != created.id:
        created.supersedes_id = created.supersedes_id or doc.id
        created.version = max(created.version, doc.version + 1)
        created = repo.update_document(created)
        doc.superseded_by_id = created.id
        repo.update_document(doc)
    _audit(repo, request, "document.retried", created)
    logger.info(
        "Retried document %s -> new document %s (outcome=%s)",
        document_id, created.id, result.outcome,
    )
    return _to_out(created)


@router.delete("/{document_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_document(
    document_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
    storage: Storage = Depends(get_storage_dep),
) -> None:
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if doc.file_path:
        try:
            storage.delete(doc.file_path)
        except Exception as exc:  # noqa: BLE001 - best-effort file cleanup
            logger.warning("Failed to delete stored file for %s: %s", document_id, exc)
    # Archive rather than hard-delete: preserves history and releases the
    # content hash for a corrected re-upload.
    repo.archive_document(document_id)
