# ADR-003 — M7 staging corpus ingestion (dedicated staging target)

> Status: **accepted for implementation; execution pending staging credentials (2026-12-13).**
> Context: M7 "Staging Corpus Ingestion" (corpus-staging track M5→M6→M7). Pre-ingestion audit + recovery report in conversation, 2026-12-13.

## Decision

Ingest the finalized M5 corpus into a **dedicated staging Supabase
project** — never the existing project (`fwxgbkwwzplslopdotpq`), which
is treated as production / production-sensitive. The loader
(`ingestion/staging/`, CLI `scripts/ingest_staging_m7.py`) is built and
tested now; execution waits until staging credentials are supplied in
`apps/api/.env.staging` (git-ignored; template `.env.staging.example`)
and the target guard passes.

## Loader contract

- **Immutable inputs:** the four M5 artifacts, pinned by SHA-256
  (`EXPECTED_SHA256`); mismatch aborts before any mapping.
- **Deterministic IDs:** corpus `document_id` preserved verbatim as
  `documents.id`; chunk IDs are `uuid5(CHUNK_NS, "<doc>:<index>")`.
- **Insert-only (P0-1 remediation):** there is no upsert anywhere. New
  IDs insert as `pending`/`is_current` with review fields unset and
  embeddings null; pre-existing IDs are reported as dry-run conflicts,
  left byte-for-byte untouched, and their chunks are never attempted.
  PostgREST writes use `Prefer: resolution=ignore-duplicates`
  (`ON CONFLICT DO NOTHING`) as defence-in-depth, so even a race
  cannot overwrite a row. Retries replay as skips.
- **Quarantine:** documents with `status_final != extracted` (442 of
  890) and non-`ready` chunks (185) are excluded from writes and
  recorded with reasons. Nothing is deleted (no delete API exists).
- **Approval preservation:** new rows land `pending`; only the admin
  review workflow can approve. Dry-run proves
  `eligible_documents = eligible_chunks = 0`.
- **No embeddings:** `embedding` stays null (no quota spend). Keyword
  lane works post-approval; semantic lane stays empty until a
  separately approved embedding pass.
- **Bounded batches:** 100 documents / 200 chunks per request, 3
  attempts with recorded failures; one `ingestion_jobs` row + one
  `audit_logs` row per run; full JSON manifest per run.
- **Adapter abstraction:** `StagingAdapter` protocol —
  `FakeStagingAdapter` (tests/dry-run) and `SupabaseStagingAdapter`
  (configurable URL/key). Target validation runs **inside**
  `SupabaseStagingAdapter.__init__`: production ref hard-denied,
  `APP_ENV` must be `local`, and the service-role JWT's `ref` claim
  (decoded locally — pairing proof, *not* signature verification;
  Supabase verifies signatures server-side) must equal the URL ref.
  Config is resolved once from the selected staging env file; shell
  variables conflicting with that file abort the run. Swapping targets
  never touches loader logic.
- **Schema contract (P0-3):** `ingestion/staging/schema_contract.py`
  statically checks every payload against migrations 001–006. Live
  staging compatibility remains **unverified** until the project
  exists and 001–006 are applied there.

## Dry-run result (2026-12-13, empty fake target)

Documents: 890 total → 448 insert, 442 quarantined
(`IMAGE_ONLY_UNPROCESSED` 52, `SCANNED_PDF_UNPROCESSED` 90,
`quarantined` 144, `stub_only` 126, `duplicate_content` 30).
Chunks: 1,777 total → 1,592 insert, 185 skipped, 0 failed.
Eligible: 0 / 0. Conflicts: none. (Re-verified after the P0
insert-only remediation; pre-existing IDs now appear as conflicts
with `documents_existing`/`chunks_existing` counts instead of updates.)

## Consequences / owner steps to execute

1. Create the dedicated staging Supabase project; apply
   `database/migrations/001–006` in order (SQL Editor).
2. Copy `apps/api/.env.staging.example` → `apps/api/.env.staging`;
   fill in **staging-only** URL/service-role key.
3. `.venv/bin/python scripts/ingest_staging_m7.py` — verify dry-run
   against staging (expect 448 inserts / 0 conflicts if empty).
4. `.venv/bin/python scripts/ingest_staging_m7.py --execute` —
   bounded upserts; re-run to confirm idempotency (0 inserts).
5. Verify counts + RLS (anon sees 0 rows until approval) before any
   approval/embeddings, each of which needs its own explicit approval.

Rollback: staging-only — delete the staging project, or (row-level)
`DELETE` by `metadata->>'m7_corpus'` in the SQL Editor. The loader
itself never deletes.
