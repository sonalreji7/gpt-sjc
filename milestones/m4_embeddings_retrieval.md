# Milestone M4: Embeddings and Retrieval

**Status**: ✅ Complete (live-verified against hosted Supabase + Gemini)

## Objectives
1. Generate real embeddings for every ingested chunk
2. Hybrid retrieval: pgvector semantic + Postgres FTS keyword, fused
3. Only approved+current knowledge is searchable (defence in depth)
4. Preserve full citation material on every hit (title, source, page)

## Deliverables
- `database/migrations/002_retrieval_functions.sql`
  - `match_document_contents(query_embedding, match_count, match_category)` — cosine via `<=>`, approved+current filter, category filter
  - `search_document_contents_fts(search_query, match_count, match_category)` — `websearch_to_tsquery` + `ts_rank`, same filters
- `ingestion/embeddings/provider.py` — `Fake` / `Gemini` (batchEmbedContents, dim=1024) / `Local` (sentence-transformers e5-large) providers behind one protocol
- `apps/api/app/services/ingestion.py` — embeds all chunks at ingest; provider failure aborts loudly (no silently unembedded chunks); audit records provider name
- `apps/api/app/services/retrieval.py` — `RetrievalService.search()`: embed query → semantic + keyword lanes (2×top_k each) → Reciprocal Rank Fusion (k=60) → approved+current re-check → top_k. Embedding failure degrades to keyword-only with a warning, never an error.
- `apps/api/app/db/models.py` — `RetrievedChunk` (citation-ready) + pgvector string→list coercion for PostgREST round-trips
- `apps/api/app/db/repositories.py` — `search_similar` / `search_keyword` on both implementations (Supabase RPCs; in-memory cosine + token-overlap for tests)
- `apps/api/app/api/search.py` — `GET /api/search?q=&top_k=&category=` returning cited hits
- `apps/api/app/api/deps.py` — cached embedding-provider dependency

## Tests / Checkups
- `pytest apps/api/tests -q` → **30 passed** (5 new retrieval tests: pending=0 hits, approved hits carry page citations, category filter, direct service fusion ordering, empty query)
- `ruff check apps/api ingestion` → clean
- **Live verification** (hosted Supabase `fwxgbkwwzplslopdotpq`, Gemini `gemini-embedding-001`, `gemini-2.5-flash`):
  - Keys verified after fixing doubled `https://` in `SUPABASE_URL`; all 4 tables + repository CRUD OK
  - Ingest 2-page fixture → 2 chunks, embeddings 2/2 dim=1024 stored
  - Migration 001 applied earlier; **migration 002 applied by user** → both RPCs live
  - Q "What documents are required at admission?" → p.2 hit first (semantic 0.65 + keyword 0.78, fused), then p.1 (semantic 0.59)
  - Test doc archived after verification (corpus left clean)
- Bugs found & fixed during live runs: `maybe_single()` returns `None` on no-row (3 sites); pgvector serializes as string on read-back; `add_contents` returns validated inputs; string-vs-enum status guard in retrieval.

## Acceptance Criteria
- [x] Every chunk embedded at ingest via provider seam (Gemini live; local/fake swappable)
- [x] Hybrid search returns ranked, fused hits with page citations
- [x] Pending documents return zero hits (RLS + RPC filter + service re-check)
- [x] Category filtering works on both lanes
- [x] Retrieval degrades gracefully when embedding provider is down (keyword lane still answers)
- [x] No secrets in code/frontend; embedding provider is server-side only

## Known Limitations
- No pgvector ANN index yet (exact scan) — fine at prototype corpus size; add HNSW per `database/seed/maintenance.sql` when corpus grows (M10 tuning).
- FTS config is `english`; Malayalam script text gets weak keyword scores — semantic lane carries multilingual queries; revisit with `simple`/custom config if Malayalam keyword recall matters (M6 evaluation).
- RRF fusion weights are fixed (k=60); thresholds for M5 abstention not yet tuned — set from evaluation data in M6.
- Cross-lingual quality (Malayalam/Manglish queries vs English docs) validated only spot-wise; systematic eval is M6.

---
*M4 checkpoint. Next: M5 RAG and answer generation.*
