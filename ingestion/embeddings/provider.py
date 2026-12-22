"""Embedding provider abstraction.

The application must not be tightly coupled to one provider (see CLAUDE.md
and Decision 001). Retrieval code talks to :class:`EmbeddingProvider`;
concrete providers are selected by ``EMBEDDING_PROVIDER``:

- ``fake``   — deterministic offline stub for tests/local dev. Produces
  stable pseudo-embeddings from a hash of the text so pipeline tests run
  without network or keys. **Not semantic** — never used for real search.
- ``gemini`` — Google Gemini embedding API (dimensions truncated to the
  configured ``embedding_dim``; requires ``GEMINI_API_KEY``).
- ``local``  — local ``sentence-transformers`` model (e.g.
  ``intfloat/multilingual-e5-large``, 1024 dims). Heavy; optional.

The default real model (Gemini) was validated against Malayalam/Manglish
retrieval quality during development.
"""

from __future__ import annotations

import hashlib
import logging
import math
from typing import Protocol

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    dim: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


def build_embedding_text(
    title: str | None, section_path: str | None, content: str
) -> str:
    """Canonical embedding input (Phase 3): title + section + content.

    Single source of truth for what gets embedded at ingestion and what
    any audit/re-embed tooling must reproduce. Stored content stays
    verbatim for citations; only the vector sees this prefix.
    """
    return "\n".join(p for p in (title, section_path, content) if p)


def embedding_input_hash(text: str) -> str:
    """Short SHA-256 fingerprint of canonical embedding input."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def validate_embedding(vector: list[float], expected_dim: int) -> None:
    """Raise ValueError if a vector is wrong-dimension or non-finite."""
    if len(vector) != expected_dim:
        raise ValueError(
            f"embedding dim {len(vector)} != expected {expected_dim}"
        )
    if not all(math.isfinite(v) for v in vector):
        raise ValueError("embedding contains non-finite values")


class FakeEmbeddingProvider:
    """Deterministic content-hash embeddings (tests/local dev only)."""

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        results: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            # Expand the 32-byte digest into dim floats deterministically.
            vector: list[float] = []
            seed = digest
            while len(vector) < self.dim:
                for byte in seed:
                    vector.append((byte / 255.0) * 2.0 - 1.0)
                    if len(vector) >= self.dim:
                        break
                seed = hashlib.sha256(seed).digest()
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            results.append([v / norm for v in vector])
        return results


class GeminiEmbeddingProvider:
    """Gemini embeddings via the Generative Language API (pooled httpx + batching)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        dim: int,
        timeout: float = 30.0,
        batch_size: int = 50,
        use_task_type: bool = False,
    ) -> None:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for EMBEDDING_PROVIDER=gemini")
        self._api_key = api_key
        self._model = model
        self.dim = dim
        self._timeout = timeout
        # Gemini batchEmbedContents caps at 100 requests per HTTP call.
        self._batch_size = max(1, min(batch_size, 100))
        self._use_task_type = use_task_type
        self._client = None

    def _get_client(self):
        import httpx  # local import: heavy deps stay optional

        if self._client is None:
            self._client = httpx.Client(
                timeout=self._timeout,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return self._client

    @staticmethod
    def _normalize(vector: list[float]) -> list[float]:
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0.0 or not math.isfinite(norm):
            return vector
        return [v / norm for v in vector]

    def embed_texts(
        self, texts: list[str], *, task_type: str | None = None
    ) -> list[list[float]]:
        if not texts:
            return []
        import httpx  # local import: heavy deps stay optional

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:batchEmbedContents"
        )
        effective_task = task_type if self._use_task_type else None
        all_vectors: list[list[float]] = []
        client = self._get_client()

        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            requests_payload = []
            for text in batch:
                req: dict[str, object] = {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": self.dim,
                }
                if effective_task:
                    req["taskType"] = effective_task
                requests_payload.append(req)
            try:
                response = client.post(
                    url,
                    params={"key": self._api_key},
                    json={"requests": requests_payload},
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(
                    f"Gemini embedding API error ({exc.response.status_code}): "
                    "check GEMINI_API_KEY and model configuration"
                ) from exc
            except httpx.HTTPError as exc:
                raise RuntimeError(f"Gemini embedding request failed: {exc}") from exc

            data = response.json()
            embeddings = data.get("embeddings", [])
            if len(embeddings) != len(batch):
                raise RuntimeError("Gemini embedding response length mismatch")
            for item in embeddings:
                vec = list(item["values"])
                # Google recommends L2-normalizing reduced-dim (<3072) outputs.
                if self.dim < 3072:
                    vec = self._normalize(vec)
                all_vectors.append(vec)
        return all_vectors


class LocalEmbeddingProvider:
    """Local sentence-transformers model (optional, heavy)."""

    def __init__(self, *, model_name: str, dim: int) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "sentence-transformers is not installed; "
                "install it with: uv pip install sentence-transformers"
            ) from exc
        self.dim = dim
        self._model = SentenceTransformer(model_name)

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(
            texts, normalize_embeddings=True, show_progress_bar=False
        )
        return [list(map(float, v)) for v in vectors]


def build_embedding_provider(settings) -> EmbeddingProvider:
    """Construct the configured provider. ``settings`` is app Settings."""
    name = settings.embedding_provider
    if name == "fake":
        return FakeEmbeddingProvider(dim=settings.embedding_dim)
    if name == "gemini":
        return GeminiEmbeddingProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_embedding_model,
            dim=settings.embedding_dim,
            batch_size=getattr(settings, "embedding_batch_size", 50),
            use_task_type=getattr(settings, "gemini_embedding_use_task_type", False),
        )
    if name == "local":
        return LocalEmbeddingProvider(
            model_name=settings.local_embedding_model,
            dim=settings.embedding_dim,
        )
    raise ValueError(f"unknown EMBEDDING_PROVIDER: {name!r}")
