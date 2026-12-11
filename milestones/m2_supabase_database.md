# Milestone M2: Supabase Infrastructure and Database

**Status**: ✅ Complete (hosted application pending credentials — see Known Limitations)

## Objectives
1. Design PostgreSQL schema for documents, chunks, audit logs, ingestion jobs
2. Enable pgvector for vector search; generate tsvector for keyword retrieval
3. Enforce Row Level Security: public reads only approved+current knowledge
4. Build repository layer with InMemory (local/tests) and Supabase implementations
5. Abstract file storage (memory / Supabase Storage bucket `documents`)

## Deliverables
- `database/migrations/001_initial_schema.sql`
  - `documents` (status workflow, `content_hash` with partial unique index
    `WHERE status <> 'archived'`, review stamps, version/is_current)
  - `document_contents` (`vector(1024)`, generated `search_vector` via
    `to_tsvector('simple', content)`, unique `(document_id, chunk_index)`)
  - `audit_logs`, `ingestion_jobs`
  - RLS enabled on all tables; anon SELECT only where
    `status='approved' AND is_current=true`; no anon write policies
- `database/seed/maintenance.sql` — pgvector index lanes (HNSW/IVF) for later tuning
- `docs/architecture/supabase-schema.md` — design reference
- `apps/api/app/db/models.py` — Pydantic domain models mirroring schema
- `apps/api/app/db/repositories.py` — `Repository` protocol,
  `InMemoryRepository`, `SupabaseRepository` (service-role server-side only)
- `apps/api/app/services/storage.py` — `MemoryStorage` / `SupabaseStorage`
- `apps/api/app/core/{config,logging,exceptions}.py`
- `scripts/check_migration.py` — offline invariant checker

## Tests / Checkups
- `.venv/bin/python scripts/check_migration.py` → **18/18 checks passed**
  (extensions, tables, CHECKs, partial hash index, generated search vector,
  RLS on all tables, anon-read gating, no anon writes, review stamps)
- Repository behaviour exercised by 25 pytest tests (in-memory impl)
- Ruff: clean

## Acceptance Criteria
- [x] Schema defined as migration file (never edit live DB directly)
- [x] pgvector column sized 1024 (multilingual-e5-large; alter via migration if model changes in M4)
- [x] RLS policies encode "only approved+current is public"
- [x] Repository protocol implemented twice (memory + Supabase)
- [x] Service-role key never exposed to frontend; secrets via env only
- [x] Offline invariant checker passes

## Known Limitations
- Migration not yet applied to a hosted Supabase project (requires
  credentials in `apps/api/.env`); verified offline + via in-memory impl.
  No local Postgres/Docker verification was possible in this environment
  (docker daemon unavailable, no pg_ctl/initdb) — re-verify with
  `psql -f database/migrations/001_initial_schema.sql` against a scratch DB
  once credentials/server exist. pgvector index tuning deferred to M4
  (`database/seed/maintenance.sql`).
- Supabase `auth.users` FKs assume the hosted project's auth schema.

---
*M2 checkpoint. Next: M3 document ingestion engine.*
