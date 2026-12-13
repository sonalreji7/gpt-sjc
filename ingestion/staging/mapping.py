"""Deterministic ID mapping and corpus-record → row mapping (M7).

The M5 corpus carries its own stable ``document_id`` values (UUIDv5-style,
derived from the canonical URL upstream). M7 preserves them verbatim as
the target ``documents.id`` — re-deriving or re-randomizing IDs would
break chunk→document references and make re-runs non-idempotent. Chunk
row IDs are derived deterministically as ``uuid5(DOCUMENT_NS, …)`` so a
re-run upserts the same rows instead of inserting duplicates.

Approval-state preservation: every ingested document lands as
``pending`` + ``is_current=true`` (mirroring the existing
``IngestionService`` invariant: only the admin review workflow can
approve). Documents whose ``status_final`` is not ``extracted`` are
*quarantined*: recorded with their reason and excluded from the upsert
set entirely, so unprocessed image/scanned-PDF content can never become
retrieval-eligible by accident.

Nothing here touches a database, the network, or an embedding provider.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

# Fixed namespace for deterministic chunk IDs. Changing this value would
# mint a fresh set of chunk rows on the next run; treat as immutable.
CHUNK_NS = uuid.UUID("6d7a1c20-7d3b-5c1a-9e2f-4b8d0a5e6f11")

EXTRACTED = "extracted"


class CorpusValidationError(ValueError):
    """A corpus artifact failed structural validation (no writes made)."""


def parse_dt(value: Any) -> datetime | None:
    """Parse an ISO-8601 corpus timestamp; ``None`` when absent/invalid.

    Publication dates are only ever carried through when the source
    explicitly provides them — never invented (CLAUDE.md directive 2).
    """
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def chunk_row_id(document_pk: uuid.UUID, chunk_index: int) -> uuid.UUID:
    """Deterministic chunk primary key from its natural key."""
    return uuid.uuid5(CHUNK_NS, f"{document_pk}:{chunk_index}")


def source_url_key(url: str | None) -> str | None:
    """Canonical URL identity for ``documents.source_url_key``.

    Reuses the ingestion service's definition (scheme+host+path, query
    kept, fragment dropped) without importing the service layer, so the
    unique-live index semantics match the rest of the pipeline.
    """
    if not url:
        return None
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(url.strip())
    if not parsed.netloc:
        return None
    path = parsed.path or "/"
    return urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, "")
    )


@dataclass(frozen=True)
class MappedDocument:
    row: dict[str, Any]
    document_id: str  # corpus document_id (== row["id"])
    status_final: str
    quarantined: bool


@dataclass(frozen=True)
class MappedChunk:
    row: dict[str, Any]
    document_id: str
    chunk_index: int
    status: str
    retrieval_ready: bool


@dataclass
class MappedCorpus:
    documents: list[MappedDocument] = field(default_factory=list)
    chunks: list[MappedChunk] = field(default_factory=list)
    quarantined_documents: list[dict[str, Any]] = field(default_factory=list)
    skipped_chunks: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def corpus_sha256(document_id: str, chunk_index: int, content: str) -> str:
    """Content fingerprint stored in chunk metadata for change detection."""
    payload = f"{document_id}:{chunk_index}:".encode() + content.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def map_document(doc: dict[str, Any], *, ingested_at: datetime) -> MappedDocument:
    """Map one ``documents_final.json`` record to a ``documents`` row.

    Raises :class:`CorpusValidationError` on structurally invalid input
    (missing identity/title) — callers collect these as failed records
    rather than aborting the whole batch (see loader).
    """
    corpus_id = doc.get("document_id")
    if not corpus_id:
        raise CorpusValidationError("document record missing document_id")
    try:
        pk = uuid.UUID(str(corpus_id))
    except (ValueError, TypeError) as exc:
        raise CorpusValidationError(f"document_id {corpus_id!r} is not a UUID") from exc
    title = (doc.get("title") or "").strip()
    if not title:
        raise CorpusValidationError(f"document {corpus_id} missing title")

    status_final = str(doc.get("status_final") or "")
    kind = str(doc.get("kind") or "")
    canonical_url = doc.get("canonical_url")
    content_hash = doc.get("content_sha256") or doc.get("sha256")
    metadata: dict[str, Any] = {
        "m7_corpus": True,
        "status_final": status_final,
        "kind": kind,
        "corpus_document_id": str(corpus_id),
        "corpus_content_sha256": content_hash,
        "provenance": doc.get("provenance"),
        "flags": doc.get("flags") or [],
        "academic_years": doc.get("academic_years") or [],
        "explicit_dates": doc.get("explicit_dates") or [],
        "chunk_count_reported": doc.get("chunk_count"),
    }
    if doc.get("parents"):
        metadata["parents"] = doc["parents"]
    if doc.get("resources"):
        metadata["resources"] = doc["resources"]

    row: dict[str, Any] = {
        "id": str(pk),
        "title": title,
        "source_url": canonical_url,
        # Corpus HTML/PDF resources are crawl-sourced by definition.
        "source_type": "crawl",
        "file_path": None,
        "category": None,
        "department": None,
        "published_at": parse_dt(doc.get("published_at")),
        "last_modified_at": parse_dt(doc.get("modified_at")),
        "ingested_at": ingested_at,
        "updated_at": ingested_at,
        "status": "pending",  # never auto-approved; review gate decides
        "is_current": True,
        "version": 1,
        "content_hash": content_hash,
        "source_url_key": source_url_key(canonical_url) if kind == "html" else None,
        "metadata": metadata,
    }
    return MappedDocument(
        row=row,
        document_id=str(corpus_id),
        status_final=status_final,
        quarantined=status_final != EXTRACTED,
    )


def map_chunk(chunk: dict[str, Any], document_pk: uuid.UUID) -> MappedChunk:
    """Map one ``chunks_final.jsonl`` record to a ``document_contents`` row.

    Only ``status == "ready"`` chunks are retrieval-ready (keyword lane;
    ``embedding`` stays ``None`` — M7 generates no embeddings). All other
    chunks (e.g. ``IMAGE_ONLY_UNPROCESSED``) are mapped but flagged
    non-ready so the loader can exclude them from the upsert set.
    """
    try:
        chunk_index = int(chunk["chunk_index"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CorpusValidationError("chunk record missing integer chunk_index") from exc
    content = chunk.get("content")
    if content is None:
        raise CorpusValidationError(f"chunk {chunk_index} missing content")
    status = str(chunk.get("status") or "")
    corpus_id = str(chunk.get("document_id"))
    metadata: dict[str, Any] = {
        "m7_corpus": True,
        "corpus_status": status,
        "corpus_content_sha256": chunk.get("content_sha256"),
        "corpus_sha256": corpus_sha256(corpus_id, chunk_index, content),
        "flags": chunk.get("flags") or [],
        "academic_years": chunk.get("academic_years") or [],
        "kind": chunk.get("kind"),
        "source_type_corpus": chunk.get("source_type"),
        "image_url": chunk.get("image_url"),
        "parent_url": chunk.get("parent_url"),
        "provenance": chunk.get("provenance"),
        "embedding_input_sha256": hashlib.sha256(
            str(chunk.get("embedding_input") or "").encode("utf-8")
        ).hexdigest(),
    }
    row: dict[str, Any] = {
        "id": str(chunk_row_id(document_pk, chunk_index)),
        "document_id": str(document_pk),
        "page_number": chunk.get("page_number"),
        "section_title": chunk.get("section_title"),
        "section_path": chunk.get("section_path"),
        "content": content,
        "chunk_index": chunk_index,
        "embedding": None,  # M7: no embeddings without explicit approval
        "chunk_size": chunk.get("chunk_size"),
        "chunk_overlap": chunk.get("chunk_overlap"),
        "metadata": metadata,
    }
    return MappedChunk(
        row=row,
        document_id=corpus_id,
        chunk_index=chunk_index,
        status=status,
        retrieval_ready=status == "ready",
    )


def map_corpus(
    documents: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
    *,
    ingested_at: datetime,
) -> MappedCorpus:
    """Map the full corpus, collecting (not raising) per-record errors.

    Quarantine policy:
    - Documents with ``status_final != "extracted"`` → quarantined, and
      all of their chunks are skipped (recorded with reason).
    - Chunks with ``status != "ready"`` → skipped, recorded with reason.
    - Structurally invalid records → errors list (failed counts).
    """
    mapped = MappedCorpus()
    by_id: dict[str, MappedDocument] = {}
    for doc in documents:
        try:
            md = map_document(doc, ingested_at=ingested_at)
        except CorpusValidationError as exc:
            mapped.errors.append(str(exc))
            continue
        by_id[md.document_id] = md
        if md.quarantined:
            mapped.quarantined_documents.append(
                {
                    "document_id": md.document_id,
                    "status_final": md.status_final,
                    "canonical_url": doc.get("canonical_url"),
                    "title": doc.get("title"),
                }
            )
        else:
            mapped.documents.append(md)

    for chunk in chunks:
        corpus_id = str(chunk.get("document_id") or "")
        parent = by_id.get(corpus_id)
        if parent is None:
            mapped.errors.append(f"chunk references unknown document_id {corpus_id!r}")
            continue
        try:
            mc = map_chunk(chunk, uuid.UUID(parent.row["id"]))
        except CorpusValidationError as exc:
            mapped.errors.append(f"{corpus_id}: {exc}")
            continue
        if parent.quarantined:
            mapped.skipped_chunks.append(
                {
                    "document_id": corpus_id,
                    "chunk_index": mc.chunk_index,
                    "status": mc.status,
                    "reason": f"parent document quarantined ({parent.status_final})",
                }
            )
        elif not mc.retrieval_ready:
            mapped.skipped_chunks.append(
                {
                    "document_id": corpus_id,
                    "chunk_index": mc.chunk_index,
                    "status": mc.status,
                    "reason": "chunk status is not 'ready'",
                }
            )
        else:
            mapped.chunks.append(mc)
    return mapped


def retrieval_eligible(
    document_row: dict[str, Any], chunk_row: dict[str, Any]
) -> bool:
    """Mirror the DB eligibility rule (RPCs + RLS): approved + current.

    M7-ingested rows are ``pending``, so nothing is eligible until a
    human approves — this predicate exists so tests and the dry-run can
    *prove* that property instead of asserting it by convention.
    """
    return (
        document_row.get("status") == "approved"
        and document_row.get("is_current") is True
    )
