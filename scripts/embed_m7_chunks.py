#!/usr/bin/env python3
"""M7 corpus embedding backfill (operator tool, local only).

Fills ``document_contents.embedding`` for chunks that have **no**
embedding yet, using the configured embedding provider and the
canonical embedding input (``build_embedding_text(title, section_path,
content)``) so the vectors match what the ingestion pipeline would have
produced.

Safety contract:

- **Fill-only.** A chunk that already carries an embedding is never
  touched — the script selects only rows where ``embedding IS NULL``,
  so an existing vector can never be overwritten or re-computed.
- **Bounded.** Batches of 50 chunks per embedding call (Gemini's
  ``batchEmbedContents`` limit) and 100 rows per database update.
- **Provenance.** Each written vector records provider / model / dim /
  input hash, matching the ingestion service's metadata contract.
- **Validated.** Dimensions and finiteness are checked before writing
  (never store a malformed vector).
- **Resumable.** Re-running only picks up rows still missing an
  embedding; already-embedded chunks are skipped.
- **Audited.** One ``ingestion_jobs`` row and one ``audit_logs`` row per
  run.

Usage (from repo root, API venv):
    apps/api/.venv/bin/python scripts/embed_m7_chunks.py --dry-run
    apps/api/.venv/bin/python scripts/embed_m7_chunks.py --execute
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
os.chdir(REPO_ROOT / "apps" / "api")

EMBED_BATCH = 20
UPDATE_BATCH = 100

#: Quota handling: Gemini's free tier rate-limits burst requests, so a
#: 429 is expected and recoverable — back off and retry the same batch.
#: A *daily* quota exhaustion is different: retrying is pointless until
#: the quota resets, so the run stops with a clear message instead.
EMBED_RETRIES = 6
EMBED_BACKOFF_SECONDS = 20.0


class DailyQuotaExhausted(RuntimeError):
    """The provider's daily embedding quota is exhausted.

    The API's error body says ``requests per day limit exceeded`` and
    reports when the quota resets. Retrying before then only wastes
    requests, so the run stops and reports the reset time.
    """


def _is_daily_quota_error(message: str) -> bool:
    lowered = message.lower()
    return "per day" in lowered or "requests per day limit" in lowered


def _embed_with_retry(provider, texts: list[str]) -> list[list[float]]:
    """Embed one batch, retrying on rate limits with linear backoff.

    The Gemini embedding API answers ``429`` when the per-minute quota
    is exhausted; that is transient, so the batch is retried with a
    growing pause instead of being failed outright. When the *daily*
    quota is exhausted, :class:`DailyQuotaExhausted` is raised so the
    caller can stop cleanly.
    """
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
                f"  rate-limited (attempt {attempt}/{EMBED_RETRIES}); "
                f"waiting {wait:.0f}s",
                flush=True,
            )
            time.sleep(wait)
    raise last_exc if last_exc else RuntimeError("embedding failed")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Write embeddings. Without this flag the run is a dry-run.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Maximum number of chunks to embed in this run (0 = no limit).",
    )
    parser.add_argument(
        "--manifest-out",
        default="/tmp/m7_embedding_backfill.json",
        help="Where to write the JSON run manifest.",
    )
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(str(REPO_ROOT / "apps" / "api" / ".env"))

    from app.core.config import get_settings
    from ingestion.embeddings.provider import (
        build_embedding_provider,
        build_embedding_text,
        embedding_input_hash,
        validate_embedding,
    )
    from supabase import create_client

    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        print("ABORT: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are not configured.")
        return 2

    provider = build_embedding_provider(settings)
    print(
        f"provider={settings.embedding_provider} "
        f"model={settings.gemini_embedding_model} dim={provider.dim}"
    )

    client = create_client(settings.supabase_url, settings.supabase_service_role_key)

    # Fill-only selection: chunks with NO embedding at all. PostgREST caps
    # a response at 1000 rows, so the selection is paged.
    rows: list[dict] = []
    page = 1000
    offset = 0
    while True:
        part = (
            client.table("document_contents")
            .select("id,document_id,content,section_path,chunk_index")
            .is_("embedding", "null")
            .order("id")
            .range(offset, offset + page - 1)
            .execute()
            .data
            or []
        )
        rows.extend(part)
        if len(part) < page:
            break
        offset += page
    if args.limit:
        rows = rows[: args.limit]

    # Resolve parent titles (canonical embedding input needs them).
    doc_ids = list({r["document_id"] for r in rows})
    titles: dict[str, str] = {}
    for i in range(0, len(doc_ids), 200):
        part = doc_ids[i : i + 200]
        for d in (
            client.table("documents")
            .select("id,title")
            .in_("id", part)
            .execute()
            .data
            or []
        ):
            titles[d["id"]] = d.get("title") or ""

    print(f"chunks missing an embedding: {len(rows)}")
    if not rows:
        print("nothing to do.")
        return 0

    started = datetime.now(UTC)
    written = 0
    failed = 0
    errors: list[str] = []

    for i in range(0, len(rows), EMBED_BATCH):
        batch = rows[i : i + EMBED_BATCH]
        texts = [
            build_embedding_text(
                titles.get(r["document_id"]), r.get("section_path"), r.get("content") or ""
            )
            for r in batch
        ]
        try:
            vectors = _embed_with_retry(provider, texts)
        except DailyQuotaExhausted as exc:
            failed += len(rows) - (i)
            errors.append(f"DailyQuotaExhausted: {exc}"[:300])
            print(f"  ABORT remaining batches — daily quota exhausted: {exc}", flush=True)
            break
        except Exception as exc:  # noqa: BLE001
            failed += len(batch)
            errors.append(f"{type(exc).__name__}: {exc}"[:300])
            print(f"  embed batch failed ({len(batch)} rows): {exc}")
            continue
        if len(vectors) != len(batch):
            failed += len(batch)
            errors.append("embedding count mismatch")
            continue

        payload = []
        for r, text, vec in zip(batch, texts, vectors, strict=True):
            try:
                validate_embedding(vec, provider.dim)
            except ValueError as exc:
                failed += 1
                errors.append(str(exc))
                continue
            metadata = {
                "embedding_provider": settings.embedding_provider,
                "embedding_model": settings.gemini_embedding_model,
                "embedding_dim": provider.dim,
                "embedding_input_hash": embedding_input_hash(text),
            }
            payload.append({"id": r["id"], "embedding": vec, "metadata": metadata})
        if not payload:
            continue
        if args.execute:
            for row in payload:
                # Guarded update: only rows that STILL have no embedding.
                # postgrest-py's ``update()`` takes one row (a list payload
                # would be sent as an INSERT and violate the primary key).
                (
                    client.table("document_contents")
                    .update(
                        {
                            "embedding": row["embedding"],
                            "metadata": row["metadata"],
                        }
                    )
                    .eq("id", row["id"])
                    .is_("embedding", "null")
                    .execute()
                )
                written += 1
        else:
            written += len(payload)
        print(f"  processed {min(i + EMBED_BATCH, len(rows))}/{len(rows)}", flush=True)

    if args.execute:
        job_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"m7-embed:{started.isoformat()}"))
        client.table("ingestion_jobs").insert(
            {
                "id": job_id,
                "job_type": "embed",
                "status": "succeeded" if failed == 0 else "failed",
                "started_at": started.isoformat(),
                "finished_at": datetime.now(UTC).isoformat(),
                "error_message": None if failed == 0 else "; ".join(errors[:5]),
                "details": {
                    "milestone": "M7-corpus-embedding-backfill",
                    "chunks_embedded": written,
                    "chunks_failed": failed,
                    "provider": settings.embedding_provider,
                    "model": settings.gemini_embedding_model,
                    "dim": provider.dim,
                },
            }
        ).execute()
        client.table("audit_logs").insert(
            {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"m7-embed-audit:{job_id}")),
                "actor_id": None,
                "action": "corpus.embeddings_backfilled",
                "document_id": None,
                "details": {
                    "job_id": job_id,
                    "chunks_embedded": written,
                    "chunks_failed": failed,
                    "provider": settings.embedding_provider,
                    "model": settings.gemini_embedding_model,
                },
                "created_at": datetime.now(UTC).isoformat(),
            }
        ).execute()

    manifest = {
        "mode": "execute" if args.execute else "dry-run",
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "chunks_missing_embedding": len(rows),
        "chunks_embedded": written,
        "chunks_failed": failed,
        "errors": errors[:20],
    }
    Path(args.manifest_out).write_text(json.dumps(manifest, indent=2), "utf-8")
    print(
        f"mode={manifest['mode']} embedded={written} failed={failed} "
        f"manifest → {args.manifest_out}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
