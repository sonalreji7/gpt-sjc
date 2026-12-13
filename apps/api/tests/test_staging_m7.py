"""M7 staging loader tests — mapping, quarantine, idempotency, guards.

All tests run against ``FakeStagingAdapter`` (in-memory); no network, no
Supabase, no embeddings. The real-corpus test is skipped when
``corpus-staging/`` is absent (it is git-ignored local state).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ingestion.staging.adapter import (
    FakeStagingAdapter,
    PRODUCTION_SENSITIVE_REF,
    StagingTargetError,
    assert_staging_target,
)
from ingestion.staging.loader import (
    CorpusInputs,
    load_corpus,
    plan_dry_run,
    run_loader,
)
from ingestion.staging.mapping import (
    chunk_row_id,
    map_corpus,
    map_document,
    retrieval_eligible,
)

NOW = datetime(2026, 12, 13, tzinfo=UTC)
DOC_ID = "254b2644-5df9-5b7c-ace4-6b113acdf1bb"


def _doc(**overrides):
    doc = {
        "document_id": DOC_ID,
        "title": "Admissions",
        "canonical_url": "https://sjdevagiri.ac.in/admission/",
        "kind": "html",
        "status_final": "extracted",
        "published_at": "2026-01-01T00:00:00+00:00",
        "content_sha256": "a" * 64,
        "provenance": "m2_clean",
    }
    doc.update(overrides)
    return doc


def _chunk(**overrides):
    chunk = {
        "document_id": DOC_ID,
        "kind": "html",
        "chunk_index": 0,
        "page_number": None,
        "section_title": "Admissions",
        "section_path": "Admissions",
        "content": "Admission details here.",
        "chunk_size": 23,
        "chunk_overlap": 0,
        "content_sha256": "b" * 64,
        "status": "ready",
        "embedding_input": "Admissions\nAdmission details here.",
        "provenance": {"source_url": "https://sjdevagiri.ac.in/admission/"},
    }
    chunk.update(overrides)
    return chunk


def _inputs(docs, chunks) -> CorpusInputs:
    return CorpusInputs(
        documents=docs,
        chunks=chunks,
        source_manifest={},
        review_queue=[],
        checksums={},
    )


# -- deterministic mapping --------------------------------------------------
def test_document_id_preserved_and_pending():
    md = map_document(_doc(), ingested_at=NOW)
    assert md.row["id"] == DOC_ID  # corpus identity preserved verbatim
    assert md.row["status"] == "pending"
    assert md.row["is_current"] is True
    assert md.row["source_url_key"] == "https://sjdevagiri.ac.in/admission/"
    assert md.row["embedding"] if "embedding" in md.row else True
    assert md.row["metadata"]["corpus_content_sha256"] == "a" * 64


def test_chunk_id_deterministic():
    pk = uuid.UUID(DOC_ID)
    assert chunk_row_id(pk, 0) == chunk_row_id(pk, 0)
    assert chunk_row_id(pk, 0) != chunk_row_id(pk, 1)
    mapped = map_corpus([_doc()], [_chunk()], ingested_at=NOW)
    row = mapped.chunks[0].row
    assert row["id"] == str(chunk_row_id(pk, 0))
    assert row["embedding"] is None  # M7 generates no embeddings
    assert row["document_id"] == DOC_ID


def test_pdf_document_has_no_url_key():
    doc = _doc(
        kind="pdf",
        canonical_url="https://sjdevagiri.ac.in/x.pdf",
        content_sha256=None,
        sha256="c" * 64,
    )
    md = map_document(doc, ingested_at=NOW)
    assert md.row["source_url_key"] is None
    assert md.row["content_hash"] == "c" * 64


# -- quarantine / skip policy -------------------------------------------------
def test_quarantined_document_and_its_chunks_excluded():
    docs = [
        _doc(),
        _doc(
            document_id="11111111-2222-3333-4444-555555555555",
            status_final="SCANNED_PDF_UNPROCESSED",
            kind="pdf",
            canonical_url="https://sjdevagiri.ac.in/scan.pdf",
        ),
    ]
    chunks = [
        _chunk(),
        _chunk(
            document_id="11111111-2222-3333-4444-555555555555",
            status="ready",
        ),
        _chunk(chunk_index=1, status="IMAGE_ONLY_UNPROCESSED", content="[Image] x"),
    ]
    mapped = map_corpus(docs, chunks, ingested_at=NOW)
    assert [d.document_id for d in mapped.documents] == [DOC_ID]
    assert len(mapped.quarantined_documents) == 1
    assert len(mapped.chunks) == 1
    reasons = {s["reason"] for s in mapped.skipped_chunks}
    assert any("quarantined" in r for r in reasons)
    assert any("not 'ready'" in r for r in reasons)


def test_invalid_document_collected_not_raised():
    mapped = map_corpus(
        [_doc(title=""), _doc()], [_chunk()], ingested_at=NOW
    )
    assert len(mapped.errors) == 1
    assert len(mapped.documents) == 1


# -- idempotency + dry-run ------------------------------------------------------
def test_execute_then_rerun_is_idempotent():
    inputs = _inputs([_doc()], [_chunk(), _chunk(chunk_index=1)])
    adapter = FakeStagingAdapter()
    first = run_loader(inputs, adapter, execute=True, now=NOW)
    assert first.documents_inserted == 1 and first.chunks_inserted == 2
    assert len(adapter.documents) == 1 and len(adapter.contents) == 2

    # P0-1 (insert-only): rerun inserts nothing; existing rows are
    # reported as conflicts and left untouched — never "updated".
    second = run_loader(inputs, adapter, execute=True, now=NOW)
    assert second.documents_inserted == 0 and second.documents_existing == 1
    assert second.chunks_inserted == 0 and second.chunks_existing == 2
    assert len(adapter.documents) == 1 and len(adapter.contents) == 2


def test_dry_run_writes_nothing():
    inputs = _inputs([_doc()], [_chunk()])
    adapter = FakeStagingAdapter()
    manifest = run_loader(inputs, adapter, execute=False, now=NOW)
    assert manifest.mode == "dry-run"
    assert manifest.documents_inserted == 1 and manifest.chunks_inserted == 1
    assert adapter.documents == {} and adapter.contents == {}
    assert adapter.jobs == [] and adapter.audit == []


def test_dry_run_plan_detects_hash_conflict():
    adapter = FakeStagingAdapter()
    other = map_document(
        _doc(document_id="99999999-8888-7777-6666-555555555555"), ingested_at=NOW
    )
    adapter.insert_documents([other.row])  # same content_hash, different id
    mapped = map_corpus([_doc()], [_chunk()], ingested_at=NOW)
    plan = plan_dry_run(mapped, adapter)
    assert any("content_hash" in c for c in plan.conflicts)


def test_batching_splits_rows():
    docs = [_doc()]
    chunks = [_chunk(chunk_index=i) for i in range(5)]
    adapter = FakeStagingAdapter()
    manifest = run_loader(
        _inputs(docs, chunks), adapter, execute=True,
        chunk_batch=2, now=NOW,
    )
    content_batches = [b for b in manifest.batches if b["kind"] == "contents"]
    assert [b["rows"] for b in content_batches] == [2, 2, 1]
    assert manifest.failed == 0


# -- eligibility -----------------------------------------------------------------
def test_nothing_ingested_is_retrieval_eligible():
    inputs = _inputs([_doc()], [_chunk()])
    adapter = FakeStagingAdapter()
    manifest = run_loader(inputs, adapter, execute=True, now=NOW)
    assert manifest.eligible_documents == 0
    assert manifest.eligible_chunks == 0
    doc_row = next(iter(adapter.documents.values()))
    assert retrieval_eligible(doc_row, {}) is False  # pending ⇒ ineligible
    assert retrieval_eligible({**doc_row, "status": "approved"}, {}) is True


# -- staging target guard ---------------------------------------------------------
def test_production_ref_hard_denied():
    with pytest.raises(StagingTargetError):
        assert_staging_target(
            f"https://{PRODUCTION_SENSITIVE_REF}.supabase.co", app_env="local"
        )


def test_empty_url_and_production_env_denied():
    with pytest.raises(StagingTargetError):
        assert_staging_target("", app_env="local")
    with pytest.raises(StagingTargetError):
        assert_staging_target(
            "https://abcdefghijklmnopqrst.supabase.co", app_env="production"
        )
    ref = assert_staging_target(
        "https://abcdefghijklmnopqrst.supabase.co", app_env="local"
    )
    assert ref == "abcdefghijklmnopqrst"


# -- real corpus (local only) -------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[3]
CORPUS = REPO_ROOT / "corpus-staging" / "chunks_final.jsonl"


@pytest.mark.skipif(not CORPUS.is_file(), reason="corpus-staging not present")
def test_real_corpus_counts_and_quarantine():
    inputs = load_corpus(REPO_ROOT / "corpus-staging")  # checksum-verified
    adapter = FakeStagingAdapter()
    manifest = run_loader(inputs, adapter, execute=True, now=NOW)
    assert manifest.documents_total == 890
    assert manifest.documents_quarantined == 442  # 890 − 448 extracted
    assert manifest.documents_inserted == 448
    assert manifest.chunks_total == 1777
    assert manifest.chunks_inserted == 1592
    assert manifest.failed == 0
    assert manifest.eligible_documents == 0 and manifest.eligible_chunks == 0
    assert all(
        r["embedding"] is None for r in adapter.contents.values()
    )
    # Idempotent re-run (insert-only): everything pre-exists → conflicts,
    # zero inserts, zero modifications.
    again = run_loader(inputs, adapter, execute=True, now=NOW)
    assert again.documents_inserted == 0 and again.chunks_inserted == 0
    assert again.documents_existing == 448 and again.chunks_existing == 1592
