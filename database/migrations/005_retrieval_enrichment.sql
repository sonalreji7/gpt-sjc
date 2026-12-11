-- GPT-Sjc — Migration 005: retrieval enrichment for citations & freshness
--
-- Re-creates the two retrieval RPCs (from 002/003) additionally returning:
--   section_path, published_at, last_verified_at, document version,
--   source_type — everything citation integrity needs (§9) without a
--   second round-trip. Filters unchanged: approved + current only.
--
-- Rollback: re-run 002 (then 003) function definitions.
--
-- NOTE (42P13 fix): Postgres forbids CREATE OR REPLACE from changing the
-- OUT-parameter (return-table) type of an existing function. 002's
-- versions return 12 columns; these return 16. So each function must be
-- DROPped first. The DROPs are IF EXISTS + signature-exact, making this
-- migration idempotent and safe to re-run in any state:
--   * fresh DB (002 applied)      -> drops 002's shape, creates 005's
--   * 005 already applied          -> drops 005's shape, recreates it
--   * functions never existed      -> no-op DROP, then CREATE

drop function if exists public.match_document_contents(vector, int, text);
drop function if exists public.search_document_contents_fts(text, int, text);

create function public.match_document_contents(
    query_embedding vector(1024),
    match_count     int default 10,
    match_category  text default null
)
returns table (
    content_id      uuid,
    document_id     uuid,
    page_number     int,
    section_title   text,
    section_path    text,
    content         text,
    chunk_index     int,
    document_title  text,
    source_url      text,
    file_path       text,
    category        text,
    source_type     text,
    version         int,
    published_at    timestamptz,
    last_verified_at timestamptz,
    similarity      double precision
)
language sql
stable
as $$
    select
        dc.id,
        dc.document_id,
        dc.page_number,
        dc.section_title,
        dc.section_path,
        dc.content,
        dc.chunk_index,
        d.title,
        d.source_url,
        d.file_path,
        d.category,
        d.source_type,
        d.version,
        d.published_at,
        d.last_verified_at,
        1 - (dc.embedding <=> query_embedding) as similarity
    from public.document_contents dc
    join public.documents d on d.id = dc.document_id
    where dc.embedding is not null
      and d.status = 'approved'
      and d.is_current = true
      and (match_category is null or d.category = match_category)
    order by dc.embedding <=> query_embedding asc
    limit greatest(match_count, 1);
$$;

create function public.search_document_contents_fts(
    search_query    text,
    match_count     int default 10,
    match_category  text default null
)
returns table (
    content_id      uuid,
    document_id     uuid,
    page_number     int,
    section_title   text,
    section_path    text,
    content         text,
    chunk_index     int,
    document_title  text,
    source_url      text,
    file_path       text,
    category        text,
    source_type     text,
    version         int,
    published_at    timestamptz,
    last_verified_at timestamptz,
    rank            double precision
)
language sql
stable
as $$
    select
        dc.id,
        dc.document_id,
        dc.page_number,
        dc.section_title,
        dc.section_path,
        dc.content,
        dc.chunk_index,
        d.title,
        d.source_url,
        d.file_path,
        d.category,
        d.source_type,
        d.version,
        d.published_at,
        d.last_verified_at,
        ts_rank(dc.search_vector, websearch_to_tsquery('simple', search_query)) as rank
    from public.document_contents dc
    join public.documents d on d.id = dc.document_id
    where dc.search_vector @@ websearch_to_tsquery('simple', search_query)
      and d.status = 'approved'
      and d.is_current = true
      and (match_category is null or d.category = match_category)
    order by rank desc
    limit greatest(match_count, 1);
$$;
