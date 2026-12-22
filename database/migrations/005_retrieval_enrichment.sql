-- GPT-Sjc — Migration 005: retrieval enrichment for citations & freshness
--
-- Re-creates the two retrieval RPCs (from 002/003) additionally returning:
--   section_path, published_at, last_verified_at, document version,
--   source_type — everything citation integrity needs (§9) without a
--   second round-trip. Filters unchanged: approved + current only.
--
-- Rollback: re-run 002 (then 003) function definitions.
-- Postgres cannot change RETURNS TABLE columns via CREATE OR REPLACE alone,
-- so drop the previous signatures from 002/003 first.
drop function if exists public.match_document_contents(vector(1024), int, text);
drop function if exists public.search_document_contents_fts(text, int, text);

create or replace function public.match_document_contents(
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

create or replace function public.search_document_contents_fts(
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
