"""Safe HTTP fetching for the crawler.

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

DEFAULT_USER_AGENT = "GPT-SJC-Crawler/0.1 (+student helpdesk prototype; respects robots.txt)"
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
        retries: int = 0,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        self._policy = policy
        self._user_agent = user_agent
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._transport = transport
        self._retries = max(0, retries)
        self._retry_backoff = retry_backoff_seconds

    def fetch(self, url: str) -> FetchedPage:
        if not is_url_allowed(url, self._policy):
            raise FetchError(f"policy: URL not allowed by allowlist: {url}")
        headers = {"User-Agent": self._user_agent, "Accept": "text/html,application/pdf"}
        final_url, content_type, body, status = self._fetch_with_retries(url, headers)
        if status >= 400 and status < 500 and status not in (408, 429):
            raise FetchError(f"http_{status}: HTTP {status} for {url}")
        if status >= 400:
            raise FetchError(f"http_{status}: HTTP {status} for {url}")
        if not is_url_allowed(final_url, self._policy):
            raise FetchError(f"redirect left the allowlist: {url} -> {final_url}")
        if len(body) > self._max_bytes:
            raise FetchError(
                f"size: response too large ({len(body)} > {self._max_bytes}) for {url}"
            )
        ctype = content_type.lower()
        if not (ctype.startswith(("text/html", "application/pdf")) or body[:5] == b"%PDF-"):
            raise FetchError(f"content_type: unsupported content-type {content_type!r} for {url}")
        return FetchedPage(url=final_url, content_type=ctype, body=body)

    def _fetch_with_retries(
        self, url: str, headers: dict[str, str]
    ) -> tuple[str, str, bytes, int]:
        """Transport call with bounded retries on transient failures.

        Retries network errors and retryable statuses (408/429/5xx) with
        linear backoff; other 4xx fail fast. Error prefixes
        (`network:`, `http_5xx:`) give callers a structured error kind.
        """
        import time

        last_exc: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                final_url, content_type, body, status = self._transport(
                    url, headers, self._timeout
                )
            except FetchError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self._retries:
                    time.sleep(self._retry_backoff * (attempt + 1))
                    continue
                raise FetchError(f"network: fetch failed for {url}: {exc}") from exc
            if status in (408, 429) or status >= 500:
                if attempt < self._retries:
                    time.sleep(self._retry_backoff * (attempt + 1))
                    continue
                raise FetchError(f"http_{status}: HTTP {status} for {url} (retries exhausted)")
            return final_url, content_type, body, status
        raise FetchError(f"network: fetch failed for {url}: {last_exc}")
