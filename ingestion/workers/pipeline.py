"""Crawl → ingest worker pipeline (M9).

One job: BFS from seed URLs over the allowlisted college site, respecting
robots.txt and the fetcher's safety caps. HTML pages are traversed for
links; PDFs flow into the *same* ingestion service as admin uploads
(validation → hash dedupe → parse → chunk → embed → `pending`), so the
review gate ("only approved is searchable") applies identically.

Crawled documents always land as `pending` — the crawler never approves
anything. Exact-duplicate PDFs are skipped via the ingestion conflict
path (hash of live documents), which also makes re-runs idempotent.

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


@dataclass
class CrawlResult:
    seeds: list[str] = field(default_factory=list)
    pages_visited: int = 0
    pdfs_ingested: int = 0
    pdfs_skipped_duplicate: int = 0
    blocked_by_robots: int = 0
    failed: int = 0
    ingested_document_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class CrawlConfig:
    max_pages: int = 200
    max_depth: int = 3
    delay_seconds: float = 1.0  # politeness between requests
    user_agent: str = "GPT-Sjc-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)"


def run_crawl(
    *,
    seeds: list[str],
    policy: CrawlPolicy,
    fetcher: Fetcher,
    robots: RobotsCache,
    ingest_pdf: IngestPdfFn | None = None,
    config: CrawlConfig | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> CrawlResult:
    """BFS-crawl `seeds`; PDFs go to `ingest_pdf(data, filename, title, source_url)`."""
    cfg = config or CrawlConfig()
    result = CrawlResult(seeds=list(seeds))
    if not policy.allowed_hosts:
        result.errors.append("crawler policy has no allowed hosts — refusing to crawl")
        return result

    seen: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    for seed in seeds:
        if is_url_allowed(seed, policy) and seed not in seen:
            seen.add(seed)
            queue.append((seed, 0))

    first_request = True
    while queue and result.pages_visited + result.pdfs_ingested < cfg.max_pages:
        url, depth = queue.popleft()
        if not robots.is_allowed(url):
            result.blocked_by_robots += 1
            continue
        if not first_request and cfg.delay_seconds > 0:
            sleep(cfg.delay_seconds)
        first_request = False
        try:
            page: FetchedPage = fetcher.fetch(url)
        except Exception as exc:  # noqa: BLE001 - crawl continues past bad pages
            result.failed += 1
            result.errors.append(f"{url}: {exc}")
            continue

        if page.is_pdf:
            if ingest_pdf is not None:
                outcome = _ingest_crawled_pdf(page, ingest_pdf, result)
                if outcome == "ingested":
                    result.pdfs_ingested += 1
                elif outcome == "duplicate":
                    result.pdfs_skipped_duplicate += 1
            continue

        result.pages_visited += 1
        if depth >= cfg.max_depth:
            continue
        for link in filter_allowed_links(page.text, page.url, policy):
            if link not in seen:
                seen.add(link)
                queue.append((link, depth + 1))

    logger.info(
        "Crawl done: pages=%d pdfs=%d dup=%d robots=%d failed=%d",
        result.pages_visited, result.pdfs_ingested,
        result.pdfs_skipped_duplicate, result.blocked_by_robots, result.failed,
    )
    return result


def _ingest_crawled_pdf(page: FetchedPage, ingest_pdf: IngestPdfFn, result: CrawlResult) -> str:
    """Run one crawled PDF through ingestion; classify duplicate vs error."""
    filename = urlparse(page.url).path.rsplit("/", 1)[-1] or "crawled.pdf"
    try:
        doc_id = ingest_pdf(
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
        result.errors.append(f"ingest {page.url}: {message}")
        return "failed"
    if doc_id:
        result.ingested_document_ids.append(str(doc_id))
    return "ingested"
