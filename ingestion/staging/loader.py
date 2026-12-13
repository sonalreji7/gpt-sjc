"""M7 staging loader: mapping → dry-run diff → bounded upsert → manifest.

Pipeline:
1. Load the four immutable M5 artifacts (checksums pinned; see
   ``EXPECTED_SHA256`` — a mismatch aborts before anything else).
2. Map the corpus deterministically (see ``mapping.py``); apply the
   quarantine policy (non-extracted documents and non-ready chunks are
   excluded from writes, recorded with reasons).
3. **Dry-run**: diff planned rows against the adapter's current state —
   expected inserts, pre-existing-ID **conflicts** (never updated),
   uniqueness conflicts, missing fields, eligibility proof. Writes
   nothing.
4. **Execute** (only via the CLI ``--execute`` path, which validates the
   staging target first): bounded-batch **insert-only** writes with
   per-batch retry, then an ingestion job + audit trail. Existing rows
   are never modified — retries and re-runs replay as skips.

No embeddings are generated, nothing is auto-approved, nothing is
deleted. ``embedding`` stays null, so semantic search finds nothing
until a separately-approved embedding pass; keyword search still
requires admin approval (documents land ``pending``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ingestion.staging.adapter import (
    DEFAULT_CHUNK_BATCH,
    DEFAULT_DOCUMENT_BATCH,
    StagingAdapter,
)
from ingestion.staging.mapping import (
    MappedCorpus,
    map_corpus,
    retrieval_eligible,
)

logger = logging.getLogger(__name__)

#: SHA-256 of the verified M5 artifacts (audit baseline, 2026-12-13).
#: The loader refuses to run against different inputs.
EXPECTED_SHA256: dict[str, str] = {
    "documents_final.json": "3d54c94e47c80a231295f60de1cb8e5b86440e2df2b05d3e3c82b56a17ab258d",
    "chunks_final.jsonl": "9f1309adc9590c9ee797825a71e2f599302e9b2c6eadbb8a60a6e9658dd2947b",
    "source_manifest_final.json": "2053c50ae34d6cf3b39eef6519d053bb3debb4a1d6109d8c63f774788a3f1a3d",
    "review_queue_final.json": "8912ed30bf14ea6d6bd477b8353e3089344599a366dca7e6b38c4cfd9d41cf58",
}

RETRY_ATTEMPTS = 3


class ArtifactIntegrityError(RuntimeError):
    """An input artifact's checksum does not match the verified baseline."""


@dataclass
class CorpusInputs:
    documents: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    source_manifest: dict[str, Any]
    review_queue: list[dict[str, Any]]
    checksums: dict[str, str] = field(default_factory=dict)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_corpus(
    staging_dir: Path, *, verify_checksums: bool = True
) -> CorpusInputs:
    """Load the four M5 artifacts; verify pinned SHA-256 when requested."""
    paths = {
        "documents_final.json": staging_dir / "documents_final.json",
        "chunks_final.jsonl": staging_dir / "chunks_final.jsonl",
        "source_manifest_final.json": staging_dir / "source_manifest_final.json",
        "review_queue_final.json": staging_dir / "review_queue_final.json",
    }
    checksums: dict[str, str] = {}
    for name, path in paths.items():
        if not path.is_file():
            raise ArtifactIntegrityError(f"missing corpus artifact: {path}")
        checksums[name] = sha256_file(path)
        if verify_checksums and checksums[name] != EXPECTED_SHA256[name]:
            raise ArtifactIntegrityError(
                f"checksum mismatch for {name}: got {checksums[name]}, "
                f"expected {EXPECTED_SHA256[name]} — inputs must be the "
                "verified M5 artifacts; refusing to proceed."
            )

    documents = json.loads(paths["documents_final.json"].read_text("utf-8"))
    chunks = [
        json.loads(line)
        for line in paths["chunks_final.jsonl"].read_text("utf-8").splitlines()
        if line.strip()
    ]
    source_manifest = json.loads(
        paths["source_manifest_final.json"].read_text("utf-8")
    )
    review_queue = json.loads(paths["review_queue_final.json"].read_text("utf-8"))
    return CorpusInputs(
        documents=documents,
        chunks=chunks,
        source_manifest=source_manifest,
        review_queue=review_queue,
        checksums=checksums,
    )


@dataclass
class DryRunPlan:
    documents_insert: int = 0
    documents_existing: int = 0  # pre-existing IDs → conflicts, never updated
    chunks_insert: int = 0
    chunks_existing: int = 0
    existing_document_ids: list[str] = field(default_factory=list)
    existing_chunk_ids: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    eligible_documents: int = 0
    eligible_chunks: int = 0
    duplicates_within_corpus: int = 0


def plan_dry_run(mapped: MappedCorpus, adapter: StagingAdapter) -> DryRunPlan:
    """Diff mapped rows against adapter state. Pure read; writes nothing.

    Every pre-existing document/chunk ID is a **conflict**: insert-only
    semantics mean it will be left byte-for-byte untouched and reported
    for human investigation — never updated, never downgraded.
    """
    plan = DryRunPlan()

    doc_ids = [d.row["id"] for d in mapped.documents]
    chunk_ids = [c.row["id"] for c in mapped.chunks]
    if len(doc_ids) != len(set(doc_ids)):
        plan.duplicates_within_corpus += len(doc_ids) - len(set(doc_ids))
        plan.conflicts.append("duplicate document ids within corpus")
    natural = [(c.row["document_id"], c.row["chunk_index"]) for c in mapped.chunks]
    if len(natural) != len(set(natural)):
        plan.duplicates_within_corpus += len(natural) - len(set(natural))
        plan.conflicts.append("duplicate (document_id, chunk_index) within corpus")

    existing_docs = adapter.existing_document_ids(doc_ids)
    existing_chunks = adapter.existing_chunk_ids(chunk_ids)
    plan.documents_existing = len(existing_docs)
    plan.documents_insert = len(doc_ids) - plan.documents_existing
    plan.chunks_existing = len(existing_chunks)
    plan.chunks_insert = len(chunk_ids) - plan.chunks_existing
    plan.existing_document_ids = sorted(existing_docs)
    plan.existing_chunk_ids = sorted(existing_chunks)
    for doc_id in plan.existing_document_ids:
        plan.conflicts.append(
            f"document {doc_id} already exists — insert-only: left "
            "unchanged, flagged for human investigation"
        )

    # Uniqueness conflicts vs. *other* live rows (same hash/url, diff id).
    live_hashes = adapter.existing_document_hashes()
    live_urls = adapter.existing_url_keys()
    for d in mapped.documents:
        row = d.row
        ch = row.get("content_hash")
        if ch and ch in live_hashes and live_hashes[ch] != row["id"]:
            plan.conflicts.append(
                f"content_hash of {row['id']} collides with existing {live_hashes[ch]}"
            )
        uk = row.get("source_url_key")
        if uk and uk in live_urls and live_urls[uk] != row["id"]:
            plan.conflicts.append(
                f"source_url_key of {row['id']} collides with existing {live_urls[uk]}"
            )
        for required in ("id", "title", "source_type", "status"):
            if not row.get(required):
                plan.missing_fields.append(f"document {row.get('id')}: missing {required}")

    # Eligibility proof: mapped rows must never be retrieval-eligible.
    eligible_doc_ids = {
        d.row["id"] for d in mapped.documents if retrieval_eligible(d.row, {})
    }
    plan.eligible_documents = len(eligible_doc_ids)
    plan.eligible_chunks = sum(
        1
        for c in mapped.chunks
        if c.row["document_id"] in eligible_doc_ids
    )
    with_embedding = sum(1 for c in mapped.chunks if c.row.get("embedding") is not None)
    if with_embedding:
        plan.conflicts.append(f"{with_embedding} chunks carry embeddings (M7 must not)")
    return plan


@dataclass
class IngestionManifest:
    mode: str  # "dry-run" | "execute"
    started_at: str
    finished_at: str | None = None
    checksums: dict[str, str] = field(default_factory=dict)
    documents_total: int = 0
    documents_inserted: int = 0
    documents_existing: int = 0  # pre-existing IDs: skipped, never updated
    documents_quarantined: int = 0
    chunks_total: int = 0
    chunks_inserted: int = 0
    chunks_existing: int = 0
    chunks_skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    quarantine_reasons: dict[str, int] = field(default_factory=dict)
    skip_reasons: dict[str, int] = field(default_factory=dict)
    eligible_documents: int = 0
    eligible_chunks: int = 0
    conflicts: list[str] = field(default_factory=list)
    batches: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _batched(rows: list[dict[str, Any]], size: int):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def _insert_with_retry(fn, rows: list[dict[str, Any]], label: str, manifest: IngestionManifest) -> bool:
    """Bounded-batch insert-only write with retry. Returns success.

    Retries are safe by construction: adapters only ever insert absent
    PKs, so replaying a partially-applied batch skips what landed and
    inserts the rest — an existing row can never be overwritten here.
    """
    last_exc: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            fn(rows)
            manifest.batches.append(
                {"kind": label, "rows": len(rows), "attempt": attempt, "status": "ok"}
            )
            return True
        except Exception as exc:  # noqa: BLE001 - recorded, batch continues
            last_exc = exc
            manifest.batches.append(
                {
                    "kind": label,
                    "rows": len(rows),
                    "attempt": attempt,
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}"[:300],
                }
            )
            logger.warning("%s batch attempt %d failed: %s", label, attempt, exc)
    manifest.errors.append(f"{label} batch failed after {RETRY_ATTEMPTS} attempts: {last_exc}")
    return False


def run_loader(
    inputs: CorpusInputs,
    adapter: StagingAdapter,
    *,
    execute: bool,
    document_batch: int = DEFAULT_DOCUMENT_BATCH,
    chunk_batch: int = DEFAULT_CHUNK_BATCH,
    now: datetime | None = None,
) -> IngestionManifest:
    """Map → plan → (optionally) insert. Returns the ingestion manifest.

    With ``execute=False`` this is a pure dry-run against the adapter's
    current state (expected inserts + pre-existing-ID conflicts). With
    ``execute=True`` only genuinely-new rows are inserted, in bounded
    batches; chunks are inserted **only** for newly-inserted documents.
    Re-runs are idempotent replay-as-skip; nothing is ever updated.
    """
    started = now or datetime.now(UTC)
    mapped = map_corpus(inputs.documents, inputs.chunks, ingested_at=started)
    plan = plan_dry_run(mapped, adapter)

    manifest = IngestionManifest(
        mode="execute" if execute else "dry-run",
        started_at=started.isoformat(),
        checksums=dict(inputs.checksums),
        documents_total=len(inputs.documents),
        documents_existing=plan.documents_existing,
        documents_quarantined=len(mapped.quarantined_documents),
        chunks_total=len(inputs.chunks),
        chunks_existing=plan.chunks_existing,
        chunks_skipped=len(mapped.skipped_chunks),
        failed=len(mapped.errors),
        errors=list(mapped.errors),
        quarantine_reasons=dict(
            Counter(q["status_final"] for q in mapped.quarantined_documents)
        ),
        skip_reasons=dict(Counter(s["reason"] for s in mapped.skipped_chunks)),
        eligible_documents=plan.eligible_documents,
        eligible_chunks=plan.eligible_chunks,
        conflicts=list(plan.conflicts),
    )
    if plan.missing_fields:
        manifest.errors.extend(plan.missing_fields)
        manifest.failed += len(plan.missing_fields)

    doc_rows = [d.row for d in mapped.documents]
    chunk_rows = [c.row for c in mapped.chunks]

    if not execute:
        manifest.documents_inserted = plan.documents_insert
        manifest.chunks_inserted = plan.chunks_insert
        manifest.finished_at = datetime.now(UTC).isoformat()
        return manifest

    # --- execute path (staging target validated at adapter construction) ---
    existing_doc_ids = set(plan.existing_document_ids)
    new_doc_rows = [r for r in doc_rows if r["id"] not in existing_doc_ids]
    # Chunks only for genuinely-new documents — never for pre-existing
    # ones (approved/archived or otherwise), however they got there.
    new_chunk_rows = [
        r for r in chunk_rows if r["document_id"] not in existing_doc_ids
    ]
    manifest.chunks_skipped += len(chunk_rows) - len(new_chunk_rows)

    job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"m7-staging:{started.isoformat()}"))
    inserted_doc_ids: set[str] = set()
    for batch in _batched(new_doc_rows, document_batch):
        if _insert_with_retry(adapter.insert_documents, batch, "documents", manifest):
            inserted_doc_ids.update(r["id"] for r in batch)
        else:
            manifest.failed += len(batch)
    # Only chunks whose parent actually landed are attempted; the rest
    # are recorded as skipped (parent conflict/failure), never forced.
    allowed_chunk_rows = [
        r for r in new_chunk_rows if r["document_id"] in inserted_doc_ids
    ]
    manifest.chunks_skipped += len(new_chunk_rows) - len(allowed_chunk_rows)
    manifest.documents_inserted = len(inserted_doc_ids)
    for batch in _batched(allowed_chunk_rows, chunk_batch):
        if _insert_with_retry(adapter.insert_contents, batch, "contents", manifest):
            manifest.chunks_inserted += len(batch)
        else:
            manifest.failed += len(batch)

    adapter.record_job(
        {
            "id": job_id,
            "job_type": "html_parse",
            "status": "succeeded" if manifest.failed == 0 else "failed",
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "error_message": None if manifest.failed == 0 else "; ".join(manifest.errors[:5]),
            "details": {
                "milestone": "M7-staging-corpus",
                "documents_inserted": manifest.documents_inserted,
                "documents_existing": manifest.documents_existing,
                "chunks_inserted": manifest.chunks_inserted,
                "chunks_existing": manifest.chunks_existing,
                "quarantined_documents": manifest.documents_quarantined,
                "skipped_chunks": manifest.chunks_skipped,
                "checksums": manifest.checksums,
            },
        }
    )
    # One audit row for the run (per-document audit at this corpus size
    # would flood audit_logs; the manifest carries the detail).
    adapter.record_audit(
        [
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"m7-audit:{job_id}")),
                "actor_id": None,
                "action": "staging_corpus.ingested",
                "document_id": None,
                "details": {
                    "job_id": job_id,
                    "documents_inserted": manifest.documents_inserted,
                    "documents_existing": manifest.documents_existing,
                    "documents_quarantined": manifest.documents_quarantined,
                    "chunks_inserted": manifest.chunks_inserted,
                    "chunks_existing": manifest.chunks_existing,
                    "chunks_skipped": manifest.chunks_skipped,
                    "failed": manifest.failed,
                    "eligible_documents": manifest.eligible_documents,
                    "eligible_chunks": manifest.eligible_chunks,
                },
                "created_at": datetime.now(UTC).isoformat(),
            }
        ]
    )
    manifest.finished_at = datetime.now(UTC).isoformat()
    return manifest
