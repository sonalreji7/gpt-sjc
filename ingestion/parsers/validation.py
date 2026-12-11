"""Upload validation for PDF ingestion.

Pure functions (no FastAPI, no database) so the same checks can run inside
the API, a background worker, or the future crawler. Raises
:class:`PdfValidationError` with a machine-readable ``kind`` so callers can
map failures to HTTP responses or job outcomes without string matching.
"""

from __future__ import annotations

import hashlib


class PdfValidationError(ValueError):
    """PDF bytes failed validation."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # empty | too_large | not_pdf | bad_extension


def sha256_hex(data: bytes) -> str:
    """Content hash used for duplicate and change detection."""
    return hashlib.sha256(data).hexdigest()


def validate_pdf_bytes(data: bytes, *, max_bytes: int, filename: str | None = None) -> str:
    """Validate raw upload bytes; return the SHA-256 content hash.

    Checks, in order: non-empty, size limit, ``.pdf`` extension (when a
    filename is available), and the ``%PDF-`` magic header (the extension
    alone is never trusted).
    """
    if not data:
        raise PdfValidationError("empty", "uploaded file is empty")
    if len(data) > max_bytes:
        raise PdfValidationError(
            "too_large",
            f"file is {len(data)} bytes; maximum allowed is {max_bytes}",
        )
    if filename and not filename.lower().endswith(".pdf"):
        raise PdfValidationError("bad_extension", "only .pdf uploads are accepted")
    if not data.startswith(b"%PDF-"):
        raise PdfValidationError("not_pdf", "file is not a valid PDF (bad header)")
    return sha256_hex(data)
