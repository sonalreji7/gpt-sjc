# ADR-003 — M7 corpus ingestion target and execution

> Status: **superseded in part (2026-12-13).** The original decision — ingest
> the finalized M5 corpus into a *dedicated staging* Supabase project and
> never into `fwxgbkwwzplslopdotpq` — is **withdrawn**: no third Supabase
> project is available (both of the owner's existing projects are actively
> used), and the owner has decided to use the existing production project
> directly after validation. The corpus was therefore ingested into the
> production project on 2026-12-13, behind an explicit `--production`
> opt-in. See "Production execution" below.
>
> Context: M7 "Staging Corpus Ingestion" (corpus-staging track M5→M6→M7).
> Pre-ingestion audit + recovery report in conversation, 2026-12-13.

## Decision (revised 2026-12-13)

Ingest the finalized M5 corpus into the **existing GPT-SJC production
project** (`fwxgbkwwzplslopdotpq`) rather than provisioning a dedicated
staging project. The loader (`ingestion/staging/`, CLI
`scripts/ingest_staging_m7.py`) keeps its default staging-only behaviour;
production requires the explicit `--production` flag and a target env file
(`apps/api/.env.production`, git-ignored).

Rationale: the owner does not want another Supabase project, both existing
projects are actively used, and the intent is to use the existing production
backend directly after validation. The guard is therefore made an
**explicit opt-in** rather than an absolute — the default path still denies
production, so an accidental run cannot write to production.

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
- **No embeddings at ingest:** `embedding` stays null (no quota spend
  during ingest). A separate, separately-approved backfill
  (`scripts/embed_m7_chunks.py`) fills vectors for chunks with no
  embedding; it never overwrites an existing vector.
- **Bounded batches:** 100 documents / 200 chunks per request, 3
  attempts with recorded failures; one `ingestion_jobs` row + one
  `audit_logs` row per run; full JSON manifest per run.
- **Adapter abstraction:** `StagingAdapter` protocol —
  `FakeStagingAdapter` (tests/dry-run) and `SupabaseStagingAdapter`
  (configurable URL/key). Target validation runs **inside**
  `SupabaseStagingAdapter.__init__`: the production ref is denied
  unless `allow_production=True` is passed explicitly, `APP_ENV` must
  be `local`, and the service-role key must belong to the named project.
  Config is resolved once from the selected env file; shell variables
  conflicting with that file abort the run. Swapping targets never
  touches loader logic.
- **Schema contract (P0-3):** `ingestion/staging/schema_contract.py`
  statically checks every payload against migrations 001–006.

### Key↔project pairing, two ways (both fail-closed)

Supabase now issues new-style opaque keys (`sb_secret_…`) that carry no
`ref` claim, so the original local-JWT-decode check cannot prove pairing
for them.

- **Legacy JWT keys** (`eyJ…`, 3 segments): the `ref` claim is decoded
  locally (payload only — *no signature verification is possible
  client-side*; Supabase verifies signatures server-side) and must equal
  the URL's ref.
- **New-style opaque keys** (`sb_secret_…`): no claim exists, so the
  **target project itself is asked** — `probe_key_project_pairing()`
  performs a read-only authenticated request against the target's REST
  root. The gateway validates the key against the project it serves and
  answers `401 Invalid API key` for a key from any other project, so a
  successful response proves the pairing. A `401`/`403` aborts the run.

## Dry-run result (2026-12-13)

Documents: 890 total → 448 insert, 442 quarantined
(`IMAGE_ONLY_UNPROCESSED` 52, `SCANNED_PDF_UNPROCESSED` 90,
`quarantined` 144, `stub_only` 126, `duplicate_content` 30).
Chunks: 1,777 total → 1,592 insert, 185 skipped, 0 failed.
Eligible: 0 / 0. Conflicts: none.

## Production execution (2026-12-13)

Pre-flight: full backup of production state (69 documents, 441 chunks
with embeddings, 61 storage objects, audit logs, jobs, feedback) to
`/tmp/prod_full_backup_20261213/`; zero M7↔production document-ID
overlap; zero content-hash collisions; zero `source_url_key` collisions.

1. **First execute** inserted 348 documents; one 100-row batch failed
   with `23505` on `documents_source_url_key_live_idx` — the old
   production set contained a current homepage row
   (`https://sjdevagiri.ac.in/`) that M7's homepage duplicates. The
   loader correctly refused to overwrite it (insert-only semantics) and
   recorded the conflict. No data was lost.
2. **Cleared the old production corpus** as instructed: 64 storage
   objects removed, 69 document rows deleted (`document_contents`
   cascades), the 348 M7 rows untouched.
3. **Second execute** inserted the remaining 100 documents and 248
   chunks → **448 documents / 1,592 chunks** in production, 0 failures,
   all rows `pending` + `is_current`.
4. **Approval** via the admin API (`POST /api/documents/{id}/review`
   with `{"action":"approve"}`), which writes an `audit_logs` row per
   decision — 448 documents approved.
5. **Embedding backfill** via `scripts/embed_m7_chunks.py` (fill-only,
   never overwrites an existing vector) → 1,592 chunks vectored.

Rollback: the backup above restores the previous corpus. The loader
itself never deletes.
