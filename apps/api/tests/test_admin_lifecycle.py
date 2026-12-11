"""Stage 4 admin lifecycle tests: metadata edit, supersede/version chain,
retry, audit entries, and error cases (offline, in-memory fakes only).

Uses the shared ``client``/``repo``/``storage`` fixtures from conftest.py
(InMemoryRepository + MemoryStorage + FakeEmbeddingProvider), so no
network and no real Supabase are involved.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.db.models import DocumentStatus
from app.db.repositories import InMemoryRepository
from tests.fixtures.make_pdf import make_pdf

_HTML_PAGE_V1 = b"""
<html lang="en"><head><title>Exam Notice</title></head>
<body>
<h1>Examinations</h1>
<p>Semester exam timetable announced for the odd semester examinations.</p>
<h2>Important dates</h2>
<p>Hall tickets will be issued through the department offices.</p>
</body></html>
"""


def _pdf(label: str) -> bytes:
    """A distinct PDF per label (identical bytes would 409 as duplicates)."""
    return make_pdf([
        f"Official notice {label}. Admissions and examination related "
        "instructions published by the college for students. "
        f"This paragraph uniquely identifies circular {label}."
    ])


def _upload(client: TestClient, label: str, title: str | None = None) -> dict:
    resp = client.post(
        "/api/documents",
        files={"file": (f"notice-{label}.pdf", _pdf(label), "application/pdf")},
        data={"title": title or f"Notice {label}"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _review(client: TestClient, doc_id: str, payload: dict):
    return client.post(f"/api/documents/{doc_id}/review", json=payload)


def _approved(client: TestClient, label: str) -> dict:
    doc = _upload(client, label)
    resp = _review(client, doc["id"], {"action": "approve"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _audit_for(repo: InMemoryRepository, document_id: str) -> list:
    return [
        entry
        for entry in repo.list_audit_logs(limit=200)
        if str(entry.document_id) == document_id
    ]


def _audit_actions(repo: InMemoryRepository, document_id: str) -> list[str]:
    return [entry.action for entry in _audit_for(repo, document_id)]


# ----------------------------------------------------------------------
# (1) Metadata edit applied on review action
# ----------------------------------------------------------------------

def test_review_metadata_edit_applied_on_approve(client: TestClient, repo: InMemoryRepository):
    doc = _upload(client, "meta-approve", title="Old title")

    resp = _review(client, doc["id"], {
        "action": "approve",
        "title": "Corrected admission notice title",
        "department": "Computer Science",
        "category": "admissions",
        "source_url": "https://college.example/notices/meta-approve.html",
        "published_at": "2026-01-15T09:00:00+00:00",
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved"
    assert body["title"] == "Corrected admission notice title"
    assert body["department"] == "Computer Science"
    assert body["category"] == "admissions"
    assert body["source_url"] == "https://college.example/notices/meta-approve.html"
    assert body["published_at"].startswith("2026-01-15T09:00:00")

    # Persisted, not just echoed in the response.
    stored = repo.get_document(uuid.UUID(doc["id"]))
    assert stored is not None
    assert stored.title == "Corrected admission notice title"
    assert stored.department == "Computer Science"
    assert stored.category == "admissions"
    fetched = client.get(f"/api/documents/{doc['id']}").json()
    assert fetched["title"] == "Corrected admission notice title"
    assert fetched["department"] == "Computer Science"


def test_review_metadata_edit_also_applied_on_reject(client: TestClient, repo: InMemoryRepository):
    """Metadata editing applies on ANY review action, not only approve."""
    doc = _upload(client, "meta-reject", title="Original title")

    resp = _review(client, doc["id"], {
        "action": "reject",
        "title": "Retitled before rejection",
        "category": "examinations",
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "rejected"
    assert body["title"] == "Retitled before rejection"
    assert body["category"] == "examinations"

    stored = repo.get_document(uuid.UUID(doc["id"]))
    assert stored.title == "Retitled before rejection"
    assert stored.category == "examinations"


# ----------------------------------------------------------------------
# (2) Supersede-on-approve archives prior, links chain, bumps version
# ----------------------------------------------------------------------

def test_approve_with_supersedes_archives_prior_and_bumps_version(
    client: TestClient, repo: InMemoryRepository
):
    v1 = _approved(client, "chain-v1")
    assert v1["version"] == 1 and v1["status"] == "approved" and v1["is_current"] is True

    v2_pending = _upload(client, "chain-v2")
    resp = _review(client, v2_pending["id"], {
        "action": "approve",
        "supersedes_id": v1["id"],
    })
    assert resp.status_code == 200, resp.text
    v2 = resp.json()
    assert v2["status"] == "approved"
    assert v2["is_current"] is True
    assert v2["supersedes_id"] == v1["id"]
    assert v2["version"] == v1["version"] + 1

    # Prior approved doc: archived + not-current, back-linked, preserved.
    prior = repo.get_document(uuid.UUID(v1["id"]))
    assert prior.status == DocumentStatus.ARCHIVED
    assert prior.is_current is False
    assert prior.superseded_by_id == uuid.UUID(v2["id"])
    fetched_prior = client.get(f"/api/documents/{v1['id']}").json()
    assert fetched_prior["status"] == "archived"
    assert fetched_prior["is_current"] is False
    assert fetched_prior["superseded_by_id"] == v2["id"]
    # Archived prior keeps its chunks (history preserved, not deleted).
    assert client.get(f"/api/documents/{v1['id']}/chunks").json()


def test_explicit_supersede_action_approves_and_archives_prior(
    client: TestClient, repo: InMemoryRepository
):
    v1 = _approved(client, "explicit-v1")
    v2_pending = _upload(client, "explicit-v2")

    resp = _review(client, v2_pending["id"], {
        "action": "supersede",
        "supersedes_id": v1["id"],
    })
    assert resp.status_code == 200, resp.text
    v2 = resp.json()
    assert v2["status"] == "approved"
    assert v2["is_current"] is True
    assert v2["supersedes_id"] == v1["id"]
    assert v2["version"] == v1["version"] + 1

    prior = repo.get_document(uuid.UUID(v1["id"]))
    assert prior.status == DocumentStatus.ARCHIVED
    assert prior.is_current is False
    assert prior.superseded_by_id == uuid.UUID(v2["id"])


# ----------------------------------------------------------------------
# (3) GET /{id}/versions returns chain in order
# ----------------------------------------------------------------------

def test_versions_endpoint_returns_chain_oldest_first(
    client: TestClient, repo: InMemoryRepository
):
    v1 = _approved(client, "versions-v1")
    v2_pending = _upload(client, "versions-v2")
    v2 = _review(client, v2_pending["id"], {
        "action": "approve", "supersedes_id": v1["id"],
    }).json()
    v3_pending = _upload(client, "versions-v3")
    v3 = _review(client, v3_pending["id"], {
        "action": "approve", "supersedes_id": v2["id"],
    }).json()

    expected_ids = [v1["id"], v2["id"], v3["id"]]
    for anchor in expected_ids:
        resp = client.get(f"/api/documents/{anchor}/versions")
        assert resp.status_code == 200, resp.text
        chain = resp.json()
        assert [d["id"] for d in chain] == expected_ids
        assert [d["version"] for d in chain] == [1, 2, 3]
        assert chain[1]["supersedes_id"] == v1["id"]
        assert chain[2]["supersedes_id"] == v2["id"]
        assert chain[0]["superseded_by_id"] == v2["id"]
        assert chain[1]["superseded_by_id"] == v3["id"]


# ----------------------------------------------------------------------
# (4) POST /{id}/retry creates a new pending document from stored bytes
# ----------------------------------------------------------------------

def test_retry_pdf_creates_new_pending_document(
    client: TestClient, repo: InMemoryRepository, storage
):
    doc = _upload(client, "retry-pdf", title="Retry notice")
    assert doc["status"] == "pending"
    original = repo.get_document(uuid.UUID(doc["id"]))
    assert original.file_path and storage.exists(original.file_path)

    resp = client.post(f"/api/documents/{doc['id']}/retry")
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["id"] != doc["id"]
    assert created["status"] == "pending"
    assert created["title"] == "Retry notice"
    assert created["supersedes_id"] == doc["id"]
    assert created["version"] == doc["version"] + 1
    assert created["file_path"] and storage.exists(created["file_path"])

    # New version is fully ingested (chunks embedded), original preserved.
    chunks = client.get(f"/api/documents/{created['id']}/chunks").json()
    assert chunks
    assert all(c["has_embedding"] is True for c in chunks)
    stored_original = repo.get_document(uuid.UUID(doc["id"]))
    assert stored_original.superseded_by_id == uuid.UUID(created["id"])


def test_retry_html_source_url_creates_new_pending_document(
    client: TestClient, repo: InMemoryRepository, storage
):
    """HTML/source_url path: ingest via the unified pipeline (fake
    embedder), then retry must re-ingest stored bytes as a new pending
    version carrying the original source_url."""
    from ingestion.embeddings.provider import FakeEmbeddingProvider

    from app.core.config import Settings
    from app.services.ingestion import IngestionService

    svc = IngestionService(
        settings=Settings(
            _env_file=None,
            embedding_provider="fake",
            storage_backend="memory",
            max_upload_bytes=25 * 1024 * 1024,
        ),
        repository=repo,
        storage=storage,
        embedding_provider=FakeEmbeddingProvider(dim=1024),
    )
    result = svc.ingest_html(
        data=_HTML_PAGE_V1,
        url="https://college.example/exam-notice.html",
        title="Exam Notice",
        category="examinations",
    )
    original = result.document
    assert original.file_path and storage.exists(original.file_path)

    approved = _review(client, str(original.id), {"action": "approve"})
    assert approved.status_code == 200, approved.text

    resp = client.post(f"/api/documents/{original.id}/retry")
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["id"] != str(original.id)
    assert created["status"] == "pending"
    assert created["source_url"] == "https://college.example/exam-notice.html"
    assert created["supersedes_id"] == str(original.id)
    assert created["version"] == original.version + 1
    assert client.get(f"/api/documents/{created['id']}/chunks").json()


# ----------------------------------------------------------------------
# (5) Audit entries
# ----------------------------------------------------------------------

def test_audit_metadata_updated_and_approve_entries(
    client: TestClient, repo: InMemoryRepository
):
    doc = _upload(client, "audit-meta")
    resp = _review(client, doc["id"], {
        "action": "approve",
        "title": "Audited title",
        "category": "admissions",
    })
    assert resp.status_code == 200, resp.text

    actions = _audit_actions(repo, doc["id"])
    assert "document.metadata_updated" in actions
    assert "document.approve" in actions

    by_action = {e.action: e for e in _audit_for(repo, doc["id"])}
    assert by_action["document.metadata_updated"].details["new_status"] == "approved"
    assert by_action["document.approve"].details["category"] == "admissions"
    assert by_action["document.approve"].details["version"] == 1


def test_audit_supersede_entry_written_for_new_version(
    client: TestClient, repo: InMemoryRepository
):
    v1 = _approved(client, "audit-sup-v1")
    v2_pending = _upload(client, "audit-sup-v2")
    resp = _review(client, v2_pending["id"], {
        "action": "supersede",
        "supersedes_id": v1["id"],
    })
    assert resp.status_code == 200, resp.text
    assert "document.supersede" in _audit_actions(repo, v2_pending["id"])


def test_audit_approve_with_supersedes_entry_written(
    client: TestClient, repo: InMemoryRepository
):
    v1 = _approved(client, "audit-appr-v1")
    v2_pending = _upload(client, "audit-appr-v2")
    resp = _review(client, v2_pending["id"], {
        "action": "approve",
        "supersedes_id": v1["id"],
    })
    assert resp.status_code == 200, resp.text
    actions = _audit_actions(repo, v2_pending["id"])
    assert "document.approve" in actions


def test_audit_retried_entry_written_on_retry(
    client: TestClient, repo: InMemoryRepository
):
    doc = _upload(client, "audit-retry")
    resp = client.post(f"/api/documents/{doc['id']}/retry")
    assert resp.status_code == 201, resp.text
    created_id = resp.json()["id"]

    assert "document.retried" in _audit_actions(repo, created_id)
    entry = next(
        e for e in _audit_for(repo, created_id) if e.action == "document.retried"
    )
    assert entry.details["new_status"] == "pending"


# ----------------------------------------------------------------------
# (6) 404 unknown id / 422 invalid action
# ----------------------------------------------------------------------

def test_review_unknown_document_404(client: TestClient):
    resp = _review(client, str(uuid.uuid4()), {"action": "approve"})
    assert resp.status_code == 404


def test_retry_unknown_document_404(client: TestClient):
    resp = client.post(f"/api/documents/{uuid.uuid4()}/retry")
    assert resp.status_code == 404


def test_versions_unknown_document_404(client: TestClient):
    resp = client.get(f"/api/documents/{uuid.uuid4()}/versions")
    assert resp.status_code == 404


def test_review_invalid_action_422_and_status_unchanged(
    client: TestClient, repo: InMemoryRepository
):
    doc = _upload(client, "bad-action")
    resp = _review(client, doc["id"], {"action": "publish"})
    assert resp.status_code == 422

    stored = repo.get_document(uuid.UUID(doc["id"]))
    assert stored.status == DocumentStatus.PENDING


def test_review_supersedes_unknown_document_422(client: TestClient):
    doc = _upload(client, "bad-supersedes")
    resp = _review(client, doc["id"], {
        "action": "approve",
        "supersedes_id": str(uuid.uuid4()),
    })
    assert resp.status_code == 422


def test_review_supersede_self_422(client: TestClient):
    doc = _upload(client, "self-supersede")
    resp = _review(client, doc["id"], {
        "action": "approve",
        "supersedes_id": doc["id"],
    })
    assert resp.status_code == 422
