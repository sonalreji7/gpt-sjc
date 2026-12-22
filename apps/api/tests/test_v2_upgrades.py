"""Regression & feature tests for the v2 architecture, security, and RAG upgrades."""

from __future__ import annotations

import math

import httpx
from fastapi.testclient import TestClient
from ingestion.crawler.allowlist import CrawlPolicy
from ingestion.crawler.fetcher import FetchError, make_safe_httpx_transport
from ingestion.embeddings.provider import FakeEmbeddingProvider, GeminiEmbeddingProvider

from app.api import deps
from app.core.config import Settings, get_settings
from app.core.security import TokenBucketLimiter
from app.db.models import Document, DocumentContent, DocumentStatus, SourceType
from app.db.repositories import InMemoryRepository
from app.main import create_app
from app.services.answer import AnswerService, HistoryTurn, Outcome, abstain_message
from app.services.auth import verify_admin
from app.services.language import detect_language
from app.services.llm import FakeLLMProvider
from app.services.query import is_chitchat
from app.services.retrieval import RetrievalService, invalidate_retrieval_cache
from app.services.storage import MemoryStorage


def _prod_client(repo: InMemoryRepository, *, trust_proxy: bool = False) -> TestClient:
    app = create_app()
    settings = Settings(
        app_env="production",
        admin_api_token="secret-admin-token",
        embedding_provider="fake",
        storage_backend="memory",
        trust_proxy_headers=trust_proxy,
        rate_limit_ask_per_minute=30.0,
        rate_limit_ask_burst=2,
        _env_file=None,
    )
    app.dependency_overrides[deps.get_repository] = lambda: repo
    app.dependency_overrides[deps.get_storage_dep] = lambda: MemoryStorage()
    app.dependency_overrides[deps.get_embedding_dep] = lambda: FakeEmbeddingProvider(dim=1024)
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMProvider()
    app.dependency_overrides[deps.get_app_settings] = lambda: settings
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


# -- Security & admin auth ---------------------------------------------------


def test_pending_documents_and_chunks_require_admin_auth():
    repo = InMemoryRepository()
    pending = Document(
        title="Draft Notice",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.PENDING,
        is_current=True,
    )
    repo.create_document(pending)
    repo.add_contents(
        [
            DocumentContent(
                document_id=pending.id,
                page_number=1,
                chunk_index=0,
                content="UNAPPROVED SECRET DRAFT",
            )
        ]
    )
    client = _prod_client(repo)
    assert client.get("/api/documents").status_code == 401
    assert client.get(f"/api/documents/{pending.id}").status_code == 401
    assert client.get(f"/api/documents/{pending.id}/chunks").status_code == 401

    headers = {"Authorization": "Bearer secret-admin-token"}
    assert client.get("/api/documents", headers=headers).status_code == 200
    assert client.get(f"/api/documents/{pending.id}", headers=headers).status_code == 200
    chunks = client.get(f"/api/documents/{pending.id}/chunks", headers=headers)
    assert chunks.status_code == 200
    assert chunks.json()[0]["content"] == "UNAPPROVED SECRET DRAFT"


def test_delete_writes_audit_log():
    repo = InMemoryRepository()
    doc = Document(
        title="To delete",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    repo.create_document(doc)
    client = _prod_client(repo)
    resp = client.delete(
        f"/api/documents/{doc.id}",
        headers={"Authorization": "Bearer secret-admin-token"},
    )
    assert resp.status_code == 204
    logs = [a for a in repo.list_audit_logs() if a.action == "document.deleted"]
    assert len(logs) == 1
    assert logs[0].document_id == doc.id


def test_admin_allowlist_and_role_claim_enforced(monkeypatch):
    settings = Settings(
        app_env="production",
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="sb_secret_test",
        admin_email_allowlist="principal@sjc.example",
    )

    def _make_client(email: str, role: str | None = None):
        class _User:
            pass

        u = _User()
        u.email = email  # type: ignore[attr-defined]
        u.id = "u-1"  # type: ignore[attr-defined]
        u.app_metadata = {"role": role} if role else {}  # type: ignore[attr-defined]

        class _Auth:
            def get_user(self, token):  # noqa: ARG002
                return type("R", (), {"user": u})()

        return type("C", (), {"auth": _Auth()})()

    monkeypatch.setattr(
        "supabase.create_client",
        lambda url, key: _make_client("random-student@gmail.com"),
    )
    assert verify_admin(settings, "Bearer jwt") is None

    monkeypatch.setattr(
        "supabase.create_client",
        lambda url, key: _make_client("principal@sjc.example"),
    )
    assert verify_admin(settings, "Bearer jwt") is not None

    monkeypatch.setattr(
        "supabase.create_client",
        lambda url, key: _make_client("staff@sjc.example", role="admin"),
    )
    assert verify_admin(settings, "Bearer jwt") is not None


def test_rate_limit_ignores_spoofed_xff_by_default():
    repo = InMemoryRepository()
    import app.main as main_module

    settings = Settings(
        app_env="production",
        admin_api_token="secret-admin-token",
        embedding_provider="fake",
        storage_backend="memory",
        trust_proxy_headers=False,
        rate_limit_ask_per_minute=30.0,
        rate_limit_ask_burst=2,
        _env_file=None,
    )
    orig = main_module.get_settings
    main_module.get_settings = lambda: settings  # type: ignore[misc]
    try:
        app = create_app()
        app.dependency_overrides[deps.get_repository] = lambda: repo
        app.dependency_overrides[deps.get_storage_dep] = lambda: MemoryStorage()
        app.dependency_overrides[deps.get_embedding_dep] = lambda: FakeEmbeddingProvider(dim=1024)
        app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMProvider()
        app.dependency_overrides[deps.get_app_settings] = lambda: settings
        app.dependency_overrides[get_settings] = lambda: settings
        with TestClient(app) as c:
            codes = [
                c.post(
                    "/api/ask",
                    json={"question": "hi"},
                    headers={"X-Forwarded-For": f"10.0.0.{i}"},
                ).status_code
                for i in range(4)
            ]
        assert codes == [200, 200, 429, 429]
    finally:
        main_module.get_settings = orig  # type: ignore[misc]


def test_token_bucket_eviction_caps_memory():
    bucket = TokenBucketLimiter(
        rate_per_minute=60.0, burst=2, max_buckets=3, idle_ttl_seconds=10.0
    )
    for i in range(10):
        bucket.allow(f"client-{i}", now=float(i))
    assert len(bucket._buckets) <= 3  # noqa: SLF001


# -- RAG retrieval, batching, cache, semantic floor -------------------------


def test_keyword_search_whole_word_and_acronyms():
    repo = InMemoryRepository()
    cafe = Document(
        title="Campus Cafe",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    ug = Document(
        title="UG Programme Guide",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    repo.create_document(cafe)
    repo.create_document(ug)
    repo.add_contents(
        [
            DocumentContent(
                document_id=cafe.id,
                page_number=1,
                chunk_index=0,
                content=(
                    "The cafe serves coffee and collects feedback from robust business students."
                ),
            ),
            DocumentContent(
                document_id=ug.id,
                page_number=1,
                chunk_index=0,
                content="UG admissions open in June.",
            ),
        ]
    )
    assert repo.search_keyword('"fee"') == []
    assert repo.search_keyword('"bus"') == []
    ug_hits = repo.search_keyword('"ug"')
    assert len(ug_hits) == 1 and ug_hits[0].document_title == "UG Programme Guide"


def test_semantic_floor_blocks_keyword_only_when_embeddings_succeeded():
    class _FixedEmbedder:
        dim = 4

        def embed_texts(self, texts, task_type=None):  # noqa: ARG002
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    repo = InMemoryRepository()
    doc_a = Document(
        title="Doc A",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    doc_b = Document(
        title="Doc B",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    repo.create_document(doc_a)
    repo.create_document(doc_b)
    repo.add_contents(
        [
            DocumentContent(
                document_id=doc_a.id,
                page_number=1,
                chunk_index=0,
                content="General college notice about hostel rules.",
                embedding=[0.4, 0.9165, 0.0, 0.0],
            ),
            DocumentContent(
                document_id=doc_b.id,
                page_number=1,
                chunk_index=0,
                content="Hostel fee payment deadline notice for college students.",
                embedding=[-1.0, 0.0, 0.0, 0.0],
            ),
        ]
    )
    ret = RetrievalService(repository=repo, embedding_provider=_FixedEmbedder())
    orig_sim = repo.search_similar
    repo.search_similar = lambda emb, top_k=10, category=None: orig_sim(  # type: ignore[method-assign]
        emb, top_k=1, category=category
    )
    ans = AnswerService(retrieval=ret, llm=FakeLLMProvider(), min_semantic_score=0.60)
    res = ans.ask("college hostel fee", top_k=5)
    assert res.abstained is True
    assert res.outcome == Outcome.NO_RELEVANT_RESULTS


def test_retrieval_cache_and_invalidation():
    calls = 0

    class _CountingEmbedder:
        dim = 4

        def embed_texts(self, texts, task_type=None):  # noqa: ARG002
            nonlocal calls
            calls += 1
            return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    repo = InMemoryRepository()
    doc = Document(
        title="Admission Notice",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    repo.create_document(doc)
    repo.add_contents(
        [
            DocumentContent(
                document_id=doc.id,
                page_number=1,
                chunk_index=0,
                content="Admission documents are required.",
                embedding=[1.0, 0.0, 0.0, 0.0],
            )
        ]
    )
    invalidate_retrieval_cache()
    ret = RetrievalService(
        repository=repo,
        embedding_provider=_CountingEmbedder(),
        cache_ttl_seconds=60,
    )
    ret.search("admission documents", top_k=3)
    ret.search("Admission   documents", top_k=3)
    assert calls == 1
    invalidate_retrieval_cache()
    ret.search("admission documents", top_k=3)
    assert calls == 2


def test_gemini_embedding_batches_task_type_and_normalizes(monkeypatch):
    seen: list[tuple[int, str | None]] = []

    class _Resp:
        def __init__(self, n: int) -> None:
            self._n = n

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"embeddings": [{"values": [3.0, 4.0]} for _ in range(self._n)]}

    class _Client:
        def __init__(self, **kwargs):  # noqa: ARG002
            pass

        def post(self, url, params=None, json=None):  # noqa: ARG002
            reqs = json["requests"]
            seen.append((len(reqs), reqs[0].get("taskType")))
            return _Resp(len(reqs))

    monkeypatch.setattr(httpx, "Client", _Client)
    provider = GeminiEmbeddingProvider(
        api_key="dummy",
        model="gemini-embedding-001",
        dim=2,
        batch_size=50,
        use_task_type=True,
    )
    vecs = provider.embed_texts(["chunk"] * 120, task_type="RETRIEVAL_DOCUMENT")
    assert [n for n, _ in seen] == [50, 50, 20]
    assert all(tt == "RETRIEVAL_DOCUMENT" for _, tt in seen)
    assert len(vecs) == 120
    norm = math.sqrt(sum(v * v for v in vecs[0]))
    assert abs(norm - 1.0) < 1e-6


# -- Conversational UX & Manglish detection ---------------------------------


def test_chitchat_and_manglish_improvements():
    chitchat = (
        "hi", "hello", "thanks", "thank you", "okay", "bye", "good morning", "who are you?"
    )
    for msg in chitchat:
        assert is_chitchat(msg) is True, f"expected chitchat: {msg}"
    assert is_chitchat("What documents are required at admission?") is False

    assert detect_language("Hostel fee ethra?") == "manglish"
    assert detect_language("Exam epzhaa?") == "manglish"
    assert detect_language("Library eppo thurakkum?") == "manglish"
    assert "0495-2355901" in abstain_message("en")
    assert "0495-2355901" in abstain_message("ml")
    assert "0495-2355901" in abstain_message("manglish")
    assert detect_language("ennanu christmas holiday") == "manglish"


def test_history_rewrites_followup_query():
    seen_queries: list[str] = []

    class _SpyRetrieval:
        last_embedding_failed = False

        def search(self, query: str, *, top_k: int = 5, category: str | None = None):  # noqa: ARG002
            seen_queries.append(query)
            return []

    class _RewriteLLM:
        def generate(self, *, system: str, user: str) -> str:
            if "Rewrite the student's latest follow-up" in system:
                return "FYUGP admission required documents"
            return "Here is the answer [1]"

    svc = AnswerService(
        retrieval=_SpyRetrieval(),  # type: ignore[arg-type]
        llm=_RewriteLLM(),  # type: ignore[arg-type]
    )
    svc.ask(
        "What documents do I need for that?",
        history=[HistoryTurn(role="user", content="How do I apply for FYUGP admission?")],
    )
    assert seen_queries == ["FYUGP admission required documents"]


# -- Crawler redirect SSRF defence ------------------------------------------


def test_safe_httpx_transport_blocks_offhost_redirect(monkeypatch):
    policy = CrawlPolicy(allowed_hosts=frozenset({"sjc.example"}), allowed_path_prefixes=("/",))
    requested: list[str] = []

    class _FakeResp:
        status_code = 302
        url = "https://sjc.example/start"
        headers = {"location": "http://169.254.169.254/latest/meta-data/"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    class _FakeClient:
        def __init__(self, **kwargs):
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def stream(self, method, url, headers=None):  # noqa: ARG002
            requested.append(url)
            return _FakeResp()

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    transport = make_safe_httpx_transport(policy)
    try:
        transport("https://sjc.example/start", {}, 5.0)
        raise AssertionError("expected FetchError on off-host redirect")
    except FetchError as exc:
        assert "allowlist" in str(exc)
    assert requested == ["https://sjc.example/start"]


def test_rrf_fuse_assigns_score_to_keyword_only_hits():
    import uuid

    from app.db.models import RetrievedChunk
    from app.services.retrieval import RRF_K, _fuse

    sem_hits = [
        RetrievedChunk(
            content_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            content=f"sem {i}",
            semantic_score=0.50 - i * 0.01,
        )
        for i in range(5)
    ]
    kw_hit = RetrievedChunk(
        content_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        content="December 2026 Christmas Holidays begin",
        keyword_score=0.35,
    )
    fused = _fuse(sem_hits, [kw_hit])
    assert kw_hit.fusion_score == 1.0 / (RRF_K + 1)
    assert kw_hit.fusion_score > 0.0
    # Rank-1 keyword hit ties rank-1 semantic hit — must be in top 2, never last.
    assert kw_hit.content_id in {fused[0].content_id, fused[1].content_id}


def test_query_expansion_typos_manglish_and_malayalam_bridge():
    from app.services.query import build_group_fts_query, group_coverage, plan_search_groups

    # Chitchat expansion
    assert is_chitchat("thank you so much") is True
    assert is_chitchat("thanks a lot") is True

    # Manglish detection
    for q in (
        "christmas holiday enna",
        "cs department hod aara",
        "college principal aaraanu",
        "scholarship kittumo college il",
        "computer science il ethokke course undu",
        "sports day ennu aanu",
        "dr anima aaraanu",
        "nss unit details ethaanu",
    ):
        assert detect_language(q) == "manglish", f"expected manglish: {q}"

    # Abbreviations & typos normalize cleanly without hurting coverage
    cs_groups = plan_search_groups("who is cs dept hod")
    assert ("computer",) in cs_groups and ("science",) in cs_groups
    assert ("department",) in cs_groups
    assert ("head", "hod") in cs_groups
    _, cov = group_coverage(
        "Dr. Anima P. Head of the Department of Computer Science", cs_groups
    )
    assert cov == 1.0

    typo_groups = plan_search_groups("admision documnts reqired for intervw")
    assert ("admission",) in typo_groups
    assert ("documents",) in typo_groups
    assert ("required",) in typo_groups
    assert ("interview",) in typo_groups

    xmas_groups = plan_search_groups("cristmas holidys 2026")
    assert ("christmas",) in xmas_groups
    assert ("holidays", "holiday") in xmas_groups
    assert "christmas" in build_group_fts_query(xmas_groups)

    # Manglish filler words stripped from FTS groups
    mg_groups = plan_search_groups("christmas holiday enna")
    assert mg_groups == [("christmas",), ("holiday", "holidays")]

    # Malayalam campus query bridges to English concepts
    ml_groups = plan_search_groups("ക്രിസ്മസ് അവധി എന്നാണ് തുടങ്ങുന്നത്?")
    assert ml_groups == [("christmas",), ("holiday", "holidays")]
    _, ml_cov = group_coverage("Dec 19: Christmas Holidays begin", ml_groups)
    assert ml_cov == 1.0

    # Lowercase academic short tokens survive
    sem_groups = plan_search_groups("s5 ug ese exm date")
    assert ("fifth", "s5") in sem_groups
    assert ("ug",) in sem_groups
    assert ("exam", "examination") in sem_groups

    # Unseen single-edit typo caught by fuzzy match without mangling names
    assert plan_search_groups("scholaship") == [("scholarship",)]
    assert plan_search_groups("who is dr anima") == [("anima",)]
    assert plan_search_groups("library eppo thurakkum") == [
        ("library",),
        ("hours", "open", "opening", "timings"),
    ]
    assert plan_search_groups("sprts day date dec")[-1] == ("december", "dec")


def test_dual_lane_semantic_floor_keeps_crosslingual_and_drops_noise():
    import uuid

    from app.db.models import RetrievedChunk
    from app.services.answer import _filter_by_semantic_floor

    def _hit(sem: float | None, kw: float | None, sources: tuple[str, ...]) -> RetrievedChunk:
        return RetrievedChunk(
            content_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            content="sample",
            semantic_score=sem,
            keyword_score=kw,
            sources=sources,
        )

    strong_dual = _hit(0.49, 0.67, ("keyword", "semantic"))   # proper-name / ML / Manglish
    weak_dual = _hit(0.52, 0.12, ("keyword", "semantic"))     # incidental overlap (WiFi)
    sem_only_low = _hit(0.55, None, ("semantic",))            # no keyword agreement
    kw_only = _hit(None, 0.80, ("keyword",))                  # missed semantic top-K
    sem_high = _hit(0.65, None, ("semantic",))                # normal strong semantic hit

    kept = _filter_by_semantic_floor(
        [strong_dual, weak_dual, sem_only_low, kw_only, sem_high],
        0.60,
        embedding_failed=False,
    )
    assert kept == [strong_dual, sem_high]


def test_ennanu_manglish_allowlist_denylist_and_standalone_no_rewrite():
    from ingestion.crawler.allowlist import CrawlPolicy, is_url_allowed

    from app.services.query import plan_search_groups

    assert detect_language("ennanu christmas holiday") == "manglish"
    assert plan_search_groups("ennanu christmas holiday") == [
        ("christmas",),
        ("holiday", "holidays"),
    ]

    policy = CrawlPolicy(allowed_hosts=frozenset({"sjdevagiri.ac.in"}))
    assert is_url_allowed("https://sjdevagiri.ac.in/department-of-computer-science/", policy)
    assert not is_url_allowed(
        "https://sjdevagiri.ac.in/department-of-computer-science-test/", policy
    )
    assert not is_url_allowed(
        "https://sjdevagiri.ac.in/wp-content/uploads/2026/09/Final-Electoral-Roll.pdf",
        policy,
    )
    assert not is_url_allowed(
        "https://sjdevagiri.ac.in/wp-content/uploads/2026/06/rank-list-ug.pdf", policy
    )

    rewrite_calls = 0

    class _CountingLLM:
        def generate(self, *, system: str, user: str) -> str:
            nonlocal rewrite_calls
            if "Rewrite the student's latest follow-up" in system:
                rewrite_calls += 1
                return "SHOULD NOT BE CALLED"
            return "Answer"

    class _SpyRet:
        last_embedding_failed = False

        def search(self, query: str, *, top_k: int = 5, category: str | None = None):  # noqa: ARG002
            return []

    svc = AnswerService(retrieval=_SpyRet(), llm=_CountingLLM())  # type: ignore[arg-type]
    svc.ask(
        "who is cs department hod",
        history=[
            HistoryTurn(role="user", content="ennanu christmas holiday"),
            HistoryTurn(role="assistant", content="Dec 19"),
        ],
    )
    assert rewrite_calls == 0


def test_groq_fallback_fast_chitchat_answer_cache_and_stale_bos_blocked(monkeypatch):
    import json

    from ingestion.crawler.allowlist import CrawlPolicy, is_url_allowed

    from app.services.llm import FallbackLLMProvider, GroqLLMProvider
    from app.services.retrieval import invalidate_retrieval_cache

    # Stale CS BoS page blocked by default denylist
    policy = CrawlPolicy(allowed_hosts=frozenset({"sjdevagiri.ac.in"}))
    assert not is_url_allowed(
        "https://sjdevagiri.ac.in/department-of-computer-science/"
        "computer-science-department-board-of-studies/",
        policy,
    )

    # Groq streaming sets reasoning_effort='none' for qwen/ models
    seen_payloads: list[dict] = []

    class _FakeStreamResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def raise_for_status(self):
            pass

        def iter_lines(self):
            for tok in ("Hello ", "Devagiri!"):
                yield "data: " + json.dumps({"choices": [{"delta": {"content": tok}}]})
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            pass

        def stream(self, method, url, headers=None, json=None):  # noqa: ARG002
            seen_payloads.append(json)
            return _FakeStreamResp()

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    groq = GroqLLMProvider(api_key="gsk_test", model="qwen/qwen3.8-27b")
    assert "".join(groq.stream(system="s", user="u")) == "Hello Devagiri!"
    assert seen_payloads[0]["reasoning_effort"] == "none"

    # FallbackLLMProvider falls back to secondary when primary raises
    class _Broken:
        def generate(self, *, system: str, user: str) -> str:
            raise RuntimeError("groq down")

        def stream(self, *, system: str, user: str):
            raise RuntimeError("groq down")
            yield  # pragma: no cover

    fb = FallbackLLMProvider(_Broken(), FakeLLMProvider())
    assert "GPT-SJC" in fb.generate(system="s", user="u")
    assert "GPT-SJC" in "".join(fb.stream(system="s", user="u"))

    # Instant chitchat never calls LLM; answer cache avoids second LLM call
    llm_calls = 0

    class _SpyLLM:
        def generate(self, *, system: str, user: str) -> str:  # noqa: ARG002
            nonlocal llm_calls
            llm_calls += 1
            return "Dr. Anima P. is the HoD [1]."

    repo = InMemoryRepository()
    doc = Document(
        title="CS Overview",
        source_type=SourceType.UPLOAD,
        status=DocumentStatus.APPROVED,
        is_current=True,
    )
    repo.create_document(doc)
    repo.add_contents(
        [
            DocumentContent(
                document_id=doc.id,
                page_number=1,
                chunk_index=0,
                content="Dr. Anima P. is Head of Department of Computer Science.",
                embedding=[1.0] * 1024,
            )
        ]
    )
    invalidate_retrieval_cache()
    ret = RetrievalService(repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024))
    ans = AnswerService(
        retrieval=ret,
        llm=_SpyLLM(),  # type: ignore[arg-type]
        cache_ttl_seconds=60,
    )
    g = ans.ask("Hey")
    assert g.abstained is False and llm_calls == 0
    r1 = ans.ask("who is cs hod")
    r2 = ans.ask("who is cs hod")
    assert r1.answer == r2.answer and llm_calls == 1
    invalidate_retrieval_cache()
    ans.ask("who is cs hod")
    assert llm_calls == 2
