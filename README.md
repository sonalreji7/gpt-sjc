# GPT-Sjc — Your campus. One answer.

> നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്.

An intelligent multilingual college helpdesk chatbot for **St. Joseph's College
(Autonomous), Devagiri, Kozhikode, Kerala**.

> **Independent student-built prototype.** GPT-Sjc is not an official college
> service and does not claim institutional endorsement. It answers only from
> verified, approved college documents — every factual claim carries a source
> citation, and the system abstains when evidence is unavailable.

## Status

| Milestone | Scope | Status |
|---|---|---|
| M1 | Foundation and architecture | ✅ Complete |
| M2 | Supabase infrastructure and database | ✅ Complete¹ |
| M3 | Document ingestion engine | ✅ Complete |
| M4 | Embeddings and retrieval | ✅ Complete |
| M5 | RAG and answer generation | ✅ Complete |
| M6 | Multilingual support and evaluation | ✅ Complete |
| M7 | Next.js student frontend | ✅ Complete |
| M8 | Admin dashboard + Supabase Auth | ✅ Complete |
| M9 | Official-website crawler pipeline | ✅ Complete² |
| M10 | Deployment artifacts + runbook | ✅ Complete² |
| M11 | Security hardening | ✅ Complete |
| M12 | Production handover | ✅ Complete |

¹ Hosted Supabase project live (migrations 001+002 applied, RLS enforced).
The code still runs against an in-memory store locally when no credentials
are configured (see [Setup](#setup)).
² Mechanism complete and live-verified; activation needs owner steps
(confirmed college domain for the crawler, cloud accounts for deploy) —
see `docs/deployment.md` and the M9/M10 milestone records.

## Architecture (current state)

```
gpt-sjc/
├── apps/
│   ├── web/                  # Next.js frontend (M7)
│   └── api/                  # FastAPI backend
│       ├── app/api/          #   routers: health, documents, jobs
│       ├── app/core/         #   config, logging, typed errors
│       ├── app/db/           #   domain models + repository layer
│       └── app/services/     #   ingestion service, storage
├── ingestion/                # shared pipeline (API/worker/crawler)
│   ├── parsers/              #   PDF validation + PyMuPDF extraction
│   ├── chunking/             #   page-preserving chunker
│   ├── embeddings/           #   provider seam (fake/gemini/local)
│   ├── crawler/              #   allowlist policy (fetch loop: M9)
│   └── workers/              #   background workers (M9)
├── database/migrations/      # SQL migrations (001: initial schema)
├── docs/                     # architecture + decision records
├── milestones/               # per-milestone acceptance records
└── scripts/                  # setup + offline checkers
```

Stack: Next.js + TypeScript · Python/FastAPI + `uv` · Supabase PostgreSQL +
pgvector · Supabase Auth/Storage · PyMuPDF · Gemini (provider-abstracted).
See `docs/decisions/001-initial-tech-stack.md` and `CLAUDE.md`.
Deployment (Vercel Python limits, worker placement) is decided in M10.

## How ingestion works (M3)

Two sources, one pipeline → `pending` → admin review → `approved` (only then
searchable):

1. **Validate** — size, `.pdf` extension, `%PDF-` magic header; SHA-256 hash.
2. **Deduplicate** — identical bytes of a live document → `409 Conflict`.
3. **Parse** — PyMuPDF, page-by-page; page numbers preserved for citations.
4. **Chunk** — sentence-packed, never across pages, with overlap.
5. **Store** — raw PDF to storage; chunks to `document_contents`
   (embeddings generated in M4).
6. **Audit** — `document.ingested` entry + ingestion job record.

Crawler fetches (M9) will enter at step 3 via the same pipeline; crawler
policy (domain/path allowlist, robots.txt respect) is already implemented
in `ingestion/crawler/allowlist.py`.

## Setup

```bash
bash scripts/setup_environment.sh     # creates .venv, installs deps, writes apps/api/.env
```

Fill in `apps/api/.env` (Supabase URL/keys, `GEMINI_API_KEY`, `ADMIN_API_TOKEN`)
— never commit a real `.env`. Then:

```bash
# apply migrations to your Supabase project (SQL editor or supabase CLI):
#   database/migrations/001_initial_schema.sql
# create the private `documents` storage bucket (see docs/architecture/supabase-schema.md)

.venv/bin/python -m uvicorn app.main:app --app-dir apps/api --reload
```

Local dev with no Supabase configured runs against an in-memory store
(`STORAGE_BACKEND=memory`, `EMBEDDING_PROVIDER=fake`) — enough for the full
ingestion API and tests.

## Verification

```bash
.venv/bin/python -m pytest apps/api/tests -q        # 25 tests
.venv/bin/python -m ruff check apps/api ingestion   # lint
.venv/bin/python scripts/check_migration.py         # offline schema/RLS invariants
```

## Security notes

- Service-role key and AI keys are server-side only; never in frontend code.
- Row Level Security: the `anon` role can read only `approved` + current
  documents and their chunks. Writes require authenticated admins.
- Admin routes require `ADMIN_API_TOKEN` (fail-closed in production when
  unset); real Supabase Auth enforcement lands in M8/M11.
- Uploaded PDFs are treated as untrusted everywhere (validation, parsing,
  and — from M5 — prompt construction).
- No student PII is ingested or sent to AI providers; the corpus is public
  institutional information only.

## Milestones

See `milestones/` for objectives, deliverables, tests, acceptance criteria,
and known limitations per milestone. Work proceeds one milestone at a time;
no milestone starts until the previous is complete and reviewed.
