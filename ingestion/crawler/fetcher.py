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
MAX_REDIRECTS = 5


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


def make_safe_httpx_transport(
    policy: CrawlPolicy,
    *,
    max_bytes: int = MAX_BYTES_DEFAULT,
    max_redirects: int = MAX_REDIRECTS,
) -> Transport:
    """Build an httpx transport that checks allowlist on every redirect hop
    and enforces Content-Type / byte caps while streaming before buffering."""

    def _transport(
        url: str, headers: dict[str, str], timeout: float
    ) -> tuple[str, str, bytes, int]:
        from urllib.parse import urljoin

        import httpx  # local import: keeps the crawler importable without httpx

        current_url = url
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            for _ in range(max_redirects + 1):
                if not is_url_allowed(current_url, policy):
                    raise FetchError(f"redirect left the allowlist: {url} -> {current_url}")
                with client.stream("GET", current_url, headers=headers) as response:
                    status = response.status_code
                    if status in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError(f"redirect missing Location header for {current_url}")
                        next_url = urljoin(str(response.url), location)
                        if not is_url_allowed(next_url, policy):
                            raise FetchError(f"redirect left the allowlist: {url} -> {next_url}")
                        current_url = next_url
                        continue
                    ctype = response.headers.get("content-type", "")
                    if status >= 400:
                        return str(response.url), ctype, b"", status
                    cl = response.headers.get("content-length")
                    if cl and cl.isdigit() and int(cl) > max_bytes:
                        raise FetchError(
                            f"size: response too large ({cl} > {max_bytes}) for {current_url}"
                        )
                    ctype_low = ctype.lower()
                    buf = bytearray()
                    for chunk in response.iter_bytes():
                        buf.extend(chunk)
                        if len(buf) > max_bytes:
                            raise FetchError(
                                f"size: response too large (>{max_bytes}) for {current_url}"
                            )
                        if len(buf) >= 5 and not (
                            ctype_low.startswith(("text/html", "application/pdf"))
                            or bytes(buf[:5]) == b"%PDF-"
                        ):
                            raise FetchError(
                                f"content_type: unsupported content-type {ctype!r} for {current_url}"
                            )
                    return str(response.url), ctype, bytes(buf), status
            raise FetchError(f"redirect: too many redirects (>{max_redirects}) for {url}")

    return _transport


def httpx_transport(
    url: str, headers: dict[str, str], timeout: float
) -> tuple[str, str, bytes, int]:
    """Legacy simple transport (prefer Fetcher default safe streaming transport)."""
    import httpx  # local import: keeps the crawler importable without httpx

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        response = client.get(url, headers=headers)
        return (
            str(response.url),
            response.headers.get("content-type", ""),
            response.content,
            response.status_code,
        )


class Fetcher:
    def __init__(
        self,
        policy: CrawlPolicy,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        max_bytes: int = MAX_BYTES_DEFAULT,
        timeout: float = 30.0,
        transport: Transport | None = None,
        retries: int = 0,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        self._policy = policy
        self._user_agent = user_agent
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._transport = (
            transport
            if transport is not None
            else make_safe_httpx_transport(policy, max_bytes=max_bytes)
        )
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
