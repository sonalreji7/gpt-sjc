"""Crawl → ingest worker pipeline.

One job: BFS from seed URLs (plus sitemap discovery) over the allowlisted
college site, respecting robots.txt (including Crawl-delay) and the fetcher's
safety caps. Both PDFs and HTML pages flow into the *same* ingestion service
as admin uploads (parse → chunk → embed → `pending`), so the review gate
("only approved is searchable") applies identically.

Crawled documents always land as `pending` — the crawler never approves
anything. Unchanged URLs refresh `last_checked_at` only (Stage-1 versioning),
changed URLs become new pending versions; re-runs are idempotent. Every run
is persisted as a `crawl` ingestion job (§12 job history).

This module is transport/repository agnostic (fetcher + robots injected),
so the whole loop is testable offline against a fake site.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlparse

from ingestion.crawler.allowlist import (
    CrawlPolicy,
    filter_allowed_links,
    is_url_allowed,
)
from ingestion.crawler.fetcher import FetchedPage, Fetcher
from ingestion.crawler.robots import RobotsCache

logger = logging.getLogger(__name__)

# ingest_pdf(data=…, filename=…, title=…, source_url=…) -> document id.
# Raises on validation failure; duplicate content raises an exception
# whose message mentions the conflict (mapped to "duplicate" below).
IngestPdfFn = Callable[..., object]
# ingest_html(data=…, url=…) -> document id | IngestionResult-like (has .outcome)
IngestHtmlFn = Callable[..., object]


@dataclass
class CrawlResult:
    seeds: list[str] = field(default_factory=list)
    pages_visited: int = 0
    pdfs_ingested: int = 0
    html_ingested: int = 0
    pdfs_skipped_duplicate: int = 0
    unchanged: int = 0
    blocked_by_robots: int = 0
    failed: int = 0
    sitemap_urls_discovered: int = 0
    ingested_document_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    error_kinds: dict[str, int] = field(default_factory=dict)
    job_id: str | None = None


@dataclass
class CrawlConfig:
    max_pages: int = 200
    max_depth: int = 3
    delay_seconds: float = 1.0  # politeness floor between requests
    user_agent: str = "GPT-Sjc-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)"
    respect_robots_delay: bool = True  # honor robots.txt Crawl-delay when larger
    use_sitemap: bool = True
    ingest_html_pages: bool = True  # ingest HTML content, not just traverse it


def run_crawl(
    *,
    seeds: list[str],
    policy: CrawlPolicy,
    fetcher: Fetcher,
    robots: RobotsCache,
    ingest_pdf: IngestPdfFn | None = None,
    ingest_html: IngestHtmlFn | None = None,
    config: CrawlConfig | None = None,
    sleep: Callable[[float], None] = time.sleep,
    job_sink: Callable[[CrawlResult], str | None] | None = None,
    fetch_text: Callable[[str], str | None] | None = None,
) -> CrawlResult:
    """BFS-crawl `seeds` (+ sitemap discovery); content goes to the ingest callbacks.

    `job_sink(result)` persists a crawl-history job (§12) and may return its
    id; it is called exactly once per run (refusals included).
    """
    cfg = config or CrawlConfig()
    result = CrawlResult(seeds=list(seeds))
    if not policy.allowed_hosts:
        result.errors.append("crawler policy has no allowed hosts — refusing to crawl")
        result.error_kinds["policy"] = 1
        result.failed = 1
        if job_sink is not None:
            result.job_id = job_sink(result)
        return result

    seen: set[str] = set()
    queue: deque[tuple[str, int]] = deque()

    def enqueue(url: str, depth: int) -> None:
        if is_url_allowed(url, policy) and url not in seen:
            seen.add(url)
            queue.append((url, depth))

    for seed in seeds:
        enqueue(seed, 0)

    # Sitemap discovery (robots-advertised + /sitemap.xml), allowlist-filtered.
    if cfg.use_sitemap and fetch_text is not None:
        from ingestion.crawler.sitemap import discover_sitemap_urls, origin_of

        origins = {origin_of(s) for s in seeds if is_url_allowed(s, policy)}
        for origin in origins:
            try:
                found = discover_sitemap_urls(
                    origin=origin,
                    policy=policy,
                    fetch_text=fetch_text,
                    robots_sitemaps=robots.sitemaps_for(seed if seeds else origin),
                )
            except Exception as exc:  # noqa: BLE001 - discovery is best-effort
                result.errors.append(f"sitemap {origin}: {exc}")
                _note_error(result, f"sitemap {origin}: {exc}")
                continue
            result.sitemap_urls_discovered += len(found)
            for u in found:
                enqueue(u, 0)

    first_request = True
    while queue and result.pages_visited + result.pdfs_ingested + result.html_ingested < cfg.max_pages:
        url, depth = queue.popleft()
        if not robots.is_allowed(url):
            result.blocked_by_robots += 1
            continue
        delay = cfg.delay_seconds
        if cfg.respect_robots_delay:
            robots_delay = robots.crawl_delay_for(url)
            if robots_delay is not None:
                delay = max(delay, robots_delay)
        if not first_request and delay > 0:
            sleep(delay)
        first_request = False
        try:
            page: FetchedPage = fetcher.fetch(url)
        except Exception as exc:  # noqa: BLE001 - crawl continues past bad pages
            result.failed += 1
            _note_error(result, f"{url}: {exc}")
            continue

        if page.is_pdf:
            if ingest_pdf is not None:
                outcome = _ingest_crawled_pdf(page, ingest_pdf, result)
                if outcome == "ingested":
                    result.pdfs_ingested += 1
                elif outcome == "unchanged":
                    result.unchanged += 1
                elif outcome == "duplicate":
                    result.pdfs_skipped_duplicate += 1
            continue

        result.pages_visited += 1
        if cfg.ingest_html_pages and ingest_html is not None:
            outcome = _ingest_crawled_html(page, ingest_html, result)
            if outcome == "ingested":
                result.html_ingested += 1
            elif outcome == "unchanged":
                result.unchanged += 1
            elif outcome == "duplicate":
                result.pdfs_skipped_duplicate += 1
        if depth >= cfg.max_depth:
            continue
        for link in filter_allowed_links(page.text, page.url, policy):
            enqueue(link, depth + 1)

    if job_sink is not None:
        try:
            result.job_id = job_sink(result)
        except Exception as exc:  # noqa: BLE001 - history must not break crawls
            logger.warning("crawl job persistence failed: %s", exc)

    logger.info(
        "Crawl done: pages=%d pdfs=%d html=%d unchanged=%d robots=%d failed=%d sitemap=%d",
        result.pages_visited, result.pdfs_ingested, result.html_ingested,
        result.unchanged, result.blocked_by_robots, result.failed,
        result.sitemap_urls_discovered,
    )
    return result


def _note_error(result: CrawlResult, message: str) -> None:
    result.errors.append(message)
    kind = message.split(":", 1)[0].split(" ", 1)[-1] if ":" in message else "error"
    kind = kind.strip() or "error"
    # Normalize to the fetcher's structured prefixes when present.
    for prefix in ("network", "policy", "size", "content_type", "redirect"):
        if prefix in message:
            kind = prefix
            break
    if kind.startswith("http_"):
        kind = "http"
    result.error_kinds[kind] = result.error_kinds.get(kind, 0) + 1


def _classify_outcome(value: object) -> tuple[str, str | None]:
    """Map an ingest callback's return to (outcome, document_id)."""
    outcome = getattr(value, "outcome", None)
    doc = getattr(value, "document", None)
    doc_id = str(doc.id) if doc is not None and getattr(doc, "id", None) else None
    if outcome == "unchanged":
        return "unchanged", doc_id
    if value is not None and doc_id is None and hasattr(value, "id"):
        doc_id = str(value.id)  # bare Document returned
    if doc_id is None and isinstance(value, str):
        doc_id = value
    return "ingested", doc_id


def _ingest_crawled_pdf(page: FetchedPage, ingest_pdf: IngestPdfFn, result: CrawlResult) -> str:
    """Run one crawled PDF through ingestion; classify duplicate vs error."""
    filename = urlparse(page.url).path.rsplit("/", 1)[-1] or "crawled.pdf"
    try:
        returned = ingest_pdf(
            data=page.body,
            filename=filename,
            title=filename,
            source_url=page.url,
        )
    except Exception as exc:  # noqa: BLE001 - classify below
        message = f"{type(exc).__name__}: {exc}"
        if "duplicate" in message.lower() or "409" in message or "already" in message.lower():
            return "duplicate"
        result.failed += 1
        _note_error(result, f"ingest {page.url}: {message}")
        return "failed"
    outcome, doc_id = _classify_outcome(returned)
    if doc_id:
        result.ingested_document_ids.append(doc_id)
    return outcome


def _ingest_crawled_html(page: FetchedPage, ingest_html: IngestHtmlFn, result: CrawlResult) -> str:
    """Run one crawled HTML page through the unified HTML pipeline."""
    try:
        returned = ingest_html(data=page.body, url=page.url)
    except Exception as exc:  # noqa: BLE001 - classify below
        message = f"{type(exc).__name__}: {exc}"
        if "duplicate" in message.lower() or "409" in message or "already" in message.lower():
            return "duplicate"
        result.failed += 1
        _note_error(result, f"ingest_html {page.url}: {message}")
        return "failed"
    outcome, doc_id = _classify_outcome(returned)
    if doc_id:
        result.ingested_document_ids.append(doc_id)
    return outcome
