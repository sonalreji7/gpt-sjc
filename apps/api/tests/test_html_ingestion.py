"""Unified ingestion tests: HTML extraction + URL versioning (offline)."""

import pytest
from ingestion.embeddings.provider import FakeEmbeddingProvider
from ingestion.parsers.html_parser import HtmlValidationError, parse_html_bytes

from app.core.config import Settings
from app.db.models import DocumentStatus, SourceType
from app.db.repositories import InMemoryRepository
from app.services.ingestion import IngestionService, source_url_key
from app.services.storage import MemoryStorage

PAGE_V1 = b"""
<html lang="en"><head><title>Admissions 2026-27</title>
<meta property="article:published_time" content="2026-01-15T09:00:00+05:30">
<script type="application/ld+json">
{"@type":"Article","dateModified":"2026-02-01T10:00:00+05:30"}
</script>
</head><body>
<nav>Home | Login | Student Portal</nav>
<header>College header junk</header>
<h1>Admissions</h1>
<p>Admissions are open for the academic year 2026-27.</p>
<h2>Eligibility</h2>
<p>Applicants need a pass in the qualifying examination.</p>
<ul><li>Mark list</li><li>Transfer certificate</li></ul>
<footer>Copyright notice junk</footer>
<script>alert("x")</script>
</body></html>
"""

PAGE_V2 = PAGE_V1.replace(b"2026-27", b"2026-27 (revised dates announced)")


def _service(repo=None):
    repo = repo or InMemoryRepository()
    svc = IngestionService(
        settings=Settings(_env_file=None, embedding_provider="fake"),
        repository=repo,
        storage=MemoryStorage(),
        embedding_provider=FakeEmbeddingProvider(dim=1024),
    )
    return svc, repo


# -- parser ------------------------------------------------------------------

def test_html_parser_extracts_sections_and_dates_drops_boilerplate():
    parsed = parse_html_bytes(PAGE_V1)
    assert parsed.title == "Admissions 2026-27"
    assert parsed.lang == "en"
    assert parsed.published_at is not None and parsed.published_at.year == 2026
    assert parsed.modified_at is not None and parsed.modified_at.month == 2
    headings = [s.heading for s in parsed.sections]
    assert "Admissions" in headings and "Eligibility" in headings
    elig = [s for s in parsed.sections if s.heading == "Eligibility"][0]
    assert "qualifying examination" in elig.text
    assert elig.heading_path == "Admissions > Eligibility"
    full = parsed.full_text
    assert "Student Portal" not in full      # nav dropped
    assert "Copyright notice" not in full    # footer dropped
    assert "alert" not in full               # script dropped


def test_html_parser_rejects_empty_shell():
    with pytest.raises(HtmlValidationError):
        parse_html_bytes(
            b"<html><head><title>x</title></head><body><script>1</script></body></html>"
        )


def test_source_url_key_strips_fragment_and_query_noise():
    key = source_url_key("https://College.Example/a/b.pdf#frag")
    assert key == "https://college.example/a/b.pdf"
    assert source_url_key("https://college.example/a?x=1") == "https://college.example/a?x=1"
    assert source_url_key(None) is None
    assert source_url_key("not-a-url") is None


# -- service: html through unified pipeline -----------------------------------

def test_ingest_html_pending_with_sections_and_dates():
    svc, repo = _service()
    result = svc.ingest_html(
        data=PAGE_V1, url="https://college.example/admissions.html", category="admissions"
    )
    doc = result.document
    assert doc.status == DocumentStatus.PENDING
    assert doc.source_type == SourceType.CRAWL
    assert doc.source_url == "https://college.example/admissions.html"
    assert doc.published_at is not None
    assert doc.version == 1 and doc.supersedes_id is None
    chunks = repo.list_contents(doc.id)
    assert chunks
    assert all(c.section_path for c in chunks)
    assert any(c.section_title == "Eligibility" for c in chunks)
    # Pending must not be searchable via answer service path (repo guard):
    from app.services.retrieval import RetrievalService

    svc_r = RetrievalService(
        repository=repo, embedding_provider=FakeEmbeddingProvider(dim=1024)
    )
    hits = svc_r.search(
        "admission eligibility", top_k=5
    )
    assert hits == []


# -- versioning ---------------------------------------------------------------

def test_unchanged_url_refreshes_check_only():
    svc, repo = _service()
    r1 = svc.ingest_html(data=PAGE_V1, url="https://college.example/admissions.html")
    r2 = svc.ingest_html(data=PAGE_V1, url="https://college.example/admissions.html")
    assert r2.outcome == "unchanged"
    assert r2.document.id == r1.document.id
    assert r2.document.last_checked_at is not None
    assert len(repo.list_documents()) == 1


def test_changed_url_creates_pending_version_preserving_prior():
    svc, repo = _service()
    r1 = svc.ingest_html(data=PAGE_V1, url="https://college.example/admissions.html")
    # Approve v1 (as admin would), then crawl changed content.
    v1 = repo.get_document(r1.document.id)
    v1.status = DocumentStatus.APPROVED
    repo.update_document(v1)

    r2 = svc.ingest_html(data=PAGE_V2, url="https://college.example/admissions.html")
    assert r2.outcome == "ingested"
    doc2 = r2.document
    assert doc2.version == 2
    assert doc2.supersedes_id == v1.id
    assert doc2.status == DocumentStatus.PENDING  # never auto-approved
    prior = repo.get_document(v1.id)
    assert prior.status == DocumentStatus.APPROVED  # untouched
    assert prior.superseded_by_id == doc2.id
    chain = repo.list_document_versions(doc2.id)
    assert [d.version for d in chain] == [1, 2]


def test_pdf_upload_duplicate_still_conflicts():
    from app.core.exceptions import ConflictError
    from tests.fixtures.make_pdf import SAMPLE_PAGE_1, make_pdf

    svc, _ = _service()
    data = make_pdf([SAMPLE_PAGE_1])
    svc.ingest_pdf(data=data, filename="n.pdf", title="Notice")
    with pytest.raises(ConflictError):
        svc.ingest_pdf(data=data, filename="n.pdf", title="Notice again")
