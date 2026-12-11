"""File storage abstraction.

Two backends behind one protocol:

- :class:`MemoryStorage` — dict-backed, for local development and tests.
- :class:`SupabaseStorage` — Supabase Storage bucket ``documents``
  (private; created by the M2 setup — see docs/architecture/supabase-schema.md).

Objects are stored under server-generated paths (``uploads/<uuid>.pdf``);
client-supplied filenames are never used as storage paths.
"""

from __future__ import annotations

import logging
from typing import Protocol

from app.core.config import Settings

logger = logging.getLogger(__name__)

BUCKET = "documents"


class Storage(Protocol):
    def put(self, path: str, data: bytes, content_type: str = "application/pdf") -> str: ...
    def get(self, path: str) -> bytes: ...
    def delete(self, path: str) -> None: ...
    def exists(self, path: str) -> bool: ...


class MemoryStorage:
    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}

    def put(self, path: str, data: bytes, content_type: str = "application/pdf") -> str:
        self._objects[path] = bytes(data)
        return path

    def get(self, path: str) -> bytes:
        try:
            return self._objects[path]
        except KeyError as exc:
            raise FileNotFoundError(path) from exc

    def delete(self, path: str) -> None:
        self._objects.pop(path, None)

    def exists(self, path: str) -> bool:
        return path in self._objects


class SupabaseStorage:
    """Supabase Storage backend (bucket must exist or be creatable)."""

    def __init__(self, settings: Settings, bucket: str = BUCKET) -> None:
        try:
            from supabase import create_client
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "supabase package is not installed; install it with: uv pip install supabase"
            ) from exc
        self._bucket = bucket
        self._client = create_client(settings.supabase_url, settings.supabase_service_role_key)
        self._ensure_bucket()

    def _ensure_bucket(self) -> None:
        try:
            self._client.storage.get_bucket(self._bucket)
        except Exception:  # noqa: BLE001 - bucket likely missing; create it
            try:
                self._client.storage.create_bucket(self._bucket, options={"public": False})
                logger.info("Created Supabase storage bucket %r (private)", self._bucket)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not create bucket %r: %s", self._bucket, exc)

    def _store(self):
        return self._client.storage.from_(self._bucket)

    def put(self, path: str, data: bytes, content_type: str = "application/pdf") -> str:
        self._store().upload(
            path,
            data,
            {"content-type": content_type, "upsert": "true"},
        )
        return path

    def get(self, path: str) -> bytes:
        return self._store().download(path)

    def delete(self, path: str) -> None:
        self._store().remove([path])

    def exists(self, path: str) -> bool:
        try:
            self._store().download(path)
            return True
        except Exception:  # noqa: BLE001 - any failure means "not retrievable"
            return False


def build_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "supabase":
        if not settings.supabase_configured:
            raise RuntimeError(
                "STORAGE_BACKEND=supabase requires SUPABASE_URL and "
                "SUPABASE_SERVICE_ROLE_KEY to be set"
            )
        return SupabaseStorage(settings)
    return MemoryStorage()
