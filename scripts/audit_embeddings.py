"""Read-only embedding cohort audit (Phase 3).

Detects embedding divergence WITHOUT writing anything: dimension outliers,
missing provenance metadata, and (only with --reembed-check) vectors that
no longer match the canonical embedding input under the configured
provider. Default mode needs no embedding calls at all — it reads stored
vectors + metadata and reports cohort shape.

Resumable & quota-safe:
  --reembed-check budgets calls via --max-calls (default 200) and writes a
  JSONL checkpoint (--checkpoint, default /tmp/gpt-sjc-emb-audit.jsonl);
  re-running skips content_ids already checkpointed.

Usage (from repo root, API venv):
    apps/api/.venv/bin/python -I scripts/audit_embeddings.py
    apps/api/.venv/bin/python -I scripts/audit_embeddings.py --reembed-check --max-calls 100

Env: SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY via apps/api/.env. Read-only:
uses a direct Postgres SELECT through psycopg when SUPABASE_DB_URL is set,
otherwise the Supabase client. Never UPDATEs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
os.chdir(REPO_ROOT / "apps" / "api")

DEFAULT_CHECKPOINT = "/tmp/gpt-sjc-emb-audit.jsonl"


def _load_checkpoint(path: str) -> set[str]:
    done: set[str] = set()
    p = Path(path)
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["content_id"])
            except (ValueError, KeyError):
                continue
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reembed-check", action="store_true",
                    help="re-embed samples and compare cosine vs stored vector (uses quota)")
    ap.add_argument("--max-calls", type=int, default=200,
                    help="max chunks to re-embed-check (quota budget)")
    ap.add_argument("--checkpoint", default=DEFAULT_CHECKPOINT)
    ap.add_argument("--sample-per-doc", type=int, default=3)
    args = ap.parse_args()

    from app.core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    if not settings.supabase_configured:
        print("ERROR: Supabase not configured in apps/api/.env.", file=sys.stderr)
        return 2

    db_url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        print("ERROR: set SUPABASE_DB_URL (direct Postgres, read-only role "
              "preferred) — cohort audit needs vector dims + metadata, which "
              "PostgREST does not expose cheaply.", file=sys.stderr)
        return 2

    import psycopg

    provider = None
    if args.reembed_check:
        from ingestion.embeddings.provider import build_embedding_provider

        provider = build_embedding_provider(settings)
        print(f"reembed-check: provider={settings.embedding_provider} "
              f"model={settings.gemini_embedding_model} dim={provider.dim} "
              f"budget={args.max_calls} calls")

    done = _load_checkpoint(args.checkpoint)
    calls = 0
    dim_counter: Counter = Counter()
    prov_counter: Counter = Counter()
    missing_prov = 0
    total = 0
    mismatches: list[dict] = []

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select dc.id, dc.document_id, dc.metadata, "
                "vector_dims(dc.embedding) as dims "
                "from public.document_contents dc "
                "where dc.embedding is not null "
                "order by dc.document_id, dc.chunk_index"
            )
            rows = cur.fetchall()

            doc_rows: dict[str, int] = Counter()
            for content_id, document_id, metadata, dims in rows:
                total += 1
                dim_counter[dims] += 1
                meta = metadata or {}
                prov = meta.get("embedding_provider")
                prov_counter[(prov, meta.get("embedding_model"), meta.get("embedding_dim"))] += 1
                if not prov:
                    missing_prov += 1
                doc_rows[str(document_id)] += 1

                if provider is None or calls >= args.max_calls:
                    continue
                if str(content_id) in done:
                    continue
                if doc_rows[str(document_id)] > args.sample_per_doc:
                    continue

                cur.execute(
                    "select d.title, dc.section_path, dc.content, dc.embedding::text "
                    "from public.document_contents dc "
                    "join public.documents d on d.id = dc.document_id "
                    "where dc.id = %s",
                    (content_id,),
                )
                full = cur.fetchone()
                if not full:
                    continue
                from ingestion.embeddings.provider import build_embedding_text

                title, section_path, content, stored_text = full
                text = build_embedding_text(title, section_path, content)
                fresh = provider.embed_texts([text])[0]
                calls += 1
                stored = [float(x) for x in stored_text.strip("[]").split(",") if x]
                if len(stored) != len(fresh):
                    mismatches.append({
                        "content_id": str(content_id),
                        "reason": f"dim stored={len(stored)} fresh={len(fresh)}",
                    })
                else:
                    dot = sum(a * b for a, b in zip(stored, fresh, strict=True))
                    ns = sum(a * a for a in stored) ** 0.5 or 1.0
                    nf = sum(b * b for b in fresh) ** 0.5 or 1.0
                    cosine = dot / (ns * nf)
                    if cosine < 0.999:
                        mismatches.append({
                            "content_id": str(content_id),
                            "reason": f"cosine={cosine:.4f}",
                        })
                with open(args.checkpoint, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"content_id": str(content_id)}) + "\n")

    print(f"\nchunks with embeddings: {total}")
    print("dimension cohorts:", dict(dim_counter))
    print("provenance cohorts (provider, model, dim):")
    for k, v in prov_counter.most_common():
        print(f"  {v:>6}  {k}")
    print(f"chunks missing provenance metadata: {missing_prov}")
    if provider is not None:
        print(f"\nreembed-check calls made: {calls} (budget {args.max_calls})")
        print(f"mismatches (<0.999 cosine or dim): {len(mismatches)}")
        for m in mismatches[:20]:
            print("  ", m)
        if mismatches:
            print("\nDIVERGENCE DETECTED — cohorts are mixed. Do NOT re-embed "
                  "blindly; plan a cohort migration (see Phase 3 notes).")
        else:
            print("\nNo divergence in sampled chunks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
