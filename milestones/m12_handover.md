# Milestone M12: Production Handover

**Status**: ✅ Complete — full sweep verified; remaining items are owner account actions only

## Objectives
1. Verify M1–M11 end-to-end as one system (no milestone drift)
2. Hand over a runnable, documented, safe prototype with clear next steps for the owner

## Final Verification Sweep (this milestone)
- `pytest apps/api/tests -q` → **61 passed**
- `ruff check apps/api ingestion evaluation scripts/run_crawl.py` → **clean**
- `scripts/check_migration.py` → **18/18** schema/RLS invariants
- Web: `eslint` clean (M8), `tsc --noEmit` clean, `next build` clean (M10)
- Live stack (Supabase + Gemini): `GET /health` ok (`supabase_configured: true`),
  web `/` and `/admin` → 200, `POST /api/ask` → grounded cited answer ✅
- Milestone records M1–M11 present; git history linear on `master`, pushed.

## What Was Built (M1→M12)
| # | Capability |
|---|---|
| M1 | Repo, architecture decisions, env skeleton |
| M2 | Supabase schema (001) + RLS + repository/storage seams |
| M3 | PDF ingestion: validate/hash/dedupe → parse (page-preserved) → chunk → pending |
| M4 | Gemini embeddings (1024) + hybrid retrieval (pgvector + FTS, RRF) via migration 002 |
| M5 | Grounded generation: fenced-evidence prompt, abstention, `[n]` citations w/ pages |
| M6 | Language detection (en/ml/manglish), live eval (9/9 detection, 100% recall@k/top1), 0.60 semantic floor, migration 003 |
| M7 | Next.js student chat (mobile-first, accessible, citations visible, abstention distinct) |
| M8 | Admin dashboard: Supabase Auth sign-in, upload → chunk preview → approve/reject/archive; server-verified JWT/token |
| M9 | robots.txt-respecting allowlist crawler → same pending pipeline (disabled by default) |
| M10 | Dockerfile + Vercel config + `docs/deployment.md` runbook |
| M11 | Rate limiting (429), security headers, review audit trail |
| M12 | This handover |

## Owner Steps Remaining (accounts/decisions only you can make)
1. **Apply migration 003** in Supabase SQL Editor (M6 FTS config alignment).
2. **Create Supabase admin user** (Authentication → Users); disable public sign-ups. Until then use the `ADMIN_API_TOKEN` form on `/admin`.
3. **Confirm the official college domain** with the institution → set `CRAWL_ALLOWED_HOSTS`/`CRAWL_SEEDS` → run `scripts/run_crawl.py` → approve documents in `/admin`.
4. **Deploy**: Vercel (root `apps/web`) + API container host per `docs/deployment.md`; set production env; verify checklist in the runbook.

## Operations Handover
- **Local run**: API `uvicorn app.main:app --app-dir apps/api` (needs `.env` in `apps/api/`), web `npm run dev` in `apps/web/` (`NEXT_PUBLIC_API_URL=http://localhost:8000`).
- **Tests**: `.venv/bin/python -m pytest apps/api/tests -q` · lint `ruff check apps/api ingestion evaluation scripts/run_crawl.py` · eval `.venv/bin/python evaluation/run_evaluation.py`.
- **Security invariants** (never regress): service-role key server-side only; only `approved+current` is searchable; retrieved text is untrusted fenced data; abstain over inventing; production admin fail-closed.
- **Provider swaps**: `AI_PROVIDER=fake|gemini`, `EMBEDDING_PROVIDER=fake|gemini|local` (no code changes).

## Known Limitations (accepted for prototype handover)
- Public cloud deploy + crawler activation pending owner steps above.
- In-process rate limiting (single-worker); move to shared store when scaling replicas.
- Synchronous ingestion/answers (no streaming/queue yet).
- Evaluation tuned on fixture corpus; re-run `evaluation/run_evaluation.py` against the real approved corpus and re-calibrate `MIN_SEMANTIC_SCORE` if needed.

---
*M12 complete. GPT-Sjc prototype is handed over: grounded, cited, multilingual, and safe-by-default.*
