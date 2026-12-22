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
    published_at: datetime | None = None
    ingested_at: datetime
    status: DocumentStatus
    content_hash: str | None = None
    version: int
    is_current: bool


class ChunkOut(BaseModel):
    chunk_index: int
    page_number: int | None = None
    section_title: str | None = None
    content: str
    has_embedding: bool


class ReviewRequest(BaseModel):
    action: str = Field(description="'approve' | 'reject' | 'archive'")
    category: str | None = None
    published_at: datetime | None = None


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
async def _read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    """Read an UploadFile incrementally so oversized bodies cannot exhaust RAM."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        piece = await file.read(chunk_size)
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds the maximum allowed size ({max_bytes} bytes).",
            )
        chunks.append(piece)
    return b"".join(chunks)


@router.post(
    "", response_model=DocumentOut, status_code=201, dependencies=[Depends(require_admin)]
)
async def upload_document(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    category: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
    repo: Repository = Depends(get_repository),
    storage: Storage = Depends(get_storage_dep),
    embedder: EmbeddingProvider = Depends(get_embedding_dep),
) -> DocumentOut:
    data = await _read_upload_bounded(file, settings.max_upload_bytes)
    service = _ingestion(settings, repo, storage, embedder)
    try:
        from starlette.concurrency import run_in_threadpool

        result = await run_in_threadpool(
            service.ingest_pdf,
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


@router.get("", response_model=list[DocumentOut], dependencies=[Depends(require_admin)])
def list_documents(
    status: DocumentStatus | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    repo: Repository = Depends(get_repository),
) -> list[DocumentOut]:
    docs = repo.list_documents(status=status, category=category, limit=limit, offset=offset)
    return [_to_out(d) for d in docs]


@router.get("/{document_id}", response_model=DocumentOut, dependencies=[Depends(require_admin)])
def get_document(
    document_id: uuid.UUID,
    repo: Repository = Depends(get_repository),
) -> DocumentOut:
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return _to_out(doc)


@router.get(
    "/{document_id}/chunks",
    response_model=list[ChunkOut],
    dependencies=[Depends(require_admin)],
)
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
    if action == "approve":
        if doc.status == DocumentStatus.ARCHIVED:
            raise HTTPException(
                status_code=409,
                detail="Archived documents cannot be approved; ingest a new version instead.",
            )
        doc.status = DocumentStatus.APPROVED
        doc.is_current = True
        # Approving a superseding version retires its prior from the live
        # set: the partial unique index allows only one current row per
        # source_url_key, so demote first (order matters in live Supabase).
        prior_id = doc.supersedes_id
        if prior_id is not None:
            prior = repo.get_document(prior_id)
            if prior is not None and prior.is_current:
                prior.is_current = False
                repo.update_document(prior)
        if payload.category:
            doc.category = payload.category
        if payload.published_at:
            doc.published_at = payload.published_at
    elif action == "reject":
        doc.status = DocumentStatus.REJECTED
    elif action == "archive":
        doc.status = DocumentStatus.ARCHIVED
        doc.is_current = False
    else:
        raise HTTPException(status_code=422, detail="action must be approve, reject, or archive.")

    doc.reviewed_at = datetime.now(UTC)
    updated = repo.update_document(doc)
    # Audit every administrative review decision with the verified actor
    #. actor_id stays null unless the identity carries a UUID;
    # the human-readable identifier is preserved in details either way.
    identity = getattr(request.state, "admin_identity", None)
    actor_kind = getattr(identity, "kind", "unconfigured-local")
    actor_label = getattr(identity, "identifier", "local-dev")
    try:
        repo.add_audit_log(
            AuditLog(
                action=f"document.{action}",
                document_id=document_id,
                details={
                    "actor_kind": actor_kind,
                    "actor": actor_label,
                    "new_status": str(getattr(updated.status, "value", updated.status)),
                    "category": updated.category,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001 - audit must never break the action
        logger.warning("Audit log write failed for document %s: %s", document_id, exc)
    from app.services.retrieval import invalidate_retrieval_cache

    invalidate_retrieval_cache()
    logger.info("Document %s reviewed: action=%s -> status=%s", document_id, action, updated.status)
    return _to_out(updated)


@router.delete("/{document_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    repo: Repository = Depends(get_repository),
    storage: Storage = Depends(get_storage_dep),
) -> None:
    doc = repo.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    file_deleted = False
    if doc.file_path:
        try:
            storage.delete(doc.file_path)
            file_deleted = True
        except Exception as exc:  # noqa: BLE001 - best-effort file cleanup
            logger.warning("Failed to delete stored file for %s: %s", document_id, exc)
    # Archive rather than hard-delete: preserves history and releases the
    # content hash for a corrected re-upload.
    repo.archive_document(document_id)

    identity = getattr(request.state, "admin_identity", None)
    actor_kind = getattr(identity, "kind", "unconfigured-local")
    actor_label = getattr(identity, "identifier", "local-dev")
    try:
        repo.add_audit_log(
            AuditLog(
                action="document.deleted",
                document_id=document_id,
                details={
                    "actor_kind": actor_kind,
                    "actor": actor_label,
                    "new_status": DocumentStatus.ARCHIVED.value,
                    "file_deleted": file_deleted,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001 - audit must never break the action
        logger.warning("Audit log write failed for delete %s: %s", document_id, exc)

    from app.services.retrieval import invalidate_retrieval_cache

    invalidate_retrieval_cache()
