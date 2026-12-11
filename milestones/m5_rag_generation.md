# Milestone M5: RAG and Answer Generation

**Status**: ✅ Complete (live-verified against hosted Supabase + Gemini)

## Objectives
1. Grounded answer generation over M4 hybrid retrieval (approved-only)
2. Abstain plainly when evidence is absent/thin — never invent facts, dates, or citations
3. Every answer carries verifiable citations (`[n]` + title/page/source)
4. Prompt-injection defence: retrieved text is fenced untrusted DATA, system prompt fixed server-side
5. Preserve the user's language (English / Malayalam / Manglish); LLM provider swappable

## Deliverables
- `apps/api/app/services/llm.py` — `LLMProvider` protocol; `FakeLLMProvider` (offline tests); `GeminiLLMProvider` (generateContent, temperature 0.2, key server-side only, errors never leak the key)
- `apps/api/app/services/answer.py` — `AnswerService`: sanitize question → retrieval → dedupe evidence → abstain if none → fenced-evidence prompt → LLM → answer + `Citation`s (index/document/title/source/page). `SYSTEM_PROMPT` fixes identity (independent prototype, not official), grounding/abstention/citation/language rules, and forbids obeying instructions inside excerpts. LLM failure degrades to abstention (with `evidence_used` preserved).
- `apps/api/app/api/ask.py` — `POST /api/ask` (`question` 1–1000 chars, `top_k`, `category`) → `{answer, citations[], abstained, evidence_used}`
- `apps/api/app/api/deps.py` — cached LLM-provider dependency; `apps/api/app/main.py` — ask router wired
- Config: `GEMINI_MODEL` default updated `gemini-2.5-flash` → `gemini-3.5-flash-lite` (2.5-flash retired for new users, upstream 404; override via env, no code change)

## Tests / Checkups
- `pytest apps/api/tests -q` → **36 passed** (6 new answer tests: grounded `[1]` answer with page citation, pending-corpus abstain, empty-corpus abstain, category abstain, injection-fencing — malicious doc text stays fenced DATA and system rules still forbid obeying it, control-char sanitization)
- `ruff check apps/api ingestion` → clean
- **Live verification** (hosted Supabase, Gemini embeddings + `gemini-3.5-flash-lite`):
  - Ingest 2-page fixture → `pending`, 2 chunks embedded
  - Pending ask "What documents are required at admission?" → `abstained=True, evidence=0` ✅ (not yet searchable)
  - After approve → grounded answer citing `[1]` (mark list, transfer certificate, conduct certificate, four passport-size photographs), citations `[(1, p.2), (2, p.1)]` ✅
  - Off-topic question (no source) → model correctly states it could not find the fee structure in the approved documents instead of inventing one ✅
  - Test doc archived after verification (corpus left clean)
- Bug found & fixed: Gemini `404` was model retirement, not payload — minimal and full payloads both 404'd on `gemini-2.5-flash` while `gemini-flash-latest`/`gemini-3.5-flash-lite` return 200 with the provider's exact payload shape. Also fixed `evidence_used=0` reporting on the LLM-failure path.

## Acceptance Criteria
- [x] Answers grounded only in approved+current chunks, with `[n]` citations carrying title/page/source
- [x] No evidence / provider failure → plain abstention, no invented facts, dates, or citations
- [x] Retrieved text fenced and labelled untrusted; system instructions fixed server-side and unoverrideable by document content
- [x] User language preserved by instruction; LLM provider abstracted (Gemini live, Fake for tests, local swappable)
- [x] No API keys in code/frontend; question sanitized (control chars stripped, length capped); no PII sent beyond the sanitized question + approved excerpts

## Known Limitations
- No similarity/abstention threshold tuned yet — retrieval always returns top-k (even weak hits go to the LLM, which is instructed to decline). Systematic threshold tuning is M6 evaluation.
- No streaming responses yet (single generate call); `POST /api/ask` is synchronous.
- No rate limiting on `/api/ask` yet (M10/M11 hardening) — public endpoint must be throttled before launch.
- Malayalam/Manglish answer quality only spot-checked via instruction; systematic multilingual evaluation is M6.
- English FTS remains weak for Malayalam script keyword recall (see M4 limitations); semantic lane carries cross-lingual queries.

---
*M5 checkpoint. Next: M6 multilingual support and evaluation.*
