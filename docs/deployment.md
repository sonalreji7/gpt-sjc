# GPT-Sjc Deployment Runbook (M10)

> **Status**: deployment artifacts ready; actual cloud provisioning needs
> the project owner's accounts (Vercel / container host / Supabase). This
> runbook is written so deploy day is a checklist, not archaeology.
> Target stays **₹0** wherever practical without compromising security.

## Architecture at deploy

```
Browser
  └─ Vercel (Next.js, apps/web)          NEXT_PUBLIC_API_URL → API origin
       └─ FastAPI container (apps/api)   env-only config (secrets server-side)
            ├─ Supabase PostgreSQL+pgvector (migrations 001–003 applied)
            ├─ Supabase Storage (private `documents` bucket)
            ├─ Supabase Auth (admin users, M8)
            └─ Gemini API (embeddings + generation, server-side key only)
```

## 1. Database (Supabase) — one-time

1. Create/confirm the Supabase project; note URL + keys.
2. Apply migrations **in order** in the SQL Editor:
   `database/migrations/001_initial_schema.sql`,
   `002_retrieval_functions.sql`, **`003_simple_fts_config.sql`** (M6 —
   still pending if not yet applied).
3. Create the private Storage bucket `documents` (see
   `docs/architecture/supabase-schema.md`).
4. Authentication → Users → Add the college admin user (email/password).
   Keep public sign-ups **disabled**.
5. Run `scripts/verify_live_supabase.py` (from `apps/api`) to confirm
   table access with the service key.

## 2. Backend (FastAPI container)

Build/run anywhere containers run (Render, Fly.io, a VPS, local Docker):

```bash
docker build -f apps/api/Dockerfile -t gpt-sjc-api .
docker run --env-file apps/api/.env -p 8000:8000 gpt-sjc-api
curl https://<api-host>/health    # {"status":"ok", ...}
```

Production env (set in the host's secret store, **never** in git):
`APP_ENV=production`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
`SUPABASE_SERVICE_ROLE_KEY`, `STORAGE_BACKEND=supabase`,
`ADMIN_API_TOKEN` (long random), `AI_PROVIDER=gemini`,
`GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`,
`EMBEDDING_PROVIDER=gemini`, `MIN_SEMANTIC_SCORE=0.60`,
`CORS_ORIGINS=https://<web-domain>`, `CRAWL_*` (when activating M9).

Notes:
- `--workers 1`: ingestion is synchronous CPU work (PyMuPDF + embeddings);
  scale by replicas, not workers, until the M9 worker queue exists.
- In production with neither `ADMIN_API_TOKEN` nor Supabase configured,
  admin routes return **503** (fail-closed, M8).

## 3. Frontend (Vercel)

1. Import the repo; set **Root Directory = `apps/web`**.
2. Environment (public values only):
   `NEXT_PUBLIC_API_URL=https://<api-host>`,
   `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
3. `apps/web/vercel.json` pins region `bom1` (Mumbai) for latency to Kerala.
4. Deploy; verify `/` (chat) and `/admin` (sign-in) load.

## 4. Post-deploy checklist

- [ ] `GET /health` returns ok with `supabase_configured: true`
- [ ] Student chat abstains on empty corpus; after an admin approves a
      document via `/admin`, chat answers with citations (en + ml)
- [ ] Admin upload → pending → approve flow works with the Supabase user
- [ ] `POST /api/documents` without/with wrong credential → 401
- [ ] No secrets in browser bundles (view-source / DevTools network:
      only `NEXT_PUBLIC_*` values present)
- [ ] Alembic-style record: note deploy date + commit SHA in
      `milestones/m10_deployment.md`

## Rollback

- Frontend: Vercel instant rollback to previous deployment.
- Backend: redeploy previous container image/commit.
- Database: migrations carry rollback notes (002/003 drop statements);
  001 is additive-only at prototype stage — take a Supabase backup
  before applying new migrations.

## Known constraints

- Vercel Python/serverless runtime is **not** used for the API (PyMuPDF +
  synchronous ingestion exceed serverless limits); the API runs as a
  container. Frontend-only on Vercel is deliberate (Decision 001).
- Background crawl scheduling (M9 worker) is operator-invoked
  (`scripts/run_crawl.py`); a cron/queue can wrap it later without
  code changes.
- Rate limiting on public endpoints is M11 hardening — deploy behind
  it before public announcement.
