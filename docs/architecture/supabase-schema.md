# Supabase Database Schema for GPT-Sjc

## Overview
Supabase PostgreSQL is the primary datastore. The schema must support:
- Document ingestion (crawler outputs and admin uploads)
- Chunked content with vector embeddings (pgvector)
- Source citations with page references
- Approval workflow (documents are searchable only after approval)
- Administrator authentication (Supabase Auth + RLS)
- Audit logging of administrative operations

pgvector extension is required for vector similarity search.

## Tables

### documents
Primary entity for every ingested document (PDF or web page).

```
id            uuid PRIMARY KEY DEFAULT gen_random_uuid()
title         text NOT NULL
source_url    text                  -- official page URL or null for uploads
file_path     text                  -- Supabase Storage path (null for crawled web pages)
source_type   text NOT NULL CHECK (source_type IN ('crawl','upload','admin'))
category      text                  -- admissions, exams, departments, notices, general
published_at  timestamptz           -- date the document was published (for filter/search)
ingested_at   timestamptz NOT NULL DEFAULT now()
updated_at    timestamptz NOT NULL DEFAULT now()
status        text NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','approved','rejected','archived'))
ingested_by   uuid REFERENCES auth.users(id)  -- null for automated crawler
version       integer NOT NULL DEFAULT 1
is_current    boolean NOT NULL DEFAULT true
metadata      jsonb NOT NULL DEFAULT '{}'::jsonb
```

Status semantics:
- `pending`  — ingested but not yet reviewed; **never searchable by the chatbot**
- `approved` — reviewed and published; searchable
- `rejected` — failed review; never searchable
- `archived` — superseded / outdated; not searchable, `is_current = false`

### document_contents
Full extracted text and segmentation from a document.

```
id            uuid PRIMARY KEY DEFAULT gen_random_uuid()
document_id   uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE
page_number   integer               -- for PDFs; null for web pages
section_title text                  -- heading at the position of this chunk
content       text NOT NULL         -- extracted text
chunk_index   integer NOT NULL      -- ordering within the document
embedding     vector(1024)          -- pgvector; null until embedding is generated
created_at    timestamptz NOT NULL DEFAULT now()
metadata      jsonb NOT NULL DEFAULT '{}'::jsonb

-- Optional: chunking parameters used (size, overlap) for reproducibility
chunk_size    integer
chunk_overlap integer

UNIQUE (document_id, chunk_index)
INDEX: (document_id, page_number)
```

Vector dimension: 1024 to match `multilingual-e5-large` (see Decision 001).
If a different embedding model is selected in M4, the column must be altered
via a migration (pgvector vectors are fixed-dimension).

### audit_logs
Audit trail for administrative operations.

```
id            uuid PRIMARY KEY DEFAULT gen_random_uuid()
actor_id      uuid REFERENCES auth.users(id)
action        text NOT NULL       -- e.g. 'document.approved', 'document.rejected'
document_id   uuid REFERENCES documents(id)
details       jsonb NOT NULL DEFAULT '{}'::jsonb
created_at    timestamptz NOT NULL DEFAULT now()
```

### ingestion_jobs (planned, M3/M9)
Tracks crawler runs and processing jobs.

```
id            uuid PRIMARY KEY DEFAULT gen_random_uuid()
job_type      text NOT NULL       -- 'crawl' | 'pdf_parse' | 'embed'
status        text NOT NULL DEFAULT 'queued'
  CHECK (status IN ('queued','running','succeeded','failed'))
started_at    timestamptz
finished_at   timestamptz
error_message text
created_at    timestamptz NOT NULL DEFAULT now()
details       jsonb NOT NULL DEFAULT '{}'::jsonb
```

## Indexes
- `documents(status)` — chat retrieval only reads `approved`
- `documents(is_current)`
- `document_contents(document_id, page_number)`
- pgvector HNSW/IVF index on `document_contents.embedding` (tuned in M4;
  per Decision 001 the exact setup is verified then, not locked now)

## Row Level Security (RLS)
RLS must be enabled on all tables.

- `documents`, `document_contents`: public `SELECT` of rows belonging to
  `approved` documents only (anonymous role may read published knowledge);
  all writes require the `authenticated` role and admin claims.
- `audit_logs`: no public access; admin-only reads.
- `ingestion_jobs`: no public access; admin-only.
- Service role key bypasses RLS and must **never** be exposed to the
  frontend or committed to the repository.

## Storage
Bucket `documents` for uploaded PDFs:
- Private by default; read access via signed URLs or publish step
- Allowed MIME types enforced server-side (application/pdf)
- Max size enforced server-side (tbd in M3)

## Migrations
Schema changes are applied exclusively via files under
`database/migrations/`, never by editing a live database directly.
Each migration documents why it exists and how to roll it back.

---
*See `database/migrations/` for the SQL implementation. This document is the
design reference; the migrations are the executable truth.*
