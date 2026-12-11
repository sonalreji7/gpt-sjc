"""Bounded live verification of allowlisted official sources (§7).

For time-sensitive queries the answer path may ask: "has anything changed
on the official pages we already index?" This module re-fetches **only**
URLs of already-approved documents (downloaded through the same safe
Fetcher: allowlist policy + robots gate + size/type caps), compares the
hash with the stored version, and reports honestly:

- ``verified_unchanged`` — live bytes match the approved version
- ``changed`` — live content differs; a **pending** new version is created
  through the unified pipeline (never auto-approved, never silently
  replacing the approved answer), and the answer flags the change
- ``unavailable`` — fetch failed / not allowlisted / robots-blocked;
  the checker *never* claims a live check happened when it didn't

User-supplied URLs are never accepted here: candidates come exclusively
from approved documents already in the corpus.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


@dataclass
class LiveCheckOutcome:
    status: str  # verified_unchanged | changed | unavailable
    checked_urls: list[str] = field(default_factory=list)
    changed_urls: list[str] = field(default_factory=list)
    detail: str = ""
    checked_at: datetime | None = None


def _content_hash(data: bytes, *, is_html: bool, parser) -> str:
    """Hash exactly the way ingestion did, so comparisons are apples-to-apples."""
    if is_html:
        parsed = parser(data)
        return hashlib.sha256(parsed.full_text.encode("utf-8")).hexdigest()
    return hashlib.sha256(data).hexdigest()


def live_check_document(
    *,
    document,
    fetcher,
    robots,
    ingest_html=None,
    ingest_pdf=None,
    parse_html_bytes_fn=None,
) -> LiveCheckOutcome:
    """Re-fetch one approved document's source URL and compare content.

    `document` is a Document with source_url + content_hash. `ingest_html` /
    `ingest_pdf` (when provided) receive changed content through the unified
    pipeline, which creates a pending version and leaves approval intact.
    """
    now = datetime.now(UTC)
    url = getattr(document, "source_url", None)
    stored_hash = getattr(document, "content_hash", None)
    if not url or not stored_hash:
        return LiveCheckOutcome(
            status="unavailable",
            detail="document has no source URL or stored hash to verify against",
            checked_at=now,
        )
    if robots is not None and not robots.is_allowed(url):
        return LiveCheckOutcome(
            status="unavailable",
            checked_urls=[url],
            detail="robots.txt disallows fetching this URL",
            checked_at=now,
        )
    try:
        page = fetcher.fetch(url)
    except Exception as exc:  # noqa: BLE001 - reported, never disguised
        return LiveCheckOutcome(
            status="unavailable",
            checked_urls=[url],
            detail=f"live fetch failed ({type(exc).__name__}: {exc})",
            checked_at=now,
        )

    is_html = not page.is_pdf
    try:
        if is_html:
            if parse_html_bytes_fn is None:
                from ingestion.parsers.html_parser import parse_html_bytes as _phb

                parse_html_bytes_fn = _phb
            live_hash = _content_hash(page.body, is_html=True, parser=parse_html_bytes_fn)
        else:
            live_hash = _content_hash(page.body, is_html=False, parser=None)
    except Exception as exc:  # noqa: BLE001
        return LiveCheckOutcome(
            status="unavailable",
            checked_urls=[url],
            detail=f"live content could not be parsed ({exc})",
            checked_at=now,
        )

    if live_hash == stored_hash:
        return LiveCheckOutcome(
            status="verified_unchanged",
            checked_urls=[url],
            detail="live content matches the approved version",
            checked_at=now,
        )

    # Changed: hand the fresh bytes to the unified pipeline, which creates
    # a pending version (approval workflow untouched).
    ingested = False
    try:
        if is_html and ingest_html is not None:
            ingest_html(data=page.body, url=page.url)
            ingested = True
        elif page.is_pdf and ingest_pdf is not None:
            filename = page.url.rsplit("/", 1)[-1] or "live.pdf"
            ingest_pdf(
                data=page.body, filename=filename, title=filename, source_url=page.url
            )
            ingested = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("live-check change ingestion failed for %s: %s", url, exc)
    return LiveCheckOutcome(
        status="changed",
        checked_urls=[url],
        changed_urls=[page.url],
        detail=(
            "live content differs from the approved version; a new pending "
            "version was submitted for review"
            if ingested
            else "live content differs from the approved version"
        ),
        checked_at=now,
    )


def live_check_documents(
    documents,
    *,
    fetcher,
    robots,
    ingest_html=None,
    ingest_pdf=None,
    parse_html_bytes_fn=None,
    max_checks: int = 3,
    on_verified=None,
) -> LiveCheckOutcome:
    """Bounded aggregate check across the top approved documents.

    ``on_verified`` (optional) is called as ``on_verified(doc, outcome)``
    for each document whose live check verified unchanged, so the API
    path can stamp ``last_verified_at`` without this pure service layer
    depending on a repository.
    """
    now = datetime.now(UTC)
    unique: list = []
    seen: set[str] = set()
    for doc in documents:
        url = getattr(doc, "source_url", None)
        if url and url not in seen:
            seen.add(url)
            unique.append(doc)
    if not unique:
        return LiveCheckOutcome(
            status="unavailable",
            detail="no allowlisted source URLs available to verify",
            checked_at=now,
        )
    checked: list[str] = []
    changed: list[str] = []
    last_detail = ""
    all_verified = True
    for doc in unique[: max(1, max_checks)]:
        outcome = live_check_document(
            document=doc,
            fetcher=fetcher,
            robots=robots,
            ingest_html=ingest_html,
            ingest_pdf=ingest_pdf,
            parse_html_bytes_fn=parse_html_bytes_fn,
        )
        checked.extend(outcome.checked_urls)
        changed.extend(outcome.changed_urls)
        last_detail = outcome.detail
        if outcome.status == "verified_unchanged" and on_verified is not None:
            try:
                on_verified(doc, outcome)
            except Exception as exc:  # noqa: BLE001 - stamping must not fake a failure
                logger.warning("live-check verified stamp failed for %s: %s", getattr(doc, "id", "?"), exc)
        if outcome.status == "changed":
            return LiveCheckOutcome(
                status="changed",
                checked_urls=checked,
                changed_urls=changed,
                detail=outcome.detail,
                checked_at=now,
            )
        if outcome.status != "verified_unchanged":
            all_verified = False
    # "verified_unchanged" only when every bounded check actually verified;
    # any unavailable/failed check keeps the aggregate honestly unavailable.
    if checked and all_verified:
        return LiveCheckOutcome(
            status="verified_unchanged",
            checked_urls=checked,
            changed_urls=[],
            detail=last_detail or "live content matches approved versions",
            checked_at=now,
        )
    return LiveCheckOutcome(
        status="unavailable", checked_urls=checked, changed_urls=changed,
        detail=last_detail, checked_at=now,
    )


def stamp_verified(document, repo, when: datetime | None = None) -> None:
    """Record a successful verification on the document (freshness stamp)."""
    document.last_verified_at = when or datetime.now(UTC)
    document.last_checked_at = when or datetime.now(UTC)
    repo.update_document(document)
