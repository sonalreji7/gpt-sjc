# Milestone M6: Multilingual Support and Evaluation

**Status**: ✅ Complete (live-verified against hosted Supabase + Gemini)

## Objectives
1. Preserve the user's language (English / Malayalam script / Manglish) end-to-end
2. Measure retrieval + abstention quality systematically (en/ml/manglish), not spot-wise
3. Calibrate an evidence-based abstention floor from evaluation data
4. Fix keyword-lane language mismatch (FTS query config)

## Deliverables
- `apps/api/app/services/language.py` — offline, dependency-free detection: Malayalam-script range → `ml`; Manglish via high-signal Latin-script function-word tokens (≥2 hits, or strong token) → `manglish`; else `en`. Per-language reply instruction strings.
- `apps/api/app/services/answer.py` — detected language surfaced on `AnswerResult.language` and injected into the user prompt as an explicit reply-language instruction (M5 rule 5 kept; detection overrides model guess). New `min_semantic_score` floor: drops scored evidence below the floor (keyword-only hits always pass — embedding outages must not silence FTS); empty evidence → abstain.
- `apps/api/app/core/config.py` + `.env.example` — `MIN_SEMANTIC_SCORE` (default **0.60**, calibrated below).
- `apps/api/app/api/ask.py` — `language` field on `AskResponse`; floor wired from settings.
- `database/migrations/003_simple_fts_config.sql` — `search_document_contents_fts` now queries with `websearch_to_tsquery('simple', …)` to match migration 001's `to_tsvector('simple', …)` index (English stemming on simple-indexed tokens weakened Malayalam/Manglish keyword recall). **User action: apply in Supabase SQL Editor.** Code degrades gracefully until applied (RPC failures → keyword lane empty, semantic lane unaffected).
- `evaluation/datasets/multilingual_qa.json` — 9 cases over the seeded fixture corpus (en ×4, ml ×3, manglish ×2; 6 answerable w/ expected page + key facts, 3 unanswerable).
- `evaluation/run_evaluation.py` — seeds fixture via real pipeline, approves, measures language accuracy, recall@k, top-1, abstention correctness, best semantic scores; `--offline` (fakes) and live modes; writes `evaluation/results.json`; archives its test document.

## Tests / Checkups
- `pytest apps/api/tests -q` → **45 passed** (9 new: en/ml/manglish detection, single-token English guard, floor disabled at 0, weak-scored dropped while keyword-only kept, all-scored-floored empties, API `language` field, service-level ml result)
- `ruff check apps/api ingestion evaluation` → clean
- **Live evaluation** (hosted Supabase, Gemini embeddings + `gemini-3.5-flash-lite`), 9 cases:
  - Language detection accuracy: **9/9 (100%)**
  - Recall@5 (answerable): **100%** · Top-1 correct page: **100%**
  - Cross-lingual works: Malayalam-script and Manglish questions retrieve the English pages and answer in-language (e.g. ml-documents → p.2 first, semantic 0.647)
  - Correct non-abstention on answerable: **100%**
  - Unanswerable abstain-or-decline (floor=0 baseline): 2/3 declined in-text (model refuses to invent); 1 answered evasively
  - **Semantic separation**: answerable min best-score **0.636** vs unanswerable max **0.575** → floor **0.60** sits in the gap (conservative: below every answerable case)
- **Floor live check** (after setting 0.60): ml answerable → Malayalam-script answer with `[1]` citations (mark list, transfer certificate, conduct certificate, photographs); en + ml unanswerable → clean abstention, never reaches the LLM. Corpus archived clean.

## Acceptance Criteria
- [x] User language detected and preserved; answers reply in that language (verified live in Malayalam script)
- [x] Systematic multilingual evaluation exists and is runnable (offline + live)
- [x] Abstention floor calibrated from data (0.60), configurable without code changes
- [x] Keyword FTS query config aligned with index (`simple`) via migration 003
- [x] No invented facts in eval corpus — cases use only seeded fixture documents

## Known Limitations
- Evaluation corpus is the 2-page fixture, not real college documents — metrics prove the *mechanism*; re-run against the real approved corpus when real documents are ingested (admin review, M8). Threshold may need re-calibration then.
- Manglish detection is a heuristic token list; unseen phrasings fall back to English (safe default, model instruction still says "same language as the question").
- Floor applies to semantic scores only; keyword-only evidence bypasses it by design.
- Migration 003 must be applied by the user in the Supabase SQL Editor (no direct-to-production DDL from code, per CLAUDE.md).

---
*M6 checkpoint. Next: M7 Next.js frontend.*
