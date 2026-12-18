#!/usr/bin/env python3
"""Fill in the missing chunks for the already-approved handbook document.

The handbook PDF was uploaded into the corpus as document
``020f6e44-d80c-47a1-944d-41fc5d6c62a5`` (status=approved) but the
upload produced **zero chunks** — the file was never parsed, so nothing
about the handbook is retrievable.

This script back-fills that document: it parses the PDF, chunks it
page-preserving, embeds every chunk, and inserts the chunks. The
document row itself is left exactly as it is (approved, current) — the
"only approved is public" rule is not bypassed, because the document
was already reviewed and approved; it simply had no content.

Safety contract:

- **Fill-only.** The script aborts if the document already has chunks, so
  it can never duplicate or overwrite existing content.
- **No status change.** It never flips ``status`` or ``is_current``.
- **Idempotent.** Re-running detects the existing chunks and exits.
- **Audited.** Writes an ``ingestion_jobs`` row and an ``audit_logs`` row.

Usage (from repo root):
    apps/api/.venv/bin/python scripts/fill_handbook_chunks.py --dry-run
    apps/api/.venv/bin/python scripts/fill_handbook_chunks.py --execute
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
load_dotenv(REPO_ROOT / "apps" / "api" / ".env")

from app.core.config import get_settings  # noqa: E402
from app.db.models import (  # noqa: E402
    AuditLog,
    DocumentContent,
    IngestionJob,
    JobStatus,
    JobType,
)
from app.db.repositories import build_repository  # noqa: E402
from ingestion.chunking.chunker import chunk_pages  # noqa: E402
from ingestion.embeddings.provider import (  # noqa: E402
    build_embedding_provider,
    build_embedding_text,
    embedding_input_hash,
    validate_embedding,
)
from ingestion.parsers.pdf_parser import parse_pdf_bytes  # noqa: E402

DEFAULT_PDF = REPO_ROOT / "Handbook-26-27.pdf"

#: Gemini's free tier rate-limits burst embedding requests, so a 429 is
#: expected and recoverable — back off and retry the same batch. A *daily*
#: quota exhaustion is different: retrying is pointless until the quota
#: resets, so the run stops with a clear message instead.
EMBED_RETRIES = 6
EMBED_BACKOFF_SECONDS = 20.0


class DailyQuotaExhausted(RuntimeError):
    """The provider's daily embedding quota is exhausted."""


def _is_daily_quota_error(message: str) -> bool:
    lowered = message.lower()
    return "per day" in lowered or "requests per day limit" in lowered


def _embed_with_retry(provider, texts: list[str]) -> list[list[float]]:
    """Embed one batch, retrying rate limits with linear backoff."""
    last_exc: Exception | None = None
    for attempt in range(1, EMBED_RETRIES + 1):
        try:
            return provider.embed_texts(texts)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            message = str(exc)
            if "429" not in message and "rate" not in message.lower():
                raise
            if _is_daily_quota_error(message):
                raise DailyQuotaExhausted(message) from exc
            wait = EMBED_BACKOFF_SECONDS * attempt
            print(
                f"  rate-limited (attempt {attempt}/{EMBED_RETRIES}); waiting {wait:.0f}s",
                flush=True,
            )
            time.sleep(wait)
    raise last_exc if last_exc else RuntimeError("embedding failed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Write the chunks. Without this flag, only report what would happen.",
    )
    parser.add_argument("--pdf", default=str(DEFAULT_PDF), help="Path to the handbook PDF.")
    parser.add_argument("--document-id", default=None, help="Target document id (auto-detected).")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        print(f"ABORT: handbook PDF not found at {pdf_path}")
        return 2

    settings = get_settings()
    if not settings.supabase_configured:
        print("ABORT: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are not configured.")
        return 2

    repo = build_repository(settings)

    # -- locate the target document ---------------------------------------
    if args.document_id:
        document = repo.get_document(uuid.UUID(args.document_id))
    else:
        from ingestion.parsers.validation import sha256_hex

        document = repo.get_document_by_hash(sha256_hex(pdf_path.read_bytes()))
    if document is None:
        print("ABORT: no corpus document matches this PDF's content hash.")
        return 2

    print(f"target document: {document.id}")
    print(f"  title   = {document.title!r}")
    print(f"  status  = {document.status}  is_current={document.is_current}")
    print(f"  file_path = {document.file_path!r}")

    existing = repo.list_contents(document.id)
    if existing:
        print(f"\nABORT: document already has {len(existing)} chunks — nothing to fill in.")
        return 0

    # -- parse + chunk ------------------------------------------------------
    data = pdf_path.read_bytes()
    parsed = parse_pdf_bytes(data)
    empty = [p.page_number for p in parsed.pages if not p.text.strip()]
    print(f"\nparsed: {parsed.page_count} pages ({len(empty)} without a text layer)")

    chunks = chunk_pages(parsed.pages, document.id)
    print(f"chunked: {len(chunks)} chunks")
    if not chunks:
        print("ABORT: handbook produced no chunks — refusing to write.")
        return 2
    sizes = sorted(c.chunk_size for c in chunks)
    print(f"  size min={sizes[0]} median={sizes[len(sizes) // 2]} max={sizes[-1]}")
    pages = {c.page_number for c in chunks}
    print(f"  pages covered: {len(pages)} (of {parsed.page_count})")

    if not args.execute:
        print("\nDRY RUN — nothing written. Re-run with --execute to fill in the chunks.")
        return 0

    # -- embed --------------------------------------------------------------
    embedder = build_embedding_provider(settings)
    print(f"\nembedding provider={settings.embedding_provider} "
          f"model={settings.gemini_embedding_model} dim={embedder.dim}")

    embed_texts = [
        build_embedding_text(document.title, c.section_path, c.content) for c in chunks
    ]
    vectors: list[list[float]] = []
    batch = 20
    for i in range(0, len(embed_texts), batch):
        vectors.extend(_embed_with_retry(embedder, embed_texts[i : i + batch]))
        print(f"  embedded {min(i + batch, len(embed_texts))}/{len(embed_texts)}", flush=True)

    if len(vectors) != len(chunks):
        print(f"ABORT: embedding count mismatch ({len(vectors)} != {len(chunks)})")
        return 2

    model_name = getattr(settings, "gemini_embedding_model", None)
    contents: list[DocumentContent] = []
    for chunk, vector, text in zip(chunks, vectors, embed_texts, strict=True):
        validate_embedding(vector, embedder.dim)
        contents.append(
            DocumentContent(
                document_id=document.id,
                page_number=chunk.page_number,
                section_title=chunk.section_title,
                section_path=chunk.section_path,
                content=chunk.content,
                chunk_index=chunk.chunk_index,
                chunk_size=chunk.chunk_size,
                chunk_overlap=chunk.chunk_overlap,
                embedding=vector,
                metadata={
                    "embedding_provider": settings.embedding_provider,
                    "embedding_model": model_name,
                    "embedding_dim": embedder.dim,
                    "embedding_input_hash": embedding_input_hash(text),
                    "source": "handbook-fill-2026-12-18",
                },
            )
        )

    repo.add_contents(contents)
    print(f"\ninserted {len(contents)} chunks for document {document.id}")

    # -- audit --------------------------------------------------------------
    now = datetime.now(UTC)
    job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"handbook-fill:{document.id}:{now.date()}"))
    repo.create_job(
        IngestionJob(
            id=uuid.UUID(job_id),
            job_type=JobType.PDF_PARSE,
            status=JobStatus.SUCCEEDED,
            started_at=now.isoformat(),
            finished_at=now.isoformat(),
            error_message=None,
            details={
                "milestone": "handbook-chunk-fill",
                "document_id": str(document.id),
                "chunks_inserted": len(contents),
                "pages": parsed.page_count,
                "provider": settings.embedding_provider,
                "model": model_name,
            },
        )
    )
    repo.add_audit_log(
        AuditLog(
            actor_id=None,
            action="document.chunks_filled",
            document_id=document.id,
            details={
                "document_id": str(document.id),
                "chunks_inserted": len(contents),
                "source": "Handbook-26-27.pdf",
            },
            created_at=now.isoformat(),
        )
    )
    print("audit + job rows written.")
    print(f"\nThe handbook is now retrievable: document {document.id} "
          f"({len(contents)} chunks, {parsed.page_count} pages).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
