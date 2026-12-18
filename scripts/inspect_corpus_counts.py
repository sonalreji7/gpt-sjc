"""Accurate, paginated corpus counts — read-only database inspection.

Paginates the local Supabase tables so counts are not truncated by the
API's 1000-row response cap. Performs SELECT queries only: it never
writes rows and never calls any external AI provider.

Usage (repo root):
    apps/api/.venv/bin/python scripts/inspect_corpus_counts.py
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
load_dotenv(ROOT / "apps" / "api" / ".env")

from app.core.config import get_settings  # noqa: E402

settings = get_settings()


def _client():
    from supabase import create_client

    return create_client(settings.supabase_url, settings.supabase_service_role_key)


def page(table, columns="*", order="id", page_size=1000):
    """Yield every row of a table via offset pagination."""
    client = _client()
    offset = 0
    while True:
        rows = (
            client.table(table)
            .select(columns)
            .order(order)
            .range(offset, offset + page_size - 1)
            .execute()
            .data
            or []
        )
        yield from rows
        if len(rows) < page_size:
            return
        offset += page_size


def main() -> int:
    docs = list(page("documents", "id,title,status,is_current,source_type"))
    print(f"documents total = {len(docs)}")
    print(f"  status      : {Counter(d.get('status') for d in docs)}")
    print(f"  is_current  : {Counter(d.get('is_current') for d in docs)}")
    print(f"  source_type : {Counter(d.get('source_type') for d in docs)}")

    approved = {
        d["id"] for d in docs if d.get("status") == "approved" and d.get("is_current")
    }
    print(f"  approved+current documents = {len(approved)}")

    total = 0
    embedded = 0
    under_approved = 0
    embedded_under_approved = 0
    per_doc: Counter = Counter()
    embedded_per_doc: Counter = Counter()
    for c in page("document_contents", "id,document_id,embedding"):
        total += 1
        has = bool(c.get("embedding"))
        embedded += int(has)
        per_doc[c["document_id"]] += 1
        embedded_per_doc[c["document_id"]] += int(has)
        if c["document_id"] in approved:
            under_approved += 1
            embedded_under_approved += int(has)

    print(f"\nchunks total = {total}")
    print(f"  with embedding    = {embedded}  ({embedded / total:.1%})")
    print(f"  without embedding = {total - embedded}")
    print(f"\nchunks under approved+current docs = {under_approved}")
    print(f"  with embedding    = {embedded_under_approved}")
    print(
        f"  without embedding = {under_approved - embedded_under_approved}"
    )

    # How many retrievable documents have ANY embedded chunk?
    docs_with_emb = sum(1 for d in approved if embedded_per_doc.get(d, 0) > 0)
    docs_no_emb = len(approved) - docs_with_emb
    print(f"\napproved+current docs with >=1 embedded chunk  = {docs_with_emb}")
    print(f"approved+current docs with ZERO embedded chunk = {docs_no_emb}")

    # Documents where SOME chunks are embedded (partial coverage).
    partial = sum(
        1
        for d in approved
        if 0 < embedded_per_doc.get(d, 0) < per_doc.get(d, 0)
    )
    print(f"approved+current docs with PARTIAL embedding   = {partial}")

    # The 'College Handbook' upload — is it in and is it retrievable?
    handbook = [d for d in docs if "handbook" in (d.get("title") or "").lower()]
    print(f"\ndocuments matching 'handbook': {len(handbook)}")
    for d in handbook:
        print(
            f"  id={d['id']} status={d.get('status')} current={d.get('is_current')} "
            f"chunks={per_doc.get(d['id'], 0)} embedded={embedded_per_doc.get(d['id'], 0)} "
            f"title={d.get('title')!r}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
