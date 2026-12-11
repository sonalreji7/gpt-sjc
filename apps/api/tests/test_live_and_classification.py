"""Query classification + bounded live verification tests (offline)."""

from types import SimpleNamespace

from app.db.models import Document, DocumentStatus, SourceType
from app.db.repositories import InMemoryRepository
from app.services.live_check import live_check_document, live_check_documents
from app.services.query_classification import classify_query

PAGE = b"""<html><head><title>Exam Notice</title></head>
<body><h1>Examinations</h1><p>Semester exam timetable announced.</p></body></html>"""

PAGE_CHANGED = PAGE.replace(b"timetable announced", b"timetable REVISED")


def _doc(repo, *, data=PAGE, url="https://college.example/notice.html"):
    from ingestion.parsers.html_parser import parse_html_bytes

    doc = Document(
        title="Exam Notice",
        source_type=SourceType.CRAWL,
        source_url=url,
        status=DocumentStatus.APPROVED,
        content_hash=__import__("hashlib").sha256(
            parse_html_bytes(data).full_text.encode("utf-8")
        ).hexdigest(),
    )
    return repo.create_document(doc)


class _Fetcher:
    def __init__(self, body):
        self.body = body

    def fetch(self, url):
        return SimpleNamespace(
            url=url, body=self.body, is_pdf=False,
            content_type="text/html", text=self.body.decode("utf-8", "replace"),
        )


class _Robots:
    def __init__(self, allowed=True):
        self.allowed = allowed

    def is_allowed(self, url):
        return self.allowed


# -- classification ------------------------------------------------------------

def test_classifies_admissions_exams_and_live():
    c = classify_query("What is the last date for admission application?")
    assert c.category == "admissions"
    assert c.requires_live_check is True

    c = classify_query("exam timetable latest update")
    assert c.category == "examinations" and c.requires_live_check is True

    c = classify_query("praveshanam enthaanu latest arippu?")  # Manglish
    assert c.category in ("admissions", "notices")
    assert c.requires_live_check is True


def test_classifies_general_and_ambiguous():
    c = classify_query("What is the capital of France?")
    assert c.category is None and c.requires_live_check is False
    assert c.is_general_knowledge is True

    c = classify_query("hi")
    assert c.ambiguous is True


def test_malayalam_script_classification():
    c = classify_query("പ്രവേശനത്തിനുള്ള അവസാന തീയതി എന്താണ്?")
    assert c.category == "admissions"
    assert c.requires_live_check is True


# -- live check ------------------------------------------------------------------

def test_live_check_verified_unchanged():
    repo = InMemoryRepository()
    doc = _doc(repo)
    out = live_check_document(
        document=doc, fetcher=_Fetcher(PAGE), robots=_Robots(True)
    )
    assert out.status == "verified_unchanged"
    assert out.changed_urls == []


def test_live_check_detects_change_and_ingests_pending():
    repo = InMemoryRepository()
    doc = _doc(repo)
    ingested = {}

    def ingest_html(*, data, url):
        ingested["url"] = url
        return SimpleNamespace(outcome="ingested")

    out = live_check_document(
        document=doc, fetcher=_Fetcher(PAGE_CHANGED), robots=_Robots(True),
        ingest_html=ingest_html,
    )
    assert out.status == "changed"
    assert ingested["url"] == "https://college.example/notice.html"
    assert "submitted for review" in out.detail


def test_live_check_unavailable_on_robot_block_and_fetch_failure():
    repo = InMemoryRepository()
    doc = _doc(repo)
    out = live_check_document(
        document=doc, fetcher=_Fetcher(PAGE), robots=_Robots(False)
    )
    assert out.status == "unavailable" and "robots" in out.detail

    class Boom:
        def fetch(self, url):
            raise RuntimeError("connection reset")

    out = live_check_document(document=doc, fetcher=Boom(), robots=_Robots(True))
    assert out.status == "unavailable" and "failed" in out.detail


def test_live_check_aggregate_bounded():
    repo = InMemoryRepository()
    doc = _doc(repo)
    out = live_check_documents([doc, doc], fetcher=_Fetcher(PAGE), robots=_Robots(True))
    assert out.status == "verified_unchanged"
    assert out.checked_urls == ["https://college.example/notice.html"]
