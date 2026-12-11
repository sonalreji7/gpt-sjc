"""Tests for ingestion/parsers/validation.py."""

import pytest
from ingestion.parsers.validation import PdfValidationError, validate_pdf_bytes

PDF_BYTES = b"%PDF-1.7\n% sample\n"


def test_accepts_valid_pdf_and_returns_hash():
    digest = validate_pdf_bytes(PDF_BYTES, max_bytes=1024, filename="notice.pdf")
    assert len(digest) == 64  # sha256 hex


def test_rejects_empty():
    with pytest.raises(PdfValidationError) as exc:
        validate_pdf_bytes(b"", max_bytes=1024)
    assert exc.value.kind == "empty"


def test_rejects_oversize():
    with pytest.raises(PdfValidationError) as exc:
        validate_pdf_bytes(PDF_BYTES, max_bytes=4)
    assert exc.value.kind == "too_large"


def test_rejects_wrong_extension():
    with pytest.raises(PdfValidationError) as exc:
        validate_pdf_bytes(PDF_BYTES, max_bytes=1024, filename="notice.docx")
    assert exc.value.kind == "bad_extension"


def test_rejects_bad_magic_even_with_pdf_extension():
    with pytest.raises(PdfValidationError) as exc:
        validate_pdf_bytes(b"not a pdf at all", max_bytes=1024, filename="fake.pdf")
    assert exc.value.kind == "not_pdf"
