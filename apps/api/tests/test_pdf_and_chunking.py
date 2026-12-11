"""Tests for PDF parsing (page preservation) and chunking."""

import uuid

import pytest
from ingestion.chunking.chunker import chunk_pages
from ingestion.parsers.pdf_parser import parse_pdf_bytes

from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf


@pytest.fixture(scope="module")
def sample_pdf() -> bytes:
    return make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])


def test_parse_preserves_pages_and_text(sample_pdf: bytes):
    parsed = parse_pdf_bytes(sample_pdf)
    assert parsed.page_count == 2
    assert [p.page_number for p in parsed.pages] == [1, 2]
    assert "Admissions are open" in parsed.pages[0].text
    assert "Documents required" in parsed.pages[1].text


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        parse_pdf_bytes(b"this is not a pdf")


def test_chunking_never_merges_pages(sample_pdf: bytes):
    parsed = parse_pdf_bytes(sample_pdf)
    doc_id = uuid.uuid4()
    chunks = chunk_pages(parsed.pages, doc_id, max_chars=400, overlap_chars=80)
    assert chunks
    assert {c.page_number for c in chunks} <= {1, 2}
    # Indexes are sequential and unique.
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    # Every chunk references the document and has size metadata.
    assert all(c.document_id == doc_id for c in chunks)
    assert all(c.chunk_size == len(c.content) for c in chunks)
    # Page-2 content appears only in page-2 chunks.
    for chunk in chunks:
        if "Documents required" in chunk.content:
            assert chunk.page_number == 2
