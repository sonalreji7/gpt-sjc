#!/usr/bin/env python3
"""Ingest the college handbook PDF into the live corpus (operator tool).

The handbook (``Handbook-26-27.pdf``) is the college's own canonical
answer source. This script runs it through the **same** ingestion
pipeline the crawler and admin uploads use:

    parse (page-preserving) → chunk (page-preserving) → embed → store

Safety contract:

- **Single document.** The whole PDF becomes one document with one
  document id, so page citations stay exact (``p.N``).
- **Idempotent.** The document identity is the PDF's SHA-256 content
  hash. Re-running finds the existing document and exits without
  creating a duplicate.
- **Never auto-approves.** The document lands ``pending``, exactly like
  any other upload. An admin must approve it before it is searchable —
  the "only approved is public" rule is not bypassed here.
- **Audited.** The ingestion service writes its own ``ingestion_jobs``
  and ``audit_logs`` rows.

Usage (from repo root):
    apps/api/.venv/bin/python scripts/ingest_handbook.py --dry-run
    apps/api/.venv/bin/python scripts/ingest_handbook.py --execute
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
load_dotenv(REPO_ROOT / "apps" / "api" / ".env")

from app.core.config import get_settings  # noqa: E402
from app.db.repositories import build_repository  # noqa: E402
from app.services.ingestion import IngestionService  # noqa: E402
from app.services.storage import build_storage  # noqa: E402
from ingestion.chunking.chunker import chunk_pages  # noqa: E402
from ingestion.embeddings.provider import build_embedding_provider  # noqa: E402
from ingestion.parsers.pdf_parser import parse_pdf_bytes  # noqa: E402
from ingestion.parsers.validation import sha256_hex  # noqa: E402

DEFAULT_PDF = REPO_ROOT / "Handbook-26-27.pdf"
DEFAULT_TITLE = "College Handbook 2026-27"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Write the handbook to the corpus. Without this flag, only report what would happen.",
    )
    parser.add_argument("--pdf", default=str(DEFAULT_PDF), help="Path to the handbook PDF.")
    parser.add_argument("--title", default=DEFAULT_TITLE, help="Document title.")
    parser.add_argument(
        "--category",
        default="handbook",
        help="Category (defaults to 'handbook' so it can be prioritised).",
    )
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        print(f"ABORT: handbook PDF not found at {pdf_path}")
        return 2

    settings = get_settings()
    if not settings.supabase_configured:
        print("ABORT: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are not configured.")
        return 2

    data = pdf_path.read_bytes()
    print(f"handbook: {pdf_path.name} ({len(data):,} bytes)")

    # -- parse (page-preserving) ------------------------------------------
    try:
        parsed = parse_pdf_bytes(data)
    except ValueError as exc:
        print(f"ABORT: could not parse handbook: {exc}")
        return 2
    empty_pages = [p.page_number for p in parsed.pages if not p.text.strip()]
    print(f"parsed: {parsed.page_count} pages, {len(empty_pages)} without a text layer")
    if empty_pages:
        print(f"  (empty pages: {empty_pages[:20]}{' ...' if len(empty_pages) > 20 else ''})")

    # -- chunk (page-preserving) ------------------------------------------
    # A provisional id is enough to build the chunks; the real id is
    # assigned when the document is created.
    import uuid

    provisional = uuid.UUID(int=0)
    chunks = chunk_pages(parsed.pages, provisional)
    print(f"chunked: {len(chunks)} chunks")
    if chunks:
        sizes = sorted(c.chunk_size for c in chunks)
        print(f"  chunk size min={sizes[0]} median={sizes[len(sizes) // 2]} max={sizes[-1]}")
        print(f"  sample: {chunks[0].content[:160]!r}")

    content_hash = sha256_hex(data)

    repo = build_repository(settings)

    # -- idempotency check ------------------------------------------------
    existing = repo.get_document_by_hash(content_hash)
    if existing is not None:
        print(f"\nEXISTS: this exact handbook is already in the corpus as document {existing.id}")
        print(f"  status={existing.status} is_current={existing.is_current} "
              f"title={existing.title!r}")
        existing_chunks = repo.list_contents(existing.id)
        print(f"  chunks={len(existing_chunks)}")
        if existing_chunks:
            print("  Nothing to do — re-running would create a duplicate.")
            return 0
        print("  NOTE: document exists but has NO chunks (the original upload "
              "produced none). It must be re-created; remove it first or use "
              "a new ingestion path.")
        return 1

    if not args.execute:
        print("\nDRY RUN — nothing written. Re-run with --execute to ingest.")
        return 0

    # -- ingest ------------------------------------------------------------
    embedder = build_embedding_provider(settings)
    print(f"\nembedding provider={settings.embedding_provider} "
          f"model={settings.gemini_embedding_model} dim={embedder.dim}")

    service = IngestionService(
        settings=settings,
        repository=repo,
        storage=build_storage(settings),
        embedding_provider=embedder,
    )
    result = service.ingest_pdf(
        data=data,
        filename=pdf_path.name,
        title=args.title,
        category=args.category,
        source_url=None,
    )
    print(f"\ningested: document={result.document.id} status={result.document.status} "
          f"chunks={result.chunk_count} file_path={result.document.file_path}")
    print("The document is PENDING — approve it in the admin review queue to "
          "make it searchable.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
