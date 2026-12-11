-- GPT-Sjc — Migration 004: document versioning, checks, crawl metadata
--
-- Supports unified PDF+HTML ingestion with lifecycle management:
--   * stable identity per logical resource (source_url_key or content hash)
--   * superseded_by chain (previous versions preserved, never overwritten)
--   * last_checked_at / last_verified_at for freshness + live-check reporting
--   * department metadata (nullable)
--   * ingestion_jobs gains 'html_parse' + 'live_check' job types
--   * document_contents gains section_path for HTML heading hierarchy
--
-- All statements are additive/idempotent (IF NOT EXISTS / guarded), so
-- re-running is safe. Rollback: see comments at the end.

-- ============================================================================
-- documents: version chain + freshness
-- ============================================================================
alter table public.documents
    add column if not exists source_url_key text,
    add column if not exists department text,
    add column if not exists last_checked_at timestamptz,
    add column if not exists last_verified_at timestamptz,
    add column if not exists last_modified_at timestamptz,
    add column if not exists supersedes_id uuid references public.documents (id) on delete set null,
    add column if not exists superseded_by_id uuid references public.documents (id) on delete set null;

-- Stable identity for crawled resources: normalized source URL. Uploads have
-- no URL; they key on content_hash (unique-live index from 001 already).
create unique index if not exists documents_source_url_key_live_idx
    on public.documents (source_url_key)
    where source_url_key is not null and is_current = true and status <> 'archived';

create index if not exists documents_last_checked_idx
    on public.documents (last_checked_at desc nulls last);
create index if not exists documents_supersedes_idx
    on public.documents (supersedes_id);

-- ============================================================================
-- document_contents: section path for HTML headings (PDFs leave it null)
-- ============================================================================
alter table public.document_contents
    add column if not exists section_path text;

-- ============================================================================
-- ingestion_jobs: new job types
-- ============================================================================
alter table public.ingestion_jobs
    drop constraint if exists ingestion_jobs_job_type_check;
alter table public.ingestion_jobs
    add constraint ingestion_jobs_job_type_check
    check (job_type in ('crawl', 'pdf_parse', 'html_parse', 'embed', 'live_check'));

-- Rollback (manual, destructive — take a backup first):
--   alter table public.ingestion_jobs drop constraint ingestion_jobs_job_type_check;
--   alter table public.ingestion_jobs add constraint ingestion_jobs_job_type_check
--     check (job_type in ('crawl', 'pdf_parse', 'embed'));
--   alter table public.document_contents drop column section_path;
--   drop index if exists public.documents_source_url_key_live_idx;
--   drop index if exists public.documents_last_checked_idx;
--   drop index if exists public.documents_supersedes_idx;
--   alter table public.documents
--     drop column source_url_key, drop column department,
--     drop column last_checked_at, drop column last_verified_at,
--     drop column last_modified_at, drop column supersedes_id,
--     drop column superseded_by_id;
