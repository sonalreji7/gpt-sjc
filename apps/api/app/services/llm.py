"""LLM provider seam — mirrors ingestion.embeddings.provider.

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

import json
import logging
from collections.abc import Iterator
from typing import Protocol

logger = logging.getLogger(__name__)


class LLMProvider(Protocol):
    def generate(self, *, system: str, user: str) -> str: ...

    def stream(
        self, *, system: str, user: str
    ) -> Iterator[str]:
        """Yield answer text in small pieces (word-chunks as they arrive)."""
        ...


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
        return ("Hi! I'm GPT-SJC, your college helpdesk. I can help with admissions, "
                "examinations, and college notices \u2014 what would you like to know?")

    def stream(self, *, system: str, user: str) -> Iterator[str]:
        # Chunk the deterministic answer by words (each piece keeps its
        # trailing space so plain concatenation rebuilds the answer);
        # tests and any custom stub providers without native streaming
        # inherit this behaviour.
        yield from (w + " " for w in self.generate(system=system, user=user).split(" "))


class GeminiLLMProvider:
    """Gemini generateContent via pooled httpx (server-side only)."""

    def __init__(self, *, api_key: str, model: str, timeout: float = 60.0) -> None:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is required for AI_PROVIDER=gemini")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout
        self._client = None

    def _get_client(self):
        import httpx  # local import: heavy deps stay optional

        if self._client is None:
            self._client = httpx.Client(
                timeout=self._timeout,
                limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            )
        return self._client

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
            response = self._get_client().post(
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

    def stream(self, *, system: str, user: str) -> Iterator[str]:
        """streamGenerateContent (SSE) — yields text as Gemini produces it."""
        import httpx  # local import: heavy deps stay optional

        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:streamGenerateContent"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 1024,
            },
        }
        try:
            # ``alt=sse`` must be passed as a query parameter. httpx's
            # ``params=`` REPLACES the whole query string, so carrying it
            # in the URL string would silently drop it — the response
            # would then be a single JSON array instead of an SSE
            # stream, yielding no text and aborting every answer.
            with self._get_client().stream(
                "POST",
                url,
                params={"key": self._api_key, "alt": "sse"},
                json=payload,
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    body = line[len("data:") :].strip()
                    if not body or body == "[DONE]":
                        continue
                    try:
                        data = json.loads(body)
                    except ValueError:
                        continue
                    try:
                        parts = data["candidates"][0]["content"]["parts"]
                    except (KeyError, IndexError, TypeError):
                        continue
                    for part in parts:
                        text = part.get("text", "")
                        if text:
                            yield text
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"Gemini API error ({exc.response.status_code}): "
                "check GEMINI_API_KEY and model configuration"
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Gemini request failed: {exc}") from exc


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
