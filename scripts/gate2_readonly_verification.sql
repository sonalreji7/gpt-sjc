-- GPT-SJC Gate 2 - READ ONLY production schema verification
-- Paste into Supabase SQL Editor for the existing production project and Run.
-- Expected G2-1 result: zero rows (no supabase_migrations schema).

-- G2-1 Migration-history presence only
select table_schema, table_name
from information_schema.tables
where table_schema = 'supabase_migrations'
order by table_name;

-- G2-2 Columns
select table_name, column_name, data_type, udt_name,
       is_nullable, column_default, is_generated, generation_expression
from information_schema.columns
where table_schema = 'public'
  and table_name in ('documents', 'document_contents', 'audit_logs', 'ingestion_jobs', 'answer_feedback')
order by table_name, ordinal_position;

-- G2-3 Generated search_vector expression
select c.relname as table_name,
       a.attname as column_name,
       pg_get_expr(ad.adbin, ad.adrelid) as generation_expression
from pg_attribute a
join pg_class c on c.oid = a.attrelid
join pg_namespace n on n.oid = c.relnamespace
left join pg_attrdef ad on ad.adrelid = a.attrelid and ad.adnum = a.attnum
where n.nspname = 'public'
  and c.relname = 'document_contents'
  and a.attname = 'search_vector';

-- G2-3b Indexes on document_contents
select indexname, indexdef
from pg_indexes
where schemaname = 'public'
  and tablename = 'document_contents'
order by indexname;

-- G2-4 Retrieval RPC identities
select p.proname,
       pg_get_function_identity_arguments(p.oid) as args,
       pg_get_function_result(p.oid) as returns_table
from pg_proc p
join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public'
  and p.proname in ('match_document_contents', 'search_document_contents_fts')
order by p.proname;

-- G2-4b Retrieval RPC full definitions
select p.proname, pg_get_functiondef(p.oid) as full_definition
from pg_proc p
join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public'
  and p.proname in ('match_document_contents', 'search_document_contents_fts')
order by p.proname;

-- G2-5 RLS enabled per table
select c.relname as table_name, c.relrowsecurity as rls_enabled
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname in ('documents', 'document_contents', 'audit_logs', 'ingestion_jobs', 'answer_feedback')
order by c.relname;

-- G2-5b RLS policies
select schemaname, tablename, policyname, permissive, roles, cmd, qual, with_check
from pg_policies
where schemaname = 'public'
order by tablename, policyname;

-- G2-6 All public indexes
select tablename, indexname, indexdef
from pg_indexes
where schemaname = 'public'
order by tablename, indexname;

-- G2-6b Constraints and foreign keys
select conname, conrelid::regclass as table_name, contype,
       pg_get_constraintdef(oid) as definition
from pg_constraint
where connamespace = 'public'::regnamespace
order by table_name, conname;

-- G2-7 Embedding dimension
select a.attname as column_name, format_type(a.atttypid, a.atttypmod) as type_with_dim
from pg_attribute a
join pg_class c on c.oid = a.attrelid
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public'
  and c.relname = 'document_contents'
  and a.attname = 'embedding';

-- G2-8 Document census
select count(*) as total_documents,
       count(*) filter (where status = 'pending') as pending,
       count(*) filter (where status = 'approved' and is_current) as approved_current,
       count(*) filter (where status = 'approved' and not is_current) as approved_superseded,
       count(*) filter (where status = 'rejected') as rejected,
       count(*) filter (where status = 'archived') as archived,
       count(distinct content_hash) filter (where content_hash is not null) as distinct_content_hashes,
       count(*) filter (where source_type = 'crawl') as crawl_docs,
       count(*) filter (where source_type = 'upload') as upload_docs
from public.documents;

-- G2-8b Chunk and embedding census
select count(*) as total_chunks,
       count(*) filter (where embedding is not null) as chunks_with_embedding,
       count(distinct document_id) as documents_with_chunks
from public.document_contents;

-- G2-8c Approved current documents with zero chunks
select d.id, d.title, d.status
from public.documents d
where d.status = 'approved' and d.is_current
  and not exists (select 1 from public.document_contents dc where dc.document_id = d.id);

-- G2-9 Embedding cohort classification from metadata only
select coalesce(metadata->>'embedding_provider', '(no stamp)') as provider_stamp,
       coalesce(metadata->>'embedding_model', '(no stamp)') as model_stamp,
       (metadata ? 'embedding_input_hash') as has_input_hash,
       (metadata ? 'embedding_dim') as has_dim_stamp,
       count(*) as chunks
from public.document_contents
where embedding is not null
group by 1, 2, 3, 4
order by chunks desc;

-- G2-9b Documents whose embedded chunks have multiple provider stamps
select document_id,
       count(distinct coalesce(metadata->>'embedding_provider', '(none)')) as provider_variants,
       count(*) as chunks
from public.document_contents
where embedding is not null
group by document_id
having count(distinct coalesce(metadata->>'embedding_provider', '(none)')) > 1
order by chunks desc
limit 50;

-- G2-10 Stored search_vector samples
select left(search_vector::text, 200) as stored_search_vector_head
from public.document_contents
where search_vector is not null
limit 3;

-- G2-10b Simple config probe
select to_tsvector('simple', 'Admission documents required examination') as simple_config_probe;

-- G2-10c English config probe
select to_tsvector('english', 'Admission documents required examination') as english_config_probe;

-- G2-10d Non-ASCII chunk share (UTF-8 byte length differs from character length)
select count(*) filter (where octet_length(content) <> char_length(content)) as chunks_with_non_ascii,
       count(*) as total_chunks
from public.document_contents;
