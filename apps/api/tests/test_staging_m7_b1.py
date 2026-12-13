"""B-1 tests: the ignore-duplicates preference reaches the wire.

Uses a real ``SyncPostgrestClient`` backed by ``httpx.MockTransport``
(no network): every outgoing request is captured, and the stub server
simulates PostgREST ``ON CONFLICT DO NOTHING`` semantics — rows whose
PK already exists are skipped and absent from the response, all other
rows are stored and returned. Also proves genuine errors (500)
propagate instead of masquerading as duplicate skips, and that the
Fake/Supabase adapters honour the same insert-only contract.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from postgrest import SyncPostgrestClient

from ingestion.staging.adapter import (
    FakeStagingAdapter,
    SupabaseStagingAdapter,
)
from ingestion.staging.mapping import map_chunk, map_document

NOW = datetime(2026, 12, 13, tzinfo=UTC)
STAGING_REF = "abcdefghijklmnopqrst"
DOC_ID = "254b2644-5df9-5b7c-ace4-6b113acdf1bb"
CHUNK_ID = "99999999-8888-7777-6666-555555555555"


def _jwt(ref: str = STAGING_REF) -> str:
    import base64

    def seg(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{seg({'alg': 'HS256', 'typ': 'JWT'})}.{seg({'ref': ref, 'role': 'service_role'})}.sig"


_URL = f"https://{STAGING_REF}.supabase.co"


class _StubPostgrest:
    """In-memory PostgREST double honouring resolution=ignore-duplicates."""

    def __init__(self, existing: dict[str, set[str]] | None = None, fail: bool = False):
        self.store: dict[str, dict[str, dict]] = {
            t: {} for t in ("documents", "document_contents")
        }
        for table, ids in (existing or {}).items():
            for i in ids:
                self.store[table][i] = {"id": i, "preexisting": True}
        self.requests: list[httpx.Request] = []
        self.fail = fail

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            return httpx.Response(
                500,
                json={"code": "XX000", "message": "simulated genuine failure"},
            )
        table = request.url.path.rstrip("/").split("/")[-1]
        rows = json.loads(request.content.decode())
        prefer = request.headers.get("Prefer", "")
        inserted = []
        for row in rows:
            if row["id"] in self.store[table]:
                if "resolution=ignore-duplicates" in prefer:
                    continue  # ON CONFLICT DO NOTHING — row untouched
                return httpx.Response(
                    409, json={"code": "23505", "message": "duplicate key"}
                )
            self.store[table][row["id"]] = dict(row)
            inserted.append({"id": row["id"]})
        return httpx.Response(201, json=inserted)


def _adapter(stub: _StubPostgrest) -> SupabaseStagingAdapter:
    key = _jwt()
    client = SyncPostgrestClient(
        _URL + "/rest/v1",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
        http_client=httpx.Client(transport=httpx.MockTransport(stub.handler)),
    )
    return SupabaseStagingAdapter(
        client, supabase_url=_URL, service_role_key=_jwt()
    )


def _doc_row(doc_id: str = DOC_ID) -> dict:
    return map_document(
        {
            "document_id": doc_id,
            "title": "Admissions",
            "canonical_url": "https://sjdevagiri.ac.in/admission/",
            "kind": "html",
            "status_final": "extracted",
            "content_sha256": "a" * 64,
        },
        ingested_at=NOW,
    ).row


def _chunk_row() -> dict:
    return map_chunk(
        {
            "document_id": DOC_ID,
            "chunk_index": 0,
            "content": "Admission details.",
            "status": "ready",
        },
        uuid.UUID(DOC_ID),
    ).row


# -- header proof ---------------------------------------------------------------
def test_prefer_header_on_document_and_chunk_inserts():
    stub = _StubPostgrest()
    adapter = _adapter(stub)
    adapter.insert_documents([_doc_row()])
    adapter.insert_contents([_chunk_row()])
    assert len(stub.requests) == 2
    for req in stub.requests:
        assert "resolution=ignore-duplicates" in req.headers.get("Prefer", ""), (
            f"missing preference on {req.url}: {req.headers.get('Prefer')!r}"
        )
        assert req.method == "POST"
        # Never an update-flavoured request.
        assert "resolution=merge-duplicates" not in req.headers.get("Prefer", "")


# -- duplicate skip, no overwrite --------------------------------------------------
def test_duplicate_document_skipped_and_untouched():
    stub = _StubPostgrest(existing={"documents": {DOC_ID}})
    adapter = _adapter(stub)
    inserted = adapter.insert_documents([_doc_row()])
    assert inserted == []  # reported as not-inserted
    assert stub.store["documents"][DOC_ID] == {"id": DOC_ID, "preexisting": True}


def test_duplicate_chunk_skipped_and_untouched():
    chunk = _chunk_row()
    stub = _StubPostgrest(existing={"document_contents": {chunk["id"]}})
    adapter = _adapter(stub)
    assert adapter.insert_contents([chunk]) == []
    assert stub.store["document_contents"][chunk["id"]] == {
        "id": chunk["id"], "preexisting": True,
    }


def test_new_rows_reported_inserted():
    stub = _StubPostgrest()
    adapter = _adapter(stub)
    assert adapter.insert_documents([_doc_row(), _doc_row(CHUNK_ID)]) == [
        DOC_ID, CHUNK_ID,
    ]
    assert adapter.insert_contents([_chunk_row()]) == [_chunk_row()["id"]]


# -- genuine errors stay visible ------------------------------------------------------
def test_genuine_error_not_misclassified_as_skip():
    stub = _StubPostgrest(fail=True)
    adapter = _adapter(stub)
    with pytest.raises(Exception) as excinfo:  # postgrest.APIError
        adapter.insert_documents([_doc_row()])
    assert "simulated genuine failure" in str(excinfo.value)


# -- fake/supabase contract parity ------------------------------------------------------
def test_fake_adapter_same_insert_only_contract():
    fake = FakeStagingAdapter()
    row = _doc_row()
    assert fake.insert_documents([row]) == []
    snapshot = dict(fake.documents[DOC_ID])
    # Re-insert with mutated payload: must be skipped, never applied.
    mutated = {**row, "status": "approved", "title": "HACKED"}
    assert fake.insert_documents([mutated]) == [DOC_ID]  # skipped IDs returned
    assert fake.documents[DOC_ID] == snapshot
    assert fake.documents[DOC_ID]["status"] == "pending"
