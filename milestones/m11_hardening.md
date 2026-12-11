# Milestone M11: Security Hardening

**Status**: ✅ Complete (live-verified)

## Objectives
1. Rate-limit public endpoints (protect free-tier provider quotas + abuse)
2. Security headers on every API response
3. Audit trail for administrative review decisions with verified actor identity

## Deliverables
- `apps/api/app/core/security.py`
  - `TokenBucketLimiter` — in-memory per-client buckets with refill; independent keys.
  - `RateLimitMiddleware` — `POST /api/ask` (30/min, burst 30) and `POST /api/documents` (10/min, burst 10) by default; client key from `X-Forwarded-For` first hop (trusted-proxy deployments) else socket peer; `429` + `Retry-After` on excess. Limits configurable via settings.
  - `SecurityHeadersMiddleware` — `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `Permissions-Policy` (no geo/mic/camera).
- `apps/api/app/core/config.py` + `.env.example` — `RATE_LIMIT_ASK_PER_MINUTE/BURST`, `RATE_LIMIT_UPLOAD_PER_MINUTE/BURST`.
- `apps/api/app/main.py` — both middlewares installed in the factory.
- `apps/api/app/api/documents.py` — review actions now write `AuditLog` rows (`document.approve|reject|archive`) with verified actor kind/label (from M8 `request.state.admin_identity`), new status, and category; audit-write failures log a warning and never break the action.

## Tests / Checkups
- `pytest apps/api/tests -q` → **61 passed** (4 new: headers present on `/health`, bucket refill/key independence, end-to-end 429 after burst=2 with real middleware stack, approve writes audit entry with `new_status=approved` + actor fields)
- `ruff check apps/api ingestion evaluation scripts/run_crawl.py` → clean
- **Live check** (restarted hardened servers): `GET /health` carries `nosniff` / `DENY` / restrictive CSP headers; web `:3000` still 200 ✅

## Acceptance Criteria
- [x] Public ask/upload endpoints throttled per client with 429 + Retry-After
- [x] Security headers on all API responses
- [x] Every admin review decision audited with actor identity
- [x] Limits tunable via env without code changes; defaults generous for a student helpdesk

## Known Limitations
- In-process limiter: correct for the single-worker container (M10); multi-replica deployments should move limits to a shared store (e.g. Redis/Upstash free tier) — noted for scale-out.
- `X-Forwarded-For` trusted only as first hop; ensure the hosting proxy strips client-supplied XFF (standard on Vercel/Render/Fly).
- No WAF/bot protection (Cloudflare free tier is the natural next layer at public launch).

---
*M11 checkpoint. Next: M12 production handover.*
