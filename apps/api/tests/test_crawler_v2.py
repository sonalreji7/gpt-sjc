"""Crawler stage-2 tests: sitemap, retries, delay, HTML ingestion, job history."""

from ingestion.crawler.allowlist import CrawlPolicy
from ingestion.crawler.fetcher import Fetcher, FetchError
from ingestion.crawler.robots import RobotsCache, parse_robots
from ingestion.crawler.sitemap import discover_sitemap_urls, parse_sitemap
from ingestion.workers.pipeline import CrawlConfig, run_crawl

POLICY = CrawlPolicy(allowed_hosts=frozenset({"college.example"}))

SITEMAP_INDEX = """<?xml version="1.0"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://college.example/sitemap-pages.xml</loc></sitemap>
  <sitemap><loc>https://evil.example/sitemap.xml</loc></sitemap>
</sitemapindex>"""

SITEMAP_PAGES = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://college.example/notices/</loc></url>
  <url><loc>https://college.example/exam.pdf</loc></url>
  <url><loc>https://other.example/secret</loc></url>
</urlset>"""


def test_parse_sitemap_index_and_urlset():
    pages, nested = parse_sitemap(SITEMAP_INDEX, base_url="https://college.example/sitemap.xml")
    assert nested == [
        "https://college.example/sitemap-pages.xml",
        "https://evil.example/sitemap.xml",
    ]
    pages, nested2 = parse_sitemap(
        SITEMAP_PAGES, base_url="https://college.example/sitemap-pages.xml"
    )
    assert len(pages) == 3 and nested2 == []


def test_sitemap_discovery_allowlist_filtered():
    docs = {
        "https://college.example/sitemap.xml": SITEMAP_INDEX,
        "https://college.example/sitemap-pages.xml": SITEMAP_PAGES,
    }
    found = discover_sitemap_urls(
        origin="https://college.example",
        policy=POLICY,
        fetch_text=lambda u: docs.get(u),
    )
    assert found == [
        "https://college.example/exam.pdf",
        "https://college.example/notices/",
    ]


def test_fetcher_retries_transient_5xx_then_succeeds():
    attempts = {"n": 0}

    def flaky(url, headers, timeout):
        attempts["n"] += 1
        if attempts["n"] < 3:
            return url, "text/html", b"", 503
        return url, "text/html", b"<html>ok</html>", 200

    fetcher = Fetcher(POLICY, transport=flaky, retries=2, retry_backoff_seconds=0)
    page = fetcher.fetch("https://college.example/")
    assert page.text == "<html>ok</html>"
    assert attempts["n"] == 3


def test_fetcher_404_fails_fast_without_retries():
    calls = {"n": 0}

    def missing(url, headers, timeout):
        calls["n"] += 1
        return url, "text/html", b"nf", 404

    fetcher = Fetcher(POLICY, transport=missing, retries=3, retry_backoff_seconds=0)
    try:
        fetcher.fetch("https://college.example/nope")
        raise AssertionError("expected FetchError")
    except FetchError as exc:
        assert "http_404" in str(exc)
    assert calls["n"] == 1


def test_robots_crawl_delay_parsed_and_cache_exposes_it():
    rules = parse_robots(
        "User-agent: GPT-Sjc-Crawler\nCrawl-delay: 7\nDisallow: /private/\n"
        "User-agent: *\nCrawl-delay: 2\n",
        "GPT-Sjc-Crawler/0.1",
    )
    assert rules.crawl_delay == 7.0
    cache = RobotsCache(
        fetch_text=lambda u: (
            "User-agent: *\nCrawl-delay: 3\n" if u.endswith("robots.txt") else None
        ),
        user_agent="GPT-Sjc-Crawler/0.1",
    )
    assert cache.crawl_delay_for("https://college.example/x") == 3.0
    assert cache.sitemaps_for("https://college.example/x") == []


def test_robots_sitemaps_advertised_in_robots_txt():
    cache = RobotsCache(
        fetch_text=lambda u: (
            "User-agent: *\nSitemap: https://college.example/sitemap.xml\n"
            if u.endswith("robots.txt") else None
        ),
        user_agent="GPT-Sjc-Crawler/0.1",
    )
    assert cache.sitemaps_for("https://college.example/") == [
        "https://college.example/sitemap.xml"
    ]


HTML_PAGE = b"""<html><head><title>Exam Notice</title></head>
<body><h1>Examinations</h1><p>The semester exam begins soon.</p>
<a href="/notices/">notices</a>
<a href="/private/secret.pdf">secret</a></body></html>"""

NOTICES_PAGE = b"""<html><head><title>Notices</title></head>
<body><h1>Notices</h1><p>Latest notices list.</p></body></html>"""

ROBOTS = "User-agent: *\nDisallow: /private/\nCrawl-delay: 5\n"


def _fake_transport(url, headers, timeout):
    routes = {
        "https://college.example/": ("text/html", HTML_PAGE),
        "https://college.example/notices/": ("text/html", NOTICES_PAGE),
        "https://college.example/exam.pdf": (
            "application/pdf", b"%PDF-1.4 fake"),
    }
    ctype, body = routes[url]
    return url, ctype, body, 200


def test_full_loop_ingests_html_and_honors_crawl_delay():
    ingested_html: list[str] = []
    ingested_pdf: list[str] = []
    sleeps: list[float] = []

    def ingest_html(*, data, url):
        ingested_html.append(url)
        return {"document": type("D", (), {"id": "doc-html"})()}

    fetcher = Fetcher(POLICY, transport=_fake_transport)
    robots = RobotsCache(
        fetch_text=lambda u: ROBOTS if u.endswith("robots.txt") else None,
        user_agent="GPT-Sjc-Crawler/0.1",
    )
    result = run_crawl(
        seeds=["https://college.example/"],
        policy=POLICY,
        fetcher=fetcher,
        robots=robots,
        ingest_pdf=lambda **kw: (
            ingested_pdf.append(kw["source_url"])
            or {"document": type("D", (), {"id": "doc-pdf"})()}
        ),
        ingest_html=ingest_html,
        config=CrawlConfig(max_pages=50, max_depth=2, delay_seconds=0.0),
        sleep=lambda s: sleeps.append(s),
        fetch_text=lambda u: None,  # no sitemap on this fake site
    )
    assert result.html_ingested == 2
    assert ingested_html == ["https://college.example/", "https://college.example/notices/"]
    assert result.blocked_by_robots >= 1  # /private/secret.pdf link gated
    # First request no sleep; subsequent honour robots Crawl-delay 5 > floor 0.
    assert sleeps and all(s >= 5.0 for s in sleeps)


def test_job_sink_persists_crawl_history():
    captured = {}

    def sink(result):
        captured.update(vars(result))
        return "job-123"

    fetcher = Fetcher(POLICY, transport=_fake_transport)
    robots = RobotsCache(fetch_text=lambda u: ROBOTS, user_agent="GPT-Sjc-Crawler/0.1")
    result = run_crawl(
        seeds=["https://college.example/"],
        policy=POLICY,
        fetcher=fetcher,
        robots=robots,
        ingest_html=lambda **kw: {"document": type("D", (), {"id": "d1"})()},
        config=CrawlConfig(max_pages=5, delay_seconds=0.0),
        sleep=lambda s: None,
        job_sink=sink,
        fetch_text=lambda u: None,
    )
    assert result.job_id == "job-123"
    assert captured["html_ingested"] == 2
    assert captured["seeds"] == ["https://college.example/"]
