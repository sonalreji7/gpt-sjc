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

SQL = (Path(__file__).parent.parent / "database/migrations/001_initial_schema.sql").read_text(
    encoding="utf-8"
)
# Normalise whitespace so alignment padding in the SQL doesn't matter.
LOWER = " ".join(SQL.lower().split())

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
