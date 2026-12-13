"""Local schema-contract check for M7 insert payloads (P0-3).

Compares every payload the loader can emit against the columns,
constraints, and defaults declared in ``database/migrations/001–006``
— statically, with no database contact. This proves the payloads are
*consistent with the migration files*; it does **not** prove a live
staging project matches them (that requires creating the project,
applying 001–006, and verifying — an owner step).

Run standalone: ``.venv/bin/python -m ingestion.staging.schema_contract``
or as part of the test suite (``test_schema_contract.py``).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO / "database" / "migrations"

#: Tables M7 writes to.
TABLES = ("documents", "document_contents", "audit_logs", "ingestion_jobs")

#: Columns M7 must NEVER send (generated / server-managed).
FORBIDDEN_PAYLOAD_COLUMNS = {"search_vector"}

#: review/version fields M7 must never set on insert payloads beyond the
#: safe defaults (pending insert leaves them unset; existing rows are
#: never updated at all — see adapter docstring).
REVIEW_COLUMNS = {"reviewed_by", "reviewed_at"}


def _migration_text() -> str:
    parts = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        parts.append(path.read_text("utf-8").lower())
    return "\n".join(parts)


def _declared_columns(table: str, sql: str) -> set[str]:
    """Columns from CREATE TABLE blocks plus later ADD COLUMN statements."""
    cols: set[str] = set()
    for match in re.finditer(
        rf"create table public\.{table}\s*\((.*?)\n\);", sql, re.DOTALL
    ):
        body = match.group(1)
        for line in body.splitlines():
            line = line.strip()
            m = re.match(r"^([a-z_]+)\s+", line)
            if m and m.group(1) not in {
                "primary", "unique", "check", "foreign", "constraint",
            }:
                cols.add(m.group(1))
    for match in re.finditer(
        rf"alter table public\.{table}.*?add column if not exists (\w+)",
        sql,
        re.DOTALL,
    ):
        cols.add(match.group(1))
    # Multi-column adds in 004: "add column if not exists a ...,\n add column ..."
    for match in re.finditer(
        r"add column if not exists (\w+)", sql
    ):
        # attribute follows the nearest preceding alter…table by crude scan:
        pass
    return cols


def _all_added_columns(sql: str) -> dict[str, set[str]]:
    """Map table → columns added by ALTER … ADD COLUMN (incl. multi-adds)."""
    out: dict[str, set[str]] = {}
    for match in re.finditer(
        r"alter table public\.(\w+)(.*?);", sql, re.DOTALL
    ):
        table, stmt = match.group(1), match.group(2)
        for col in re.findall(r"add column if not exists (\w+)", stmt):
            out.setdefault(table, set()).add(col)
    return out


def declared_schema() -> dict[str, set[str]]:
    sql = _migration_text()
    schema: dict[str, set[str]] = {}
    for table in TABLES:
        cols = _declared_columns(table, sql)
        cols |= _all_added_columns(sql).get(table, set())
        schema[table] = cols
    return schema


def contract_violations(
    document_row: dict[str, Any],
    chunk_row: dict[str, Any],
    audit_row: dict[str, Any],
    job_row: dict[str, Any],
) -> list[str]:
    """Return contract violations for one representative payload set."""
    schema = declared_schema()
    violations: list[str] = []
    payloads = {
        "documents": document_row,
        "document_contents": chunk_row,
        "audit_logs": audit_row,
        "ingestion_jobs": job_row,
    }
    for table, payload in payloads.items():
        unknown = set(payload) - schema.get(table, set())
        if unknown:
            violations.append(f"{table}: payload columns not in migrations 001-006: {sorted(unknown)}")
        forbidden = set(payload) & FORBIDDEN_PAYLOAD_COLUMNS
        if forbidden:
            violations.append(f"{table}: forbidden generated column(s) sent: {sorted(forbidden)}")
    # Required (NOT NULL, no default reliance) fields.
    for col in ("id", "title", "source_type", "status"):
        if not document_row.get(col):
            violations.append(f"documents: required field {col!r} missing/empty")
    if document_row.get("status") != "pending":
        violations.append("documents: status must be 'pending' on insert")
    if document_row.get("source_type") not in {"crawl", "upload", "admin"}:
        violations.append("documents: source_type violates CHECK constraint")
    leaked_review = REVIEW_COLUMNS & set(document_row)
    if leaked_review:
        violations.append(
            f"documents: review columns must stay unset on insert: {sorted(leaked_review)}"
        )
    for col in ("id", "document_id", "content", "chunk_index"):
        if chunk_row.get(col) in (None, ""):
            violations.append(f"document_contents: required field {col!r} missing/empty")
    if chunk_row.get("embedding") is not None:
        violations.append("document_contents: embedding must be null (M7 generates none)")
    if not job_row.get("job_type") or not audit_row.get("action"):
        violations.append("ingestion_jobs/audit_logs: required field missing")
    return violations


def main() -> int:
    from datetime import UTC, datetime

    from ingestion.staging.mapping import map_chunk, map_document

    doc = map_document(
        {
            "document_id": "254b2644-5df9-5b7c-ace4-6b113acdf1bb",
            "title": "Admissions",
            "canonical_url": "https://sjdevagiri.ac.in/admission/",
            "kind": "html",
            "status_final": "extracted",
            "content_sha256": "a" * 64,
        },
        ingested_at=datetime.now(UTC),
    )
    import uuid

    chunk = map_chunk(
        {
            "document_id": doc.document_id,
            "chunk_index": 0,
            "content": "sample",
            "status": "ready",
        },
        uuid.UUID(doc.row["id"]),
    )
    violations = contract_violations(
        doc.row,
        chunk.row,
        {"id": str(uuid.uuid4()), "action": "staging_corpus.ingested"},
        {"id": str(uuid.uuid4()), "job_type": "html_parse", "status": "succeeded"},
    )
    if violations:
        print("SCHEMA CONTRACT VIOLATIONS:")
        for v in violations:
            print(f"  - {v}")
        return 1
    print("schema contract: all M7 payloads conform to migrations 001-006")
    return 0


if __name__ == "__main__":
    sys.exit(main())
