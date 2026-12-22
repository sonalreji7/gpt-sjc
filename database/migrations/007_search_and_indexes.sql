-- GPT-SJC — Migration 007: HNSW vector index + dual-config weighted FTS
--
-- Fixes three retrieval bottlenecks identified in audit:
--   1. Adds an HNSW cosine index on document_contents.embedding so semantic
--      search scales smoothly past a few thousand chunks (no full seq scan).
--   2. Adds dual weighted generated tsvectors:
--        * search_vector_en     — stemmed 'english' (title/section A, body B)
--        * search_vector_simple — unstemmed 'simple' (preserves Malayalam,
--                                 Manglish, and exact acronyms like UG/PG/CAP)
--      leaving the legacy `search_vector` column untouched for safety.
--   3. Updates search_document_contents_fts (same return signature as 005!)
--      to match against both vectors plus the parent document title, while
--      hard-filtering to documents.status = 'approved' AND is_current = true.
--
-- All statements are additive/idempotent.
-- Rollback: see comments at bottom.

-- ============================================================================
-- 1. HNSW cosine index for pgvector semantic search
-- ============================================================================
create index if not exists document_contents_embedding_hnsw_idx
    on public.document_contents
    using hnsw (embedding vector_cosine_ops)
    with (m = 16, ef_construction = 64);

-- ============================================================================
-- 2. Dual-config weighted FTS columns + GIN indexes
-- ============================================================================
alter table public.document_contents
    add column if not exists search_vector_en tsvector generated always as (
        setweight(to_tsvector('english', coalesce(section_title, '') || ' ' || coalesce(section_path, '')), 'A')
        || setweight(to_tsvector('english', coalesce(content, '')), 'B')
    ) stored;

alter table public.document_contents
    add column if not exists search_vector_simple tsvector generated always as (
        setweight(to_tsvector('simple', coalesce(section_title, '') || ' ' || coalesce(section_path, '')), 'A')
        || setweight(to_tsvector('simple', coalesce(content, '')), 'B')
    ) stored;

create index if not exists document_contents_search_en_idx
    on public.document_contents using gin (search_vector_en);

create index if not exists document_contents_search_simple_idx
    on public.document_contents using gin (search_vector_simple);

create index if not exists documents_title_search_en_idx
    on public.documents using gin (to_tsvector('english', coalesce(title, '')));

create index if not exists documents_title_search_simple_idx
    on public.documents using gin (to_tsvector('simple', coalesce(title, '')));

-- ============================================================================
-- 3. Dual-config keyword search RPC (exact 005 return signature)
-- ============================================================================
create or replace function public.search_document_contents_fts(
    search_query    text,
    match_count     int default 10,
    match_category  text default null
)
returns table (
    content_id       uuid,
    document_id      uuid,
    page_number      int,
    section_title    text,
    section_path     text,
    content          text,
    chunk_index      int,
    document_title   text,
    source_url       text,
    file_path        text,
    category         text,
    source_type      text,
    version          int,
    published_at     timestamptz,
    last_verified_at timestamptz,
    rank             double precision
)
language sql
stable
as $$
    with q as (
        select
            websearch_to_tsquery('english', search_query) as tsq_en,
            websearch_to_tsquery('simple', search_query)  as tsq_simple
    )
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
        greatest(
            ts_rank(
                setweight(to_tsvector('english', coalesce(d.title, '')), 'A') || dc.search_vector_en,
                q.tsq_en
            ),
            ts_rank(
                setweight(to_tsvector('simple', coalesce(d.title, '')), 'A') || dc.search_vector_simple,
                q.tsq_simple
            )
        ) as rank
    from public.document_contents dc
    join public.documents d on d.id = dc.document_id
    cross join q
    where (
        (setweight(to_tsvector('english', coalesce(d.title, '')), 'A') || dc.search_vector_en) @@ q.tsq_en
        or (setweight(to_tsvector('simple', coalesce(d.title, '')), 'A') || dc.search_vector_simple) @@ q.tsq_simple
    )
      and d.status = 'approved'
      and d.is_current = true
      and (match_category is null or d.category = match_category)
    order by rank desc
    limit greatest(match_count, 1);
$$;

-- Rollback (manual):
--   re-run 005_retrieval_enrichment.sql to restore the previous RPC body;
--   drop index if exists public.document_contents_embedding_hnsw_idx;
--   drop index if exists public.document_contents_search_en_idx;
--   drop index if exists public.document_contents_search_simple_idx;
--   drop index if exists public.documents_title_search_en_idx;
--   drop index if exists public.documents_title_search_simple_idx;
--   alter table public.document_contents drop column if exists search_vector_en;
--   alter table public.document_contents drop column if exists search_vector_simple;
