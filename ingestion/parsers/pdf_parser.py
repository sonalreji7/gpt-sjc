"""PDF text extraction with page preservation (PyMuPDF).

Every extracted page keeps its 1-based page number and its text so that
chunks — and eventually chatbot citations — remain traceable to the exact
page of the source notice. See CLAUDE.md: "Preserve document source and
page references."
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ParsedPage:
    page_number: int  # 1-based
    text: str


@dataclass
class ParsedPdf:
    pages: list[ParsedPage] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)
    page_count: int = 0

    @property
    def full_text(self) -> str:
        return "\n".join(p.text for p in self.pages if p.text.strip())


def parse_pdf_bytes(data: bytes) -> ParsedPdf:
    """Extract text page-by-page from raw PDF bytes.

    Raises:
        ValueError: if the bytes are not a readable PDF, or the PDF has no
            pages. Scanned/image-only PDFs produce empty pages — callers
            should treat a fully-empty result as a parse failure (OCR is out
            of scope until a real need appears; see Decision 001).
    """
    try:
        import pymupdf  # PyMuPDF
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise RuntimeError(
            "PyMuPDF is not installed; install it with: uv pip install pymupdf"
        ) from exc

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"could not open PDF: {exc}") from exc

    try:
        result = ParsedPdf(page_count=doc.page_count)
        meta = doc.metadata or {}
        result.metadata = {
            str(k): str(v) for k, v in meta.items() if v not in (None, "")
        }
        for index in range(1, doc.page_count + 1):
            page = doc.load_page(index - 1)
            text = page.get_text("text")
            result.pages.append(ParsedPage(page_number=index, text=text))
        if result.page_count == 0:
            raise ValueError("PDF has no pages")
        # Scanned PDFs yield no text layer. Surface that explicitly rather
        # than silently producing an empty document.
        if not result.full_text.strip():
            raise ValueError(
                "PDF contains no extractable text (possibly scanned/image-only)"
            )
        logger.info(
            "Parsed PDF: %d pages, %d chars",
            result.page_count,
            len(result.full_text),
        )
        return result
    finally:
        doc.close()
