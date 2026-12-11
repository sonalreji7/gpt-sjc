-- GPT-Sjc — Migration 002: Retrieval RPC functions (M4)
--
-- Adds two Postgres functions used by hybrid retrieval:
--   * match_document_contents  — pgvector cosine similarity over
--     approved+current documents only.
--   * search_document_contents_fts — full-text (tsvector) keyword search
--     over approved+current documents only.
--
-- Both functions hard-filter on documents.status='approved' AND
-- is_current=true, so pending/rejected/archived content can never leak
-- into chatbot answers regardless of caller.
--
-- Rollback: DROP FUNCTION IF EXISTS match_document_contents(vector, int, text);
--           DROP FUNCTION IF EXISTS search_document_contents_fts(text, int, text);

-- ============================================================================
-- Semantic search (pgvector cosine distance)
-- ============================================================================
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
    content         text,
    chunk_index     int,
    document_title  text,
    source_url      text,
    file_path       text,
    category        text,
    published_at    timestamptz,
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
        dc.content,
        dc.chunk_index,
        d.title,
        d.source_url,
        d.file_path,
        d.category,
        d.published_at,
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

-- ============================================================================
-- Keyword search (tsvector / ts_rank)
-- ============================================================================
-- Note: migration 001 generates search_vector with weighted
-- to_tsvector('english', section_title) ^ 'A' || to_tsvector('english', content) ^ 'B'.
-- Queries here use websearch_to_tsquery for natural-language friendly parsing.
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
        ts_rank(dc.search_vector, websearch_to_tsquery('english', search_query)) as rank
    from public.document_contents dc
    join public.documents d on d.id = dc.document_id
    where dc.search_vector @@ websearch_to_tsquery('english', search_query)
      and d.status = 'approved'
      and d.is_current = true
      and (match_category is null or d.category = match_category)
    order by rank desc
    limit greatest(match_count, 1);
$$;
