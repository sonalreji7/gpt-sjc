# GPT-Sjc Deployment Runbook — live testing (Vercel + container host)

> **Status**: deployment artifacts ready; actual cloud provisioning needs
> the project owner's accounts (Vercel / container host / Supabase). This
> runbook is written so deploy day is a checklist, not archaeology.
> Target stays **₹0** wherever practical without compromising security.
> GPT-Sjc is an **independent student prototype, not an official college
> service** — keep that disclaimer visible on the deployed site.

Verified against the code: `apps/api/app/core/config.py` (env names),
`apps/api/Dockerfile` (port 8000, `/health`, `--workers 1`),
`apps/web/src/lib/api.ts` + `adminApi.ts` (`NEXT_PUBLIC_API_URL`),
`apps/api/app/api/documents.py` + `ask.py` (routes below). Full env table:
[`../README.md`](../README.md#-environment-variables-appsapi-env--from-envexample-matches-appsapiappcoreconfigpy)
and [`../.env.example`](../.env.example) (repo root; matches `config.py` exactly — 33 vars).

## Architecture at deploy

```
Browser
  └─ Vercel (Next.js, apps/web)          NEXT_PUBLIC_API_URL → API origin
       └─ FastAPI container (apps/api)   env-only config (secrets server-side)
            ├─ Supabase PostgreSQL+pgvector (migrations 001–005 applied, in order)
            ├─ Supabase Storage (private `documents` bucket)
            ├─ Supabase Auth (admin users) and/or ADMIN_API_TOKEN
            ├─ Crawler / live-check (operator-invoked; disabled until CRAWL_ALLOWED_HOSTS set)
            └─ Gemini API (embeddings + generation, server-side key only)
```

## 1. Database (Supabase) — one-time

1. Create/confirm the Supabase project; note URL + anon (publishable) key +
   service-role key (service-role is **server-side only**, never in frontend/git).
2. Apply migrations **in this exact order** in the SQL Editor (each file is
   additive/idempotent; take a backup/snapshot first):
   1. `database/migrations/001_initial_schema.sql` — schema, pgvector, RLS
   2. `database/migrations/002_retrieval_functions.sql` — retrieval RPCs
   3. `database/migrations/003_simple_fts_config.sql` — `'simple'` FTS config
   4. `database/migrations/004_versioning_and_checks.sql` — **required before
      005**: `supersedes_id`/`superseded_by_id` version chain, `department`,
      `last_checked_at`/`last_verified_at`/`last_modified_at`,
      `document_contents.section_path`, new job types (`html_parse`, `live_check`)
   5. `database/migrations/005_retrieval_enrichment.sql` — recreates the two
      retrieval RPCs returning `section_path`, `published_at`,
      `last_verified_at`, `version`, `source_type` for citations/freshness
      (rollback: re-run 002 then 003).
   Skipping 004/005 breaks versioning/HTML/live-check and citation enrichment.
3. Create the private Storage bucket **`documents`** (Storage → New bucket;
   **private**, not public). The API also tries to create it on startup
   (`SupabaseStorage._ensure_bucket`) but create it explicitly so failures are
   visible before first upload. See `docs/architecture/supabase-schema.md`.
4. Authentication → Users → Add the admin user (email/password). Keep public
   sign-ups **disabled**. Alternatively/also set a long random
   `ADMIN_API_TOKEN` on the API and use the "Local dev token" sign-in on
   `/admin` (CLI/server-to-server). Either credential is verified server-side;
   in production with **neither** configured, admin routes return **503**.
5. Copy [`../.env.example`](../.env.example) to `apps/api/.env` (never commit)
   and fill real values. From repo root run
   `.venv/bin/python scripts/verify_live_supabase.py` to confirm table access
   with the service key (it loads `apps/api/.env`; needs `python-dotenv`,
   present in the dev venv via `supabase` deps — `pip install python-dotenv`
   if your venv lacks it).

## 2. Backend (FastAPI container)

Build/run anywhere containers run (Render, Fly.io, a VPS, local Docker).
**Build from the repo root** (the Dockerfile copies `apps/api/pyproject.toml`,
`apps/api/app`, and the shared `ingestion/` package):

```bash
docker build -f apps/api/Dockerfile -t gpt-sjc-api .   # from repo root!
docker run --env-file apps/api/.env -p 8000:8000 gpt-sjc-api
curl http://localhost:8000/health
# {"status":"ok","app_env":"production","supabase_configured":true,
#  "storage_backend":"supabase","embedding_provider":"gemini"}
```

Verified Dockerfile facts (`apps/api/Dockerfile`): python:3.12-slim ×2 stages,
non-root `gptsjc`, `EXPOSE 8000`, `HEALTHCHECK` → `GET http://127.0.0.1:8000/health`,
CMD `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1`.
On a container host, route external HTTPS to container port **8000** and set
the env vars below in the host's secret store (**never** in git). There is no
`--port $PORT` shim — if your host injects a different port, you must either
map it to 8000 or rebuild with that port in the CMD.

Production env (full list/defaults in README + `.env.example`):
`APP_ENV=production`, `LOG_LEVEL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
`SUPABASE_SERVICE_ROLE_KEY`, `STORAGE_BACKEND=supabase`,
`ADMIN_API_TOKEN` (long random; **or** rely solely on a Supabase admin user JWT),
`AI_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`,
`EMBEDDING_PROVIDER=gemini`, `GEMINI_EMBEDDING_MODEL=gemini-embedding-001`,
`EMBEDDING_DIM=1024`, `MIN_SEMANTIC_SCORE=0.60`,
`RATE_LIMIT_ASK_PER_MINUTE=30`, `RATE_LIMIT_ASK_BURST=30`,
`RATE_LIMIT_UPLOAD_PER_MINUTE=10`, `RATE_LIMIT_UPLOAD_BURST=10`,
`MAX_UPLOAD_BYTES=26214400`,
`CORS_ORIGINS=https://<web-domain>` (exact Vercel origin, comma-separated —
this is the browser origin the API accepts; wrong value ⇒ CORS failures).
Repository selection note: Supabase DB is used iff `SUPABASE_URL` +
`SUPABASE_SERVICE_ROLE_KEY` are both set; `STORAGE_BACKEND=supabase`
additionally *requires* both or startup raises.

Crawler / live-check env — **⚠️ confirm the college's official domain with
the institution first; never guess a domain.** Leaving
`CRAWL_ALLOWED_HOSTS` empty is the safe default (crawler refuses to run,
live-check is a no-op). When (and only when) confirmed:
`CRAWL_ALLOWED_HOSTS=<official-domain>[,<more>]`, `CRAWL_SEEDS=`,
`CRAWL_PATH_PREFIXES=/`, `CRAWL_MAX_PAGES=200`, `CRAWL_MAX_DEPTH=3`,
`CRAWL_DELAY_SECONDS=1.0`, `CRAWL_TIMEOUT_SECONDS=30`, `CRAWL_RETRIES=2`,
`CRAWL_USE_SITEMAP=true`, `CRAWL_INGEST_HTML=true`, and only then optionally
`LIVE_CHECK_ENABLED=true` with `LIVE_CHECK_MAX_AGE_SECONDS=3600`
(live-check does nothing unless the allowlist is also set — see
`apps/api/app/api/deps.py:get_live_checker`).

Notes:
- `--workers 1`: ingestion is synchronous CPU work (PyMuPDF + embeddings);
  scale by replicas, not workers, until a worker queue exists.
- In production with neither `ADMIN_API_TOKEN` nor Supabase configured,
  admin routes return **503** (fail-closed).
- Local run without Docker: `uv venv --python 3.12 .venv` + deps (see
  `run/pull_and_install.sh`), then `bash run/run_api.sh` (API :8000) —
  or directly from `apps/api`:
  `PYTHONPATH=<repo-root>:<repo-root>/apps/api ../../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.
  Settings load `apps/api/.env` (cwd-relative), so run from `apps/api`.

## 3. Frontend (Vercel)

1. Import the repo; set **Root Directory = `apps/web`** (framework preset:
   Next.js; `apps/web/vercel.json` already pins region `bom1` — Mumbai —
   for latency to Kerala, and `"framework": "nextjs"`).
2. Environment (public values only — exact names used in
   `apps/web/src/lib/api.ts` + `adminApi.ts`; there is **no**
   `NEXT_PUBLIC_API_BASE_URL`):
   `NEXT_PUBLIC_API_URL=https://<api-host>` (no trailing slash; default
   `http://localhost:8000` locally),
   `NEXT_PUBLIC_SUPABASE_URL=https://<project-ref>.supabase.co`,
   `NEXT_PUBLIC_SUPABASE_ANON_KEY=<anon/publishable key>`.
   Never put `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY`, or
   `ADMIN_API_TOKEN` here — `NEXT_PUBLIC_*` ships to the browser.
3. Redeploy after changing env vars (Next.js inlines them at build time).
4. Deploy; verify `/` (chat) and `/admin` (sign-in) load.
5. Set the API's `CORS_ORIGINS` to the final Vercel origin and restart the
   API container if you changed it.

## 4. Post-deploy smoke tests (run in order)

```bash
API=https://<api-host>          # no trailing slash
WEB=https://<web-domain>
TOKEN=<ADMIN_API_TOKEN>          # or the Supabase admin user's access token

# 1) Health — expect status ok, supabase_configured true, production env
curl -s $API/health

# 2) Admin gate is fail-closed — expect 401 (credential configured but none/wrong sent)
curl -s -o /dev/null -w '%{http_code}\n' -X POST $API/api/documents        # 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST $API/api/documents \
  -H "Authorization: Bearer wrong" -F file=@/dev/null                       # 401

# 3) Ask on (near-)empty corpus — expect abstained:true, no invented facts
curl -s -X POST $API/api/ask -H 'Content-Type: application/json' \
  -d '{"question":"What is the last date for exam registration?"}'

# 4) Upload a small real text PDF — expect 201, status "pending" (invisible to students)
curl -s -X POST $API/api/documents -H "Authorization: Bearer $TOKEN" \
  -F file=@notice.pdf -F title="Smoke notice" -F category=notices
#    note the returned id; preview chunks:
curl -s $API/api/documents/<id>/chunks -H "Authorization: Bearer $TOKEN"

# 5) Approve — only now searchable/citable
curl -s -X POST $API/api/documents/<id>/review \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"action":"approve"}'
#    supersede/retry later: {"action":"supersede","supersedes_id":"<old-id>"}
#    and POST /api/documents/<id>/retry (re-ingests as fresh pending version)

# 6) Ask again (en + ml/manglish) — expect answer with [n] citations
#    (title, page/section, source_url) in the question's language
curl -s -X POST $API/api/ask -H 'Content-Type: application/json' \
  -d '{"question":"<fact from notice.pdf>"}'

# 7) Crawler rehearsal (only after CRAWL_ALLOWED_HOSTS confirmed — §2):
#    from repo root:  .venv/bin/python scripts/run_crawl.py --dry-run
#    expect: allowlist/seeds printed, no ingestion; without it: exit 2.
#    Live-check smoke: with LIVE_CHECK_ENABLED=true + allowlist set, ask a
#    time-sensitive question against an approved URL-backed doc and check
#    `live_check_status` (verified_unchanged | changed | unavailable) in the
#    /api/ask response; changed content lands as a NEW pending version.
```

- [ ] `GET /health` returns ok with `supabase_configured: true`
- [ ] Student chat abstains on empty corpus; after approval answers with citations (en + ml)
- [ ] Admin upload → pending → preview → approve works (Supabase user JWT or `ADMIN_API_TOKEN`)
- [ ] `POST /api/documents` without/with wrong credential → 401
- [ ] No secrets in browser bundles (view-source / DevTools network: only `NEXT_PUBLIC_*` present)
- [ ] Offline suite green on the deployed commit: `bash run/verify.sh` (100 tests · Ruff · migration checker · ESLint · tsc)
- [ ] Release record: note deploy date + commit SHA in your changelog / release notes

## Rollback

- Frontend: Vercel instant rollback to previous deployment.
- Backend: redeploy previous container image/commit.
- Database: migration headers carry rollback notes (004 drops its columns/
  constraints/indexes; 005 rollback = re-run 002 then 003; 002/003 have drop
  statements). 001 is additive-only at prototype stage — take a Supabase
  backup/snapshot **before** applying any new migration.

## Known constraints

- Vercel Python/serverless runtime is **not** used for the API (PyMuPDF +
  synchronous ingestion exceed serverless limits); the API runs as a
  container. Frontend-only on Vercel is deliberate (Decision 001).
- Crawl scheduling is operator-invoked (`scripts/run_crawl.py`, run from the
  repo root on a host with `apps/api/.env`); a cron/queue can wrap it later
  without code changes. Crawled/changed content lands `pending` — an admin
  must approve/supersede it before students can see it.
- Rate limiting is in-process per client (`RATE_LIMIT_*`): correct for the
  single-worker (`--workers 1`) container; a shared store is needed if you
  scale to replicas.
- Live-check is bounded (≤3 checks/ask, freshness-gated) and **off by
  default**; enable only with a confirmed allowlist.
