"""Safe HTTP fetching for the crawler (M9).

Defences (a crawl target is untrusted input — see CLAUDE.md):
- http/https only, redirects re-checked against the allowlist policy
- response size capped (default 25 MB, matching upload limits)
- content-type must be HTML (pages) or PDF (documents); anything else
  is rejected before it can reach the ingestion pipeline
- explicit crawler User-Agent; per-request timeout
- no credential URLs, no cookies/auth forwarded
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from ingestion.crawler.allowlist import CrawlPolicy, is_url_allowed

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "GPT-Sjc-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)"
MAX_BYTES_DEFAULT = 25 * 1024 * 1024


@dataclass(frozen=True)
class FetchedPage:
    url: str
    content_type: str
    body: bytes

    @property
    def is_pdf(self) -> bool:
        return self.content_type.startswith("application/pdf") or self.body[:5] == b"%PDF-"

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class FetchError(RuntimeError):
    pass


# Transport signature: (url, headers, timeout) -> (final_url, content_type, body, status)
Transport = Callable[[str, dict[str, str], float], tuple[str, str, bytes, int]]


def httpx_transport(url: str, headers: dict[str, str], timeout: float) -> tuple[str, str, bytes, int]:
    import httpx  # local import: keeps the crawler importable without httpx

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        response = client.get(url, headers=headers)
        return str(response.url), response.headers.get("content-type", ""), response.content, response.status_code


class Fetcher:
    def __init__(
        self,
        policy: CrawlPolicy,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        max_bytes: int = MAX_BYTES_DEFAULT,
        timeout: float = 30.0,
        transport: Transport = httpx_transport,
    ) -> None:
        self._policy = policy
        self._user_agent = user_agent
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._transport = transport

    def fetch(self, url: str) -> FetchedPage:
        if not is_url_allowed(url, self._policy):
            raise FetchError(f"URL not allowed by policy: {url}")
        headers = {"User-Agent": self._user_agent, "Accept": "text/html,application/pdf"}
        try:
            final_url, content_type, body, status = self._transport(url, headers, self._timeout)
        except FetchError:
            raise
        except Exception as exc:
            raise FetchError(f"fetch failed for {url}: {exc}") from exc
        if status >= 400:
            raise FetchError(f"HTTP {status} for {url}")
        if not is_url_allowed(final_url, self._policy):
            raise FetchError(f"redirect left the allowlist: {url} -> {final_url}")
        if len(body) > self._max_bytes:
            raise FetchError(f"response too large ({len(body)} > {self._max_bytes}) for {url}")
        ctype = content_type.lower()
        if not (ctype.startswith(("text/html", "application/pdf")) or body[:5] == b"%PDF-"):
            raise FetchError(f"unsupported content-type {content_type!r} for {url}")
        return FetchedPage(url=final_url, content_type=ctype, body=body)
