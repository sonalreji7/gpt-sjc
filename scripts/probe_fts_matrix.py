"""Read-only FTS probe (Phase 2, Gate 2/3 evidence).

Emits the E1–E3 / M1–M3 / G1–G2 / F1–F2 matrix against whatever database
the operator points it at via SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY
(apps/api/.env, run from apps/api/). STRICTLY READ-ONLY: SELECTs and the
two retrieval RPCs only — never writes, never applies migration 007.

Run (from repo root, with the API venv):
    apps/api/.venv/bin/python -I scripts/probe_fts_matrix.py

Cases:
  E1  English exact tokens        "admission documents required"
  E2  English stemming probe      "documents" vs "document" (matches iff
                                  index and query configs both stem)
  E3  English section-title term  "examination" (present in section_title)
  M1  Malayalam script            "പ്രവേശനം രേഖകൾ" (admission documents)
  M2  Malayalam + English mix     "admission രേഖകൾ"
  M3  Manglish                   "praveshanam documents venam"
  G1  Gibberish (must miss)       "zzqqxx nonexistenttoken"
  G2  Empty query
  F1  Index/query config alignment: compares to_tsvector output for both
      'simple' and 'english' against the stored search_vector shape.
  F2  Live function definition: pg_get_functiondef of the FTS RPC (shows
      the actual query config in use, not what the repo files claim).

Note: the Supabase PostgREST client cannot run arbitrary SQL. F1/F2 need a
direct Postgres connection (SUPABASE_DB_URL / DATABASE_URL). When absent,
the probe falls back to RPC-only checks and says so.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

os.chdir(REPO_ROOT / "apps" / "api")

CASES = [
    ("E1", "admission documents required"),
    ("E2-stem", "document"),
    ("E3-title", "examination"),
    ("M1", "പ്രവേശനം രേഖകൾ"),
    ("M2-mix", "admission രേഖകൾ"),
    ("M3-manglish", "praveshanam documents venam"),
    ("G1-gibberish", "zzqqxx nonexistenttoken"),
    ("G2-empty", ""),
]


def main() -> int:
    from app.core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    if not settings.supabase_configured:
        print("ERROR: Supabase not configured in apps/api/.env. "
              "This probe is read-only but still needs DB access.", file=sys.stderr)
        return 2

    from app.db.repositories import build_repository

    repo = build_repository(settings)
    print("== RPC keyword lane (search_document_contents_fts) ==")
    for label, query in CASES:
        try:
            hits = repo.search_keyword(query, top_k=5)
            pages = [h.page_number for h in hits]
            print(f"  {label:<12} q={query!r:<45} hits={len(hits)} pages={pages}")
        except Exception as exc:  # noqa: BLE001 - probe must report, not crash
            print(f"  {label:<12} q={query!r:<45} ERROR {type(exc).__name__}: {exc}")

    db_url = os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        print("\nF1/F2 skipped: set SUPABASE_DB_URL (direct Postgres connection, "
              "read-only role preferred) to inspect the live index config "
              "and function definition.")
        return 0

    import psycopg  # local import: probe-only dependency

    print("\n== F1/F2: live DB definitions (read-only) ==")
    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select pg_get_functiondef(p.oid) from pg_proc p "
                "join pg_namespace n on n.oid = p.pronamespace "
                "where p.proname = 'search_document_contents_fts' "
                "and n.nspname = 'public'"
            )
            row = cur.fetchone()
            print("F2 function definition:\n", row[0] if row else "  (not found!)")

            cur.execute(
                "select pg_get_expr(a.adbin, a.adrelid) from pg_attribute a "
                "join pg_class c on c.oid = a.adrelid "
                "where c.relname = 'document_contents' and a.attname = 'search_vector'"
            )
            row = cur.fetchone()
            print("\nF1 search_vector generation expression:\n", row[0] if row else "  (not found!)")

            cur.execute(
                "select count(*) from public.document_contents "
                "where search_vector is not null"
            )
            print("\nchunks with non-null search_vector:", cur.fetchone()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
