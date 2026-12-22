"""Crawler policy: domain/path allowlisting and link extraction.

This module is the *policy* layer for the automated website ingestion
. It answers "may we fetch this URL?" and "which links does
this page publish?" — pure, offline-testable functions. The crawl loop
itself (fetching, robots.txt enforcement over HTTP, scheduling, change
detection) is implemented on top of this policy
(see ingestion/workers/pipeline.py).

Rules enforced here:
- http/https schemes only (no javascript:, mailto:, data:, ...)
- host must match the allowlist (exact host or a subdomain of it when
  ``allow_subdomains`` is set)
- path must start with one of the allowed prefixes
- URLs with embedded credentials are rejected
- fragments are stripped (they never change the fetched document)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urlunparse

DEFAULT_DENY_PATH_SUBSTRINGS: tuple[str, ...] = (
    "-test",
    "test-page",
    "about-me",
    "hire-me",
    "photography-home",
    "new-home-page",
    "rank-list",
    "ranklist",
    "electoral-roll",
    "electoral_roll",
    "selected-list",
    "waiting-list-candidates",
    "computer-science-department-board-of-studies",
)


@dataclass(frozen=True)
class CrawlPolicy:
    allowed_hosts: frozenset[str]
    allowed_path_prefixes: tuple[str, ...] = ("/",)
    allow_subdomains: bool = False
    allowed_schemes: frozenset[str] = field(default=frozenset({"http", "https"}))
    denied_path_substrings: tuple[str, ...] = DEFAULT_DENY_PATH_SUBSTRINGS

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "allowed_hosts", frozenset(h.lower() for h in self.allowed_hosts)
        )


def _host_allowed(host: str, policy: CrawlPolicy) -> bool:
    if host in policy.allowed_hosts:
        return True
    if policy.allow_subdomains:
        return any(host.endswith("." + allowed) for allowed in policy.allowed_hosts)
    return False


def is_url_allowed(url: str, policy: CrawlPolicy) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in policy.allowed_schemes:
        return False
    if parsed.username or parsed.password:
        return False  # credentials in URL: never crawl
    host = (parsed.hostname or "").lower()
    if not host or not _host_allowed(host, policy):
        return False
    path = parsed.path or "/"
    low_path = path.lower()
    if any(marker in low_path for marker in policy.denied_path_substrings):
        return False
    return any(path.startswith(prefix) for prefix in policy.allowed_path_prefixes)


def normalise_url(url: str) -> str:
    """Strip the fragment (fragments do not identify a distinct document)."""
    parsed = urlparse(url)
    return urlunparse(parsed._replace(fragment=""))


class _LinkExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                self.links.append(value)


def extract_links(html: str, base_url: str) -> list[str]:
    """Return absolute links found in ``html``, de-duplicated, order-stable."""
    parser = _LinkExtractor()
    parser.feed(html)
    seen: set[str] = set()
    results: list[str] = []
    for href in parser.links:
        absolute = normalise_url(urljoin(base_url, href))
        if absolute not in seen:
            seen.add(absolute)
            results.append(absolute)
    return results


def filter_allowed_links(html: str, base_url: str, policy: CrawlPolicy) -> list[str]:
    """Links from ``html`` that the policy permits crawling."""
    return [u for u in extract_links(html, base_url) if is_url_allowed(u, policy)]
