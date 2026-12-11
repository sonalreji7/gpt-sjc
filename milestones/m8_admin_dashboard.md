# Milestone M8: Admin Dashboard and Supabase Auth

**Status**: ✅ Complete (live-verified; Supabase account creation is a user step — see below)

## Objectives
1. Admin sign-in via Supabase Auth (email/password); server-side verification only
2. Dashboard: upload PDFs → preview chunks/pages → approve/reject/archive
3. Only approved+current documents are student-visible/searchable (gate unchanged)
4. No service-role key or admin token ever in frontend code/bundle

## Deliverables
- `apps/api/app/services/auth.py` — `verify_admin()`: accepts `ADMIN_API_TOKEN` (constant-time, server-to-server/CLI) **or** a Supabase user JWT verified server-side via Supabase Auth `get_user` (token never trusted on sight; no JWT-secret handling). `admin_auth_configured()` drives fail-closed 503 in production when nothing is configured; local open mode only when truly unconfigured.
- `apps/api/app/api/deps.py` — `require_admin` reworked on the verifier; verified identity stored on `request.state` for audit trails.
- `apps/web/src/lib/supabase.ts` — browser client with **anon/publishable key only** (`NEXT_PUBLIC_SUPABASE_*`); null-safe when unconfigured.
- `apps/web/src/lib/adminApi.ts` — typed admin client (list/upload/chunks/review/delete) sending the Bearer credential.
- `apps/web/src/app/admin/page.tsx` — `/admin`: Supabase sign-in form + local-dev token form (memory-only, never localStorage); upload form (PDF, title, category) → pending; status-filtered document list; chunk preview with page numbers + embedding flags; Approve (makes searchable) / Reject / Archive / Remove-and-archive actions with confirm.
- `apps/web/src/app/layout.tsx` — Ask/Admin nav; `globals.css` — dashboard styles + header nav.
- `apps/web/.env.example` — `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_ANON_KEY` documented as public-by-design (RLS-protected), service-role key explicitly banned from frontend.

## Tests / Checkups
- `pytest apps/api/tests -q` → **49 passed** (4 new: local-open unconfigured, token accept/reject semantics, stubbed Supabase JWT accepted with admin email identity, bad JWT rejected + configured-detection)
- `ruff check apps/api ingestion evaluation` → clean · `eslint` clean · `tsc --noEmit` clean · `next build` → `/` + `/admin` static OK
- Secret scan (exact-value match): service-role key and `ADMIN_API_TOKEN` absent from `apps/web/src` and from `apps/web/.env.local` (which contains only URL + publishable anon key) ✅
- **Live flow** (API `:8000` Supabase+Gemini, web `:3000`): no-auth upload → **401**; wrong token → **401**; token list OK; upload fixture → `pending`, chunk preview shows p.1/p.2 + embedded ✓; student chat while pending → abstains; approve → Malayalam chat answers in Malayalam script with `[1]` citations `[(1,p.2),(2,p.1)]`; archive → clean ✅

## Acceptance Criteria
- [x] Admin routes require a server-verified credential (401 without/with wrong; fail-closed 503 path in production)
- [x] Dashboard covers upload → pending → chunk/page preview → approve/reject/archive
- [x] Approval is the only path to searchable (pending abstains — verified live)
- [x] No secrets in frontend source, bundle config, or web env (anon key only)
- [x] Existing token-based CLI/server flows keep working

## Known Limitations / User Steps
- **Create the Supabase admin user**: Supabase Dashboard → Authentication → Users → Add user (email + password for the college admin). Until then, use the local `ADMIN_API_TOKEN` form on `/admin` (works today). Sign-ups should stay **disabled** in Supabase Auth settings (admins are provisioned manually) — dashboard has no public sign-up by design.
- Audit logging of who approved what: identity is captured on `request.state`; wiring it into `audit_logs` rows on review actions is M11 hardening.
- Rate limiting / brute-force protection on auth endpoints: Supabase Auth has built-in limits; FastAPI-level throttling lands in M10/M11.
- No CSRF token surface: admin API uses Bearer header (not cookies) from the SPA, so classic CSRF does not apply; token storage is in-memory for the dev-token path.

---
*M8 checkpoint. Next: M9 official-website crawler pipeline.*
