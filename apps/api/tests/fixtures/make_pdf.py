"""Generate small, deterministic test PDFs with PyMuPDF.

Used by the ingestion test-suite so parse/chunk tests run fully offline.
"""

from __future__ import annotations


def make_pdf(pages: list[str]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        # insert_textbox wraps long lines within the page rect.
        rect = pymupdf.Rect(72, 72, 520, 720)
        page.insert_textbox(rect, text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


SAMPLE_PAGE_1 = (
    "Admissions are open for the academic year 2026-27. "
    "Applicants must submit the online application form before the last date. "
    "Eligibility requires a pass in the qualifying examination with the "
    "prescribed minimum marks."
)

SAMPLE_PAGE_2 = (
    "Documents required at admission: mark list, transfer certificate, "
    "conduct certificate, and four passport-size photographs. "
    "The examination notification for the odd semester will be published "
    "on the college notice board."
)
