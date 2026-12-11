"""HTTP-level tests for /api/documents and /api/jobs."""

from fastapi.testclient import TestClient

from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf


def _upload(client: TestClient, data: bytes, filename: str = "notice.pdf", title: str = "Notice"):
    return client.post(
        "/api/documents",
        files={"file": (filename, data, "application/pdf")},
        data={"title": title},
    )


def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_upload_list_get_chunks_review_flow(client: TestClient):
    data = make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])
    resp = _upload(client, data, title="Admission notice 2026")
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert doc["status"] == "pending"

    # List + filter
    listed = client.get("/api/documents?status=pending").json()
    assert any(d["id"] == doc["id"] for d in listed)

    # Get by id
    fetched = client.get(f"/api/documents/{doc['id']}")
    assert fetched.status_code == 200

    # Chunks with page numbers
    chunks = client.get(f"/api/documents/{doc['id']}/chunks").json()
    assert chunks
    assert any(c["page_number"] == 1 for c in chunks)
    assert all(c["has_embedding"] is True for c in chunks)  # M4: embedded at ingest

    # Approve -> visible/searchable state
    reviewed = client.post(
        f"/api/documents/{doc['id']}/review",
        json={"action": "approve", "category": "admissions"},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["status"] == "approved"

    # Jobs are observable
    jobs = client.get("/api/jobs").json()
    assert any(j["status"] == "succeeded" for j in jobs)


def test_upload_rejects_non_pdf(client: TestClient):
    resp = client.post(
        "/api/documents",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"title": "Bad"},
    )
    assert resp.status_code in (415, 422)


def test_upload_duplicate_returns_409(client: TestClient):
    data = make_pdf([SAMPLE_PAGE_1])
    assert _upload(client, data).status_code == 201
    assert _upload(client, data).status_code == 409


def test_missing_document_404(client: TestClient):
    import uuid

    resp = client.get(f"/api/documents/{uuid.uuid4()}")
    assert resp.status_code == 404
