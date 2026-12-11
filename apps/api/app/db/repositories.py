"""Repository layer.

Two implementations of one protocol:

- :class:`InMemoryRepository` — zero-dependency store used for local
  development and the test suite. It implements the *same* invariants as
  the SQL schema (pending-by-default, hash uniqueness among live
  documents, approved+current filtering).
- :class:`SupabaseRepository` — talks to Supabase PostgreSQL. Reads go
  through the anon key when available (RLS still applies); writes always
  use the service-role client on the server.

Vector similarity search (pgvector) and keyword retrieval are M4 concerns;
this layer intentionally exposes plain data access only.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from app.core.config import Settings
from app.db.models import (
    AuditLog,
    Document,
    DocumentContent,
    DocumentStatus,
    IngestionJob,
    JobStatus,
)

logger = logging.getLogger(__name__)


class Repository(Protocol):
    # -- documents -----------------------------------------------------------
    def create_document(self, document: Document) -> Document: ...
    def get_document(self, document_id: uuid.UUID) -> Document | None: ...
    def get_document_by_hash(self, content_hash: str) -> Document | None: ...
    def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Document]: ...
    def update_document(self, document: Document) -> Document: ...
    def archive_document(self, document_id: uuid.UUID) -> Document | None: ...

    # -- chunks --------------------------------------------------------------
    def add_contents(self, contents: list[DocumentContent]) -> list[DocumentContent]: ...
    def list_contents(self, document_id: uuid.UUID) -> list[DocumentContent]: ...

    # -- audit ---------------------------------------------------------------
    def add_audit_log(self, entry: AuditLog) -> AuditLog: ...
    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLog]: ...

    # -- jobs ----------------------------------------------------------------
    def create_job(self, job: IngestionJob) -> IngestionJob: ...
    def update_job(self, job: IngestionJob) -> IngestionJob: ...
    def get_job(self, job_id: uuid.UUID) -> IngestionJob | None: ...
    def list_jobs(
        self, *, status: JobStatus | None = None, limit: int = 100
    ) -> list[IngestionJob]: ...


# ============================================================================
# In-memory implementation
# ============================================================================
class InMemoryRepository:
    """Deterministic, dependency-free repository for local dev and tests."""

    def __init__(self) -> None:
        self._documents: dict[uuid.UUID, Document] = {}
        self._contents: dict[uuid.UUID, list[DocumentContent]] = {}
        self._audit_logs: list[AuditLog] = []
        self._jobs: dict[uuid.UUID, IngestionJob] = {}

    # -- documents -----------------------------------------------------------
    def create_document(self, document: Document) -> Document:
        if document.content_hash:
            existing = self.get_document_by_hash(document.content_hash)
            if existing is not None:
                raise ValueError(
                    f"duplicate content_hash {document.content_hash[:12]}… "
                    f"(existing document {existing.id})"
                )
        document.ingested_at = datetime.now(UTC)
        document.updated_at = document.ingested_at
        self._documents[document.id] = document
        self._contents.setdefault(document.id, [])
        return document

    def get_document(self, document_id: uuid.UUID) -> Document | None:
        return self._documents.get(document_id)

    def get_document_by_hash(self, content_hash: str) -> Document | None:
        for doc in self._documents.values():
            if doc.content_hash == content_hash and doc.status != DocumentStatus.ARCHIVED:
                return doc
        return None

    def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Document]:
        items = list(self._documents.values())
        if status is not None:
            items = [d for d in items if d.status == status]
        if category is not None:
            items = [d for d in items if d.category == category]
        items.sort(key=lambda d: d.ingested_at, reverse=True)
        return items[offset : offset + limit]

    def update_document(self, document: Document) -> Document:
        if document.id not in self._documents:
            raise KeyError(f"document {document.id} not found")
        document.updated_at = datetime.now(UTC)
        self._documents[document.id] = document
        return document

    def archive_document(self, document_id: uuid.UUID) -> Document | None:
        doc = self._documents.get(document_id)
        if doc is None:
            return None
        doc.status = DocumentStatus.ARCHIVED
        doc.is_current = False
        return self.update_document(doc)

    # -- chunks ----------------------------------------------------------------
    def add_contents(self, contents: list[DocumentContent]) -> list[DocumentContent]:
        seen_indexes: set[tuple[uuid.UUID, int]] = {
            (c.document_id, c.chunk_index)
            for chunks in self._contents.values()
            for c in chunks
        }
        for chunk in contents:
            key = (chunk.document_id, chunk.chunk_index)
            if key in seen_indexes:
                raise ValueError(
                    f"duplicate chunk_index {chunk.chunk_index} "
                    f"for document {chunk.document_id}"
                )
            seen_indexes.add(key)
        for chunk in contents:
            self._contents.setdefault(chunk.document_id, []).append(chunk)
        return contents

    def list_contents(self, document_id: uuid.UUID) -> list[DocumentContent]:
        return sorted(self._contents.get(document_id, []), key=lambda c: c.chunk_index)

    # -- audit -----------------------------------------------------------------
    def add_audit_log(self, entry: AuditLog) -> AuditLog:
        self._audit_logs.append(entry)
        return entry

    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLog]:
        return list(reversed(self._audit_logs))[:limit]

    # -- jobs ------------------------------------------------------------------
    def create_job(self, job: IngestionJob) -> IngestionJob:
        self._jobs[job.id] = job
        return job

    def update_job(self, job: IngestionJob) -> IngestionJob:
        if job.id not in self._jobs:
            raise KeyError(f"job {job.id} not found")
        self._jobs[job.id] = job
        return job

    def get_job(self, job_id: uuid.UUID) -> IngestionJob | None:
        return self._jobs.get(job_id)

    def list_jobs(self, *, status: JobStatus | None = None, limit: int = 100) -> list[IngestionJob]:
        items = list(self._jobs.values())
        if status is not None:
            items = [j for j in items if j.status == status]
        items.sort(key=lambda j: j.created_at, reverse=True)
        return items[:limit]


# ============================================================================
# Supabase implementation
# ============================================================================
class SupabaseRepository:
    """Supabase-backed repository.

    Uses the service-role client (server-side only) for writes and reads, so
    RLS bypass happens exclusively inside the trusted backend process. Row
    Level Security still protects any direct client access.
    """

    def __init__(self, settings: Settings) -> None:
        try:
            from supabase import Client, create_client
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "supabase package is not installed; "
                "install it with: uv pip install supabase"
            ) from exc

        self._client: Client = create_client(
            settings.supabase_url, settings.supabase_service_role_key
        )

    # -- helpers ---------------------------------------------------------------
    @staticmethod
    def _to_document(row: dict[str, Any]) -> Document:
        return Document(**row)

    @staticmethod
    def _from_document(document: Document) -> dict[str, Any]:
        data = document.model_dump(mode="json")
        return data

    # -- documents ---------------------------------------------------------------
    def create_document(self, document: Document) -> Document:
        payload = self._from_document(document)
        result = (
            self._client.table("documents")
            .insert(payload)
            .execute()
        )
        rows = getattr(result, "data", []) or []
        if not rows:
            raise RuntimeError("insert into documents returned no rows")
        return self._to_document(rows[0])

    def get_document(self, document_id: uuid.UUID) -> Document | None:
        result = (
            self._client.table("documents")
            .select("*")
            .eq("id", str(document_id))
            .maybe_single()
            .execute()
        )
        if not result.data:
            return None
        return self._to_document(result.data)

    def get_document_by_hash(self, content_hash: str) -> Document | None:
        result = (
            self._client.table("documents")
            .select("*")
            .eq("content_hash", content_hash)
            .neq("status", DocumentStatus.ARCHIVED.value)
            .maybe_single()
            .execute()
        )
        if not result.data:
            return None
        return self._to_document(result.data)

    def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        category: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Document]:
        query = self._client.table("documents").select("*")
        if status is not None:
            query = query.eq("status", status.value)
        if category is not None:
            query = query.eq("category", category)
        result = query.order("ingested_at", desc=True).range(offset, offset + limit - 1).execute()
        return [self._to_document(row) for row in (result.data or [])]

    def update_document(self, document: Document) -> Document:
        payload = self._from_document(document)
        payload.pop("id", None)
        result = (
            self._client.table("documents")
            .update(payload)
            .eq("id", str(document.id))
            .execute()
        )
        rows = getattr(result, "data", []) or []
        if not rows:
            raise KeyError(f"document {document.id} not found")
        return self._to_document(rows[0])

    def archive_document(self, document_id: uuid.UUID) -> Document | None:
        doc = self.get_document(document_id)
        if doc is None:
            return None
        doc.status = DocumentStatus.ARCHIVED
        doc.is_current = False
        return self.update_document(doc)

    # -- chunks -------------------------------------------------------------------
    def add_contents(self, contents: list[DocumentContent]) -> list[DocumentContent]:
        if not contents:
            return []
        payloads: list[dict[str, Any]] = []
        for chunk in contents:
            data = chunk.model_dump(mode="json")
            # search_vector is a generated column; never send it.
            data.pop("search_vector", None)
            payloads.append(data)
        result = self._client.table("document_contents").insert(payloads).execute()
        rows = getattr(result, "data", []) or []
        return [DocumentContent(**row) for row in rows]

    def list_contents(self, document_id: uuid.UUID) -> list[DocumentContent]:
        result = (
            self._client.table("document_contents")
            .select("*")
            .eq("document_id", str(document_id))
            .order("chunk_index")
            .execute()
        )
        return [DocumentContent(**row) for row in (result.data or [])]

    # -- audit ----------------------------------------------------------------------
    def add_audit_log(self, entry: AuditLog) -> AuditLog:
        payload = entry.model_dump(mode="json")
        result = self._client.table("audit_logs").insert(payload).execute()
        rows = getattr(result, "data", []) or []
        return AuditLog(**rows[0]) if rows else entry

    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLog]:
        result = (
            self._client.table("audit_logs")
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return [AuditLog(**row) for row in (result.data or [])]

    # -- jobs -----------------------------------------------------------------------
    def create_job(self, job: IngestionJob) -> IngestionJob:
        payload = job.model_dump(mode="json")
        result = self._client.table("ingestion_jobs").insert(payload).execute()
        rows = getattr(result, "data", []) or []
        return IngestionJob(**rows[0]) if rows else job

    def update_job(self, job: IngestionJob) -> IngestionJob:
        payload = job.model_dump(mode="json")
        payload.pop("id", None)
        result = (
            self._client.table("ingestion_jobs")
            .update(payload)
            .eq("id", str(job.id))
            .execute()
        )
        rows = getattr(result, "data", []) or []
        if not rows:
            raise KeyError(f"job {job.id} not found")
        return IngestionJob(**rows[0])

    def get_job(self, job_id: uuid.UUID) -> IngestionJob | None:
        result = (
            self._client.table("ingestion_jobs")
            .select("*")
            .eq("id", str(job_id))
            .maybe_single()
            .execute()
        )
        if not result.data:
            return None
        return IngestionJob(**result.data)

    def list_jobs(self, *, status: JobStatus | None = None, limit: int = 100) -> list[IngestionJob]:
        query = self._client.table("ingestion_jobs").select("*")
        if status is not None:
            query = query.eq("status", status.value)
        result = query.order("created_at", desc=True).limit(limit).execute()
        return [IngestionJob(**row) for row in (result.data or [])]


def build_repository(settings: Settings) -> Repository:
    """Select the repository implementation from configuration."""
    if settings.supabase_configured:
        logger.info("Using SupabaseRepository (URL=%s)", settings.supabase_url[:40])
        return SupabaseRepository(settings)
    logger.warning(
        "Supabase not configured — using InMemoryRepository (local dev/tests only)"
    )
    return InMemoryRepository()
