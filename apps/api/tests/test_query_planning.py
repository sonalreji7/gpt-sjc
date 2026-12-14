"""Tests for the keyword-lane query planner and coverage reranking.

These cover the defect that made natural-language questions abstain:
the raw question was forwarded to ``websearch_to_tsquery``, where a bare
sentence is ANDed, so a question matched only if a single chunk contained
*every* word (including "what", "must", "bring").
"""

from __future__ import annotations

import uuid

from ingestion.embeddings.provider import FakeEmbeddingProvider

from app.db.models import Document, DocumentContent, SourceType
from app.db.repositories import InMemoryRepository
from app.services.query import (
    build_fts_query,
    coverage_score,
    plan_terms,
    term_coverage,
    tokenize,
)
from app.services.retrieval import MIN_KEYWORD_COVERAGE, RetrievalService

ADMISSION_TEXT = (
    "Make sure you carry all the required documents and have made the fee "
    "payment. Sports quota candidates report at the Jimmy George Sports "
    "Pavilion near the college ground."
)


class TestTokenize:
    def test_keeps_malayalam_conjuncts_intact(self):
        """A ``\\w`` regex splits Malayalam at the virama and destroys it."""
        tokens = tokenize("പ്രവേശന സമയത്ത് രേഖകൾ")
        assert tokens == ["പ്രവേശന", "സമയത്ത്", "രേഖകൾ"]

    def test_splits_on_punctuation(self):
        assert tokenize("admission, documents: required!") == [
            "admission",
            "documents",
            "required",
        ]

    def test_empty_input(self):
        assert tokenize("") == []
        assert tokenize("   ,.; ") == []


class TestPlanTerms:
    def test_drops_interrogatives_and_function_words(self):
        terms = plan_terms("What documents are required at admission?")
        assert "what" not in terms
        assert "are" not in terms
        assert "at" not in terms
        assert "documents" in terms
        assert "required" in terms
        assert "admission" in terms

    def test_keeps_content_words_in_first_appearance_order(self):
        terms = plan_terms("admission interview requirements documents")
        assert terms == ["admission", "interview", "requirements", "documents"]

    def test_keeps_short_acronyms(self):
        terms = plan_terms("What are the PG admission dates for UG?")
        assert "pg" in terms
        assert "ug" in terms

    def test_drops_single_letters_that_are_not_acronyms(self):
        terms = plan_terms("a b c documents")
        assert terms == ["documents"]

    def test_preserves_non_english_script(self):
        terms = plan_terms("പ്രവേശന സമയത്ത് രേഖകൾ")
        assert "പ്രവേശന" in terms
        assert "രേഖകൾ" in terms

    def test_empty_and_blank_input(self):
        assert plan_terms("") == []
        assert plan_terms("   ") == []
        assert plan_terms("what is the?") == []

    def test_caps_number_of_terms(self):
        terms = plan_terms(" ".join(f"term{i}" for i in range(50)))
        assert len(terms) <= 10


class TestBuildFtsQuery:
    def test_joins_with_or(self):
        # "documents" also emits its singular variant "document" (see
        # _variants), so the query is not a bare two-term join.
        assert build_fts_query(["admission", "documents"]) == (
            '"admission" or "documents" or "document"'
        )

    def test_quotes_every_term(self):
        q = build_fts_query(["admission", "documents"])
        # Each emitted term (incl. the "document" variant) is quoted.
        assert q.count('"') == 6

    def test_prevents_tsquery_operator_injection(self):
        """User text must never be able to inject tsquery operators."""
        q = build_fts_query(["admission", "&", "!", "document:*", "(x)", "a'b"])
        for op in ("&", "!", ":*", "(", ")", "'"):
            assert op not in q.replace('"', "")
        # Only alphanumeric tokens survive.
        assert q == '"admission"'

    def test_empty_terms_produce_empty_query(self):
        assert build_fts_query([]) == ""
        assert build_fts_query(["", "  "]) == ""

    def test_includes_plural_variants(self):
        q = build_fts_query(["admissions"])
        assert '"admissions"' in q
        assert '"admission"' in q


class TestCoverage:
    def test_exact_term_match(self):
        matched, coverage = term_coverage("admission documents required", ["documents"])
        assert matched == {"documents"}
        assert coverage == 1.0

    def test_stem_match_tolerates_inflection(self):
        """The FTS index is English-stemmed, so 'required' matches 'requir'."""
        _, coverage = term_coverage("all the required documents", ["required"])
        assert coverage == 1.0

    def test_partial_coverage(self):
        matched, coverage = term_coverage("admission interview", ["admission", "documents"])
        assert matched == {"admission"}
        assert coverage == 0.5

    def test_no_terms_is_zero(self):
        assert coverage_score("anything", []) == 0.0


def _repo_with_chunks() -> InMemoryRepository:
    repo = InMemoryRepository()
    doc = Document(
        id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        title="Admission Interview Instructions UG",
        content_hash="a" * 64,
        source_type=SourceType.CRAWL,
        status="approved",
        is_current=True,
    )
    repo.create_document(doc)
    repo.add_contents(
        [
            DocumentContent(
                id=uuid.UUID("22222222-2222-2222-2222-222222222222"),
                document_id=doc.id,
                content=ADMISSION_TEXT,
                chunk_index=0,
                section_title="Instructions",
            )
        ]
    )
    return repo


class TestRetrievalKeywordLane:
    def test_natural_language_question_returns_evidence(self):
        """The regression: this exact question used to abstain."""
        svc = RetrievalService(
            repository=_repo_with_chunks(),
            embedding_provider=FakeEmbeddingProvider(dim=1024),
        )
        hits = svc.search_keyword_only(
            "What documents must I bring to the admission interview?", top_k=5
        )
        assert hits, "a natural-language question must not return zero rows"
        assert hits[0].document_title == "Admission Interview Instructions UG"

    def test_question_words_are_not_required(self):
        svc = RetrievalService(
            repository=_repo_with_chunks(),
            embedding_provider=FakeEmbeddingProvider(dim=1024),
        )
        assert svc.search_keyword_only("what documents must i bring", top_k=5)

    def test_unrelated_question_returns_no_evidence(self):
        svc = RetrievalService(
            repository=_repo_with_chunks(),
            embedding_provider=FakeEmbeddingProvider(dim=1024),
        )
        hits = svc.search_keyword_only("hostel mess menu wednesday lunch", top_k=5)
        assert hits == []

    def test_blank_query_returns_nothing(self):
        svc = RetrievalService(
            repository=_repo_with_chunks(),
            embedding_provider=FakeEmbeddingProvider(dim=1024),
        )
        assert svc.search_keyword_only("   ", top_k=5) == []
        assert svc.search_keyword_only("", top_k=5) == []

    def test_pending_documents_are_never_returned(self):
        repo = _repo_with_chunks()
        doc = repo.get_document(uuid.UUID("11111111-1111-1111-1111-111111111111"))
        doc.status = "pending"
        repo.update_document(doc)
        svc = RetrievalService(
            repository=repo,
            embedding_provider=FakeEmbeddingProvider(dim=1024),
        )
        assert svc.search_keyword_only("required documents admission", top_k=5) == []

    def test_coverage_threshold_constant_is_sane(self):
        assert 0 < MIN_KEYWORD_COVERAGE < 1
