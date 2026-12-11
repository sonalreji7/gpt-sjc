"""Hardening tests: security headers, rate limiting, review audit trail."""

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import TokenBucketLimiter
from tests.fixtures.make_pdf import SAMPLE_PAGE_1, make_pdf


def test_security_headers_present(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert "default-src 'none'" in resp.headers.get("content-security-policy", "")


def test_token_bucket_refills():
    bucket = TokenBucketLimiter(rate_per_minute=60.0, burst=2)  # 1 token/sec
    assert bucket.allow("k", now=0.0)[0] is True
    assert bucket.allow("k", now=0.0)[0] is True
    allowed, retry = bucket.allow("k", now=0.0)
    assert allowed is False and retry > 0
    assert bucket.allow("k", now=1.5)[0] is True
    # Different keys are independent.
    assert bucket.allow("other", now=0.0)[0] is True


def test_ask_rate_limit_returns_429_after_burst():
    # End-to-end: build an app whose ask bucket bursts at 2, then the
    # third rapid POST /api/ask must be 429 with Retry-After.
    from fastapi.testclient import TestClient as TC

    from app.core.config import get_settings as _gs
    from app.main import create_app

    settings = Settings(
        app_env="local",
        embedding_provider="fake",
        storage_backend="memory",
        min_semantic_score=0.0,
        rate_limit_ask_per_minute=30.0,
        rate_limit_ask_burst=2,
        _env_file=None,
    )
    _gs.cache_clear()
    import app.main as main_module

    original = main_module.get_settings
    main_module.get_settings = lambda: settings  # type: ignore[misc]
    try:
        app = create_app()
        from ingestion.embeddings.provider import FakeEmbeddingProvider

        from app.db.repositories import InMemoryRepository
        from app.services.llm import FakeLLMProvider
        from app.services.storage import MemoryStorage

        repo = InMemoryRepository()
        store = MemoryStorage()
        from app.api import deps

        app.dependency_overrides[deps.get_repository] = lambda: repo
        app.dependency_overrides[deps.get_storage_dep] = lambda: store
        app.dependency_overrides[deps.get_storage] = lambda: store
        app.dependency_overrides[deps.get_embedding_dep] = lambda: FakeEmbeddingProvider(dim=1024)
        app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMProvider()
        app.dependency_overrides[deps.get_app_settings] = lambda: settings

        with TC(app) as c:
            codes = [
                c.post("/api/ask", json={"question": "hi"}).status_code
                for _ in range(3)
            ]
        assert codes[0] == 200 and codes[1] == 200
        assert codes[2] == 429
    finally:
        main_module.get_settings = original  # type: ignore[misc]
        _gs.cache_clear()


def test_review_writes_audit_log(client: TestClient, repo):
    data = make_pdf([SAMPLE_PAGE_1])
    resp = client.post(
        "/api/documents",
        files={"file": ("notice.pdf", data, "application/pdf")},
        data={"title": "Audit test notice"},
    )
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    r = client.post(
        f"/api/documents/{doc_id}/review",
        json={"action": "approve", "category": "notices"},
    )
    assert r.status_code == 200, r.text
    logs = repo.list_audit_logs(limit=50)
    review_logs = [a for a in logs if a.action == "document.approve"]
    assert review_logs, "approve must write an audit entry"
    entry = review_logs[-1]
    assert str(entry.document_id) == doc_id
    assert entry.details.get("new_status") == "approved"
    assert "actor_kind" in entry.details
