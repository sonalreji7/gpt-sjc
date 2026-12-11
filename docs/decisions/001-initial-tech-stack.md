# Decision Record 001: Initial Technology Stack

**Date**: 2026-12-11
**Decision**: Adopt the proposed technology stack with verified limitations and abstractions

## Verified Technology Choices

### Frontend: Next.js
- **Selected**: Next.js 14+ with App Router
- **Rationale**: 
  - React framework with SSR/SSG support needed for college pages
  - App Router provides file-based routing and middleware
  - Mobile-first capabilities align with project requirements
  - Vercel-native optimization (primary deployment target)
- **Verification needed**: 
  - Verify Vercel Python runtime limitations for API routes
  - Confirm App Router stability for production college exhibition use
  - Ensure middleware can handle rate limiting and auth checks

### Backend: Python + FastAPI
- **Selected**: FastAPI with Python 3.11+
- **Rationale**:
  - Modern, fast Python framework with automatic OpenAPI docs
  - Good for API endpoints that serve the RAG pipeline
  - Async support for external provider calls (Gemini, pgvector queries)
  - `uv` as Python manager satisfies the budget/performance requirement
- **Verification needed**:
  - Verify `uv` availability and speed in the execution environment
  - Confirm FastAPI can handle background workers for PDF processing
  - Test CORS configuration for Next.js frontend integration

### Database: Supabase PostgreSQL
- **Selected**: Supabase-hosted PostgreSQL with pgvector extension
- **Rationale**:
  - Hosted PostgreSQL eliminates self-hosted DB infrastructure cost
  - pgvector enables vector similarity search inside the database (RAG core)
  - Supabase Auth provides administrator authentication out-of-the-box
  - Supabase Storage handles PDF uploads and document assets
  - Free tier aligns with ₹0 budget target (requires terms verification)
- **Verification needed**:
  - **CRITICAL**: Verify Supabase free-tier restrictions permit institutional/project usage
  - Confirm pgvector extension can be enabled on free tier
  - Test row-level security (RLS) policy configuration
  - Verify storage bucket limits for PDF documents
  - Check connection pooling limits for expected traffic

### Vector Search: pgvector
- **Selected**: Native pgvector PostgreSQL extension
- **Rationale**:
  - No separate vector database required (cost saving)
  - pgvector SQL similarity functions integrate directly with queries
  - Single-database simplification aligns with modular monolith architecture
- **Verification needed**:
  - pgvector index performance (IVF vs. flat) at expected document volumes
  - Migration strategy for enabling extension on Supabase
  - Index maintenance and reindexing policies
  - similarity search latency expectations

### Python Management: uv
- **Selected**: `uv` as the Python package manager
- **Rationale**:
  - Significantly faster than pip (30-100x faster benchmarks)
  - Handles virtual environments, locking, and installation
  - Aligns with budget target (free, no commercial licensing)
- **Verification needed**:
  - Confirm `uv` installation and functionality in this environment
  - Test `uv` with FastAPI and common ML packages
  - Verify `uv` can resolve multilingual embedding model dependencies

### AI Provider: Gemini (initially, abstracted)
- **Selected**: Gemini API as the initial LLM provider
- **Rationale**:
  - Capable of grounded generation with tool use (supports RAG pipeline)
  - Provider abstraction layer designed from the start
  - Cost-effective for prototype/exhibition phase
- **Verification needed**:
  - Gemini API access and quota availability
  - Provider abstraction implementation (not tightly coupled to Gemini)
  - Fallback provider design (OpenAI, Anthropic as alternatives)
  - Cost per query for expected student usage patterns

### Embeddings: Multilingual Embedding Model
- **Selected**: To be chosen — candidates under evaluation
- **Rationale**:
  - Must support English, Malayalam, and Manglish (Malayalam in Latin script)
  - Enables cross-lingual retrieval for RAG
  - Must integrate with pgvector for similarity search
- **Candidates under evaluation**:
  - `intfloat/multilingual-e5-large` (Microsoft Research, open weights, 1024 dims):
    strong multilingual/M Malayalam coverage, self-host or via API; MIT-licensed code
  - `LaBSE`: Supports 100+ languages, older architecture
  - Gemini `gemini-embedding-001` (1024 dims via truncation): tight integration
  - Custom model fine-tuned for Malayalam: Best quality, highest development cost
- **Status update (M3)**: embedding generation is behind an interface with an
  offline deterministic stub for tests; the real model is selected and
  validated in M4 against the 1024-dim column in migration 001.
- **Verification needed**:
  - Select one model and test retrieval accuracy with college document samples
  - Test cross-lingual search (English query → Malayalam document matches and vice versa)
  - Verify embedding dimensionality compatibility with pgvector
  - Calculate cost per embedding for budget planning
  - Assess language coverage for Manglish code-switched text

### Deployment: Vercel + Worker Infrastructure
- **Selected**: Vercel for frontend + suitable worker infrastructure for ingestion
- **Rationale**:
  - Next.js deployment is Vercel-optimized (zero-config)
  - aligns with budget target (free tier available)
  - Provider abstraction allows worker technology swapping
- **Critical Verification needed**:
  - ⚠️ **Vercel Python runtime limitations** — Do NOT assume Vercel functions are suitable for long-running PDF processing
  - Verify serverless function timeout limits (typically 10s on Hobby, 30s on Pro)
  - Determine background job processing technology:
    - Option A: Vercel Cron Jobs + Edge Functions for scheduled crawler
    - Option B: Separate worker service (Fly.io, Railway, Supabase Edge Functions)
    - Option C: Supabase background workers (if available on free tier)
    - Option D: Dedicated Python worker process (outside Vercel)
  - If Vercel Python is unsuitable for ingestion: design separate worker deployment
  - Verify free-tier terms permit the expected institutional usage patterns
  - Test Vercel edge function capabilities for rate limiting and auth

### File Storage: Supabase Storage
- **Selected**: Supabase Storage buckets with public/private access controls
- **Rationale**:
  - Integrated with Supabase Auth and RLS
  - Handles PDF uploads from administrator dashboard
  - CDN delivery for student document access
- **Verification needed**:
  - Free-tier storage limits (bucket size, daily egress)
  - Public bucket security — ensure only approved documents are accessible
  - Signed URL generation for private document access
  - File type validation and virus scanning integration

### Authentication: Supabase Auth
- **Selected**: Supabase Auth (email/password, OAuth providers)
- **Rationale**:
  - Hosted authentication eliminates auth infrastructure cost
  - Role-based access for administrator dashboard
  - Integrated with Supabase RLS for database security
- **Verification needed**:
  - Email/password signup flow for administrators
  - OAuth provider options (Google, GitHub for student sign-in if needed)
  - Session management and token refresh
  - RLS policy integration with auth users

### PDF Processing: PyMuPDF (fitz)
- **Selected**: PyMuPDF for PDF text extraction
- **Rationale**:
  - Fast and mature PDF parsing library
  - Preserves page numbers and formatting information
  - Python bindings are well-maintained
  - Free/open-source alignment with budget target
- **Verification needed**:
  - Text extraction quality from college PDF notices/circulars
  - Page number preservation for citation purposes
  - Memory usage characteristics for multi-page documents
  - Handling of encrypted or scanned PDFs (may need OCR fallback)

### Language Support: English, Malayalam, Manglish
- **Selected**: Three-language support from foundation
- **Rationale**:
  - English: Primary LLM and query language
  - Malayalam: Official script; Dravidian language, Dravidian embedding support needed
  - Manglish: Malayalam written in English script (code-switching); informal handling needed
- **Verification needed**:
  - Language detection accuracy for mixed-language queries
  - Embedding model coverage for all three language variants
  - Manglish normalization/preprocessing strategy
  - Malayalam script rendering in Next.js UI
  - Multilingual response generation quality

## Rejected Alternatives (with reasons)

| Technology | Rejected Because |
|---|---|
| Create React App + separate backend | Overly complex; Next.js App Router provides better integration |
| Django REST Framework | Heavier than needed; FastAPI is more aligned with performance goals |
| Pinecone/Weaviate vector database | Additional cost; pgvector keeps everything in Supabase (budget alignment) |
| OpenAI embeddings only | Limited multilingual support; Malayalam/Manglish not well-covered |
| AWS Lambda for backend | More complex than Supabase/FastAPI free tier; vendor lock-in |
| TensorFlow.js in frontend | ML inference in browser is heavy; better to keep embedding generation on server |
| WordPress as backend | Does not align with RAG/chatbot architecture requirements |

## Budget Verification (₹0 Target)

| Component | Free Tier Available? | Institutional Usage Permitted? |
|---|---|---|
| Supabase (PostgreSQL + Auth + Storage) | Yes (Pro tier) | **UNVERIFIED** — must confirm |
| Vercel (Frontend hosting) | Yes (Hobby/Pro) | **UNVERIFIED** — must confirm |
| Gemini API | Pay-per-use | Yes (with API key registration) |
| `uv` Python manager | Yes (open-source) | Yes |
| pgvector (PostgreSQL extension) | Yes (included) | Yes (as part of Supabase) |
| PyMuPDF | Yes (MIT-licensed) | Yes |

**Action Required**: Verify Supabase and Vercel free/Pro tiers permit institutional/project usage before public deployment.

## Provider Abstraction Design (High-Level)

The application must be designed so LLM and embedding providers can be swapped without rewriting core logic. Design decisions:

### LLM Abstraction Layer
- Define a `generation` interface with methods: `generate(prompt, context)`, `embed(texts)`
- Implement Gemini provider first
- Abstract provider configuration via environment variables
- Error handling should be provider-agnostic (network failures, quota exhaustion, etc.)
- Provider selection via `AI_PROVIDER=gemini` env var (swap to `openai` or `anthropic` later)

### Embedding Abstraction Layer
- Define `embed(texts)` function that returns vector embeddings
- Implement for chosen model (e.g., `multilingual-e5-large`)
- Abstract via env var: `EMBEDDING_PROVIDER=openai-e5`
- Future: swap to Gemini embeddings or custom model without changing retrieval code

### Configuration via Environment Variables
See the repository-root `.env.example` (the executable source of truth).
Summary:
```bash
# LLM provider
AI_PROVIDER=gemini
GEMINI_API_KEY=...            # for fallback/other providers later

# Embedding provider
EMBEDDING_PROVIDER=fake       # fake (tests) | gemini | local (M4)
EMBEDDING_DIM=1024

# Supabase (service-role key is server-side ONLY)
SUPABASE_URL=...
SUPABASE_ANON_KEY=...
SUPABASE_SERVICE_ROLE_KEY=...
```

## Decision Status
**PROVISIONAL** — This stack is adopted pending the verifications listed above. M2 will begin actual Supabase project creation and initial dependency installation to validate the stack in practice.

---
*Next milestone: M2 — Supabase infrastructure and database. Do not begin M2 until M1 acceptance criteria are met and the technology stack verifications are complete.*