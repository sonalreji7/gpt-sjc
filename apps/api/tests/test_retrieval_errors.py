"""Repository RPC error handling + answer outcome taxonomy.

M-R fix phase 1: RPC failures must NOT be swallowed into empty results;
answer outcomes must be distinguishable internally while the user-facing
text stays the plain abstention message.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from ingestion.embeddings.provider import FakeEmbeddingProvider

from app.core.exceptions import RetrievalDatabaseError
from app.db.repositories import InMemoryRepository, SupabaseRepository
from app.services.answer import ABSTAIN_MESSAGE, AnswerService, Outcome
from app.services.llm import FakeLLMProvider
from app.services.retrieval import RetrievalService
from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf


# -- fakes ---------------------------------------------------------------------
class _FakeResult:
    def __init__(self, data):
        self.data = data


class _FakeRPC:
    def __init__(self, behaviour):
        self._behaviour = behaviour  # ("raise", exc) | ("return", data)

    def execute(self):
        kind, payload = self._behaviour
        if kind == "raise":
            raise payload
        return _FakeResult(payload)


class _FakeClient:
    def __init__(self, behaviour):
        self._behaviour = behaviour

    def rpc(self, name, params):  # noqa: ARG002 - test double
        return _FakeRPC(self._behaviour)


def _supa_repo(behaviour) -> SupabaseRepository:
    repo = object.__new__(SupabaseRepository)
    repo._client = _FakeClient(behaviour)  # type: ignore[attr-defined]
    return repo


def _valid_row(**overrides):
    row = {
        "content_id": str(uuid.uuid4()),
        "document_id": str(uuid.uuid4()),
        "document_title": "Notice",
        "source_url": "http://example.test/n",
        "file_path": None,
        "category": None,
        "page_number": 1,
        "section_title": None,
        "section_path": None,
        "published_at": None,
        "last_verified_at": None,
        "content": "hello",
        "chunk_index": 0,
        "similarity": 0.9,
        "rank": 0.5,
    }
    row.update(overrides)
    return row


# -- repository: failure must raise, never return [] ---------------------------
def test_rpc_timeout_raises_typed_error() -> None:
    repo = _supa_repo(("raise", TimeoutError("timed out")))
    with pytest.raises(RetrievalDatabaseError) as excinfo:
        repo.search_similar([0.0] * 1024, top_k=5)
    assert excinfo.value.operation == "match_document_contents"
    assert excinfo.value.cause_type == "TimeoutError"
    assert "temporarily unavailable" in excinfo.value.message


def test_rpc_connection_failure_raises_typed_error() -> None:
    repo = _supa_repo(("raise", ConnectionError("connection refused")))
    with pytest.raises(RetrievalDatabaseError) as excinfo:
        repo.search_keyword("admission", top_k=5)
    assert excinfo.value.operation == "search_document_contents_fts"
    assert excinfo.value.cause_type == "ConnectionError"


def test_rpc_malformed_payload_raises() -> None:
    repo = _supa_repo(("return", None))
    with pytest.raises(RetrievalDatabaseError):
        repo.search_similar([0.0] * 1024)


def test_rpc_malformed_row_raises() -> None:
    repo = _supa_repo(("return", [{"unexpected": "shape"}]))
    with pytest.raises(RetrievalDatabaseError):
        repo.search_similar([0.0] * 1024)


def test_rpc_legitimate_empty_result_returns_empty_list() -> None:
    repo = _supa_repo(("return", []))
    assert repo.search_similar([0.0] * 1024) == []
    assert repo.search_keyword("nothingmatches") == []


def test_rpc_success_parses_rows() -> None:
    repo = _supa_repo(("return", [_valid_row()]))
    hits = repo.search_similar([0.0] * 1024)
    assert len(hits) == 1 and hits[0].semantic_score == pytest.approx(0.9)


# -- outcome taxonomy ------------------------------------------------------------
def _seeded_repo() -> InMemoryRepository:
    repo = InMemoryRepository()
    from app.db.models import DocumentStatus

    from app.services.ingestion import IngestionService
    from app.services.storage import MemoryStorage

    from app.core.config import Settings

    settings = Settings(
        app_env="local", embedding_provider="fake", storage_backend="memory"
    )
    svc = IngestionService(
        settings=settings,
        repository=repo,
        storage=MemoryStorage(),
        embedding_provider=FakeEmbeddingProvider(dim=1024),
    )
    result = svc.ingest_pdf(
        data=make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2]),
        filename="notice.pdf",
        title="Admission notice",
    )
    doc = repo.get_document(result.document.id)
    assert doc is not None
    doc.status = DocumentStatus.APPROVED
    repo.update_document(doc)
    return repo


def _answer(repo, *, llm=None, embedder=None, floor=0.0):
    retrieval = RetrievalService(
        repository=repo,
        embedding_provider=embedder or FakeEmbeddingProvider(dim=1024),
    )
    svc = AnswerService(
        retrieval=retrieval,
        llm=llm or FakeLLMProvider(),
        min_semantic_score=floor,
    )
    return svc


def test_outcome_answered() -> None:
    svc = _answer(_seeded_repo())
    r = svc.ask("What documents are required at admission?")
    assert r.outcome == Outcome.ANSWERED
    assert not r.abstained and r.citations


def test_outcome_no_approved_evidence_on_empty_corpus() -> None:
    svc = _answer(InMemoryRepository())
    r = svc.ask("anything at all?")
    assert r.outcome == Outcome.NO_APPROVED_EVIDENCE
    assert r.answer == ABSTAIN_MESSAGE  # user-facing text unchanged, no leak


def test_outcome_no_relevant_results_when_floored_out() -> None:
    repo = _seeded_repo()
    # Floor above any fake-embedding score: hits exist but all filtered.
    svc = _answer(repo, floor=0.99)
    r = svc.ask("What documents are required at admission?")
    assert r.outcome == Outcome.NO_RELEVANT_RESULTS
    assert r.answer == ABSTAIN_MESSAGE


class _FailingEmbedder:
    dim = 1024

    def embed_texts(self, texts):  # noqa: ARG002
        raise RuntimeError("provider down (simulated)")


def test_outcome_embedding_failure_when_keyword_lane_also_empty() -> None:
    # Keyword lane on InMemory matches token overlap; use a gibberish query
    # with no token overlap so both lanes are empty.
    svc = _answer(_seeded_repo(), embedder=_FailingEmbedder())
    r = svc.ask("zzqqxx nonexistenttoken")
    assert r.outcome == Outcome.EMBEDDING_PROVIDER_FAILURE
    assert r.answer == ABSTAIN_MESSAGE


def test_embedding_failure_degrades_to_keyword_success() -> None:
    svc = _answer(_seeded_repo(), embedder=_FailingEmbedder())
    r = svc.ask("documents required admission examination")
    # Keyword lane rescues: answered (degraded), not failed.
    assert r.outcome == Outcome.ANSWERED
    assert not r.abstained


class _FailingLLM:
    def generate(self, *, system, user):  # noqa: ARG002
        raise RuntimeError("llm down (simulated)")

    def stream(self, *, system, user):  # noqa: ARG002
        raise RuntimeError("llm down (simulated)")
        yield  # pragma: no cover


def test_outcome_generation_failure() -> None:
    svc = _answer(_seeded_repo(), llm=_FailingLLM())
    r = svc.ask("What documents are required at admission?")
    assert r.outcome == Outcome.GENERATION_PROVIDER_FAILURE
    assert r.answer == ABSTAIN_MESSAGE
    assert "llm down" not in r.answer  # internals never leak


class _EmptyLLM:
    def generate(self, *, system, user):  # noqa: ARG002
        return "   "

    def stream(self, *, system, user):  # noqa: ARG002
        yield ""


def test_outcome_insufficient_evidence_on_empty_generation() -> None:
    svc = _answer(_seeded_repo(), llm=_EmptyLLM())
    r = svc.ask("What documents are required at admission?")
    assert r.outcome == Outcome.INSUFFICIENT_EVIDENCE
    assert r.answer == ABSTAIN_MESSAGE


def test_outcome_retrieval_database_failure() -> None:
    class _BoomRepo(InMemoryRepository):
        def search_keyword(self, query, *, top_k=10, category=None):  # noqa: ARG002
            raise RetrievalDatabaseError("search_document_contents_fts", ConnectionError("down"))

    svc = _answer(_BoomRepo())
    r = svc.ask("documents required admission")
    assert r.outcome == Outcome.RETRIEVAL_DATABASE_FAILURE
    assert r.answer == ABSTAIN_MESSAGE
    assert "search_document" not in r.answer and "ConnectionError" not in r.answer


def test_stream_taxonomy_matches_ask_for_empty_retrieval() -> None:
    svc = _answer(_seeded_repo(), embedder=_FailingEmbedder())
    results = list(svc.ask_stream("zzqqxx nonexistenttoken"))
    assert results and results[-1].outcome == Outcome.EMBEDDING_PROVIDER_FAILURE
    assert results[-1].answer == ABSTAIN_MESSAGE
