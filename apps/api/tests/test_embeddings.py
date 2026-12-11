"""Tests for the embedding provider seam."""

from ingestion.embeddings.provider import FakeEmbeddingProvider


def test_fake_provider_is_deterministic_and_normalised():
    provider = FakeEmbeddingProvider(dim=64)
    first = provider.embed_texts(["hello world"])
    second = provider.embed_texts(["hello world"])
    assert first == second
    assert len(first[0]) == 64
    norm = sum(v * v for v in first[0]) ** 0.5
    assert abs(norm - 1.0) < 1e-6


def test_fake_provider_distinguishes_texts():
    provider = FakeEmbeddingProvider(dim=64)
    vectors = provider.embed_texts(["admissions", "examinations"])
    assert vectors[0] != vectors[1]
