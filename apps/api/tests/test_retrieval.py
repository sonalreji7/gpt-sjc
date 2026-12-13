"""Retrieval tests: hybrid retrieval (semantic + keyword, approved-only)."""

from fastapi.testclient import TestClient
from ingestion.embeddings.provider import FakeEmbeddingProvider

from app.services.retrieval import RetrievalService
from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf


def _seed(client: TestClient, *, approve: bool = True):
    data = make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])
    resp = client.post(
        "/api/documents",
        files={"file": ("notice.pdf", data, "application/pdf")},
        data={"title": "Admission & exams notice"},
    )
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    if approve:
        r = client.post(
            f"/api/documents/{doc_id}/review",
            json={"action": "approve", "category": "admissions"},
        )
        assert r.status_code == 200, r.text
    return doc_id


def test_search_returns_hits_only_after_approval(client: TestClient, repo):
    # Pending: nothing searchable.
    _seed(client, approve=False)
    resp = client.get("/api/search", params={"q": "admission documents"})
    assert resp.status_code == 200
    assert resp.json()["hits"] == []


def test_search_finds_approved_chunks_with_citations(client: TestClient):
    doc_id = _seed(client, approve=True)
    resp = client.get("/api/search", params={"q": "documents required admission"})
    assert resp.status_code == 200, resp.text
    hits = resp.json()["hits"]
    assert hits, "expected at least one hit"
    top = hits[0]
    assert top["document_id"] == doc_id
    assert top["document_title"]
    assert top["page_number"] in (1, 2)
    assert top["content"]
    assert top["sources"]  # semantic and/or keyword


def test_search_category_filter(client: TestClient):
    _seed(client, approve=True)
    resp = client.get(
        "/api/search", params={"q": "admission", "category": "examinations"}
    )
    assert resp.status_code == 200
    assert resp.json()["hits"] == []


def test_retrieval_service_direct(repo, client: TestClient):
    _seed(client, approve=True)
    svc = RetrievalService(repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024))
    hits = svc.search("examination notification", top_k=3)
    assert hits
    assert all(h.document_id for h in hits)
    # Ranked: fusion scores descending.
    scores = [h.fusion_score for h in hits]
    assert scores == sorted(scores, reverse=True)


def test_lane_isolated_semantic_and_keyword(client: TestClient, repo):
    _seed(client, approve=True)
    svc = RetrievalService(repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024))

    sem = svc.search_semantic("documents required admission", top_k=5)
    kw = svc.search_keyword_only("documents required admission", top_k=5)
    assert sem and kw
    assert all(h.semantic_score is not None for h in sem)
    assert all(h.keyword_score is not None for h in kw)
    assert svc.last_embedding_failed is False


def test_lane_isolated_pending_doc_invisible(client: TestClient, repo):
    _seed(client, approve=False)
    svc = RetrievalService(repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024))
    assert svc.search_semantic("documents required admission") == []
    assert svc.search_keyword_only("documents required admission") == []


def test_lane_semantic_embedding_failure_flagged(client: TestClient, repo):
    _seed(client, approve=True)

    class _Failing:
        dim = 1024

        def embed_texts(self, texts):
            raise RuntimeError("down")

    svc = RetrievalService(repository=repo, embedding_provider=_Failing())
    assert svc.search_semantic("documents required admission") == []
    assert svc.last_embedding_failed is True
    # Keyword lane unaffected by embedding failure.
    assert svc.search_keyword_only("documents required admission")


def test_lane_top_k_slicing(client: TestClient, repo):
    _seed(client, approve=True)
    svc = RetrievalService(repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024))
    assert len(svc.search_semantic("admission documents examination", top_k=1)) <= 1
    assert len(svc.search_keyword_only("admission documents examination", top_k=1)) <= 1


def test_empty_query_returns_nothing(client: TestClient):
    _seed(client, approve=True)
    svc_resp = client.get("/api/search", params={"q": "   "})
    # min_length=1 allows whitespace-only at HTTP layer; service trims to [].
    assert svc_resp.status_code == 200
    assert svc_resp.json()["hits"] == []
