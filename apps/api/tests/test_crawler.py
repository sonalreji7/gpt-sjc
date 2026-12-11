"""Crawler tests: crawler policy, robots, fetcher, and crawl→ingest loop (offline)."""

import pytest
from ingestion.crawler.allowlist import CrawlPolicy, filter_allowed_links, is_url_allowed
from ingestion.crawler.fetcher import Fetcher, FetchError
from ingestion.crawler.robots import RobotsCache, parse_robots
from ingestion.workers.pipeline import CrawlConfig, run_crawl

from tests.fixtures.make_pdf import SAMPLE_PAGE_1, make_pdf

POLICY = CrawlPolicy(
    allowed_hosts=frozenset({"college.example"}),
    allowed_path_prefixes=("/",),
)

# --- robots ------------------------------------------------------------------

ROBOTS = """
User-agent: *
Disallow: /private/
Disallow: /tmp/*
Allow: /tmp/public.html

User-agent: GPT-Sjc-Crawler
Disallow: /admin/
Crawl-delay: 2
"""


def test_robots_specific_agent_wins():
    rules = parse_robots(ROBOTS, "GPT-Sjc-Crawler/0.1")
    assert rules.is_allowed("/admin/panel") is False
    assert rules.is_allowed("/notices/2026.pdf") is True
    assert rules.crawl_delay == 2.0


def test_robots_wildcard_fallback():
    rules = parse_robots(ROBOTS, "SomeOtherBot")
    assert rules.is_allowed("/private/secret") is False
    assert rules.is_allowed("/tmp/public.html") is True  # longer Allow wins
    assert rules.is_allowed("/tmp/other") is False


def test_robots_cache_strict_on_fetch_failure():
    cache = RobotsCache(lambda url: None, user_agent="GPT-Sjc-Crawler", strict=True)
    assert cache.is_allowed("https://college.example/anything") is False


# --- policy + fetcher ---------------------------------------------------------

def test_policy_blocks_offhost_and_credentials():
    assert is_url_allowed("https://college.example/notices/a.pdf", POLICY)
    assert not is_url_allowed("https://evil.example/x", POLICY)
    assert not is_url_allowed("https://user:pw@college.example/x", POLICY)
    assert not is_url_allowed("javascript:alert(1)", POLICY)


def test_filter_allowed_links():
    html = (
        '<a href="/notices/a.pdf">a</a> <a href="https://other.example/b">b</a> '
        '<a href="/notices/a.pdf">dup</a>'
    )
    links = filter_allowed_links(html, "https://college.example/", POLICY)
    assert links == ["https://college.example/notices/a.pdf"]


def _fake_transport(pages: dict[str, tuple[str, bytes]]):
    def transport(url, headers, timeout):  # noqa: ARG001
        if url not in pages:
            return url, "text/html", b"not found", 404
        ctype, body = pages[url]
        return url, ctype, body, 200

    return transport


def test_fetcher_rejects_bad_type_and_oversize():
    pages = {
        "https://college.example/x.bin": ("application/octet-stream", b"\x00\x01\x02"),
        "https://college.example/big.html": ("text/html", b"x" * 100),
    }
    fetcher = Fetcher(POLICY, transport=_fake_transport(pages), max_bytes=10)
    with pytest.raises(FetchError):
        fetcher.fetch("https://college.example/x.bin")
    with pytest.raises(FetchError):
        fetcher.fetch("https://college.example/big.html")
    with pytest.raises(FetchError):
        fetcher.fetch("https://other.example/")


# --- full loop over a fake site ----------------------------------------------

FAKE_SITE = {
    "https://college.example/": (
        "text/html",
        b'<a href="/notices/">Notices</a> <a href="https://other.example/x">off</a>',
    ),
    "https://college.example/notices/": (
        "text/html",
        b'<a href="admission.pdf">Admission</a> <a href="/private/secret.pdf">s</a>',
    ),
    "https://college.example/notices/admission.pdf": (
        "application/pdf",
        make_pdf([SAMPLE_PAGE_1]),
    ),
    "https://college.example/private/secret.pdf": (
        "application/pdf",
        make_pdf(["SECRET — must never be crawled"]),
    ),
}

FAKE_ROBOTS = "User-agent: *\nDisallow: /private/\n"


def test_crawl_loop_ingests_pdf_respects_robots_and_stays_pending():
    fetcher = Fetcher(POLICY, transport=_fake_transport(FAKE_SITE))
    robots = RobotsCache(
        lambda url: FAKE_ROBOTS if url.endswith("/robots.txt") else None,
        user_agent="GPT-Sjc-Crawler",
    )
    ingested: list[dict] = []

    def ingest_pdf(*, data, filename, title, source_url):
        ingested.append({"data": data, "filename": filename, "source_url": source_url})
        return "doc-1"

    result = run_crawl(
        seeds=["https://college.example/"],
        policy=POLICY,
        fetcher=fetcher,
        robots=robots,
        ingest_pdf=ingest_pdf,
        config=CrawlConfig(max_pages=50, max_depth=3, delay_seconds=0.0),
        sleep=lambda s: None,
    )
    assert result.pdfs_ingested == 1
    assert result.blocked_by_robots >= 1  # /private/secret.pdf never fetched
    assert ingested[0]["filename"] == "admission.pdf"
    assert ingested[0]["source_url"] == "https://college.example/notices/admission.pdf"
    assert ingested[0]["data"][:5] == b"%PDF-"


def test_crawl_refuses_without_allowlist():
    empty = CrawlPolicy(allowed_hosts=frozenset())
    fetcher = Fetcher(empty, transport=_fake_transport({}))
    robots = RobotsCache(lambda url: "", user_agent="GPT-Sjc-Crawler")
    result = run_crawl(
        seeds=["https://college.example/"],
        policy=empty,
        fetcher=fetcher,
        robots=robots,
        config=CrawlConfig(delay_seconds=0.0),
        sleep=lambda s: None,
    )
    assert result.pages_visited == 0
    assert result.errors
