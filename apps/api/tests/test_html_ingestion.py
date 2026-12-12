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


# -- regression: Avada/WordPress notice pages (skip-stack + root scoping) ------

AVADA_CHROME_LEAK = b"""
<html><head><title>Notice</title></head><body>
<div class="fusion-main-menu"><ul><li>Menu item</li></ul></div>
<h1>Examinations</h1>
<div class="post-content">
  <p>The semester exam for Audit Course will be conducted on 27th March 2025.</p>
</div>
</body></html>
"""

AVADA_VOID_INPUT = b"""
<html><head><title>Notice</title></head><body>
<form><input type="text" name="s"><button>Go</button></form>
<h1>Examinations</h1>
<p>The semester exam for Audit Course will be conducted on 27th March 2025.</p>
</body></html>
"""

AVADA_NESTED_NAV = b"""
<html><head><title>Notice</title></head><body>
<h1>Examinations</h1>
<div class="post-content">
  <div class="fusion-text">
    <nav><div class="menu">Menu</div></nav>
    <p>First real paragraph about the exam on 27th March 2025.</p>
  </div>
  <p>Second real paragraph: Semester 3 Audit Course.</p>
</div>
</body></html>
"""

AVADA_MULTI_ROOT = b"""
<html><head><title>Notice</title></head><body>
<div class="fusion-text">College tagline boilerplate</div>
<h1>Examinations</h1>
<div class="post-content">
  <p>The semester exam for Audit Course will be conducted on 27th March 2025.</p>
</div>
</body></html>
"""


AVADA_H1_OUTSIDE_ROOT = b"""
<html><head><title>Exam Notice</title></head><body>
<h1>Audit Course Examination</h1>
<div class="post-content">
  <p><img src="/scan.jpg" alt="" width="699" height="989"></p>
  <h3>Recent Posts</h3>
  <p>November 25, 2026</p>
</div>
</body></html>
"""


def test_html_parser_pre_root_h1_cites_root_image_evidence():
    # The <h1> sits outside post-content (pending stash), but it is the
    # notice's title: the image-evidence section must cite it, not the
    # first sidebar heading seen inside the root. Regression: evidence
    # cited "Recent Posts" and audit queries missed entirely.
    parsed = parse_html_bytes(
        AVADA_H1_OUTSIDE_ROOT, base_url="https://college.example/notices/audit.html"
    )
    evidence = [s for s in parsed.sections if s.text.startswith("[Image]")]
    assert len(evidence) == 1
    assert evidence[0].heading == "Audit Course Examination"
    assert evidence[0].heading_path == "Audit Course Examination"


def test_html_parser_chrome_div_does_not_swallow_following_content():
    # A chrome-class <div> opens a skipped subtree; its </div> must close
    # it. Regression: the old counter only decremented for _SKIP_TAGS
    # members, and <div> is not one — everything after the menu vanished.
    parsed = parse_html_bytes(AVADA_CHROME_LEAK)
    assert "Audit Course" in parsed.full_text
    assert "Menu item" not in parsed.full_text


def test_html_parser_void_input_does_not_swallow_following_content():
    # <input> is void: HTMLParser emits no end tag, so it must never open
    # a skipped subtree. Regression: a search form swallowed the page.
    parsed = parse_html_bytes(AVADA_VOID_INPUT)
    assert "Audit Course" in parsed.full_text


def test_html_parser_nested_chrome_does_not_close_content_root_early():
    # A <div> inside <nav> inside the content root must not decrement the
    # root depth. Regression: the root closed early and trailing notice
    # paragraphs were discarded.
    parsed = parse_html_bytes(AVADA_NESTED_NAV)
    assert "First real paragraph" in parsed.full_text
    assert "Second real paragraph" in parsed.full_text
    assert "Menu" not in parsed.full_text


def test_html_parser_later_content_root_not_shadowed_by_header_one():
    # Templates sprinkle root-class divs (e.g. fusion-text) in the header;
    # the first must not lock scoping away from the real post body.
    parsed = parse_html_bytes(AVADA_MULTI_ROOT)
    assert "Audit Course" in parsed.full_text
    assert "27th March 2025" in parsed.full_text


# -- regression: image-only notice bodies --------------------------------------
# Some official pages carry the entire notice as a scanned <img> inside the
# content root (empty alt, no text nodes). The parser must surface it as a
# citable visual-evidence section — never transcribed, never invented.

IMAGE_ONLY_PAGE = b"""
<html><head><title>Audit Course Supplementary Examination</title></head><body>
<div class="post-content">
  <h2>Audit Course Supplementary Examination</h2>
  <p><img src="/wp-content/uploads/2025_Pashs_page-0001.jpg" alt="" width="699" height="989"></p>
  <p><img src="/logo.png" alt="College logo" width="120" height="120"></p>
</div>
</body></html>
"""


def test_html_parser_image_only_notice_yields_evidence_section():
    parsed = parse_html_bytes(
        IMAGE_ONLY_PAGE, base_url="https://college.example/notices/audit.html"
    )
    evidence = [s for s in parsed.sections if s.text.startswith("[Image]")]
    assert len(evidence) == 1
    # Largest rendered image wins; URL resolved against the page URL.
    assert "https://college.example/wp-content/uploads/2025_Pashs_page-0001.jpg" in evidence[0].text
    # Small decorative images are not evidence.
    assert "logo.png" not in parsed.full_text


def test_html_parser_image_alt_text_quoted_when_present():
    page = IMAGE_ONLY_PAGE.replace(b'alt=""', b'alt="Exam timetable scan"')
    parsed = parse_html_bytes(page, base_url="https://college.example/notices/audit.html")
    assert 'Image alt text: "Exam timetable scan"' in parsed.full_text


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
    # Regression (live Supabase 23505): a superseding version must not be
    # created current — the still-live prior holds the url_key slot under
    # documents_source_url_key_live_idx until approval promotes v2.
    assert doc2.is_current is False
    prior = repo.get_document(v1.id)
    assert prior.status == DocumentStatus.APPROVED  # untouched
    assert prior.is_current is True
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
