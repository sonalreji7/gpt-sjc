"""LLM provider seam (M5) — mirrors ingestion.embeddings.provider.

The answer service talks only to :class:`LLMProvider`; concrete providers
are selected by ``AI_PROVIDER``:

- ``fake``   — deterministic offline stub for tests. Echoes evidence
  excerpts so tests can assert grounding/citation wiring without network.
- ``gemini`` — Google Gemini generateContent API (initial provider per
  CLAUDE.md; swappable without touching answer logic).

System instructions are built server-side by the answer service and passed
as the ``system`` argument; providers must never let retrieved content
override them (prompt-injection defence, CLAUDE.md §Prompt Injection).
"""

from __future__ import annotations

import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class LLMProvider(Protocol):
    def generate(self, *, system: str, user: str) -> str: ...


class FakeLLMProvider:
    """Deterministic stub: quotes the first evidence block, cites [1].

    Used only in tests/local dev. It deliberately produces a minimal,
    obviously-mechanical answer so grounding tests stay honest.
    """

    def generate(self, *, system: str, user: str) -> str:
        # Evidence block format comes from AnswerService._build_user_prompt:
        #   """[1] (title, p.N)\n<content>\n"""
        excerpt = ""
        marker = '"""[1]'
        idx = user.find(marker)
        if idx >= 0:
            start = user.find("\n", idx)
            end = user.find('"""', start + 1) if start >= 0 else -1
            if 0 <= start < end:
                excerpt = user[start + 1 : end].strip()
        if excerpt:
            return f"Based on the approved source: {excerpt[:200]} [1]"
        return "I could not find this in the approved documents yet. [1]"


class GeminiLLMProvider:
    """Gemini generateContent via httpx (server-side only)."""

    def __init__(self, *, api_key: str, model: str, timeout: float = 60.0) -> None:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for AI_PROVIDER=gemini")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout

    def generate(self, *, system: str, user: str) -> str:
        import httpx  # local import: heavy deps stay optional

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0.2,  # low: factual grounding over creativity
                "maxOutputTokens": 1024,
            },
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(
                    url, params={"key": self._api_key}, json=payload
                )
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"Gemini API error ({exc.response.status_code}): "
                "check GEMINI_API_KEY and model configuration"
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Gemini request failed: {exc}") from exc

        data = response.json()
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Gemini response had no usable text") from exc


def build_llm_provider(settings) -> LLMProvider:
    """Construct the configured LLM provider. ``settings`` is app Settings."""
    name = settings.ai_provider
    if name == "fake":
        return FakeLLMProvider()
    if name == "gemini":
        return GeminiLLMProvider(
            api_key=settings.gemini_api_key, model=settings.gemini_model
        )
    raise ValueError(f"unknown AI_PROVIDER: {name!r}")
