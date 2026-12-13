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
    """Gemini embeddings via the Generative Language API (httpx)."""

    def __init__(self, *, api_key: str, model: str, dim: int, timeout: float = 30.0) -> None:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for EMBEDDING_PROVIDER=gemini")
        self._api_key = api_key
        self._model = model
        self.dim = dim
        self._timeout = timeout

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        import httpx  # local import: heavy deps stay optional

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:batchEmbedContents"
        )
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "outputDimensionality": self.dim,
                }
                for text in texts
            ]
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(
                    url,
                    params={"key": self._api_key},
                    json=payload,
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
        if len(embeddings) != len(texts):
            raise RuntimeError("Gemini embedding response length mismatch")
        return [list(item["values"]) for item in embeddings]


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
        )
    if name == "local":
        return LocalEmbeddingProvider(
            model_name=settings.local_embedding_model,
            dim=settings.embedding_dim,
        )
    raise ValueError(f"unknown EMBEDDING_PROVIDER: {name!r}")
