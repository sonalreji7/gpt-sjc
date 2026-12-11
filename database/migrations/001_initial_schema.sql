-- GPT-Sjc — Migration 001: Initial schema
--
-- Creates the core tables for GPT-Sjc: documents, document_contents (chunks
-- with pgvector embeddings), audit_logs, and ingestion_jobs.
--
-- Rollback: DROP TABLE IF EXISTS ingestion_jobs, audit_logs,
-- document_contents, documents; (extension left in place — harmless).

-- ============================================================================
-- Extensions
-- ============================================================================
create extension if not exists vector;
create extension if not exists pgcrypto;

-- ============================================================================
-- updated_at trigger helper
-- ============================================================================
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

-- ============================================================================
-- documents
-- ============================================================================
create table public.documents (
    id            uuid primary key default gen_random_uuid(),
    title         text not null,
    source_url    text,
    file_path     text,                       -- Supabase Storage path (uploads only)
    source_type   text not null check (source_type in ('crawl', 'upload', 'admin')),
    category      text,
    published_at  timestamptz,
    ingested_at   timestamptz not null default now(),
    updated_at    timestamptz not null default now(),
    status        text not null default 'pending'
                      check (status in ('pending', 'approved', 'rejected', 'archived')),
    -- SHA-256 of the raw source bytes (PDF file / page HTML). Drives duplicate
    -- detection and change detection in the ingestion pipeline (M3/M9).
    content_hash  text,
    ingested_by   uuid references auth.users (id) on delete set null,
    -- Review stamps (populated by the M8 admin workflow; recorded here so the
    -- audit trail survives even if audit_logs rows are pruned).
    reviewed_by   uuid references auth.users (id) on delete set null,
    reviewed_at   timestamptz,
    version       integer not null default 1,
    is_current    boolean not null default true,
    metadata      jsonb not null default '{}'::jsonb
);

-- At most one live (non-archived) document per content hash: the same bytes
-- can never produce two searchable documents. Superseded copies are archived
-- (status='archived'), which releases the hash for the new version.
create unique index documents_content_hash_live_idx
    on public.documents (content_hash)
    where content_hash is not null and status <> 'archived';

create trigger documents_set_updated_at
    before update on public.documents
    for each row execute function public.set_updated_at();

create index documents_status_idx       on public.documents (status);
create index documents_is_current_idx   on public.documents (is_current);
create index documents_published_at_idx on public.documents (published_at desc);
create index documents_category_idx     on public.documents (category);

-- ============================================================================
-- document_contents (chunks + embeddings)
-- ============================================================================
create table public.document_contents (
    id            uuid primary key default gen_random_uuid(),
    document_id   uuid not null references public.documents (id) on delete cascade,
    page_number   integer,
    section_title text,
    content       text not null,
    chunk_index   integer not null,
    -- 1024 dims matches multilingual-e5-large (see docs/decisions/001);
    -- alter via a later migration if the embedding model changes.
    embedding     vector(1024),
    -- Precomputed tsvector for the keyword half of hybrid retrieval (M4).
    -- Written by the ingestion pipeline via `to_tsvector('simple', content)`;
    -- the 'simple' dictionary avoids stemming/stopword surprises for
    -- Malayalam and Manglish text.
    search_vector tsvector generated always as (to_tsvector('simple', content)) stored,
    chunk_size    integer,
    chunk_overlap integer,
    metadata      jsonb not null default '{}'::jsonb,
    created_at    timestamptz not null default now(),
    unique (document_id, chunk_index)
);

create index document_contents_document_idx
    on public.document_contents (document_id, page_number);
create index document_contents_search_idx
    on public.document_contents using gin (search_vector);

-- ============================================================================
-- audit_logs
-- ============================================================================
create table public.audit_logs (
    id          uuid primary key default gen_random_uuid(),
    actor_id    uuid references auth.users (id) on delete set null,
    action      text not null,
    document_id uuid references public.documents (id) on delete set null,
    details     jsonb not null default '{}'::jsonb,
    created_at  timestamptz not null default now()
);

create index audit_logs_created_at_idx on public.audit_logs (created_at desc);
create index audit_logs_actor_idx      on public.audit_logs (actor_id);
create index audit_logs_document_idx   on public.audit_logs (document_id);

-- ============================================================================
-- ingestion_jobs
-- ============================================================================
create table public.ingestion_jobs (
    id            uuid primary key default gen_random_uuid(),
    job_type      text not null check (job_type in ('crawl', 'pdf_parse', 'embed')),
    status        text not null default 'queued'
                      check (status in ('queued', 'running', 'succeeded', 'failed')),
    started_at    timestamptz,
    finished_at   timestamptz,
    error_message text,
    details       jsonb not null default '{}'::jsonb,
    created_at    timestamptz not null default now()
);

create index ingestion_jobs_status_idx    on public.ingestion_jobs (status);
create index ingestion_jobs_created_at_idx on public.ingestion_jobs (created_at desc);

-- ============================================================================
-- Row Level Security
-- ============================================================================
alter table public.documents         enable row level security;
alter table public.document_contents enable row level security;
alter table public.audit_logs        enable row level security;
alter table public.ingestion_jobs    enable row level security;

-- Public (anon) may read only approved, current documents.
create policy "public read approved documents"
    on public.documents
    for select
    to anon
    using (status = 'approved' and is_current = true);

-- Authenticated users may read all documents (admin dashboard).
create policy "authenticated read all documents"
    on public.documents
    for select
    to authenticated
    using (true);

-- Only authenticated users (admins) may write documents.
create policy "authenticated insert documents"
    on public.documents
    for insert
    to authenticated
    with check (true);

create policy "authenticated update documents"
    on public.documents
    for update
    to authenticated
    using (true)
    with check (true);

create policy "authenticated delete documents"
    on public.documents
    for delete
    to authenticated
    using (true);

-- Public may read chunks of approved, current documents only.
create policy "public read approved contents"
    on public.document_contents
    for select
    to anon
    using (
        exists (
            select 1 from public.documents d
            where d.id = document_contents.document_id
              and d.status = 'approved'
              and d.is_current = true
        )
    );

create policy "authenticated read all contents"
    on public.document_contents
    for select
    to authenticated
    using (true);

create policy "authenticated insert contents"
    on public.document_contents
    for insert
    to authenticated
    with check (true);

create policy "authenticated update contents"
    on public.document_contents
    for update
    to authenticated
    using (true)
    with check (true);

create policy "authenticated delete contents"
    on public.document_contents
    for delete
    to authenticated
    using (true);

-- audit_logs: admin-only reads; writes via service role (backend) or authenticated.
create policy "authenticated read audit_logs"
    on public.audit_logs
    for select
    to authenticated
    using (true);

create policy "authenticated insert audit_logs"
    on public.audit_logs
    for insert
    to authenticated
    with check (true);

-- ingestion_jobs: admin-only.
create policy "authenticated read ingestion_jobs"
    on public.ingestion_jobs
    for select
    to authenticated
    using (true);

create policy "authenticated insert ingestion_jobs"
    on public.ingestion_jobs
    for insert
    to authenticated
    with check (true);

create policy "authenticated update ingestion_jobs"
    on public.ingestion_jobs
    for update
    to authenticated
    using (true)
    with check (true);

create policy "authenticated delete ingestion_jobs"
    on public.ingestion_jobs
    for delete
    to authenticated
    using (true);
