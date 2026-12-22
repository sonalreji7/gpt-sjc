#!/usr/bin/env python3
"""Offline structural check for database/migrations/*.sql.

No database server is touched. The checker verifies the security-critical
invariants of migration 001 that are easy to regress silently:

- pgvector + pgcrypto extensions are created
- all four tables exist with their CHECK constraints
- the live content-hash unique index is partial (status <> 'archived')
- RLS is enabled on every table
- the anon role can only read approved+current documents and their chunks
- generated search_vector column exists
- no policy grants anon write access

Usage: .venv/bin/python scripts/check_migration.py
Exit code 0 = all checks passed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent.parent / "database/migrations"
SQL = (MIGRATIONS_DIR / "001_initial_schema.sql").read_text(encoding="utf-8")
SQL_005 = (MIGRATIONS_DIR / "005_retrieval_enrichment.sql").read_text(encoding="utf-8")
SQL_006 = (MIGRATIONS_DIR / "006_answer_feedback.sql").read_text(encoding="utf-8")
SQL_007 = (MIGRATIONS_DIR / "007_search_and_indexes.sql").read_text(encoding="utf-8")
# Normalise whitespace so alignment padding in the SQL doesn't matter.
LOWER = " ".join(SQL.lower().split())
LOWER_005 = " ".join(SQL_005.lower().split())
LOWER_006 = " ".join(SQL_006.lower().split())
LOWER_007 = " ".join(SQL_007.lower().split())

CHECKS: list[tuple[str, bool]] = [
    ("pgvector extension created", "create extension if not exists vector" in LOWER),
    ("pgcrypto extension created", "create extension if not exists pgcrypto" in LOWER),
    ("documents table", bool(re.search(r"create table public\.documents\b", LOWER))),
    ("document_contents table", "create table public.document_contents" in LOWER),
    ("audit_logs table", "create table public.audit_logs" in LOWER),
    ("ingestion_jobs table", "create table public.ingestion_jobs" in LOWER),
    (
        "document status CHECK",
        "check (status in ('pending', 'approved', 'rejected', 'archived'))" in LOWER,
    ),
    (
        "live content-hash unique index is partial",
        "documents_content_hash_live_idx" in LOWER
        and "where content_hash is not null and status <> 'archived'" in LOWER,
    ),
    (
        "search_vector generated column",
        "search_vector tsvector generated always as" in LOWER,
    ),
    ("RLS enabled on documents", "alter table public.documents enable row level security" in LOWER),
    (
        "RLS enabled on document_contents",
        "alter table public.document_contents enable row level security" in LOWER,
    ),
    ("RLS enabled on audit_logs", "alter table public.audit_logs enable row level security" in LOWER),
    (
        "RLS enabled on ingestion_jobs",
        "alter table public.ingestion_jobs enable row level security" in LOWER,
    ),
    (
        "anon reads approved+current documents only",
        "to anon" in LOWER
        and "using (status = 'approved' and is_current = true)" in LOWER,
    ),
    (
        "anon reads chunks of approved+current documents only",
        "d.status = 'approved'" in LOWER and "d.is_current = true" in LOWER,
    ),
    ("review stamps present", "reviewed_by" in LOWER and "reviewed_at" in LOWER),
    ("content_hash column present", "content_hash text" in LOWER),
    # Migration 005: must DROP previous RPC signatures before changing RETURNS TABLE
    (
        "005 drops old RPC signatures before recreate",
        "drop function if exists public.match_document_contents" in LOWER_005
        and "drop function if exists public.search_document_contents_fts" in LOWER_005,
    ),
    # Migration 006: feedback RLS enabled and no anon access
    (
        "006 RLS enabled on answer_feedback",
        "alter table public.answer_feedback enable row level security" in LOWER_006,
    ),
    (
        "006 no anon policies on answer_feedback",
        "to anon" not in LOWER_006,
    ),
    # Migration 007: HNSW index + dual FTS + approved/current gate preserved
    (
        "007 HNSW vector index created",
        "using hnsw" in LOWER_007 and "vector_cosine_ops" in LOWER_007,
    ),
    (
        "007 dual FTS columns (english + simple)",
        "search_vector_en" in LOWER_007 and "search_vector_simple" in LOWER_007,
    ),
    (
        "007 RPC filters approved+current only",
        "d.status = 'approved'" in LOWER_007 and "d.is_current = true" in LOWER_007,
    ),
]


def main() -> int:
    # Negative invariant: no policy may grant the anon role write access.
    anon_write = bool(
        re.search(r"to anon[^;]*for (insert|update|delete)", LOWER, flags=re.DOTALL)
    )
    CHECKS.append(("no anon write policies", not anon_write))

    failures = 0
    for name, ok in CHECKS:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
        failures += 0 if ok else 1
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
