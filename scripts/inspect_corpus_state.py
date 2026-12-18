"""Read-only inspection of the live corpus state (no Gemini calls, no writes).

Answers: how many documents/chunks exist, what statuses they carry, how
many are approved+current (i.e. actually retrievable), how many have
embeddings, and what a sample of the *retrievable* chunk text looks like.

Usage (repo root):
    apps/api/.venv/bin/python scripts/inspect_corpus_state.py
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


def _page(table, columns="*", order="id", page_size=1000):
    """Yield every row of a table via offset pagination (SELECT only).

    The API's response cap is 1000 rows, so a single .limit() call
    silently truncates; paging gives the true totals.
    """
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
    client = _client()
    print(f"supabase={settings.supabase_url}")

    docs = list(
        _page("documents", "id,title,status,is_current,category,source_type,source_url")
    )
    print(f"\ndocuments total={len(docs)}")
    print(f"  status      : {Counter(d.get('status') for d in docs)}")
    print(f"  is_current  : {Counter(d.get('is_current') for d in docs)}")
    print(f"  source_type : {Counter(d.get('source_type') for d in docs)}")
    print(f"  category    : {Counter(d.get('category') for d in docs)}")
    retrievable = [
        d for d in docs if d.get("status") == "approved" and d.get("is_current")
    ]
    print(f"  APPROVED+CURRENT (retrievable): {len(retrievable)}")
    for d in retrievable[:40]:
        print(f"    - {d.get('title')!r} [{d.get('source_type')}] {d.get('source_url')}")

    contents = list(
        _page(
            "document_contents",
            "id,document_id,chunk_index,content,embedding,metadata,section_path",
        )
    )
    print(f"\nchunks total={len(contents)}")
    print(f"  with embedding : {sum(1 for c in contents if c.get('embedding'))}")
    print(f"  without        : {sum(1 for c in contents if not c.get('embedding'))}")
    doc_status = {d["id"]: d.get("status") for d in docs}
    by_parent = Counter(doc_status.get(c.get("document_id")) for c in contents)
    print(f"  chunks by parent status: {by_parent}")

    approved_ids = {d["id"] for d in retrievable}
    live_chunks = [c for c in contents if c.get("document_id") in approved_ids]
    print(f"\nchunks under approved+current docs: {len(live_chunks)}")
    print(f"  with embedding : {sum(1 for c in live_chunks if c.get('embedding'))}")

    # What the LLM would actually see for a sample.
    print("\n--- sample retrievable chunk text (first 8) ---")
    for c in live_chunks[:8]:
        text = (c.get("content") or "").replace("\n", " ")
        print(f"  * {c.get('section_path')!r}: {text[:220]!r}")

    # Flag chunks whose text looks like navigation noise rather than content.
    noise_markers = (
        "Announcements",
        "Quick Links",
        "Home About Us",
        "Read more",
        "Click here",
        "Menu",
    )
    noisy = [
        c
        for c in live_chunks
        if any(m.lower() in (c.get("content") or "").lower() for m in noise_markers)
    ]
    print(f"\nchunks containing nav-boilerplate markers: {len(noisy)}")
    for c in noisy[:5]:
        print(f"  ! {(c.get('content') or '')[:200]!r}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
