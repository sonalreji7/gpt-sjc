"""Meaningful-content extraction from official webpages (unified ingestion).

Parses an HTML document into ordered, heading-aware text **sections** using
only the standard library (`html.parser`) — no new dependency. Navigation,
headers/footers, forms, scripts/styles and other boilerplate are dropped;
titles, headings, paragraphs, lists and table cells are kept. Dates are
extracted only when the page itself states them (`<time datetime>`,
`datePublished`/`dateModified` JSON-LD, `article:published_time` meta) —
never invented.

Output mirrors the PDF shape: a list of `ParsedSection`s with stable order,
each carrying its heading path (e.g. `"Admissions > Eligibility"`) so the
shared chunker can produce citation-ready chunks with section references.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

logger = logging.getLogger(__name__)

_SKIP_TAGS = frozenset(
    {
        "script", "style", "noscript", "nav", "header", "footer", "form",
        "button", "input", "select", "textarea", "svg", "iframe", "object",
        "embed", "aside", "figure", "figcaption",
    }
)
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_TAGS = frozenset(
    {"p", "li", "tr", "td", "th", "blockquote", "pre", "dt", "dd", "caption"}
)


@dataclass
class ParsedSection:
    heading: str | None  # nearest heading text (or page title at the top)
    heading_path: str | None  # "H1 > H2 > ..." breadcrumb, when nested
    text: str


@dataclass
class ParsedHtml:
    title: str | None = None
    sections: list[ParsedSection] = field(default_factory=list)
    published_at: datetime | None = None
    modified_at: datetime | None = None
    lang: str | None = None

    @property
    def full_text(self) -> str:
        return "\n\n".join(s.text for s in self.sections if s.text.strip())


class HtmlValidationError(ValueError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # empty | too_large | not_html | no_content


def validate_html_bytes(data: bytes, *, max_bytes: int) -> None:
    """Basic safety validation before parsing untrusted markup."""
    if not data:
        raise HtmlValidationError("empty", "empty HTML document")
    if len(data) > max_bytes:
        raise HtmlValidationError(
            "too_large", f"HTML is {len(data)} bytes; maximum allowed is {max_bytes}"
        )
    head = data[:4096].lower()
    markers = (b"<html", b"<!doctype", b"<head", b"<body")
    if not any(m in head for m in markers):
        raise HtmlValidationError("not_html", "document does not look like HTML")


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


class _SectionExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.lang: str | None = None
        self.published_at: datetime | None = None
        self.modified_at: datetime | None = None
        self.sections: list[ParsedSection] = []
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._heading_level: int | None = None
        self._heading_parts: list[str] = []
        self._path: list[tuple[int, str]] = []  # (level, text)
        self._block_parts: list[str] | None = None
        self._jsonld_parts: list[str] | None = None
        self._time_stack: list[str] = []

    # -- helpers -------------------------------------------------------------
    def _current_heading(self) -> tuple[str | None, str | None]:
        if not self._path:
            return (self.title, self.title)
        heading = self._path[-1][1]
        path = " > ".join(t for _, t in self._path)
        return heading, path

    def _flush_block(self) -> None:
        if self._block_parts is None:
            return
        text = re.sub(r"\s+", " ", "".join(self._block_parts)).strip()
        self._block_parts = None
        if not text:
            return
        heading, path = self._current_heading()
        same_section = (
            self.sections
            and self.sections[-1].heading_path == path
            and self.sections[-1].heading == heading
        )
        if same_section:
            # Merge consecutive blocks under the same heading only when the
            # previous section came from continuous prose; lists/tables are
            # separate blocks but merging keeps chunks coherent.
            self.sections[-1].text = f"{self.sections[-1].text} {text}".strip()
        else:
            self.sections.append(ParsedSection(heading=heading, heading_path=path, text=text))

    # -- HTMLParser hooks ------------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "html" and attr.get("lang"):
            self.lang = attr["lang"]
        if tag in _SKIP_TAGS:
            # JSON-LD scripts carry dates — capture, don't render.
            if tag == "script" and (attr.get("type") or "").lower() == "application/ld+json":
                self._jsonld_parts = []
                return
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
        elif tag in _HEADING_TAGS:
            self._flush_block()
            self._heading_level = int(tag[1])
            self._heading_parts = []
        elif tag == "time":
            self._time_stack.append(attr.get("datetime") or "")
        elif tag == "meta":
            key = (attr.get("property") or attr.get("name") or "").lower()
            content = attr.get("content") or ""
            if key in ("article:published_time", "article:modified_time",
                       "og:updated_time", "date", "dcterms.date"):
                parsed = _parse_iso(content)
                if parsed is not None:
                    if "modified" in key or "updated" in key:
                        self.modified_at = self.modified_at or parsed
                    else:
                        self.published_at = self.published_at or parsed
        elif tag in _BLOCK_TAGS:
            self._flush_block()
            self._block_parts = []
        elif tag == "br" and self._block_parts is not None:
            self._block_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._jsonld_parts is not None:
            self._read_jsonld("".join(self._jsonld_parts))
            self._jsonld_parts = None
            return
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
            text = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
            self.title = text or None
        elif tag in _HEADING_TAGS and self._heading_level is not None:
            text = re.sub(r"\s+", " ", "".join(self._heading_parts)).strip()
            level = self._heading_level
            self._heading_level = None
            self._heading_parts = []
            if text:
                self._path = [(l, t) for l, t in self._path if l < level]
                self._path.append((level, text))
        elif tag == "time":
            raw = self._time_stack.pop() if self._time_stack else ""
            parsed = _parse_iso(raw)
            if parsed is not None and self.published_at is None:
                self.published_at = parsed
        elif tag in _BLOCK_TAGS:
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if self._jsonld_parts is not None:
            self._jsonld_parts.append(data)
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._skip_depth:
            return
        if self._heading_level is not None:
            self._heading_parts.append(data)
            return
        if self._block_parts is not None:
            self._block_parts.append(data)
        elif data.strip():
            # Bare text outside a block tag (e.g. direct <div> text).
            self._block_parts = [data]

    # -- JSON-LD dates --------------------------------------------------------
    def _read_jsonld(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph") if isinstance(item.get("@graph"), list) else []
            nodes = [item] + [n for n in graph if isinstance(n, dict)]
            for node in nodes:
                pub = _parse_iso(str(node.get("datePublished") or ""))
                mod = _parse_iso(str(node.get("dateModified") or ""))
                if pub is not None and self.published_at is None:
                    self.published_at = pub
                if mod is not None and self.modified_at is None:
                    self.modified_at = mod


def parse_html_bytes(data: bytes) -> ParsedHtml:
    """Extract heading-aware sections from raw HTML bytes.

    Raises HtmlValidationError('no_content') when nothing meaningful
    survives boilerplate stripping (e.g. a JS-shell page) — callers treat
    that as a failed ingestion, never an empty document.
    """
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception as exc:  # pragma: no cover - decode with replace cannot fail
        raise HtmlValidationError("not_html", f"undecodable HTML: {exc}") from exc
    parser = _SectionExtractor()
    parser.feed(text)
    parser.close()
    parser._flush_block()
    sections = [s for s in parser.sections if s.text.strip()]
    if not sections:
        raise HtmlValidationError(
            "no_content", "no readable content after boilerplate stripping"
        )
    result = ParsedHtml(
        title=parser.title,
        sections=sections,
        published_at=parser.published_at,
        modified_at=parser.modified_at,
        lang=parser.lang,
    )
    logger.info(
        "Parsed HTML: %d sections, %d chars (%s)",
        len(sections), len(result.full_text), result.title or "untitled",
    )
    return result
