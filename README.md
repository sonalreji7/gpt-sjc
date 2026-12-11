<div align="center">

# 🎓 GPT-Sjc — Your campus. One answer.

### നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്.

**An intelligent multilingual college helpdesk chatbot** for
**St. Joseph's College (Autonomous), Devagiri, Kozhikode, Kerala** —
grounded answers, **always with sources**, in English · മലയാളം · Manglish.

[![Milestones](https://img.shields.io/badge/Milestones-M1%E2%80%93M12%20complete-brightgreen)](#-milestone-journey)
[![Tests](https://img.shields.io/badge/tests-100-brightgreen)](#-verification)
[![Stack](https://img.shields.io/badge/stack-Next.js%20%C2%B7%20FastAPI%20%C2%B7%20Supabase%20%C2%B7%20Gemini-blue)](#-tech-stack)
[![License](https://img.shields.io/badge/license-prototype-lightgrey)](#-license--credits)
[![Status](https://img.shields.io/badge/status-independent%20prototype-orange)](#-important-notice)

</div>

> ⚠️ **Important notice:** GPT-Sjc is an **independent, student-built prototype**.
> It is **not** an official college service and claims no institutional endorsement.
> It answers **only** from verified, admin-approved college documents — every factual
> claim carries a verifiable citation, and when evidence is unavailable it
> **abstains instead of guessing**. Always verify important dates/deadlines with
> the college office or the [official website](https://sjcdevagiri.ac.in).

---

## 📖 Contents

- [✨ Features](#-features)
- [🏗️ Architecture at a glance](#️-architecture-at-a-glance)
- [🧠 RAG pipeline (how an answer is born)](#-rag-pipeline-how-an-answer-is-born)
- [📥 Ingestion pipeline](#-ingestion-pipeline)
- [🛡️ Security & trust model](#️-security--trust-model)
- [🛠️ Tech stack](#️-tech-stack)
- [🗂️ Repository map](#️-repository-map)
- [🚀 Quick start (pull · install · run)](#-quick-start-pull--install--run)
- [🧪 Verification](#-verification)
- [🌐 Multilingual evaluation results](#-multilingual-evaluation-results)
- [🗓️ Milestone journey](#️-milestone-journey)
- [⚠️ Limitations & known issues](#️-limitations--known-issues)
- [🤝 Contributing & license](#-contributing--license)

---

## ✨ Features

| | |
|---|---|
| 🔎 **Grounded answers only** | Hybrid retrieval (semantic pgvector + keyword FTS, RRF-fused) over **approved+current** documents only — pending uploads are invisible to students |
| 📚 **Citations on every claim** | `[n]` markers + title, **page number**, and official-source link, so students can verify independently |
| 🤐 **Honest abstention** | No evidence (or below the calibrated similarity floor) ⇒ plain *"I couldn't find this…"* — never invented facts, dates, or citations |
| 🌍 **Truly multilingual** | Ask in **English**, **മലയാളം** (Malayalam script) or **Manglish** (Latin-script Malayalam); the reply preserves your language |
| 🛡️ **Prompt-injection proof** | Retrieved text is fenced as *untrusted DATA*; system instructions are fixed server-side and cannot be overridden by document content |
| 👩‍💼 **Admin review gate** | Dashboard upload → chunk/page preview → approve / reject / archive / **supersede** (new version replaces an older one; earlier versions are preserved, never overwritten) + **retry** re-ingestion. Approval is the *only* path to searchable knowledge |
| 🕷️ **Polite crawler + live-check** | Allowlist + robots.txt-respecting BFS crawler for the official site, plus optional bounded live re-verification of approved sources on time-sensitive queries (`LIVE_CHECK_ENABLED`, off by default). Both stay disabled until the verified domain is configured (`CRAWL_ALLOWED_HOSTS`) |
| 🔒 **Hardened API** | Per-client rate limiting (429 + Retry-After), security headers, server-verified admin auth, audit trail for every review decision |
| 🔌 **Provider-abstracted AI** | LLM & embeddings behind protocols — swap Gemini ↔ local/fake with env vars, zero code changes |

---

## 🏗️ Architecture at a glance

A **modular monolith**: one Next.js frontend, one FastAPI backend, one shared
ingestion package, hosted Supabase underneath. No microservices, no Kubernetes.

```mermaid
flowchart TB
    subgraph Client["Clients"]
        STU["🎓 Students<br/>Next.js chat :3000"]
        ADM["👩‍💼 Admins<br/>Next.js dashboard /admin"]
    end

    subgraph Vercel["Frontend host (Vercel / local)"]
        WEB["apps/web — Next.js 16 + React 19 + TypeScript<br/>typed API client · no secrets in bundle"]
    end

    subgraph API["Backend container (Dockerfile)"]
        FAST["apps/api — FastAPI<br/>rate-limit + security-headers middleware"]
        ASK["POST /api/ask<br/>grounded answers + citations"]
        DOC["/api/documents · /search · /jobs<br/>upload · review/supersede/retry · audit"]
        ING["IngestionService<br/>validate → parse → chunk → embed"]
    end

    subgraph Shared["Shared pipeline (same code paths)"]
        CRW["Crawler<br/>allowlist · robots.txt · BFS · sitemap<br/>+ LIVE_CHECK re-verification"]
        PRS["PyMuPDF + HTML parser<br/>page/section-preserving"]
        CHK["Sentence chunker<br/>never across pages"]
        EMB["Embedding providers<br/>Gemini · local e5 · fake"]
        LLM["LLM providers<br/>Gemini · fake"]
    end

    DB[("🐘 Supabase PostgreSQL<br/>pgvector · FTS · RLS")]
    ST[("🗄️ Supabase Storage<br/>private documents bucket")]
    AU["🔐 Supabase Auth<br/>admin users"]
    GM["✨ Google Gemini<br/>embeddings + generation<br/>(server-side key only)"]

    STU --> WEB --> FAST
    ADM --> WEB
    FAST --> ASK & DOC
    ASK --> ING
    CRW --> ING
    ING --> PRS --> CHK --> EMB
    EMB --> DB
    DOC --> ST & DB
    ASK --> LLM
    LLM --> GM
    EMB --> GM
    ADM -. "JWT verified server-side" .-> AU
```

**Design principles** (see [`CLAUDE.md`](CLAUDE.md) + [`docs/decisions/001-initial-tech-stack.md`](docs/decisions/001-initial-tech-stack.md)):

- **₹0 budget first** — free tiers everywhere (Supabase, Vercel, Gemini free API), without compromising security.
- **Provider abstraction** — `LLMProvider` / `EmbeddingProvider` protocols; concrete providers are env-selected.
- **Defence in depth** — approved-only filtering at RLS **and** SQL RPC **and** service re-check.
- **Never trust the frontend** — all authorization is verified server-side.

---

## 🧠 RAG pipeline (how an answer is born)

```mermaid
flowchart TD
    Q["Student question<br/>(en / ml / manglish)"] --> SAN["Sanitize<br/>control chars stripped · capped 1000"]
    SAN --> LANG["Detect language<br/>script range + Manglish tokens"]
    LANG --> EMBQ["Embed question<br/>(Gemini, 1024-dim)"]
    EMBQ --> SEM["Semantic lane<br/>pgvector cosine RPC"]
    LANG --> KW["Keyword lane<br/>Postgres FTS 'simple' RPC"]
    SEM --> FUSE["Reciprocal Rank Fusion<br/>k = 60"]
    KW --> FUSE
    FUSE --> GUARD{"Parent doc<br/>approved + current?"}
    GUARD -->|no| DROP["Drop chunk"]
    GUARD -->|yes| FLOOR{"Best semantic score<br/>≥ 0.60 floor?"}
    FLOOR -->|no evidence left| ABS1["🤐 ABSTAIN<br/>plain 'couldn't find' answer"]
    FLOOR -->|yes| PROMPT["Build prompt<br/>evidence fenced as DATA<br/>+ fixed system rules<br/>+ reply-in-language instruction"]
    PROMPT --> GEN["Gemini generate<br/>temperature 0.2"]
    GEN -->|provider error / empty| ABS2["🤐 ABSTAIN<br/>(evidence_used preserved)"]
    GEN --> OK["✅ Answer + citations<br/>[n] → title · page · source URL"]
    DROP --> FLOOR
```

**Why the floor?** Live evaluation (M6) showed a clean gap — answerable questions
scored ≥ **0.636**, unanswerable ≤ **0.575** — so `MIN_SEMANTIC_SCORE=0.60` turns
"the model politely declined" into a *deterministic* abstention. Keyword-only hits
always pass the floor (an embedding outage must never silence FTS).

**Prompt-injection defence:** excerpts are wrapped in `"""…"""` fences labelled
*untrusted data*, and the server-side system prompt (fixed) forbids obeying any
instruction inside them, forbids inventing facts/dates/citations, and requires
same-language replies. This is unit-tested with a malicious fixture document.

---

## 📥 Ingestion pipeline

Every source — dashboard upload **or** crawler — flows through the *same* pipeline
and lands as **`pending`** (invisible to students until an admin approves):

```mermaid
flowchart LR
    UP["📤 Admin upload<br/>(dashboard)"] --> VAL
    CR["🕷️ Crawler PDF/HTML<br/>(official site)"] --> VAL
    VAL["Validate<br/>size · .pdf %PDF- magic / HTML · SHA-256 hash<br/>stable URL identity · versioning"] --> DUP{"Duplicate / unchanged<br/>live version?"}
    DUP -->|html| HPARSE["Parse — HTML parser<br/>section_path preserved"]
    HPARSE --> CHUNK
    DUP -->|yes| C409["409 Conflict<br/>(idempotent re-runs)"]
    DUP -->|no| PARSE["Parse — PyMuPDF<br/>page numbers preserved"]
    PARSE --> CHUNK["Chunk — sentence-packed<br/>never across pages, overlap"]
    CHUNK --> EMB["Embed every chunk<br/>1024-dim (provider failure = abort loudly)"]
    EMB --> STORE["Store file + chunks<br/>status = pending"]
    STORE --> AUD["Audit log +<br/>ingestion job record"]
    AUD --> REV{"👩‍💼 Admin review<br/>(/admin dashboard)"}
    REV -->|approve| APP["✅ approved + current<br/>→ searchable + citable"]
    REV -->|supersede| SUP["new version approved<br/>prior archived + not-current<br/>(chain preserved)"]
    REV -->|retry| RET["re-ingest stored bytes<br/>as fresh pending version"]
    REV -->|reject / archive| END["⛔ never searchable"]
```

**Crawler** — [`ingestion/crawler/`](ingestion/crawler/): domain/path allowlist
policy → robots.txt (per-agent groups, strict on fetch failure) → safe fetcher
(25 MB cap, HTML/PDF gate, redirect re-check) → BFS with politeness delay (+ optional sitemap).
**Ships disabled** (`CRAWL_ALLOWED_HOSTS` empty): activating it requires confirming
the college's official domain with the institution — never guess a domain.
Run it with [`scripts/run_crawl.py`](scripts/run_crawl.py) (`--dry-run` supported).

**Live-check** — for time-sensitive queries, `POST /api/ask` may re-fetch the
*allowlisted* source URL of already-approved evidence (bounded, freshness-gated
by `LIVE_CHECK_MAX_AGE_SECONDS`), report `live_check_status`, and ingest changed
content as a **new pending version** — never silently overwriting approved
knowledge. Disabled by default (`LIVE_CHECK_ENABLED=false`); it does nothing
unless `CRAWL_ALLOWED_HOSTS` is also set.

---

## 🛡️ Security & trust model

```mermaid
flowchart TB
    subgraph Browser["Browser (untrusted)"]
        direction LR
        B1["Next.js bundle<br/>only NEXT_PUBLIC_* (public)"]
    end
    subgraph Server["Server (trusted)"]
        direction LR
        S1["FastAPI<br/>service-role key · Gemini key<br/>ADMIN_API_TOKEN"]
        S2["RLS on every table<br/>anon reads approved+current only"]
    end
    B1 -->|"Supabase JWT (admin)<br/>verified via Auth get_user"| S1
    S1 --> S2
    S1 -->|"no student PII ever leaves"| GEM["Gemini API"]
```

| Control | Implementation |
|---|---|
| **Secrets** | Service-role key + AI keys server-side only; exact-value scan proves they never appear in `apps/web` source or `.env.local` |
| **Row Level Security** | `anon` role: SELECT approved+current only. Writes require authenticated admins |
| **Admin auth (fail-closed)** | `Authorization: Bearer` = `ADMIN_API_TOKEN` **or** Supabase user JWT verified server-side; production + unconfigured ⇒ **503** |
| **Upload safety** | Size cap (25 MB), extension + `%PDF-` magic check, SHA-256 dedupe → 409 |
| **Prompt injection** | Evidence fenced as DATA, fixed system prompt, question sanitized (control chars stripped, length capped) |
| **Abuse** | Token-bucket rate limits on `POST /api/ask` (30/min) & uploads (10/min) → `429 + Retry-After` |
| **Headers** | `nosniff`, `X-Frame-Options: DENY`, restrictive CSP, `no-referrer` |
| **Privacy** | No student PII ingested or sent to providers; corpus = public institutional documents only |
| **Audit** | Every admin review decision logged with verified actor identity |

---

## 🛠️ Tech stack

| Layer | Technology | Notes |
|---|---|---|
| Frontend | **Next.js 16 · React 19 · TypeScript** (App Router) | Mobile-first, accessible (ARIA live log, focus rings, ≥48px targets), dark-mode aware |
| Backend | **Python 3.12 · FastAPI · Pydantic v2 · uvicorn** | Modular monolith; typed settings from env |
| Database | **Supabase PostgreSQL + pgvector** | Migrations `001` schema+RLS → `002` retrieval RPCs → `003` FTS config → `004` versioning/checks (`supersedes` chain, `last_checked_at`/`last_verified_at`, `section_path`) → `005` retrieval enrichment (citation/freshness fields; **apply 001→005 in order**) |
| Search | pgvector cosine + Postgres FTS (`'simple'`) → **RRF (k=60)** | Approved+current enforced at 3 layers |
| Storage / Auth | Supabase Storage (private bucket) · Supabase Auth | Anon key in frontend (RLS-protected); service-role key server-only |
| PDF / HTML | **PyMuPDF + HTML parser** | Page-preserving PDF extraction (page numbers → citations); HTML keeps `section_path` heading hierarchy |
| Embeddings | **Gemini `gemini-embedding-001`** (1024-dim) · local `multilingual-e5-large` · fake (tests) | One protocol, env-selected |
| LLM | **Gemini `gemini-3.5-flash-lite`** (temp 0.2) · fake (tests) | `gemini-2.5-flash` was retired upstream — model is env-configurable |
| Tooling | **uv · pytest (100 tests) · Ruff · ESLint · tsc strict** | Offline-first test suite (fakes, no network/keys needed) |
| Deploy | **Vercel** (web) + **Docker container** (API) | See [`docs/deployment.md`](docs/deployment.md) |

Provider seams in code: [`app/services/llm.py`](apps/api/app/services/llm.py) ·
[`ingestion/embeddings/provider.py`](ingestion/embeddings/provider.py) ·
[`app/services/storage.py`](apps/api/app/services/storage.py) ·
[`app/db/repositories.py`](apps/api/app/db/repositories.py) (in-memory ⇄ Supabase).

---

## 🗂️ Repository map

```
gpt-sjc/
├── apps/
│   ├── web/                  # Next.js frontend — chat (/) + admin dashboard (/admin)
│   └── api/                  # FastAPI backend
│       ├── app/api/          #   routers: health · documents · jobs · search · ask
│       ├── app/core/         #   config · logging · typed errors · security middleware (M11)
│       ├── app/db/           #   domain models + repository layer (memory / Supabase)
│       └── app/services/     #   ingestion · retrieval (RRF) · answer · language · auth · storage
├── ingestion/                # shared pipeline
│   ├── parsers/              #   PDF validation + PyMuPDF extraction · HTML parser (section_path)
│   ├── chunking/             #   page-preserving sentence chunker
│   ├── embeddings/           #   provider seam: fake / gemini / local
│   ├── crawler/              #   allowlist policy · robots.txt · safe fetcher · sitemap
│   └── workers/              #   crawl → ingest BFS pipeline
├── database/migrations/      # 001 schema+RLS · 002 retrieval RPCs · 003 FTS config · 004 versioning/checks · 005 retrieval enrichment
├── evaluation/               # multilingual QA dataset + runner + results
├── docs/
│   ├── deployment.md         # runbook: Supabase → API container → Vercel → verify
│   ├── architecture/         # supabase-schema.md
│   └── decisions/            # 001-initial-tech-stack.md
├── run/                      # ⭐ pull · install · run · verify scripts (all OSes)
├── scripts/                  # setup · migration checker · live verify · crawler CLI
└── CLAUDE.md                 # authoritative project rules (read this first as a contributor)
```

---

## 🚀 Quick start (pull · install · run)

> **New here?** Start with [`run/README.md`](run/README.md) — one-command scripts for every OS.

**Linux · macOS · WSL2**

```bash
git clone https://github.com/sonalreji7/gpt-sjc.git && cd gpt-sjc
bash run/pull_and_install.sh      # pull + venv + deps + env files (never overwrites yours)
# → fill REAL keys in apps/api/.env and NEXT_PUBLIC_* in apps/web/.env.local
# → apply database/migrations 001 → 002 → 003 → 004 → 005 in the Supabase SQL Editor
bash run/run_all.sh               # API :8000 + web :3000 (Ctrl+C stops both)
```

**Manual (no run scripts):**

```bash
# API (uv) — from repo root; .venv created by run/pull_and_install.sh or:
#   uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python fastapi "uvicorn[standard]" pydantic pydantic-settings httpx pymupdf python-multipart supabase pytest ruff mypy
cp .env.example apps/api/.env     # then fill real keys (never commit apps/api/.env)
cd apps/api && ../../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
#   (PYTHONPATH must include repo root + apps/api so `app` and `ingestion` import;
#    run/run_api.sh does this for you)
# Web (npm) — separate terminal:
cp apps/web/.env.example apps/web/.env.local   # then set NEXT_PUBLIC_* values
cd apps/web && npm install && npm run dev -- --port 3000 --hostname 127.0.0.1
# Tests:  .venv/bin/python -m pytest apps/api/tests -q   (from repo root)
#         npm --prefix apps/web run lint
```

**Windows (native)** — same via `run\pull_and_install.ps1` → `run\run_all.ps1`
(after the one-time `Set-ExecutionPolicy -Scope Process Bypass` if needed).

Then open:

| URL | What |
|---|---|
| http://localhost:3000 | 🎓 Student chat — ask in English / മലയാളം / Manglish |
| http://localhost:3000/admin | 👩‍💼 Admin — sign in, upload PDFs, preview chunks, approve |
| http://localhost:8000/health | API health |

**No keys yet?** Skip Supabase/Gemini in `.env` (`STORAGE_BACKEND=memory`,
`EMBEDDING_PROVIDER=fake`, `AI_PROVIDER=fake`) and the *entire* system runs
offline in-memory — perfect for evaluation and CI.
(Note: the repository is selected by Supabase config, not `STORAGE_BACKEND`:
with `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` set the DB is Supabase;
`STORAGE_BACKEND=supabase` additionally requires both to be set or startup fails.)

### Environment variables (`apps/api/.env` — from `.env.example`, matches `apps/api/app/core/config.py`)

| Variable | Default (local) | Notes |
|---|---|---|
| `APP_ENV` | `local` | `production` + no admin credential ⇒ admin routes **503**. |
| `LOG_LEVEL` | `INFO` | |
| `SUPABASE_URL` / `SUPABASE_ANON_KEY` / `SUPABASE_SERVICE_ROLE_KEY` | empty | Service-role key **server-side only**; both URL+service-role ⇒ `supabase_configured`. |
| `STORAGE_BACKEND` | `memory` | `memory` \| `supabase` (private `documents` bucket; auto-created if missing). |
| `ADMIN_API_TOKEN` | empty | Bearer token for admin routes; or use a Supabase Auth admin user JWT verified server-side. |
| `AI_PROVIDER` | `gemini` | `gemini` \| `fake` (tests/offline). `gemini` requires `GEMINI_API_KEY`. |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | empty / `gemini-3.5-flash-lite` | Server-side only. |
| `EMBEDDING_PROVIDER` | `fake` | `fake` \| `gemini` \| `local`. |
| `GEMINI_EMBEDDING_MODEL` / `LOCAL_EMBEDDING_MODEL` / `EMBEDDING_DIM` | `gemini-embedding-001` / `intfloat/multilingual-e5-large` / `1024` | |
| `MIN_SEMANTIC_SCORE` | `0.60` | Abstention floor; `0` disables. |
| `RATE_LIMIT_ASK_PER_MINUTE` / `_BURST` | `30` / `30` | Per-client token buckets. |
| `RATE_LIMIT_UPLOAD_PER_MINUTE` / `_BURST` | `10` / `10` | |
| `CRAWL_ALLOWED_HOSTS` | empty (= disabled) | **Confirm the official domain with the institution first — never guess.** Comma-separated. |
| `CRAWL_SEEDS` / `CRAWL_PATH_PREFIXES` | empty / `/` | Seeds default to `https://<first allowed host>/`. |
| `CRAWL_MAX_PAGES` / `CRAWL_MAX_DEPTH` / `CRAWL_DELAY_SECONDS` / `CRAWL_TIMEOUT_SECONDS` / `CRAWL_RETRIES` | `200` / `3` / `1.0` / `30` / `2` | |
| `CRAWL_USE_SITEMAP` / `CRAWL_INGEST_HTML` | `true` / `true` | |
| `LIVE_CHECK_ENABLED` / `LIVE_CHECK_MAX_AGE_SECONDS` | `false` / `3600` | Live-check only runs if enabled **and** `CRAWL_ALLOWED_HOSTS` non-empty. |
| `MAX_UPLOAD_BYTES` | `26214400` (25 MiB) | |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated; set to the Vercel origin in production. |

Frontend (`apps/web/.env.local`, Vercel env): `NEXT_PUBLIC_API_URL` (exact name used in
`apps/web/src/lib/api.ts` + `adminApi.ts`; default `http://localhost:8000`),
`NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`. See [`docs/deployment.md`](docs/deployment.md).

---

## 🧪 Verification

```bash
bash run/verify.sh     # or .\run\verify.ps1 on Windows
```
Runs: **pytest (100 tests)** · **Ruff** · **migration invariant checker** ·
**ESLint** · **tsc (strict)** — all offline, no keys required.
(equivalently: `.venv/bin/python -m pytest apps/api/tests -q` ·
`.venv/bin/ruff check apps/api ingestion evaluation scripts/run_crawl.py` ·
`.venv/bin/python scripts/check_migration.py` · `npm --prefix apps/web run lint` ·
`./apps/web/node_modules/.bin/tsc --noEmit -p apps/web/tsconfig.json`)

Live checks (need real keys in `apps/api/.env`):

```bash
.venv/bin/python evaluation/run_evaluation.py    # multilingual eval vs live Supabase+Gemini
.venv/bin/python scripts/verify_live_supabase.py # table-access smoke test
.venv/bin/python scripts/run_crawl.py --dry-run  # crawler rehearsal (needs CRAWL_ALLOWED_HOSTS)
```

## 🌐 Multilingual evaluation results (M6, live)

9-case dataset ([`evaluation/datasets/multilingual_qa.json`](evaluation/datasets/multilingual_qa.json)) —
English / Malayalam-script / Manglish questions over a seeded fixture corpus:

| Metric | Result |
|---|---|
| Language detection accuracy | **9/9 (100%)** |
| Recall@5 (answerable) | **100%** |
| Top-1 correct page | **100%** |
| Cross-lingual (ml/manglish → English docs) | ✅ works, answers in-question-language |
| Semantic separation | answerable ≥ 0.636 vs unanswerable ≤ 0.575 → floor **0.60** |

Full detail: [`evaluation/results.json`](evaluation/results.json).

---

## 🗓️ Milestone journey

Built one milestone at a time, each with tests + acceptance criteria:

| # | Milestone | Highlights |
|---|---|---|
| M1 | Foundation | Repo, stack decision (ADR 001), env skeleton |
| M2 | Database | Schema + RLS + repository/storage seams (migration 001) |
| M3 | Ingestion | Validate → parse → chunk → pending; review gate |
| M4 | Retrieval | 1024-dim embeddings; hybrid pgvector+FTS RPCs, RRF (migration 002) |
| M5 | Generation | Grounded answers, abstention, `[n]` citations, injection fencing |
| M6 | Multilingual + eval | Language detection, calibrated 0.60 floor, FTS fix (migration 003) |
| M7 | Frontend | Next.js student chat — accessible, mobile-first |
| M8 | Admin | Dashboard + Supabase Auth, server-verified JWT/token |
| M9 | Crawler | robots.txt BFS → same pending pipeline (disabled by default) |
| M10 | Deployment | Dockerfile + Vercel config + runbook |
| M11 | Hardening | Rate limits, security headers, audit trail |
| M12 | Handover | Full M1–M11 sweep verified; owner steps remain |
| Post-M12 | Versioning / HTML / live-check | Migration 004 (version chain, freshness, checks, crawl metadata) + 005 (retrieval enrichment); HTML ingestion with `section_path`; retry/supersede endpoints; bounded `LIVE_CHECK` re-verification (still off by default) |

---

## ⚠️ Limitations & known issues

Honest list — nothing here is hidden:

- **Prototype corpus:** live answers currently come from a small seeded fixture +
  whatever admins approve. Real notices need admin upload (or crawler activation).
- **Crawler ships disabled** — activate only after confirming the official college
  domain with the institution (`CRAWL_ALLOWED_HOSTS`).
- **Deployment is artifact-ready, not yet public** — needs owner cloud accounts;
  step-by-step in [`docs/deployment.md`](docs/deployment.md). Supabase owner
  steps: apply migrations 001→005 in order, create the private `documents`
  bucket, create the admin user (or set `ADMIN_API_TOKEN`), and confirm the
  official domain before setting `CRAWL_ALLOWED_HOSTS`.
- **In-process rate limiting** (single-worker container). Scale-out ⇒ shared store.
- **Synchronous everything:** no streaming answers, no job queue yet (operator-run CLI).
- **Text PDFs only** — scanned/image PDFs need OCR (out of scope by design).
- **Threshold tuned on fixture data** — re-run the live eval against the real
  approved corpus and recalibrate `MIN_SEMANTIC_SCORE` if needed.
- **Manglish detection is heuristic** (token list) — safely falls back to English.

---

## 🤝 Contributing & license

**Contributors:** read [`CLAUDE.md`](CLAUDE.md) first — it is the authoritative rulebook
(never invent college facts, milestone discipline, security invariants, coding standards).
Then `bash run/verify.sh` before and after your change.

**License:** student prototype — all rights reserved by the project owner unless
otherwise stated. Not affiliated with or endorsed by St. Joseph's College (Autonomous),
Devagiri. College documents remain the property of their respective publishers;
this system stores only admin/crawler-approved public documents for retrieval.

<div align="center">

**GPT-Sjc** · നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്. · *Your campus. One answer.*

</div>
