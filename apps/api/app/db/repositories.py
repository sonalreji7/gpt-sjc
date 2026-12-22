"""Repository layer.

Two implementations of one protocol:

- :class:`InMemoryRepository` — zero-dependency store used for local
  development and the test suite. It implements the *same* invariants as
  the SQL schema (pending-by-default, hash uniqueness among live
  documents, approved+current filtering).
- :class:`SupabaseRepository` — talks to Supabase PostgreSQL. Reads go
  through the anon key when available (RLS still applies); writes always
  use the service-role client on the server.

The retrieval contract: ``search_similar`` (pgvector cosine in
Supabase, in-Python cosine in memory) and ``search_keyword`` (Postgres FTS
in Supabase, token overlap in memory). Both only ever return chunks whose
parent document is ``approved`` + ``is_current``, matching migration 002.
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from app.core.config import Settings
from app.core.exceptions import RetrievalDatabaseError
from app.db.models import (
    AnswerFeedback,
    AuditLog,
    Document,
    DocumentContent,
    DocumentStatus,
    IngestionJob,
    JobStatus,
    RetrievedChunk,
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
    # -- versioning (§4): stable URL identity + version chains -------------
    def get_document_by_url_key(self, source_url_key: str) -> Document | None: ...
    def list_document_versions(self, document_id: uuid.UUID) -> list[Document]: ...

    # -- chunks --------------------------------------------------------------
    def add_contents(self, contents: list[DocumentContent]) -> list[DocumentContent]: ...
    def list_contents(self, document_id: uuid.UUID) -> list[DocumentContent]: ...

    # -- retrieval --------------------------------------------------------
    def search_similar(
        self, embedding: list[float], *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]: ...
    def search_keyword(
        self, query: str, *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]: ...

    # -- audit ---------------------------------------------------------------
    def add_audit_log(self, entry: AuditLog) -> AuditLog: ...
    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLog]: ...

    # -- answer feedback -----------------------------------------------------
    def add_answer_feedback(self, feedback: AnswerFeedback) -> AnswerFeedback: ...
    def list_answer_feedback(self, *, limit: int = 100) -> list[AnswerFeedback]: ...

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
        self._feedback: list[AnswerFeedback] = []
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

    def get_documents_by_ids(
        self, document_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, Document]:
        return {
            doc_id: self._documents[doc_id]
            for doc_id in document_ids
            if doc_id in self._documents
        }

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

    def get_document_by_url_key(self, source_url_key: str) -> Document | None:
        for doc in self._documents.values():
            if (
                doc.source_url_key == source_url_key
                and doc.is_current
                and doc.status != DocumentStatus.ARCHIVED
            ):
                return doc
        return None

    def list_document_versions(self, document_id: uuid.UUID) -> list[Document]:
        """Full version chain containing `document_id`, oldest first."""
        doc = self._documents.get(document_id)
        if doc is None:
            return []
        # Walk to the root, then forward via superseded_by links.
        root = doc
        seen: set[uuid.UUID] = set()
        while root.supersedes_id and root.supersedes_id in self._documents and root.id not in seen:
            seen.add(root.id)
            root = self._documents[root.supersedes_id]
        chain = [root]
        seen = {root.id}
        current = root
        while current.superseded_by_id and current.superseded_by_id in self._documents:
            nxt = self._documents[current.superseded_by_id]
            if nxt.id in seen:
                break
            chain.append(nxt)
            seen.add(nxt.id)
            current = nxt
        return chain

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

    # -- retrieval (in-Python) ---------------------------------------------
    def _approved_chunks(
        self, category: str | None
    ) -> list[tuple[Document, DocumentContent]]:
        pairs: list[tuple[Document, DocumentContent]] = []
        for doc_id, chunks in self._contents.items():
            doc = self._documents.get(doc_id)
            if doc is None or doc.status != DocumentStatus.APPROVED or not doc.is_current:
                continue
            if category is not None and doc.category != category:
                continue
            pairs.extend((doc, c) for c in chunks)
        return pairs

    @staticmethod
    def _to_retrieved(doc: Document, chunk: DocumentContent, score: float | None) -> RetrievedChunk:
        return RetrievedChunk(
            content_id=chunk.id,
            document_id=doc.id,
            document_title=doc.title,
            source_url=doc.source_url,
            file_path=doc.file_path,
            category=doc.category,
            page_number=chunk.page_number,
            section_title=chunk.section_title,
            section_path=chunk.section_path,
            published_at=doc.published_at,
            last_verified_at=doc.last_verified_at,
            content=chunk.content,
            chunk_index=chunk.chunk_index,
            semantic_score=score,
        )

    def search_similar(
        self, embedding: list[float], *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]:
        def cosine(a: list[float], b: list[float]) -> float:
            if len(a) != len(b):
                return -1.0
            dot = sum(x * y for x, y in zip(a, b, strict=True))
            na = math.sqrt(sum(x * x for x in a)) or 1.0
            nb = math.sqrt(sum(y * y for y in b)) or 1.0
            return dot / (na * nb)

        scored: list[tuple[float, Document, DocumentContent]] = []
        for doc, chunk in self._approved_chunks(category):
            if chunk.embedding is None:
                continue
            scored.append((cosine(embedding, chunk.embedding), doc, chunk))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [self._to_retrieved(d, c, s) for s, d, c in scored[:top_k]]

    def search_keyword(
        self, query: str, *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]:
        # Reuse the query planner's tokenizer (keeping Malayalam combining
        # marks attached). When the query is an FTS quoted OR expression
        # (`"ug" or "fee"`), extract the quoted terms directly so 2-letter
        # acronyms like UG/PG are preserved while bare `or` is ignored.
        from app.services.query import tokenize

        quoted = [q.strip().lower() for q in re.findall(r'"([^"]+)"', query) if q.strip()]
        if quoted:
            tokens = list(dict.fromkeys(quoted))
        else:
            tokens = list(
                dict.fromkeys(
                    t.lower() for t in tokenize(query) if t.lower() != "or" and len(t) >= 2
                )
            )
        if not tokens:
            return []
        scored: list[tuple[float, Document, DocumentContent]] = []
        for doc, chunk in self._approved_chunks(category):
            text = (
                f"{doc.title or ''} {chunk.section_path or ''} "
                f"{chunk.section_title or ''} {chunk.content}"
            )
            doc_tokens = [t.lower() for t in tokenize(text)]
            if not doc_tokens:
                continue
            token_set = set(doc_tokens)
            # Count whole-token matches (and simple prefix stem tolerance for
            # terms >= 4 chars), eliminating substring false positives like
            # 'fee' matching 'coffee' or 'bus' matching 'business'.
            hits = 0
            for tok in tokens:
                hits += doc_tokens.count(tok)
                if len(tok) >= 4:
                    hits += sum(
                        1
                        for dt in token_set
                        if dt != tok
                        and dt.startswith(tok)
                        and len(dt) - len(tok) <= 3
                    )
            if hits:
                scored.append((float(hits), doc, chunk))
        scored.sort(key=lambda t: t[0], reverse=True)
        out: list[RetrievedChunk] = []
        for score, doc, chunk in scored[:top_k]:
            rc = self._to_retrieved(doc, chunk, None)
            rc.keyword_score = score
            rc.sources = ("keyword",)
            out.append(rc)
        return out

    # -- audit -----------------------------------------------------------------
    def add_audit_log(self, entry: AuditLog) -> AuditLog:
        self._audit_logs.append(entry)
        return entry

    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLog]:
        return list(reversed(self._audit_logs))[:limit]

    # -- answer feedback -----------------------------------------------------
    def add_answer_feedback(self, feedback: AnswerFeedback) -> AnswerFeedback:
        self._feedback.append(feedback)
        return feedback

    def list_answer_feedback(self, *, limit: int = 100) -> list[AnswerFeedback]:
        return list(reversed(self._feedback))[:limit]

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

    # Both search_similar and search_keyword RPCs enforce
    # status='approved' AND is_current=true inside Postgres SQL.
    rpc_enforces_approved = True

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
        # maybe_single() returns None (not an empty response) when no row matches.
        if result is None or not getattr(result, "data", None):
            return None
        return self._to_document(cast(dict[str, Any], result.data))

    def get_documents_by_ids(
        self, document_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, Document]:
        if not document_ids:
            return {}
        result = (
            self._client.table("documents")
            .select("*")
            .in_("id", [str(d) for d in document_ids])
            .execute()
        )
        out: dict[uuid.UUID, Document] = {}
        for row in result.data or []:
            doc = self._to_document(cast(dict[str, Any], row))
            out[doc.id] = doc
        return out

    def get_document_by_hash(self, content_hash: str) -> Document | None:
        result = (
            self._client.table("documents")
            .select("*")
            .eq("content_hash", content_hash)
            .neq("status", DocumentStatus.ARCHIVED.value)
            .maybe_single()
            .execute()
        )
        # maybe_single() returns None (not an empty response) when no row matches.
        if result is None or not getattr(result, "data", None):
            return None
        return self._to_document(cast(dict[str, Any], result.data))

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
        return [self._to_document(cast(dict[str, Any], row)) for row in (result.data or [])]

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

    def get_document_by_url_key(self, source_url_key: str) -> Document | None:
        result = (
            self._client.table("documents")
            .select("*")
            .eq("source_url_key", source_url_key)
            .eq("is_current", True)
            .neq("status", DocumentStatus.ARCHIVED.value)
            .maybe_single()
            .execute()
        )
        if result is None or not getattr(result, "data", None):
            return None
        return self._to_document(cast(dict[str, Any], result.data))

    def list_document_versions(self, document_id: uuid.UUID) -> list[Document]:
        """Full version chain containing `document_id`, oldest first."""
        doc = self.get_document(document_id)
        if doc is None:
            return []
        root = doc
        seen: set[uuid.UUID] = {root.id}
        while root.supersedes_id:
            parent = self.get_document(root.supersedes_id)
            if parent is None or parent.id in seen:
                break
            seen.add(parent.id)
            root = parent
        chain = [root]
        current = root
        while current.superseded_by_id:
            nxt = self.get_document(current.superseded_by_id)
            if nxt is None or nxt.id in seen:
                break
            seen.add(nxt.id)
            chain.append(nxt)
            current = nxt
        return chain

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
        if not rows:
            raise RuntimeError("insert into document_contents returned no rows")
        # Return the validated inputs (ids/timestamps already set); pgvector
        # round-trips as a string, so re-parsing rows would need coercion.
        return contents

    def list_contents(self, document_id: uuid.UUID) -> list[DocumentContent]:
        result = (
            self._client.table("document_contents")
            .select("*")
            .eq("document_id", str(document_id))
            .order("chunk_index")
            .execute()
        )
        return [DocumentContent(**cast(dict[str, Any], row)) for row in (result.data or [])]

    # -- retrieval (Supabase RPCs, migration 002) -------------------------
    @staticmethod
    def _row_to_retrieved(row: dict[str, Any], score_key: str) -> RetrievedChunk:
        chunk = RetrievedChunk(
            content_id=uuid.UUID(row["content_id"]) if row.get("content_id") else None,
            document_id=uuid.UUID(row["document_id"]),
            document_title=row.get("document_title"),
            source_url=row.get("source_url"),
            file_path=row.get("file_path"),
            category=row.get("category"),
            page_number=row.get("page_number"),
            section_title=row.get("section_title"),
            section_path=row.get("section_path"),
            published_at=row.get("published_at"),
            last_verified_at=row.get("last_verified_at"),
            content=row.get("content") or "",
            chunk_index=row.get("chunk_index") or 0,
        )
        score = row.get(score_key)
        if score_key == "similarity":
            chunk.semantic_score = float(score) if score is not None else None
            chunk.sources = ("semantic",)
        else:
            chunk.keyword_score = float(score) if score is not None else None
            chunk.sources = ("keyword",)
        return chunk

    def _rpc_retrieval(
        self, rpc_name: str, params: dict[str, Any], score_key: str
    ) -> list[RetrievedChunk]:
        """Execute a retrieval RPC, distinguishing failure from zero results.

        An actual zero-result search returns ``[]`` from a successful
        response. Any transport/DB/malformed-response failure raises
        :class:`RetrievalDatabaseError` with the RPC name and cause type
        (logged server-side; no payloads, rows, or credentials exposed).
        """
        try:
            result = self._client.rpc(rpc_name, params).execute()
        except Exception as exc:  # noqa: BLE001 - re-raised typed below
            logger.warning(
                "retrieval RPC %s failed: %s: %s", rpc_name, type(exc).__name__, exc
            )
            raise RetrievalDatabaseError(rpc_name, exc) from exc
        rows = getattr(result, "data", None)
        if rows is None:
            logger.warning("retrieval RPC %s returned no data payload", rpc_name)
            raise RetrievalDatabaseError(rpc_name)
        if not isinstance(rows, list):
            logger.warning(
                "retrieval RPC %s returned malformed payload type=%s",
                rpc_name,
                type(rows).__name__,
            )
            raise RetrievalDatabaseError(rpc_name)
        try:
            return [self._row_to_retrieved(r, score_key) for r in rows]
        except Exception as exc:  # noqa: BLE001 - malformed row shape
            logger.warning(
                "retrieval RPC %s returned malformed rows: %s: %s",
                rpc_name,
                type(exc).__name__,
                exc,
            )
            raise RetrievalDatabaseError(rpc_name, exc) from exc

    def search_similar(
        self, embedding: list[float], *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]:
        return self._rpc_retrieval(
            "match_document_contents",
            {
                "query_embedding": embedding,
                "match_count": top_k,
                "match_category": category,
            },
            "similarity",
        )

    def search_keyword(
        self, query: str, *, top_k: int = 10, category: str | None = None
    ) -> list[RetrievedChunk]:
        return self._rpc_retrieval(
            "search_document_contents_fts",
            {
                "search_query": query,
                "match_count": top_k,
                "match_category": category,
            },
            "rank",
        )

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
        return [AuditLog(**cast(dict[str, Any], row)) for row in (result.data or [])]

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
        if result is None or not getattr(result, "data", None):
            return None
        return IngestionJob(**cast(dict[str, Any], result.data))

    def list_jobs(self, *, status: JobStatus | None = None, limit: int = 100) -> list[IngestionJob]:
        query = self._client.table("ingestion_jobs").select("*")
        if status is not None:
            query = query.eq("status", status.value)
        result = query.order("created_at", desc=True).limit(limit).execute()
        return [IngestionJob(**cast(dict[str, Any], row)) for row in (result.data or [])]

    # -- answer feedback -----------------------------------------------------
    def add_answer_feedback(self, feedback: AnswerFeedback) -> AnswerFeedback:
        payload = feedback.model_dump(mode="json")
        result = self._client.table("answer_feedback").insert(payload).execute()
        rows = getattr(result, "data", []) or []
        return AnswerFeedback(**cast(dict[str, Any], rows[0])) if rows else feedback

    def list_answer_feedback(self, *, limit: int = 100) -> list[AnswerFeedback]:
        result = (
            self._client.table("answer_feedback")
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return [AnswerFeedback(**cast(dict[str, Any], row)) for row in (result.data or [])]


def build_repository(settings: Settings) -> Repository:
    """Select the repository implementation from configuration."""
    if settings.supabase_configured:
        logger.info("Using SupabaseRepository (URL=%s)", settings.supabase_url[:40])
        return SupabaseRepository(settings)
    logger.warning(
        "Supabase not configured — using InMemoryRepository (local dev/tests only)"
    )
    return InMemoryRepository()
