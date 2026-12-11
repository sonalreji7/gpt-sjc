# Milestone M10: Deployment

**Status**: ⚠️ Artifacts complete & locally verified — cloud provisioning pending owner accounts (see User Steps)

## Objectives
1. ₹0-friendly production topology: Vercel frontend + containerized FastAPI
2. Env-only configuration (no secrets in images/git), fail-closed production auth
3. A runbook that makes deploy day a checklist

## Deliverables
- `apps/api/Dockerfile` — multi-stage (`python:3.12-slim`), non-root user, deps installed in builder stage, app + shared `ingestion` package copied (API imports `ingestion.*`), `HEALTHCHECK` on `/health`, uvicorn CMD (1 worker: ingestion is synchronous CPU work).
- `apps/web/vercel.json` — Next.js framework pin, region `bom1`.
- `docs/deployment.md` — full runbook: Supabase one-time setup (migrations 001–003 in order, private bucket, admin user, sign-ups off), backend container build/run + production env list, Vercel root-dir/env steps, post-deploy verification checklist, rollback (Vercel instant rollback, previous image, migration rollback notes).

## Tests / Checkups
- `vercel.json` parses as valid JSON ✅
- **Container-layout simulation** (same `/app` layout + `PYTHONPATH` + CMD the Dockerfile uses, since this machine's Docker socket is group-restricted for the current user): booted uvicorn → `GET /health` ok (`supabase_configured: true`, gemini) and `POST /api/ask` returned a grounded, cited answer ✅ — image build itself is a deploy-day step.
- Frontend `next build` clean (M7/M8); backend 57 tests pass.

## Acceptance Criteria
- [x] Backend deployable as a single container with env-only config
- [x] Frontend deployable via Vercel root-dir `apps/web` with public env only
- [x] Runbook covers DB → backend → frontend → verification → rollback
- [x] Production fail-closed behavior documented (no admin credential ⇒ 503)

## User Steps (account actions only you can do)
1. **Apply migration 003** in Supabase SQL Editor (`database/migrations/003_simple_fts_config.sql`) — M6 carry-over.
2. **Create the admin user**: Supabase → Authentication → Users → Add user; disable public sign-ups.
3. **Deploy**: Vercel import (root `apps/web`) + container host for the API (Render/Fly/VPS) per `docs/deployment.md`; set env per runbook; point `NEXT_PUBLIC_API_URL` at the API and `CORS_ORIGINS` at the web domain.
4./serverlocally today: Docker group access (`sudo usermod -aG docker $USER`) lets you `docker build` the image yourself.

## Known Limitations
- Not yet deployed to a public URL (needs owner accounts/payment-method-free tiers).
- No autoscaling/queue: single-worker container; crawl is operator-run CLI.
- Rate limiting + security hardening before public launch = M11 (next).

---
*M10 checkpoint (artifacts). Next: M11 hardening, then M12 handover.*
