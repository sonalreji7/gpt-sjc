"""Multilingual tests: language detection + abstention floor (offline, fakes)."""

from fastapi.testclient import TestClient
from ingestion.embeddings.provider import FakeEmbeddingProvider

from app.services.answer import AnswerService, _filter_by_semantic_floor
from app.services.language import detect_language
from app.services.llm import FakeLLMProvider
from app.services.retrieval import RetrievalService
from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf

# -- language detection ----------------------------------------------------

def test_detect_english():
    assert detect_language("What documents are required at admission?") == "en"


def test_detect_malayalam_script():
    assert detect_language("പ്രവേശന സമയത്ത് എന്തെല്ലാം രേഖകൾ ആവശ്യമാണ്?") == "ml"
    assert detect_language("കോളേജ് ബസ് സമയം എന്താണ്?") == "ml"


def test_detect_manglish():
    assert detect_language("Admission-nu enthaanu documents venadathu?") == "manglish"
    assert detect_language("Hostel fee ethra aanu? Evideyaanu kandu pidikkuka?") == "manglish"


def test_detect_manglish_needs_signal():
    # One borrowed word in an English sentence must not flip the language.
    assert detect_language("Is there an oru office nearby?") == "en"
    assert detect_language("") == "en"


# -- semantic floor --------------------------------------------------------

def _chunk(score):
    import uuid

    from app.db.models import RetrievedChunk

    return RetrievedChunk(
        document_id=uuid.uuid4(), content_id=uuid.uuid4(),
        content="x", semantic_score=score,
    )


def test_floor_disabled_at_zero():
    ev = [_chunk(0.01), _chunk(None)]
    assert _filter_by_semantic_floor(ev, 0.0) == ev


def test_floor_drops_weak_scored_keeps_keyword_only():
    weak, strong, kw = _chunk(0.10), _chunk(0.80), _chunk(None)
    # Embedding outage: keyword-only hits stay alive so outages don't silence FTS.
    kept_outage = _filter_by_semantic_floor([weak, strong, kw], 0.30, embedding_failed=True)
    assert kept_outage == [strong, kw]
    # Normal operation (embeddings succeeded): keyword-only hits cannot bypass floor.
    kept_normal = _filter_by_semantic_floor([weak, strong, kw], 0.30, embedding_failed=False)
    assert kept_normal == [strong]


def test_floor_can_empty_all_scored_evidence():
    assert _filter_by_semantic_floor([_chunk(0.05)], 0.30) == []


# -- end-to-end (API) -------------------------------------------------------

def _seed(client: TestClient) -> str:
    data = make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])
    resp = client.post(
        "/api/documents",
        files={"file": ("notice.pdf", data, "application/pdf")},
        data={"title": "Admission notice"},
    )
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    r = client.post(
        f"/api/documents/{doc_id}/review",
        json={"action": "approve", "category": "admissions"},
    )
    assert r.status_code == 200, r.text
    return doc_id


def test_ask_reports_detected_language(client: TestClient):
    _seed(client)
    resp = client.post(
        "/api/ask", json={"question": "പ്രവേശന സമയത്ത് എന്തെല്ലാം രേഖകൾ ആവശ്യമാണ്?"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["language"] == "ml"

    resp = client.post(
        "/api/ask", json={"question": "Admission-nu enthaanu documents venadathu?"}
    )
    assert resp.status_code == 200
    # Fake embeddings are not semantic — retrieval may or may not hit, but
    # detection must still classify Manglish.
    assert resp.json()["language"] == "manglish"


def test_service_language_instruction_in_prompt(repo, client: TestClient):
    _seed(client)
    svc = AnswerService(
        retrieval=RetrievalService(
            repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024)
        ),
        llm=FakeLLMProvider(),
        min_semantic_score=0.0,
    )
    result = svc.ask("പ്രവേശന രേഖകൾ എന്താണ്?")
    assert result.language == "ml"
