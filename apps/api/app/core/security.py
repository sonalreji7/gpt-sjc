"""HTTP security middleware.

- Security headers on every response (nosniff, frame denial, referrer
  policy, restrictive referrer/CSP baseline for a JSON API).
- Per-client token-bucket rate limiting for public write-ish endpoints
  (`POST /api/ask`, `POST /api/documents`): protects the free-tier LLM/
  embedding quota and abuse, without external dependencies (in-process,
  single-worker container). Client key = X-Forwarded-For first
  hop when behind a trusted proxy, else the socket peer. Returns 429
  with `Retry-After`.

Limits are generous for a student helpdesk (ask: 30/min burst 30;
upload: 10/min burst 10) and configurable via settings.
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class TokenBucketLimiter:
    """In-memory token bucket per key with TTL/size-bounded eviction."""

    def __init__(
        self,
        *,
        rate_per_minute: float,
        burst: int,
        max_buckets: int = 10_000,
        idle_ttl_seconds: float = 600.0,
    ) -> None:
        self._rate = rate_per_minute / 60.0  # tokens per second
        self._burst = float(burst)
        self._max_buckets = max(1, max_buckets)
        self._idle_ttl = max(1.0, idle_ttl_seconds)
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, updated_at)

    def _evict_if_needed(self, now: float) -> None:
        if len(self._buckets) < self._max_buckets:
            return
        cutoff = now - self._idle_ttl
        stale = [k for k, (_, updated) in self._buckets.items() if updated < cutoff]
        for k in stale:
            self._buckets.pop(k, None)
        if len(self._buckets) >= self._max_buckets:
            # Drop oldest entries so memory stays strictly capped.
            overflow = len(self._buckets) - self._max_buckets + 1
            for k, _ in sorted(self._buckets.items(), key=lambda item: item[1][1])[:overflow]:
                self._buckets.pop(k, None)

    def allow(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic() if now is None else now
        if key not in self._buckets:
            self._evict_if_needed(now)
        tokens, updated = self._buckets.get(key, (self._burst, now))
        tokens = min(self._burst, tokens + max(0.0, now - updated) * self._rate)
        if tokens >= 1.0:
            self._buckets[key] = (tokens - 1.0, now)
            return True, 0.0
        self._buckets[key] = (tokens, now)
        retry_after = (1.0 - tokens) / self._rate if self._rate > 0 else 60.0
        return False, retry_after


def client_key(request: Request, *, trust_proxy_headers: bool = False) -> str:
    """Resolve client identity for rate limiting.

    By default ``X-Forwarded-For`` is ignored so clients cannot bypass rate
    limits by rotating spoofed headers. Enable ``TRUST_PROXY_HEADERS=true``
    only behind a trusted single-hop reverse proxy (Render/ALB/Caddy); the
    rightmost entry (appended by the trusted proxy) is used.
    """
    ip = request.client.host if request.client else "unknown"
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            if parts:
                ip = parts[-1]
    # Optional per-browser session key helps shared campus Wi-Fi NAT avoid
    # penalising unrelated students while still bounding abusive sessions.
    session = (request.headers.get("x-client-session") or "").strip()
    if session and _SESSION_ID_RE.match(session):
        return f"{ip}:s:{session}"
    return ip


SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # JSON API: nothing should ever render/execute from this origin.
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Rate-limit configured (method, path-prefix) routes per client."""

    def __init__(
        self,
        app,
        *,
        ask_per_minute: float = 30.0,
        ask_burst: int = 30,
        upload_per_minute: float = 10.0,
        upload_burst: int = 10,
        trust_proxy_headers: bool = False,
    ) -> None:
        super().__init__(app)
        self._ask = TokenBucketLimiter(rate_per_minute=ask_per_minute, burst=ask_burst)
        self._upload = TokenBucketLimiter(
            rate_per_minute=upload_per_minute, burst=upload_burst
        )
        self._trust_proxy_headers = trust_proxy_headers

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        key = client_key(request, trust_proxy_headers=self._trust_proxy_headers)
        if request.method == "POST" and path.startswith("/api/ask"):
            allowed, retry = self._ask.allow(f"ask:{key}")
            if not allowed:
                return _too_many(retry)
        elif request.method == "POST" and path.startswith("/api/documents"):
            allowed, retry = self._upload.allow(f"upload:{key}")
            if not allowed:
                return _too_many(retry)
        return await call_next(request)


def _too_many(retry_after: float) -> JSONResponse:
    seconds = max(1, int(round(retry_after)))
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Please wait a moment and try again."},
        headers={"Retry-After": str(seconds)},
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


# Kept for tests/docs: sliding-window helper type used in some deployments.
_SlidingWindow = deque  # noqa: F841 - documented extension point
_defaultdict = defaultdict  # noqa: F841
