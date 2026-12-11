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

    # Administrator auth — interim bearer-token seam. Real Supabase Auth
    # enforcement arrives with the admin dashboard and is hardened
    # When unset in production, admin endpoints return 503.
    admin_api_token: str = ""

    # LLM provider (initial: Gemini; provider-abstracted)
    ai_provider: str = "gemini"
    gemini_api_key: str = ""
    # gemini-2.5-flash was retired for new users (404); Google recommends
    # gemini-3.5-flash-lite. Override via GEMINI_MODEL without code changes.
    gemini_model: str = "gemini-3.5-flash-lite"

    # Embeddings
    embedding_provider: EmbeddingProvider = "fake"
    gemini_embedding_model: str = "gemini-embedding-001"
    local_embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_dim: int = 1024

    # Answer abstention: minimum best semantic (cosine)
    # similarity for evidence to reach the LLM. 0 disables the floor.
    # Calibrated conservatively from evaluation/ runs (see README).
    min_semantic_score: float = Field(default=0.60, ge=0.0, le=1.0)

    # Rate limiting: per-client token buckets on POST /api/ask and
    # POST /api/documents. Generous by default; raise for launch traffic.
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
