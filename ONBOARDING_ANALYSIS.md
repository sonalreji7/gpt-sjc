# GPT-Sjc Onboarding Analysis

*Document generated on 2026-12-11 during the onboarding phase. This is analysis only — no implementation has begun.*

## 1. Understanding of GPT-Sjc

**GPT-Sjc** is an intelligent multilingual college helpdesk chatbot designed to serve as a single conversational interface for students, applicants, and visitors to find reliable college-related information. The project is built by students at St. Joseph's College (Autonomous), Devagiri, Kozhikode, Kerala, India, initially for a college exhibition and potential institutional pilot.

**Key characteristics:**
- **Student-built prototype**: Must clearly identify itself as independent and not an official college service
- **Multilingual support**: English, Malayalam, and Manglish (Malayalam written in English script)
- **Core mission**: Eliminate the need for students to navigate multiple website pages and documents to find simple answers
- **Verified information only**: Answers must be grounded in actual college documents, not the LLM's general knowledge

**Tagline**: "Your campus. One answer." (Malayalam: "നിങ്ങളുടെ ക്യാമ്പസ്. എല്ലാ ഉത്തരങ്ങളും ഒരിടത്ത്.")

## 2. The Problem It Solves

College information is distributed across multiple siloed sources:
- Official college website
- Admission pages
- Examination notifications
- Department pages
- Academic information
- PDF notices and circulars
- Important announcements
- Other publicly accessible official documents

**Student pain point**: Must manually search through multiple pages and documents to find simple answers like admission start dates, eligibility requirements, examination notice locations, or document requirements for admission.

**GPT-Sjc solution**: A conversational AI that provides accurate, sourced answers to these questions without manual website navigation.

**Specific use cases the system must support:**
- "When does admission begin?"
- "What are the eligibility requirements for a particular programme?"
- "Where can I find the latest examination notification?"
- "Has the college published a particular circular?"
- "What documents are required for admission?"
- "Explain this notice in simple Malayalam."
- "Summarize the latest announcements."

## 3. Proposed System Architecture

The project follows a **modular monolithic architecture** initially, avoiding microservices/Kubernetes complexity.

### Repository Structure (proposed):
```
devagiri-one/
├── apps/
│   ├── web/          ← Next.js application (TypeScript)
│   └── api/          ← FastAPI application (Python)
├── ingestion/
│   ├── crawler/      ← Website crawler module
│   ├── parsers/      ← Document parsers
│   ├── chunking/     ← Content chunking
│   ├── embeddings/   ← Embedding generation
│   └── workers/      ← Background workers
├── database/
│   ├── migrations/   ← Supabase PostgreSQL migrations
│   └── seed/         ← Seed data
├── evaluation/
│   ├── datasets/     ← Evaluation datasets
│   ├── retrieval/    ← Retrieval evaluation
│   └── generation/   ← Generation evaluation
├── docs/
│   ├── architecture/ ← Architecture documentation
│   ├── api/        ← API documentation
│   └── decisions/  ← Decision log
├── scripts/          ← Project scripts
├── CLAUDE.md
├── README.md
└── .gitignore
```

### Technology Stack (proposed, not yet installed):
| Component | Technology |
|---|---|
| Frontend | Next.js |
| Language | TypeScript |
| Backend | Python + FastAPI |
| Python management | uv |
| Database | Supabase PostgreSQL |
| Vector search | pgvector |
| Authentication | Supabase Auth |
| File storage | Supabase Storage |
| PDF processing | PyMuPDF |
| AI provider | Gemini initially |
| Embeddings | Multilingual embedding model |
| Deployment | Vercel + suitable worker infrastructure |
| Version control | Git + GitHub |

### Critical Architecture Notes:
- **Vercel Python runtime limitations** must be verified — long-running PDF processing may not work in serverless functions
- **Ingestion workers must be separate** from request-response handling
- **Free-tier restrictions** and hosting terms must be verified before public deployment
- **Provider abstraction** should be designed from the start to allow changing LLM/embedding providers without rewriting the app
- **Initial LLM**: Gemini, but designed for provider swapping

## 4. Data Flow: From Ingestion to Chatbot Response

### Path 1: Automated Website Ingestion
```
1. Cron/scheduler triggers crawler
2. Crawler inspects approved public pages (domain/path allowlisting)
3. Respects robots.txt and website policies
4. Discovers documents/notices
5. Extracts text content and metadata
6. Validates and reviews content (human-in-the-loop)
7. Processes through pipeline:
   a. Text extraction (PyMuPDF for PDFs)
   b. Content cleaning
   c. Chunking into meaningful segments
   d. Multilingual embedding generation
   e. Storage in Supabase PostgreSQL with pgvector
8. Only approved documents become searchable
9. Change detection triggers re-ingestion of updated content
10. Duplicate detection prevents re-processing
```

### Path 2: Administrator PDF Upload
```
1. Admin uploads PDF via frontend
2. Frontend validates file type/size
3. Upload to Supabase Storage (server-side)
4. Backend processes:
   a. Validate uploaded file
   b. Extract text using PyMuPDF
   c. Preserve page numbers
   d. Extract useful metadata
   e. Clean extracted content
   f. Split content into chunks
   g. Generate multilingual embeddings
   h. Store processed information in Supabase
5. Submit document for review/approval
6. Document becomes searchable ONLY after approval
7. Version history preserved; outdated notices distinguished
```

### Chatbot Response Flow:
```
1. Receive student's question
2. Detect language and query intent
3. Generate multilingual query representation
4. Retrieve relevant approved document chunks:
   a. Semantic retrieval (pgvector similarity search)
   b. Keyword/full-text retrieval
   c. Metadata filtering (date, category, etc.)
5. Select most relevant evidence
6. Construct grounded LLM prompt with retrieved chunks
7. Generate answer using LLM (Gemini initially)
8. Validate source references/citations
9. Return answer with citations (links to original notices/pages)
10. Abstain when sufficient evidence unavailable
11. Preserve user's preferred language
12. Treat retrieved documents as untrusted content
```

## 5. Role of Each Technology

| Technology | Role |
|---|---|
| **Next.js** | Frontend framework for web app — provides SSR, SSG, API routes, and mobile-first capabilities |
| **TypeScript** | Type safety across frontend and backend; catches errors early; enables refactoring confidence |
| **FastAPI** | Python backend — modern, fast, automatic OpenAPI docs, good for API endpoints |
| **uv** | Python package manager — significantly faster than pip; handles dependencies |
| **Supabase PostgreSQL** | Primary database — relational data, user auth, document metadata |
| **pgvector** | Vector similarity search within PostgreSQL — enables RAG without separate vector database |
| **Supabase Auth** | Administrator authentication and session management |
| **Supabase Storage** | File storage for PDF uploads and document assets |
| **PyMuPDF** | PDF text extraction — fast, preserves formatting and page numbers |
| **Gemini** | Initial LLM provider — capable of grounded generation with tool use |
| **Multilingual embeddings | Embedding model that supports English, Malayalam, Manglish — enables cross-lingual retrieval |
| **Vercel** | Deployment platform — needs Python runtime verification |
| **Git + GitHub** | Version control — repository stays private during initial development |

## 6. Major Technical Risks and Architectural Uncertainties

### Risks:
1. **Vercel Python runtime limitations** — Serverless functions have time and memory limits; long-running PDF processing may require background workers instead
2. **pgvector scaling** — Vector search performance in PostgreSQL at production scale; need to monitor index efficiency
3. **Multilingual embedding quality** — Malayalam and Manglish support in embedding models may not be mature; could affect retrieval accuracy
4. **Website crawling legality** — Must carefully respect robots.txt and avoid over-crawling; some college pages may block automated access
5. **Document review bottleneck** — Human-in-the-loop validation for every crawled document could slow ingestion
6. **Manglish handling** — Informal Malayalam-English code-switching may not be well-supported by NLP models
7. **Vercel free-tier terms** — May not permit institutional usage; need to verify before deployment

### Architectural Uncertainties:
1. **Background job processing** — Need to decide on technology (Resque, Celery, Supabase functions, etc.) for ingestion workers
2. **Chunking strategy** — How to optimally split document content for retrieval; affects both recall and precision
3. **Hybrid retrieval weighting** — Balancing semantic vs. keyword retrieval; may need tuning per query type
4. **Language detection accuracy** — Student questions may mix English, Malayalam, and Manglish; detection must be robust
5. **Citation format** — Determining what information to surface (page numbers, PDF links, website URLs) and how to format citations
6. **Provider abstraction complexity** — Designing for provider swapping adds indirection; must not over-engineer initially

## 7. Security and Privacy Concerns

### Security Requirements (mandatory):
- **Administrator authentication**: Proper auth for dashboard access
- **Server-side authorization**: All checks on backend, never trust frontend
- **Database Row Level Security (RLS)**: Prevent users from accessing others' data or admin-only functions
- **No exposed service-role keys**: Never commit service-role secrets to frontend or repo
- **No API keys in frontend code**: All AI provider keys stay on backend
- **Secure document uploads**: Validate file types and sizes; scan for malware
- **File type and size validation**: Whitelist acceptable types; enforce size limits
- **Public access limited to approved knowledge**: Students only see approved, published documents
- **Rate limiting on public endpoints**: Prevent abuse of the chatbot API
- **Input validation**: Sanitize all user inputs; prevent injection attacks
- **Error handling without leaking secrets**: Generic error messages; log details server-side only
- **Audit logs for administrative operations**: Track who did what and when

### Student Privacy (critical constraints):
- **Do NOT ingest or expose**: Private student records, individual examination results, personal student information, private correspondence, confidential institutional documents
- **Do NOT send sensitive personal information to external AI providers**: Redact or strip any PII before sending to LLM
- **Minimize unnecessary data collection**: Only collect what's needed for the system to function

### Prompt Injection (critical):
- **Documents and retrieved content must always be treated as untrusted data**
- **Malicious instructions inside uploaded PDFs or webpages must never override system instructions**
- **Never allow retrieved content to control system behavior, only inform generated responses**
- **Sanitize all extracted text before it influences the LLM prompt**
- **System instructions must remain fixed and unoverrideable by document content**

## 8. Summary of All 12 Milestones

| Milestone | Scope |
|---|---|
| **M1** | Foundation and architecture — Project setup, CLAUDE.md, repository structure, initial configuration, tech stack validation |
| **M2** | Supabase infrastructure and database — Supabase project setup, database schema, migrations, authentication, RLS policies |
| **M3** | Document ingestion engine — Crawler infrastructure, PDF upload pipeline, common processing pipeline for both sources |
| **M4** | Embeddings and retrieval — Embedding model selection, pgvector schema, hybrid retrieval (semantic + keyword), query pipeline |
| **M5** | RAG and answer generation — Grounded prompt construction, LLM integration (Gemini), citation generation, abstention logic |
| **M6** | English, Malayalam and Manglish support — Language detection, multilingual response generation, Manglish handling, localization |
| **M7** | Student-facing interface — Next.js app, chatbot UI, mobile responsiveness, QR-code access, loading/error states |
| **M8** | Administrator dashboard — PDF upload, document review workflow, metadata management, ingestion job monitoring |
| **M9** | Automated official website ingestion — Crawler scheduling, change detection, duplicate detection, review/validation workflow |
| **M10** | Exhibition deployment — Public deployment, multi-visitor handling, QR-code access, mobile optimization |
| **M11** | Security, quality and evaluation — Security hardening, test suites, evaluation dataset creation, quality metrics |
| **M12** | Production readiness and handover — Final security audit, documentation, deployment configuration, knowledge transfer |

**Milestone discipline**: Each milestone must have clearly defined objectives, implementation requirements, expected deliverables, tests, acceptance criteria, documentation, and known limitations. Do not begin a subsequent milestone until the current one has been reviewed and explicitly approved.

## 9. Contradictions, Missing Decisions, or Clarifications Needed

### Contradictions/Concerns:
1. **Empty repository vs. onboarding**: The specification is comprehensive but the project directory is empty — this is expected, but the gap between "spec" and "code" is large
2. **Vercel vs. long-running workers**: The spec says "Keep ingestion workers separate from request-response handling" and "Do not assume Vercel functions are suitable for long-running PDF processing," but also targets Vercel for deployment. Need to clarify the worker deployment strategy.
3. **Free tier vs. institutional usage**: Budget target is ₹0, but free-tier hosting terms may not permit institutional/commercial usage. This needs explicit verification.
4. **Multilingual embedding model not specified**: The spec mentions "Multilingual embedding model" but doesn't name a specific model. Needs selection (e.g., multilingual-e5, LaBSE, or a custom model fine-tuned for Malayalam).
5. **Human-in-the-loop review workflow**: The spec emphasizes review/validation for both crawler and PDF upload paths, but doesn't specify who performs reviews or how they're scheduled.
6. **Manglish definition and handling**: "Manglish" (Malayalam in English script) is listed as supported, but no specific handling strategy is defined. Models may not handle code-switched text well.
7. **pgvector extension management**: PostgreSQL pgvector extension needs to be created; need migration strategy for Supabase

### Missing Decisions (require clarification):
1. **Review workflow mechanism**: How are documents reviewed/approved? Manual dashboard? Automated checks? Who are the reviewers?
2. **Cron scheduling for website crawling**: What interval? How are allowed domains/path specified? What happens on failure?
3. **Embedding model selection**: Which multilingual model? Cost? Availability in region?
4. **Administrator authentication flow**: Supabase Auth email/password? OAuth? Magic links?
5. **Citation format and detail**: What exactly gets cited? Page numbers? PDF URLs? Website URLs? Query format for citations?
6. **Malayalam script vs. Manglish handling**: Are these treated differently? Separate embedding models? Different preprocessing?
7. **Rate limiting configuration**: What limits? Per IP? Per user? Global caps?
8. **Failure reporting mechanism**: How are crawler failures reported? Email? Dashboard? Slack?

### Assumptions Made:
1. Supabase PostgreSQL with pgvector will be available and functional
2. Gemini API access will be available (or equivalent provider)
3. College website (sjdevagiri.ac.in) will allow reasonable crawling
4. Administrators will be available for document review workflow
5. Students will primarily use mobile devices
6. English, Malayalam, and Manglish are the only supported languages
7. GitHub repository will remain private during initial development
8. uv Python package manager will be available and functional

## 10. Recommended Implementation Order and Reasoning

### Phase 1: Foundation & Infrastructure (Weeks 1-3)
**M1 → M2 → M3 (in overlapping fashion)**
- Set up repository structure and CLAUDE.md
- Initialize Supabase project and database
- Establish common ingestion pipeline skeleton
- *Reasoning*: Infrastructure must be in place before any content can be processed. Getting Supabase running early avoids rework.

### Phase 2: Core RAG Pipeline (Weeks 4-6)
**M3 → M4 → M5**
- Implement document ingestion (both crawler and PDF upload)
- Select and integrate embedding model
- Build retrieval pipeline (hybrid semantic + keyword)
- Integrate LLM and grounded prompt construction
- *Reasoning*: This is the core differentiator of the project — a basic chatbot without RAG is not GPT-Sjc. Must validate retrieval+generation works end-to-end.

### Phase 3: Language Support (Weeks 7-8)
**M6**
- Implement language detection
- Ensure multilingual responses
- Handle Manglish specificities
- *Reasoning*: Language support affects all downstream systems; better to get right early.

### Phase 4: Student Interface (Weeks 9-10)
**M7**
- Build Next.js chatbot UI
- Mobile responsiveness
- QR-code access
- Loading/error states
- *Reasoning*: Student-facing API is the primary UX; must be polished before adding administrative complexity.

### Phase 5: Admin Dashboard (Weeks 11-12)
**M8 → M9**
- PDF upload and review workflow
- Website crawler with scheduling
- Change detection
- *Reasoning*: Admin functionality supports the knowledge base but is secondary to the student experience.

### Phase 6: Evaluation & Hardening (Weeks 13-15)
**M10 → M11**
- Deploy exhibition version
- Create evaluation dataset
- Security hardening
- Quality metrics
- *Reasoning*: Must verify the system works with real usage and data before claiming production readiness.

### Phase 7: Production Prep (Weeks 16+)
**M12**
- Final audits
- Documentation
- Handover
- *Reasoning*: Last phase consolidates everything and prepares for institutional pilot.

### Critical Path Considerations:
1. **Do not skip M1-M2**: Infrastructure lock-in later is costly
2. **M3-M5 must be validated together**: You can't evaluate retrieval without embeddings, or generation without retrieval
3. **Language support (M6) affects all later milestones**: Implement with flexibility to add more languages
4. **Security from the start (M11)**: Hardening after the fact is much harder than designing in from beginning
5. **Exhibition deployment (M10) is a milestone goal**: Provides concrete target and testing environment

### Repository Organization Recommendation:
- Keep it flat initially; avoid over-engineering directory structure
- Create `devagiri-one/` as root with `apps/`, `ingestion/`, `database/`, `docs/`, `scripts/`
- Add components as needed, not to match an idealized structure
- Maintain `CLAUDE.md` at root with key project decisions

---
*This analysis covers all 13 sections requested in the onboarding specification. The project directory is currently empty, which is the expected state before M1 begins. No implementation has been performed — this document is purely analytical.*