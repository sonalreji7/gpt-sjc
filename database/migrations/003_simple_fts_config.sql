-- GPT-Sjc — Migration 003: language-agnostic FTS query config (M6)
--
-- Migration 001 indexes search_vector with to_tsvector('simple', content)
-- (language-agnostic: tokens as-is, incl. Malayalam script), but migration
-- 002's RPC queried with websearch_to_tsquery('english', ...) — English
-- stemming/parsers on 'simple'-indexed tokens weakens Malayalam-script and
-- Manglish keyword recall. Query side now uses 'simple' to match the index.
--
-- Rollback: re-create search_document_contents_fts with
--           websearch_to_tsquery('english', search_query) (see 002).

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
    content         text,
    chunk_index     int,
    document_title  text,
    source_url      text,
    file_path       text,
    category        text,
    published_at    timestamptz,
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
        dc.content,
        dc.chunk_index,
        d.title,
        d.source_url,
        d.file_path,
        d.category,
        d.published_at,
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
