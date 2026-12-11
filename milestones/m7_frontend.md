# Milestone M7: Next.js Frontend (Student Chat)

**Status**: ✅ Complete (production build + live server smoke)

## Objectives
1. Mobile-first, minimal, accessible student chat over `POST /api/ask`
2. Citations always visible; abstentions visually distinct (never guess)
3. Clear independent-prototype identity; no official-service implication
4. Zero secrets in frontend code (`NEXT_PUBLIC_*` is public by definition)

## Deliverables
- `apps/web/` — Next.js 16 + React 19 + TypeScript (App Router, `src/`)
- `src/lib/api.ts` — typed client: `AskResponse`/`Citation` mirroring the FastAPI contract (incl. M6 `language`); base URL from `NEXT_PUBLIC_API_URL`; typed error extraction without leaking internals
- `src/components/Chat.tsx` — chat UI: suggestion chips (en/ml/manglish), Enter-to-send (Shift+Enter newline), abortable in-flight requests ("Stop"), `aria-live` log, plain-text rendering of answers (backend text is never interpreted as HTML), citation list with title + page + official-source link, distinct dashed style + "No reliable source found" tag for abstentions, focus returned to input after each turn
- `src/app/layout.tsx` — GPT-Sjc identity, Malayalam tagline, prototype disclaimer ("not an official college service… verify dates with the college office")
- `src/app/globals.css` — warm institutional palette, dark-mode support, visible focus rings, ≥48px touch targets, high contrast
- `src/app/page.tsx` — chat home
- `.env.example` — `NEXT_PUBLIC_API_URL` only, with explicit "no secrets here" warning

## Tests / Checkups
- `eslint` → clean · `tsc --noEmit` (strict) → clean · `next build` → compiled, static prerender OK
- Live smoke: API on `:8000` (Supabase+Gemini) + web on `:3000` — page serves correct title/disclaimer/Malayalam tagline; `POST /api/ask` (Malayalam question) returns `language:"ml"` with correct abstention on the (deliberately clean) empty corpus
- Secret scan: no service-role key / API key / JWT strings anywhere under `apps/web/src`
- **M1–M7 full verification pass** (this milestone): pytest **45 passed**, ruff clean, migration checker **18/18**, web lint+types+build clean, all milestones M1–M6 records present, git history intact

## Acceptance Criteria
- [x] Student can ask in English/Malayalam/Manglish and see grounded answers or honest abstentions
- [x] Every sourced answer shows citations (title, page, official link when available)
- [x] Prototype identity unmistakable; no copied logos/endorsement implied
- [x] Mobile-first + accessible (labels, focus rings, aria-live, contrast, touch targets)
- [x] No secrets in frontend; backend URL configurable without code changes

## Known Limitations
- No approved documents in the live corpus right now (all test docs archived) — chat abstains until an admin approves real documents (M8 dashboard enables this; until then, verify answers via the evaluation fixture flow).
- No streaming yet (backend is single-response; M10 can add SSE).
- No rate limiting on `/api/ask` yet (M10/M11) — do not expose publicly before then.
- Admin UI intentionally absent — that is M8.

---
*M7 checkpoint. Next: M8 admin dashboard + Supabase Auth.*
