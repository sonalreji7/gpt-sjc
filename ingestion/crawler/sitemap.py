"""Sitemap discovery for the crawler (standard library only).

Fetches `/sitemap.xml` (and any `Sitemap:` lines advertised in robots.txt)
for allowlisted hosts, parses `<url>`/`<sitemapindex>` documents, and
returns page URLs **after** the same allowlist policy filter as BFS link
discovery — a sitemap can never widen the crawl beyond policy. Index
sitemaps are followed one level deep (bounded, robots-gated by caller).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

from ingestion.crawler.allowlist import CrawlPolicy, is_url_allowed

logger = logging.getLogger(__name__)

FetchText = Callable[[str], str | None]


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_sitemap(xml_text: str, *, base_url: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, nested_sitemap_urls) from one sitemap document."""
    pages: list[str] = []
    nested: list[str] = []
    try:
        root = ElementTree.fromstring(xml_text)
    except Exception as exc:  # noqa: BLE001 - malformed sitemap = no discovery
        logger.warning("sitemap parse failed for %s: %s", base_url, exc)
        return pages, nested
    kind = _localname(root.tag)
    for elem in root.iter():
        loc = (elem.text or "").strip()
        if _localname(elem.tag) != "loc" or not loc:
            continue
        url = urljoin(base_url, loc)
        if kind == "sitemapindex":
            nested.append(url)
        else:
            pages.append(url)
    return pages, nested


def discover_sitemap_urls(
    *,
    origin: str,
    policy: CrawlPolicy,
    fetch_text: FetchText,
    robots_sitemaps: list[str] | None = None,
    max_nested: int = 20,
) -> list[str]:
    """Discover allowlisted page URLs from robots/sitemap.xml for an origin.

    `origin` is like ``https://college.example``. Every candidate is
    re-checked with `is_url_allowed`; off-policy URLs are dropped.
    """
    candidates: list[str] = []
    queue: list[str] = []
    for sm in robots_sitemaps or []:
        if sm not in queue:
            queue.append(sm)
    default_sm = urljoin(origin + "/", "sitemap.xml")
    if default_sm not in queue:
        queue.append(default_sm)

    seen_docs: set[str] = set()
    nested_expanded = 0
    while queue and nested_expanded <= max_nested:
        doc_url = queue.pop(0)
        if doc_url in seen_docs or not is_url_allowed(doc_url, policy):
            continue
        seen_docs.add(doc_url)
        text = fetch_text(doc_url)
        if not text:
            continue
        pages, nested = parse_sitemap(text, base_url=doc_url)
        candidates.extend(pages)
        for n in nested:
            if n not in seen_docs and n not in queue:
                queue.append(n)
        nested_expanded += 1

    allowed = sorted({u for u in candidates if is_url_allowed(u, policy)})
    logger.info("sitemap discovery for %s: %d allowlisted URLs", origin, len(allowed))
    return allowed


def origin_of(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else url
