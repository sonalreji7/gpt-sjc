"""Test wiring: in-memory repository/storage, unlimited test settings."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# The `ingestion` package lives at the repo root; pytest must see both
# apps/api (for `app`) and the repo root (for `ingestion`).
_REPO_ROOT = Path(__file__).resolve().parents[3]
for _p in (str(_REPO_ROOT), str(Path(__file__).resolve().parents[1])):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.repositories import InMemoryRepository
from app.main import create_app
from app.services.storage import MemoryStorage


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        app_env="local",
        embedding_provider="fake",
        storage_backend="memory",
        admin_api_token="",  # local mode: admin routes open for tests
        max_upload_bytes=25 * 1024 * 1024,
    )


@pytest.fixture()
def repo() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture()
def storage() -> MemoryStorage:
    return MemoryStorage()


@pytest.fixture()
def client(repo: InMemoryRepository, storage: MemoryStorage) -> TestClient:
    app = create_app()

    async def _repo_override():
        return repo

    async def _storage_override():
        return storage

    from ingestion.embeddings.provider import FakeEmbeddingProvider

    from app.api import deps

    app.dependency_overrides[deps.get_repository] = _repo_override
    app.dependency_overrides[deps.get_storage_dep] = _storage_override
    app.dependency_overrides[deps.get_storage] = _storage_override
    app.dependency_overrides[deps.get_embedding_dep] = lambda: FakeEmbeddingProvider(dim=1024)
    app.dependency_overrides[deps.get_embedding_provider] = lambda: FakeEmbeddingProvider(dim=1024)

    from app.services.llm import FakeLLMProvider

    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMProvider()
    app.dependency_overrides[deps.get_llm_provider] = lambda: FakeLLMProvider()
    # min_semantic_score=0: FakeEmbeddingProvider scores are non-semantic
    # (~0), so the calibrated production floor (0.60) must not apply here.
    # Floor behaviour itself is unit-tested directly in test_multilingual.py.
    test_settings = Settings(
        app_env="local",
        embedding_provider="fake",
        storage_backend="memory",
        admin_api_token="",
        supabase_url="",
        supabase_anon_key="",
        supabase_service_role_key="",
        min_semantic_score=0.0,
    )
    app.dependency_overrides[deps.get_app_settings] = lambda: test_settings
    # require_admin depends on get_settings directly; without this override
    # it reads the developer's real apps/api/.env (with ADMIN_API_TOKEN set)
    # and every admin-guarded test route 401s.
    app.dependency_overrides[get_settings] = lambda: test_settings
    return TestClient(app)
