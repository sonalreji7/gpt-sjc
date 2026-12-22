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
_ROOT_CONTAINER_TAGS = frozenset({"div", "section", "article", "main"})
# Void elements never get an end tag from HTMLParser — pushing them onto
# the skip stack would swallow the rest of the page (e.g. <input> in a
# search form). They have no subtree, so they are simply ignored.
_VOID_TAGS = frozenset(
    {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }
)
_BLOCK_TAGS = frozenset(
    {"p", "li", "tr", "td", "th", "blockquote", "pre", "dt", "dd", "caption"}
)

# Class markers for boilerplate containers that are not semantic
# <nav>/<header>/<footer> (e.g. Fusion/Avada mega-menus, off-canvas panels,
# popup/search builders). A container whose class contains any marker is
# skipped wholesale. Names are specific enough that main-content wrappers
# ("post-content", "fusion-text", ...) never match.
_CHROME_CLASS_MARKERS = (
    "fusion-main-menu", "fusion-megamenu", "fusion-header", "fusion-footer",
    "awb-off-canvas", "off-canvas", "offcanvas", "fusion-popup",
    "search-form", "fusion-contact-info",
)

# Main-content roots: when one appears, only these subtrees are extracted
# and everything outside them (sidebars, mega-menus, footers) is dropped —
# even plain <div> prose, which otherwise leaks as sections.
_CONTENT_ROOT_CLASSES = (
    "post-content", "entry-content", "fusion-text", "fusion-title",
    "the-content", "article-content", "page-content",
)


def _class_attr(attrs: list[tuple[str, str | None]]) -> str:
    for name, value in attrs:
        if name == "class" and value:
            return value.lower()
    return ""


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
        # Images found inside a content root, as
        # (src, alt, width, height, heading, heading_path) with the
        # heading context captured at the image's position. Some notices
        # exist only as a scanned image (alt="" or missing); a large
        # image is recorded as visual evidence — never as text.
        self.images: list[tuple[str, str, int | None, int | None, str | None, str | None]] = []
        # Stack of skipped (boilerplate) open tags, innermost last. A stack
        # — not a bare counter — so end tags pop the exact element that
        # opened the skip; a counter leaks whenever a skipped container's
        # tag is outside _SKIP_TAGS (chrome <div>s) or gets no end tag.
        self._skip_stack: list[str] = []
        self._in_title = False
        self._title_parts: list[str] = []
        self._heading_level: int | None = None
        self._heading_parts: list[str] = []
        self._path: list[tuple[int, str]] = []  # (level, text)
        self._block_parts: list[str] | None = None
        self._jsonld_parts: list[str] | None = None
        self._time_stack: list[str] = []
        # Main-content-root scoping: if the page declares a content root,
        # text outside it is chrome even when it is not <nav>/<footer>.
        self._root_seen = False
        self._in_root = False
        self._root_depth = 0
        self._pending_sections: list[ParsedSection] = []
        # Breadcrumb captured when the (first) content root opens; used as
        # the heading context for root-scoped sections until a real
        # in-root heading replaces it.
        self._root_path: list[tuple[int, str]] = []

    # -- helpers -------------------------------------------------------------
    @property
    def _skip_depth(self) -> int:
        return len(self._skip_stack)

    def _current_heading(self) -> tuple[str | None, str | None]:
        # Root-scoped blocks cite the breadcrumb captured at root entry
        # (typically the page <h1>) until an in-root heading replaces it.
        if (
            self._in_root
            and self._root_path
            and (not self._path or self._path == self._root_path)
        ):
            heading = self._root_path[-1][1]
            path = " > ".join(t for _, t in self._root_path)
            return heading, path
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
        # Inside a content root -> root-scoped sections; outside any root
        # -> pending stash. parse_html_bytes prefers root-scoped sections
        # when a root was seen, else falls back to the stash.
        target = self.sections if self._in_root else self._pending_sections
        same_section = (
            target
            and target[-1].heading_path == path
            and target[-1].heading == heading
        )
        if same_section:
            target[-1].text = f"{target[-1].text} {text}".strip()
        else:
            target.append(ParsedSection(heading=heading, heading_path=path, text=text))

    # -- HTMLParser hooks ------------------------------------------------------
    def _outside_content(self) -> bool:
        """True only after the root closed (before it opens we stash)."""
        return self._root_seen and not self._in_root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "html" and attr.get("lang"):
            self.lang = attr["lang"]
        # Chrome containers first (mega-menus, off-canvas panels, search
        # popups): skip wholesale even though they use plain <div>s. Doing
        # this before root tracking means skipped containers never disturb
        # the root-depth counter, and a content root nested inside chrome
        # never activates.
        if not self._skip_depth and tag in ("div", "section", "aside", "ul", "form"):
            cls = _class_attr(attrs)
            if any(m in cls for m in _CHROME_CLASS_MARKERS):
                self._skip_stack.append(tag)
                return
        if tag in _SKIP_TAGS:
            # JSON-LD scripts carry dates — capture, don't render.
            if tag == "script" and (attr.get("type") or "").lower() == "application/ld+json":
                self._jsonld_parts = []
                return
            if tag not in _VOID_TAGS:  # void tags (<input>, <embed>) have no subtree
                self._skip_stack.append(tag)
            return
        if self._skip_depth:
            return
        # Content-root tracking for non-skipped containers. Any root-class
        # div activates scoping (not just the first): templates sprinkle
        # e.g. "fusion-text" in header/footer, and locking onto the first
        # would scope boilerplate and drop the real post body that follows.
        if tag in _ROOT_CONTAINER_TAGS:
            cls = _class_attr(attrs)
            if any(m in cls for m in _CONTENT_ROOT_CLASSES):
                # Flush any open block first: pre-root text goes to the
                # pending stash, in-root text stays root-scoped.
                self._flush_block()
                if not self._in_root:
                    self._root_seen = True
                    self._in_root = True
                    self._root_depth = 1
                    # Headings seen before the root opens (e.g. the page
                    # <h1> title, rendered outside post-content) belong to
                    # the root's content: carry the breadcrumb in so
                    # root-scoped sections cite the page title, not
                    # whatever sidebar heading comes first inside.
                    if self._path and not self._root_path:
                        self._root_path = list(self._path)
                else:
                    self._root_depth += 1
            elif self._in_root:
                self._root_depth += 1
        # Outside a declared content root, only <title> (needed for the
        # document name) is captured; headings/blocks/text are chrome.
        if self._outside_content() and tag != "title":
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
        elif tag == "img" and self._in_root and not self._skip_depth:
            src = (attr.get("src") or "").strip()
            if src:
                def _dim(name: str) -> int | None:
                    try:
                        return int(attr.get(name) or "")
                    except ValueError:
                        return None

                _heading, _path = self._current_heading()
                self.images.append(
                    (
                        src,
                        (attr.get("alt") or "").strip(),
                        _dim("width"),
                        _dim("height"),
                        _heading,
                        _path,
                    )
                )

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._jsonld_parts is not None:
            self._read_jsonld("".join(self._jsonld_parts))
            self._jsonld_parts = None
            return
        # Pop the skip stack through this tag, if it opened a skipped
        # subtree. Popping "through" also discards unclosed elements
        # nested inside it (HTMLParser tolerates mismatched nesting).
        was_skipping = bool(self._skip_stack)
        if tag in self._skip_stack:
            while self._skip_stack:
                if self._skip_stack.pop() == tag:
                    break
        # Content-root exit: only containers that were counted on entry
        # (i.e. not inside a skipped subtree) decrement the depth. End
        # tags inside skipped chrome must not close the root early.
        if (
            not was_skipping
            and self._in_root
            and tag in _ROOT_CONTAINER_TAGS
        ):
            self._root_depth -= 1
            if self._root_depth <= 0:
                # Flush before leaving the root so trailing in-root text
                # (e.g. an unclosed <p>) stays root-scoped.
                self._flush_block()
                self._in_root = False
                self._root_depth = 0
        if self._skip_depth:
            return
        if self._outside_content() and tag != "title":
            return
        if tag == "title":
            self._in_title = False
            text = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()
            self.title = text or None
        elif tag in _HEADING_TAGS and self._heading_level is not None:
            text = re.sub(r"\s+", " ", "".join(self._heading_parts)).strip()
            level = self._heading_level
            in_root = self._in_root
            self._heading_level = None
            self._heading_parts = []
            if text:
                if in_root and self._root_path and self._path == self._root_path:
                    # First real in-root heading replaces the carried-in
                    # breadcrumb (which stays as its parent context).
                    self._path = list(self._root_path)
                self._path = [(l, t) for l, t in self._path if l < level]
                self._path.append((level, text))
                if in_root:
                    self._root_path = list(self._path)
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
        if self._outside_content():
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
            raw_graph = item.get("@graph")
            graph = raw_graph if isinstance(raw_graph, list) else []
            nodes = [item] + [n for n in graph if isinstance(n, dict)]
            for node in nodes:
                pub = _parse_iso(str(node.get("datePublished") or ""))
                mod = _parse_iso(str(node.get("dateModified") or ""))
                if pub is not None and self.published_at is None:
                    self.published_at = pub
                if mod is not None and self.modified_at is None:
                    self.modified_at = mod


# An in-root image counts as document evidence only when rendered at a
# scan-like size (>= 500x500 px): per the pixel-area rule below, the
# largest in-root image meeting this bar becomes one evidence section.
# Logos, avatars and thumbnails stay below it and are ignored. The size
# comes from the page's own width/height attributes — no fetch, no OCR.
_MIN_EVIDENCE_IMAGE_PX = 500


def parse_html_bytes(data: bytes, *, base_url: str | None = None) -> ParsedHtml:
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
    # If a main-content root appeared, the root-scoped sections are the
    # document; everything stashed outside it is chrome. If the root
    # scoped sections somehow came out empty, fall back to the stash so
    # a quirky template never ingests an empty page.
    if parser._root_seen and any(s.text.strip() for s in parser.sections):
        scoped = parser.sections
    elif parser._root_seen:
        scoped = parser._pending_sections
    else:
        scoped = parser._pending_sections
    sections = [s for s in scoped if s.text.strip()]
    # Image-only notices: some official pages carry their entire body as a
    # scanned image inside the content root (no text nodes at all). Record
    # the largest rendered image as a visual-evidence section so the
    # document is retrievable and citable via its source URL. The section
    # text is a fixed template — it says the content is an image and quotes
    # the page's own alt text when present; it never transcribes the image.
    if parser._root_seen and parser.images:
        from urllib.parse import urljoin

        def _area(img: tuple[str, str, int | None, int | None, str | None, str | None]) -> int:
            return (img[2] or 0) * (img[3] or 0)

        best = max(parser.images, key=_area)
        if _area(best) >= _MIN_EVIDENCE_IMAGE_PX * _MIN_EVIDENCE_IMAGE_PX:
            src, alt, _w, _h, heading, path = best
            absolute = urljoin(base_url, src) if base_url else src
            if heading is None:
                heading, path = (parser.title, parser.title)
            text = (
                "[Image] This page's main content is presented as an image, "
                "not machine-readable text."
            )
            if alt:
                text += f' Image alt text: "{alt}".'
            text += f" Image: {absolute}"
            section = ParsedSection(heading=heading, heading_path=path, text=text)
            if not any(
                s.heading_path == section.heading_path
                and absolute in s.text
                for s in sections
            ):
                sections.append(section)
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
