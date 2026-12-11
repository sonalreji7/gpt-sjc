# Milestone M3: Document Ingestion Engine

**Status**: ✅ Complete

## Objectives
1. Single pipeline shared by admin PDF uploads (now) and crawler fetches (M9)
2. Validate → hash/dedupe → parse (page-preserving) → chunk → store → audit,
   always landing in `pending` (never searchable until reviewed)
3. Embedding provider seam (real model selected/validated in M4)
4. Document/jobs/health API with fail-closed admin auth
5. Crawler policy layer (allowlist, link extraction; fetch loop in M9)

## Deliverables
- `ingestion/parsers/validation.py` — size/extension/magic-header checks,
  SHA-256 content hash, typed `PdfValidationError` kinds
- `ingestion/parsers/pdf_parser.py` — PyMuPDF page-by-page extraction;
  page numbers preserved; empty/scanned PDFs rejected explicitly
- `ingestion/chunking/chunker.py` — sentence-packed chunks, never across
  pages (exact page citations), overlap from whole sentences
- `ingestion/embeddings/provider.py` — `EmbeddingProvider` protocol:
  `Fake` (offline deterministic), `Gemini`, `Local` (sentence-transformers)
- `ingestion/crawler/allowlist.py` — host/path allowlist, credential-URL and
  non-http rejection, link extraction/filtering, fragment normalisation
- `apps/api/app/services/ingestion.py` — pipeline service: creates job,
  validates, dedupes (ConflictError → 409), parses, chunks, stores file,
  writes chunks (embeddings null until M4), audits, completes job
- `apps/api/app/api/{documents,jobs,health,deps}.py` —
  `POST/GET /api/documents`, `GET /{id}`, `GET /{id}/chunks`,
  `POST /{id}/review` (approve/reject/archive), `DELETE` (archive),
  `GET /api/jobs[/{id}]`, `GET /health`; admin routes behind
  `require_admin` (401 without bearer token; 503 fail-closed in production
  when `ADMIN_API_TOKEN` unset; open in local dev with warning)
- `apps/api/app/main.py` — app factory, CORS from config, typed error handler
- `apps/api/pyproject.toml`, `requirements.txt`

## Tests / Checkups
- `pytest apps/api/tests -q` → **25 passed** (validation, parser/chunker
  page fidelity, fake embeddings determinism, service dedupe/audit/jobs,
  HTTP upload→list→chunks→approve→jobs flow, 409/404/415 paths, crawler policy)
- `ruff check apps/api ingestion` → clean
- **Live smoke test** (uvicorn, real HTTP): upload generated 2-page PDF →
  `201 pending`; chunks carry `page_number` 1/2; approve →
  `approved/admissions`; jobs show `succeeded`; duplicate bytes → `409`;
  `.txt` upload → `415`

## Acceptance Criteria
- [x] Both-source pipeline exists (upload path live; crawl path enters at parse step in M9)
- [x] Only approved documents are ever searchable (pending default + RLS gate)
- [x] Page references preserved end-to-end (parser → chunk → API)
- [x] Duplicate/change detection via SHA-256 + partial unique index
- [x] Admin operations audited; ingestion jobs observable
- [x] No secrets in code/frontend; uploads treated as untrusted

## Known Limitations
- Embeddings are generated behind the seam but not yet written by the
  pipeline (chunk `embedding` stays null); real model + pgvector index +
  hybrid retrieval are M4.
- No background worker yet — ingestion runs synchronously in-request
  (fine for exhibition-scale PDFs; worker separation is M9/M10 per spec).
- Scanned/image-only PDFs rejected (no OCR) — revisit if corpus needs it.
- Admin auth is a bearer-token seam; Supabase Auth enforcement is M8/M11.
- DELETE archives instead of hard-deleting (history-preserving; hash released).

---
*M3 checkpoint. Next: M4 embeddings and retrieval.*
