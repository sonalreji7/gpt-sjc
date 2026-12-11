"""Tests for the M9 crawler policy layer (allowlist + link extraction)."""

from ingestion.crawler.allowlist import (
    CrawlPolicy,
    extract_links,
    filter_allowed_links,
    is_url_allowed,
    normalise_url,
)

POLICY = CrawlPolicy(
    allowed_hosts=frozenset({"sjdevagiri.ac.in"}),
    allowed_path_prefixes=("/notices", "/admissions", "/examinations"),
)


def test_allows_listed_host_and_path():
    assert is_url_allowed("https://sjdevagiri.ac.in/notices/2026.pdf", POLICY)


def test_rejects_other_host():
    assert not is_url_allowed("https://example.com/notices/x", POLICY)


def test_rejects_unlisted_path():
    assert not is_url_allowed("https://sjdevagiri.ac.in/private/leak", POLICY)


def test_rejects_credentials_and_non_http():
    assert not is_url_allowed("https://user:pw@sjdevagiri.ac.in/notices/x", POLICY)
    assert not is_url_allowed("javascript:alert(1)", POLICY)
    assert not is_url_allowed("mailto:a@sjdevagiri.ac.in", POLICY)


def test_subdomain_only_when_enabled():
    strict = CrawlPolicy(allowed_hosts=frozenset({"sjdevagiri.ac.in"}))
    assert not is_url_allowed("https://www.sjdevagiri.ac.in/notices/x", strict)
    lax = CrawlPolicy(
        allowed_hosts=frozenset({"sjdevagiri.ac.in"}), allow_subdomains=True
    )
    assert is_url_allowed("https://www.sjdevagiri.ac.in/notices/x", lax)


def test_extract_and_filter_links():
    html = """
    <a href="/notices/a.pdf">A</a>
    <a href="https://external.example/notices/b.pdf">B</a>
    <a href="/examinations/c.html#top">C</a>
    <a href="mailto:x@sjdevagiri.ac.in">M</a>
    """
    base = "https://sjdevagiri.ac.in/"
    links = extract_links(html, base)
    assert "https://sjdevagiri.ac.in/notices/a.pdf" in links
    allowed = filter_allowed_links(html, base, POLICY)
    assert allowed == [
        "https://sjdevagiri.ac.in/notices/a.pdf",
        "https://sjdevagiri.ac.in/examinations/c.html",
    ]
    assert normalise_url("https://sjdevagiri.ac.in/x.html#frag").endswith("x.html")
