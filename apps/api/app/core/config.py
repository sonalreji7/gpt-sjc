"""Application settings.

All configuration comes from environment variables (see the repository-root
``.env.example``). Secrets are never hardcoded and never shipped to the
frontend: ``SUPABASE_SERVICE_ROLE_KEY`` and API keys live server-side only.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

EmbeddingProvider = Literal["fake", "gemini", "local"]
StorageBackend = Literal["memory", "supabase"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime
    app_env: Literal["local", "production"] = "local"
    log_level: str = "INFO"

    # Supabase (empty in local dev => in-memory repository is used)
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""

    # Storage
    storage_backend: StorageBackend = "memory"

    # Administrator auth — bearer-token seam or Supabase Auth user JWT.
    # When unset in production, admin endpoints return 503 (fail-closed).
    admin_api_token: str = ""
    # Comma-separated email allowlist for Supabase Auth admins (recommended in
    # production so arbitrary authenticated users cannot access admin routes).
    admin_email_allowlist: str = ""
    # When True, Supabase Auth users must carry app_metadata.role == "admin"
    # (or appear in ADMIN_EMAIL_ALLOWLIST).
    admin_require_role: bool = False

    # LLM provider ("gemini" | "groq" | "fake"; provider-abstracted)
    ai_provider: str = "gemini"
    gemini_api_key: str = ""
    # gemini-2.5-flash was retired for new users (404); Google recommends
    # gemini-3.5-flash-lite. Override via GEMINI_MODEL without code changes.
    gemini_model: str = "gemini-3.5-flash-lite"
    # Groq fast OpenAI-compatible inference (used when AI_PROVIDER=groq; falls
    # back to Gemini automatically if GEMINI_API_KEY is also configured).
    groq_api_key: str = ""
    groq_model: str = "qwen/qwen3.8-27b"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # Answer cache (in-process TTL cache for standalone grounded replies;
    # invalidated automatically when retrieval cache epoch bumps).
    answer_cache_ttl_seconds: int = Field(default=300, ge=0)
    answer_cache_max_entries: int = Field(default=256, ge=0)

    # Embeddings
    embedding_provider: EmbeddingProvider = "fake"
    gemini_embedding_model: str = "gemini-embedding-001"
    local_embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_dim: int = 1024
    # Gemini batchEmbedContents caps at 100 items per call; stay safely below.
    embedding_batch_size: int = Field(default=50, ge=1, le=100)
    # Send taskType=RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY to Gemini embeddings.
    # Enable after re-embedding existing corpus vectors with taskType.
    gemini_embedding_use_task_type: bool = False

    # Retrieval cache (in-process TTL cache; invalidated on doc review/delete).
    retrieval_cache_ttl_seconds: int = Field(default=300, ge=0)
    retrieval_cache_max_entries: int = Field(default=512, ge=0)

    # Answer abstention: minimum best semantic (cosine)
    # similarity for evidence to reach the LLM. 0 disables the floor.
    # Calibrated conservatively from evaluation/ runs (see README).
    min_semantic_score: float = Field(default=0.60, ge=0.0, le=1.0)

    # Rate limiting: per-client token buckets on POST /api/ask and
    # POST /api/documents. Generous by default; raise for launch traffic.
    trust_proxy_headers: bool = False
    rate_limit_ask_per_minute: float = Field(default=30.0, gt=0)
    rate_limit_ask_burst: int = Field(default=30, ge=1)
    rate_limit_upload_per_minute: float = Field(default=10.0, gt=0)
    rate_limit_upload_burst: int = Field(default=10, ge=1)

    # Crawler. Empty hosts = crawler refuses to run (safe default):
    # set CRAWL_ALLOWED_HOSTS to the college's verified official domain(s)
    # only after confirming them with the institution. Comma-separated.
    crawl_allowed_hosts: str = ""
    crawl_seeds: str = ""  # comma-separated seed URLs on allowed hosts
    crawl_path_prefixes: str = "/"
    crawl_max_pages: int = Field(default=200, ge=1)
    crawl_max_depth: int = Field(default=3, ge=0)
    crawl_delay_seconds: float = Field(default=1.0, ge=0.0)
    crawl_timeout_seconds: float = Field(default=30.0, gt=0)
    crawl_retries: int = Field(default=2, ge=0)
    crawl_use_sitemap: bool = True
    crawl_ingest_html: bool = True
    # Bounded live verification for time-sensitive queries (§7). Off by
    # default: enabling it lets /api/ask re-check allowlisted sources.
    live_check_enabled: bool = False
    live_check_max_age_seconds: int = Field(default=3600, ge=0)

    # Upload limits
    max_upload_bytes: int = Field(default=25 * 1024 * 1024, ge=1)

    # CORS (comma-separated origins)
    cors_origins: str = "http://localhost:3000"

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_email_allowlist_set(self) -> frozenset[str]:
        return frozenset(
            e.strip().lower() for e in self.admin_email_allowlist.split(",") if e.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
