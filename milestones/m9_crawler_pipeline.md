# Milestone M9: Official-Website Crawler Pipeline

**Status**: ✅ Complete (mechanism live-verified; production domain activation is a user step — see below)

## Objectives
1. BFS-crawl the official college site within a strict allowlist
2. Respect robots.txt; polite delay; hard size/type/time budgets
3. PDFs enter the *same* ingestion pipeline as uploads → always `pending` until admin approval (M8)
4. Never crawl an unverified/guessed domain

## Deliverables
- `ingestion/crawler/robots.py` — robots.txt parser (per-agent groups, `*` fallback, longest-match allow/disallow, crawl-delay) + per-host cache; strict mode treats unreachable robots.txt as disallow-all.
- `ingestion/crawler/fetcher.py` — safe fetcher: allowlist pre-check, redirect target re-checked against policy, 25 MB cap, HTML/PDF content-type gate (magic-byte PDF detection), explicit crawler UA, timeout. Transport injectable for tests.
- `ingestion/workers/pipeline.py` — `run_crawl()`: BFS with depth/page budgets, robots gate, politeness delay, HTML link traversal (policy-filtered), PDF → ingest callback with duplicate classification (409 → skipped, idempotent re-runs). Empty allowlist → refuses to run.
- `apps/api/app/services/ingestion.py` — new `source_url` parameter (crawled docs carry their origin URL into citations).
- `apps/api/app/core/config.py` / `.env.example` — `CRAWL_ALLOWED_HOSTS` (empty default = disabled), `CRAWL_SEEDS`, `CRAWL_PATH_PREFIXES`, `CRAWL_MAX_PAGES`, `CRAWL_MAX_DEPTH`, `CRAWL_DELAY_SECONDS`.
- `scripts/run_crawl.py` — operator CLI (`--dry-run` supported); refuses with instructions when no hosts configured; ingests as `SourceType.CRAWL`, prints pending count for dashboard review.

## Tests / Checkups
- `pytest apps/api/tests -q` → **57 passed** (8 new crawler tests: robots agent-specific + wildcard + longest-match + strict-cache, policy blocks off-host/credential/non-http, link filtering/dedupe, fetcher rejects bad type/oversize/off-host, full fake-site loop: PDF ingested once, `/private/` blocked by robots, empty-allowlist refusal)
- `ruff check apps/api ingestion evaluation scripts/run_crawl.py` → clean
- **Live-storage loop** (real Supabase + Gemini ingestion, local fake site on `127.0.0.1:8766`): 2 pages visited, 1 PDF ingested as `pending` with correct `source_url` + 2 embedded chunks, robots-blocked secret PDF never fetched, cleanup archived ✅

## Acceptance Criteria
- [x] Only allowlisted hosts/paths fetched; redirects off-allowlist rejected
- [x] robots.txt respected (strict on failure); delay + budgets enforced
- [x] Crawled PDFs pass through validation/dedupe/parse/chunk/embed as `pending` (never auto-approved)
- [x] Re-runs idempotent (hash duplicates skipped)
- [x] Crawler disabled until a verified domain is explicitly configured

## Known Limitations / User Steps
- **Production activation**: the college's official domain must be confirmed with the institution, then set in `apps/api/.env` (`CRAWL_ALLOWED_HOSTS=...`, `CRAWL_SEEDS=https://<domain>/...`) and run via `scripts/run_crawl.py`. Guessed domains do not resolve/verify from this environment and were deliberately not hardcoded.
- HTML *page content* (non-PDF) is traversed for links but not ingested as documents — notice PDFs are the corpus; HTML-to-text ingestion can be added later if needed.
- No scheduler/cloud worker yet: operator-run CLI. Scheduled runs + retries belong with deployment (M10).
- sitemap.xml discovery not implemented (seed + BFS only).

---
*M9 checkpoint. Next: M10 deployment.*
