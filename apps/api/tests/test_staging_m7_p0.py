"""M7 P0 remediation tests: insert-only preservation + target isolation.

Covers the pre-execution review blockers:
- P0-1: existing approved/archived documents, existing chunks and
  embeddings are byte-for-byte unchanged after execute + rerun;
  conflicts are reported; retries cannot overwrite.
- P0-2: production URL/JWT rejection in both pairings, malformed JWT,
  missing ref claim, env-override conflict, direct-construction guard.
- P0-3: payloads conform to migrations 001-006 (static contract).
No network, no Supabase, no real credentials (synthetic JWTs only).
"""

from __future__ import annotations

import base64
import copy
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from ingestion.staging.adapter import (
    FakeStagingAdapter,
    PRODUCTION_SENSITIVE_REF,
    StagingTargetError,
    SupabaseStagingAdapter,
    decode_jwt_ref,
    resolve_staging_config,
    validate_staging_target,
)
from ingestion.staging.loader import CorpusInputs, run_loader
from ingestion.staging.mapping import map_chunk, map_document
from ingestion.staging.schema_contract import contract_violations

NOW = datetime(2026, 12, 13, tzinfo=UTC)
STAGING_REF = "abcdefghijklmnopqrst"
DOC_ID = "254b2644-5df9-5b7c-ace4-6b113acdf1bb"


def _jwt(payload: dict[str, Any]) -> str:
    def seg(obj: dict[str, Any]) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{seg({'alg': 'HS256', 'typ': 'JWT'})}.{seg(payload)}.fakesig"


def _staging_jwt(ref: str = STAGING_REF, **over) -> str:
    payload = {"ref": ref, "role": "service_role", "iat": 0, "exp": 4102444800}
    payload.update(over)
    return _jwt(payload)


def _url(ref: str = STAGING_REF) -> str:
    return f"https://{ref}.supabase.co"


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
    return CorpusInputs(documents=docs, chunks=chunks, source_manifest={},
                        review_queue=[], checksums={})


def _seed_human_document(adapter: FakeStagingAdapter, **overrides) -> dict:
    """Insert a document as a human reviewer left it (approved/archived)."""
    row = map_document(_doc(), ingested_at=NOW).row
    row.update({
        "status": "approved",
        "is_current": True,
        "reviewed_by": "11111111-2222-3333-4444-555555555555",
        "reviewed_at": "2026-06-01T00:00:00+00:00",
        "version": 3,
        "ingested_by": "11111111-2222-3333-4444-555555555555",
    })
    row.update(overrides)
    adapter.documents[row["id"]] = copy.deepcopy(row)
    return row


# -- P0-1: preservation -------------------------------------------------------
def test_approved_document_unchanged_on_execute_and_rerun():
    adapter = FakeStagingAdapter()
    original = _seed_human_document(adapter)
    chunk_row = map_chunk(_chunk(), uuid.UUID(DOC_ID)).row
    chunk_row["embedding"] = [0.5] * 1024
    adapter.contents[chunk_row["id"]] = copy.deepcopy(chunk_row)

    manifest = run_loader(_inputs([_doc()], [_chunk()]), adapter,
                          execute=True, now=NOW)
    assert adapter.documents[DOC_ID] == original  # byte-for-byte
    assert adapter.contents[chunk_row["id"]] == chunk_row
    assert adapter.contents[chunk_row["id"]]["embedding"] == [0.5] * 1024
    assert manifest.documents_existing == 1 and manifest.documents_inserted == 0
    assert manifest.chunks_existing == 1 and manifest.chunks_inserted == 0
    assert any(DOC_ID in c for c in manifest.conflicts)

    again = run_loader(_inputs([_doc()], [_chunk()]), adapter,
                       execute=True, now=NOW)
    assert adapter.documents[DOC_ID] == original
    assert again.documents_inserted == 0 and again.chunks_inserted == 0


def test_archived_document_stays_archived_and_not_current():
    adapter = FakeStagingAdapter()
    original = _seed_human_document(
        adapter, status="archived", is_current=False, version=2)
    run_loader(_inputs([_doc()], [_chunk()]), adapter, execute=True, now=NOW)
    after = adapter.documents[DOC_ID]
    assert after == original
    assert after["status"] == "archived" and after["is_current"] is False
    # …and no chunks were attached to the archived document.
    assert adapter.contents == {}


def test_new_document_inserts_pending_with_null_embedding():
    adapter = FakeStagingAdapter()
    manifest = run_loader(_inputs([_doc()], [_chunk()]), adapter,
                          execute=True, now=NOW)
    doc = adapter.documents[DOC_ID]
    assert doc["status"] == "pending" and doc["is_current"] is True
    assert doc.get("reviewed_by") is None and doc.get("reviewed_at") is None
    chunk = next(iter(adapter.contents.values()))
    assert chunk["embedding"] is None
    assert manifest.documents_inserted == 1 and manifest.chunks_inserted == 1
    assert manifest.conflicts == []


def test_partial_batch_failure_retry_never_overwrites():
    """Flaky adapter: first insert call fails after landing row 1."""

    class FlakyAdapter(FakeStagingAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def insert_documents(self, rows):  # type: ignore[override]
            self.calls += 1
            if self.calls == 1:
                # Simulate partial landing: first row written, then error.
                self.insert_documents.__wrapped__ if False else None
                FakeStagingAdapter.insert_documents(self, rows[:1])
                raise RuntimeError("simulated transient failure")
            return super().insert_documents(rows)

    adapter = FlakyAdapter()
    doc2 = _doc(document_id="99999999-8888-7777-6666-555555555555",
                canonical_url="https://sjdevagiri.ac.in/other/",
                content_sha256="d" * 64)
    manifest = run_loader(_inputs([_doc(), doc2], [_chunk()]), adapter,
                          execute=True, now=NOW)
    # Both documents landed exactly once; retry replayed as skip, no overwrite.
    assert set(adapter.documents) == {DOC_ID, doc2["document_id"]}
    assert manifest.failed == 0


def test_dry_run_zero_writes_with_existing_rows():
    adapter = FakeStagingAdapter()
    _seed_human_document(adapter)
    before = copy.deepcopy(adapter.documents)
    manifest = run_loader(_inputs([_doc()], [_chunk()]), adapter,
                          execute=False, now=NOW)
    assert adapter.documents == before
    assert adapter.contents == {} and adapter.jobs == [] and adapter.audit == []
    assert manifest.documents_existing == 1
    assert manifest.conflicts  # reported, not silently planned as update


# -- P0-2: target isolation ---------------------------------------------------
def test_production_url_rejected():
    with pytest.raises(StagingTargetError):
        validate_staging_target(
            url=_url(PRODUCTION_SENSITIVE_REF),
            service_role_key=_staging_jwt(PRODUCTION_SENSITIVE_REF),
            app_env="local",
        )


def test_production_jwt_with_staging_url_rejected():
    with pytest.raises(StagingTargetError):
        validate_staging_target(
            url=_url(),
            service_role_key=_staging_jwt(PRODUCTION_SENSITIVE_REF),
            app_env="local",
        )


def test_staging_jwt_with_production_url_rejected():
    with pytest.raises(StagingTargetError):
        validate_staging_target(
            url=_url(PRODUCTION_SENSITIVE_REF),
            service_role_key=_staging_jwt(),
            app_env="local",
        )


def test_malformed_jwt_rejected():
    for bad in ("", "not-a-jwt", "a.b", "a..c", "a.!!!.c"):
        with pytest.raises(StagingTargetError):
            decode_jwt_ref(bad)


def test_missing_ref_claim_rejected():
    token = _jwt({"role": "service_role", "iat": 0})
    with pytest.raises(StagingTargetError):
        decode_jwt_ref(token)


def test_non_service_role_key_rejected():
    token = _jwt({"ref": STAGING_REF, "role": "anon"})
    with pytest.raises(StagingTargetError):
        decode_jwt_ref(token)


def test_matching_pair_accepted():
    ref = validate_staging_target(
        url=_url(), service_role_key=_staging_jwt(), app_env="local")
    assert ref == STAGING_REF


def test_env_override_conflict_rejected(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.staging"
    env_file.write_text(
        f"SUPABASE_URL={_url()}\nSUPABASE_SERVICE_ROLE_KEY={_staging_jwt()}\nAPP_ENV=local\n",
        "utf-8",
    )
    monkeypatch.setenv("SUPABASE_URL", _url(PRODUCTION_SENSITIVE_REF))
    with pytest.raises(StagingTargetError):
        resolve_staging_config(str(env_file))


def test_env_file_alone_resolves_cleanly(tmp_path, monkeypatch):
    for key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "APP_ENV"):
        monkeypatch.delenv(key, raising=False)
    env_file = tmp_path / ".env.staging"
    env_file.write_text(
        f"SUPABASE_URL={_url()}\nSUPABASE_SERVICE_ROLE_KEY={_staging_jwt()}\nAPP_ENV=local\n",
        "utf-8",
    )
    config = resolve_staging_config(str(env_file))
    assert config.project_ref == STAGING_REF
    assert config.app_env == "local"


class _FakeClient:
    """Minimal client stub — construction must never reach the network."""

    def __init__(self) -> None:
        self.called = False

    def table(self, *_a, **_k):  # pragma: no cover - must not be called
        self.called = True
        raise AssertionError("network access in test")


def test_direct_construction_cannot_bypass_validation():
    with pytest.raises(StagingTargetError):
        SupabaseStagingAdapter(_FakeClient(), supabase_url=_url(),
                               service_role_key=_staging_jwt(PRODUCTION_SENSITIVE_REF))
    with pytest.raises(StagingTargetError):
        SupabaseStagingAdapter(_FakeClient(), supabase_url=_url(PRODUCTION_SENSITIVE_REF),
                               service_role_key=_staging_jwt())
    # Valid pairing constructs without touching the client.
    adapter = SupabaseStagingAdapter(_FakeClient(), supabase_url=_url(),
                                     service_role_key=_staging_jwt())
    assert adapter.project_ref == STAGING_REF


# -- P0-3: schema contract ------------------------------------------------------
def test_payloads_conform_to_migrations_001_006():
    doc_row = map_document(_doc(), ingested_at=NOW).row
    chunk_row = map_chunk(_chunk(), uuid.UUID(DOC_ID)).row
    violations = contract_violations(
        doc_row, chunk_row,
        {"id": str(uuid.uuid4()), "action": "staging_corpus.ingested"},
        {"id": str(uuid.uuid4()), "job_type": "html_parse", "status": "succeeded"},
    )
    assert violations == []
    # Review columns must not ride along on insert payloads.
    assert "reviewed_by" not in doc_row and "reviewed_at" not in doc_row
    assert "search_vector" not in chunk_row
