"""M7 staging corpus ingestion (isolated target only).

Loads the finalized M5 corpus artifacts into a *dedicated staging*
Supabase project — never the production-sensitive project. The loader is
deterministic and idempotent, generates no embeddings, performs no OCR,
never auto-approves documents, and never deletes rows. Database access
is behind a small adapter protocol so the same code runs against an
in-memory fake (tests/dry-run) or a real Supabase client (staging).

See ``docs/decisions/003-m7-staging-corpus-ingestion.md``.
"""
