# ADR-002 — FTS configuration (M-R0 diagnostics, DRAFT)

> Status: **draft — M-R0 complete; four gates converted to owner actions (see "M-R0 blocker pack" in conversation, 2026-12-12). Decision pending branch/language probes.**
> Context: RAG Reliability Diagnostic + Remediation Plan M-R0.
> Constraints honoured: no code change, no migration, no production write during M-R0.

## Problem

Keyword lane returns 0 rows for natural-language queries while stemmed fragments hit.
Live `search_vector` values are English-stemmed and weighted
(e.g. `'admiss':1B 'requir':22B 'document':1B`, weights A+B present),
while the live query functions (migrations 003/005) use the
`'simple'` configuration (no stemming, no stopword removal).

Repository migrations are mutually inconsistent:

- `001`: column defined as `to_tsvector('simple', content)` (content only).
- `002`: comment + function assume `english` weighted
  `section_title^A || content^B`.
- `003`/`005`: functions query with `'simple'`.

The live column matches **none** of these definitions exactly:
its values carry A/B weights and stems, i.e. it was created
outside the recorded migration chain (or by an unrecorded variant).

## M-R0 evidence captured so far (read-only)

| Item | Finding |
|---|---|
| Local project | `fwxgbkwwzplslopdotpq.supabase.co` (service-role + anon keys present), `app_env=local`, `embedding_provider=gemini` / `gemini-embedding-001`, dim 1024, `llm=gemini-3.5-flash-lite`, `MIN_SEMANTIC_SCORE=0.60`, `storage=supabase` |
| Web env | `apps/web/.env.local`: `NEXT_PUBLIC_SUPABASE_URL` → same project; `NEXT_PUBLIC_API_URL` → `localhost:8000` (no production API origin recorded in repo) |
| Management API | `api.supabase.com/v1/projects/<ref>/database/query` with service-role key → **401** (requires personal access token / OAuth — not available in this environment). Function bodies (`pg_get_functiondef`) therefore **cannot** be captured from here; requires SQL Editor or PAT. |
| PostgREST introspection | RPCs exposed: `match_document_contents(query_embedding, match_count, match_category)`, `search_document_contents_fts(search_query, match_count, match_category)`. Tables: `documents`, `document_contents`, `audit_logs`, `ingestion_jobs`, `answer_feedback`. Signatures match migrations 005. Bodies unverifiable via PostgREST. |
| Live column shape | `search_vector` readable via PostgREST; values stemmed with A/B weights (3365 B-weights, 556 A-weights in first 200 chunk vectors) → weighted `english` construction at index time. |
| Census | 69 documents (44 pending / 13 approved (11 approved+current) / 12 archived); 441 chunks, 440 embedded, 97 searchable; 2 approved+current docs with 0 chunks; 1 approved synthetic fixture (`[M4 live test] Admission notice`, 2 chunks), 9 archived fixtures. |
| Embedding cohorts | Two full censuses attempted (440-chunk; 64-doc stratified). Both exhausted the Gemini embedding free-tier quota (HTTP 429) — the full census is **deferred**, not faked. Pivot sample re-confirmed: approved fixture & archived fixture chunks = bare-content vectors (ctx_cos 0.845, bare_cos 1.0000); earlier sampling showed pending chunks = canonical `title+section_path+content` (ctx_cos ≈ 1.0, bare 0.57–0.65). M-R5 must re-run the census with batching/backoff budgeted. |
| Language/branch test feasibility | Local Docker daemon **denied** (socket permission); no local `initdb`/`postgres` server binaries (psql client 18.7 only); no `supabase` CLI. A safe branch probe therefore requires either a Supabase dashboard branch (needs account access) or a granted local Postgres+pgvector runtime. **Not executed in this pass — remains an open M-R0 gate.** Owner procedure supplied in blocker pack (Gate 3). |
| Ground-truth content for probes | Genuine text verified read-only: Academic Calendar PDF chunks (e.g. "College Reopens S5 UG, S3 UG & S3 PG begin"), Essay Competition chunk, pending `/admission/` course lists, 3 Malayalam-script chunks (photography-day page ×2 dupes, magazine page), 1 Manglish-adjacent chunk (ASAP page). ML corpus is thin — probe expectations set accordingly. |
| Planted canaries (new) | Branch-only canary chunks with known tokens (Malayalam / Manglish / English stems) make probe pass/fail binary — see blocker pack Gate 3. Never inserted into the main project. |

## M-R0 blocker pack (2026-12-12) — owner actions, no code/migration/write

Four gates converted to exact owner steps (full text in conversation):
Gate 1 production-identity checklist (Render env names + Supabase project
ref/hosts, never secret values); Gate 2 read-only SQL pack (column expr,
function bodies via `pg_get_functiondef`, config parsers, indexes,
`supabase_migrations.schema_migrations` history) with safe return path;
Gate 3 benchmark suite on an isolated branch only (canary + genuine
ground truth, `simple` vs `english`-weighted, false-match baselines) with
Supabase-branch and local-docker procedures; Gate 4 deferred, resumable
M-R5 audit design (batch 10, checkpoint file, backoff, quota stop-rules,
zero writes during audit). Revised M-R1 go/no-go checklist included.

## Decision (pending)

Canonical target: index and query with the **same** configuration,
weighted (`section_title^A || content^B`) — candidate `english`,
subject to mandatory branch verification that Malayalam-script and
Manglish tokens retain recall under the chosen configuration
(approval condition 1). If `english` degrades ML/Manglish recall,
fallback is aligned `simple` on both sides **plus** OR-term query
construction. Migration 007/rollback 008 remain drafts until the
branch probes pass.

## Risks / unknowns carried into M-R1

- Production API host + env values unknown (no IaC in repo; web env points
  to localhost). Production project identity vs local project unconfirmed.
- Whether production DB has migrations 003/004/005 applied is unverifiable
  from this environment (needs PAT/SQL Editor).
- Gemini embedding free-tier 429s observed during census → re-embed
  planning (M-R5) must batch/back off.
- Error taxonomy (approval condition 5) not yet implemented — M-R0
  documents the four-way distinction as a requirement for M-R6 logging;
  currently all failures collapse to one abstain message.
