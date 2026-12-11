"""Structure-aware, page-preserving text chunking.

Strategy (deliberately simple and deterministic — no ML required):

1. Normalise whitespace within each page.
2. Split each page into sentences (works for English and Malayalam, whose
   sentences end with ``.``/``!``/``?``; Manglish behaves like English here).
3. Greedily pack sentences into chunks up to ``max_chars``, carrying an
   overlap of whole sentences (at least ``overlap_chars`` worth) into the
   next chunk so context is not severed at boundaries.
4. Never merge across pages: a chunk always belongs to exactly one page,
   which keeps page citations exact.

The output ordering (``chunk_index``) follows document order.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from ingestion.parsers.pdf_parser import ParsedPage

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE = re.compile(r"\s+")


@dataclass
class Chunk:
    document_id: uuid.UUID
    page_number: int | None
    content: str
    chunk_index: int
    chunk_size: int
    chunk_overlap: int
    section_title: str | None = None
    section_path: str | None = None


def _normalise(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]


def _pack_sentences(sentences: list[str], max_chars: int, min_overlap_chars: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for sentence in sentences:
        if current and current_len + 1 + len(sentence) > max_chars:
            chunks.append(" ".join(current))
            # Carry trailing sentences worth at least min_overlap_chars.
            overlap: list[str] = []
            overlap_len = 0
            for tail in reversed(current):
                if overlap_len >= min_overlap_chars and overlap:
                    break
                overlap.insert(0, tail)
                overlap_len += len(tail) + 1
            current = overlap
            current_len = sum(len(s) for s in current) + max(0, len(current) - 1)
        current.append(sentence)
        current_len += len(sentence) + (1 if len(current) > 1 else 0)

    if current:
        chunks.append(" ".join(current))
    return chunks


def chunk_sections(
    sections: list,
    document_id: uuid.UUID,
    *,
    max_chars: int = 1200,
    overlap_chars: int = 200,
) -> list[Chunk]:
    """Chunk HTML sections (heading-aware; preserves section citations).

    Accepts objects with ``heading`` / ``heading_path`` / ``text`` attributes
    (``ingestion.parsers.html_parser.ParsedSection``). Never merges across
    sections, so every chunk keeps an exact heading citation.
    """
    chunks: list[Chunk] = []
    index = 0
    for section in sections:
        text = _normalise(getattr(section, "text", "") or "")
        if not text:
            continue
        for piece in _pack_sentences(_sentences(text), max_chars, overlap_chars):
            chunks.append(
                Chunk(
                    document_id=document_id,
                    page_number=None,
                    content=piece,
                    chunk_index=index,
                    chunk_size=len(piece),
                    chunk_overlap=overlap_chars,
                    section_title=getattr(section, "heading", None),
                    section_path=getattr(section, "heading_path", None),
                )
            )
            index += 1
    return chunks


def chunk_pages(
    pages: list[ParsedPage],
    document_id: uuid.UUID,
    *,
    max_chars: int = 1200,
    overlap_chars: int = 200,
) -> list[Chunk]:
    """Chunk parsed pages into citation-ready segments."""
    chunks: list[Chunk] = []
    index = 0
    for page in pages:
        text = _normalise(page.text)
        if not text:
            continue
        for piece in _pack_sentences(_sentences(text), max_chars, overlap_chars):
            chunks.append(
                Chunk(
                    document_id=document_id,
                    page_number=page.page_number,
                    content=piece,
                    chunk_index=index,
                    chunk_size=len(piece),
                    chunk_overlap=overlap_chars,
                )
            )
            index += 1
    return chunks
