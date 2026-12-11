"""Multilingual evaluation runner.

Seeds the synthetic fixture corpus (evaluation/datasets/synthetic_corpus.json
-- fictional "Example College Baumster" documents, example.invalid URLs,
invented dates; NEVER production data) through the real ingestion pipeline,
approves them, then measures per case:

- language detection (expected vs detected, and the answer language field)
- query classification (category / requires_live_check / is_general_knowledge
  vs the dataset's expected values; expected category "general" matches a
  detected None, since the classifier leaves general questions uncategorized)
- retrieval: expected page/title/section/url/date in the top-k? top-1?
  best semantic score (for floor calibration)
- abstention correctness: answerable cases must not abstain; unanswerable
  cases must abstain *or* decline in-text without stating facts
- citation correctness: title / page / section / url / published-date of the
  citations returned with the answer, plus [n] marker coverage
- groundedness: expected facts present in the answer (live LLM). Offline the
  FakeLLM echoes the top evidence excerpt, so facts are checked against the
  answer AND the retrieved evidence text, and labelled accordingly.

Modes:
  --offline   in-memory repo + Fake embedder + Fake LLM (no network/keys;
              semantic scores are meaningless here -- retrieval metrics are
              keyword/fusion only. CI smoke. NOTE: with the FakeLLM echoing
              evidence, unanswerable cases are expected NOT to abstain --
              abstention quality is only measurable with a real LLM.)
  (default)   live: settings from apps/api/.env (Supabase + Gemini).
              Seeds "[eval] SYNTHETIC" documents, approves, runs, archives.

Writes evaluation/results.json and prints a summary table. Exit code 0
always (report, not gate) unless seeding itself fails (2 if live mode is
not configured).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

DATASET = REPO_ROOT / "evaluation" / "datasets" / "multilingual_qa.json"
CORPUS = REPO_ROOT / "evaluation" / "datasets" / "synthetic_corpus.json"
RESULTS = REPO_ROOT / "evaluation" / "results.json"

# Decline phrasings across the supported languages (en / ml script / manglish).
_DECLINE_EN = (
    "could not find", "couldn't find", "could not be found", "no information",
    "not in the", "unable to find", "does not contain", "do not contain",
    "not mentioned", "not available in", "no approved",
)
_DECLINE_ML = (
    "കണ്ടെത്താനായില്ല", "കണ്ടെത്താൻ കഴിഞ്ഞില്ല", "വിവരങ്ങൾ ലഭ്യമല്ല",
    "വിവരങ്ങൾ ഇല്ല", "ലഭ്യമല്ല", "രേഖകളിൽ ഇല്ല", "പരാമർശമില്ല",
)
_DECLINE_MANGLISH = (
    "kandupidik", "kandupidikk", "kittilla", "illa enn",
)


def _declines(answer: str) -> bool:
    low = answer.lower()
    if any(p in low for p in _DECLINE_EN):
        return True
    if any(p in answer for p in _DECLINE_ML):
        return True
    return any(p in low for p in _DECLINE_MANGLISH)


def _category_ok(expected: str | None, detected: str | None) -> bool:
    if expected == "general":
        return detected in (None, "general")
    return expected == detected


def _iso(value) -> str:
    """published_at may be a datetime (retrieval hits) or ISO str (citations)."""
    if value is None:
        return ""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _section_of(cit) -> str:
    return (getattr(cit, "section_path", None) or getattr(cit, "section_title", None)
            or getattr(cit, "document_title", None) or "")


def _rate(items: list[dict], key: str) -> float | None:
    vals = [r.get(key) for r in items if r.get(key) is not None]
    return (sum(1 for v in vals if v) / len(vals)) if vals else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="in-memory + fakes")
    ap.add_argument("--top-k", type=int, default=5)
    args = ap.parse_args()

    cases = json.loads(DATASET.read_text(encoding="utf-8"))["cases"]
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))["documents"]
    # expected published date (YYYY-MM-DD prefix) per document title
    date_by_title = {
        d["title"]: d["published_at"][:10] for d in corpus if d.get("published_at")
    }

    if args.offline:
        # Deterministic local stack — no .env required.
        os.chdir(REPO_ROOT / "apps" / "api")
        from app.core.config import Settings
        from app.db.repositories import InMemoryRepository
        from app.services.llm import FakeLLMProvider
        from app.services.storage import MemoryStorage

        from ingestion.embeddings.provider import FakeEmbeddingProvider

        settings = Settings(_env_file=None, embedding_provider="fake",
                            ai_provider="fake")
        repo = InMemoryRepository()
        storage = MemoryStorage()
        embedder = FakeEmbeddingProvider(dim=settings.embedding_dim)
        llm = FakeLLMProvider()
        live = False
    else:
        os.chdir(REPO_ROOT / "apps" / "api")  # Settings env_file=".env" is cwd-relative
        from app.core.config import get_settings

        get_settings.cache_clear()
        settings = get_settings()
        if not settings.supabase_configured:
            print("ERROR: live eval needs Supabase configured in apps/api/.env "
                  "(or run --offline).", file=sys.stderr)
            return 2
        from app.db.repositories import build_repository
        from app.services.llm import build_llm_provider
        from app.services.storage import build_storage

        from ingestion.embeddings.provider import build_embedding_provider

        repo = build_repository(settings)
        storage = build_storage(settings)
        embedder = build_embedding_provider(settings)
        llm = build_llm_provider(settings)
        live = True

    from app.db.models import DocumentStatus
    from app.services.answer import AnswerService
    from app.services.ingestion import IngestionService
    from app.services.language import detect_language
    from app.services.query_classification import classify_query
    from app.services.retrieval import RetrievalService
    from tests.fixtures.make_pdf import make_pdf

    ingestion = IngestionService(
        settings=settings, repository=repo, storage=storage,
        embedding_provider=embedder,
    )

    seeded_ids: list[str] = []
    try:
        for spec in corpus:
            title = f"[eval] SYNTHETIC {spec['title']}" if live else spec["title"]
            published = None
            if spec.get("published_at"):
                published = datetime.fromisoformat(spec["published_at"])
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
            if spec.get("format") == "pdf":
                result = ingestion.ingest_pdf(
                    data=make_pdf(spec["pages"]),
                    filename=f"{spec['id']}.pdf",
                    title=title,
                    category=spec.get("category"),
                    published_at=published,
                )
            else:
                result = ingestion.ingest_html(
                    data=spec["html"].encode("utf-8"),
                    title=title,
                    url=spec["url"],
                    category=spec.get("category"),
                )
            doc_id = result.document.id
            seeded_ids.append(doc_id)
            doc = repo.get_document(doc_id)
            doc.status = DocumentStatus.APPROVED
            repo.update_document(doc)

        retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
        svc = AnswerService(retrieval=retrieval, llm=llm)  # floor 0: raw evidence

        rows = []
        for case in cases:
            question = case["question"]
            cl = classify_query(question)
            # Mirror AnswerService.ask: retrieval uses the classified category.
            hits = retrieval.search(question, top_k=args.top_k, category=cl.category)
            pages = [h.page_number for h in hits]
            titles = [h.document_title for h in hits]
            best_sem = max((h.semantic_score for h in hits if h.semantic_score is not None), default=None)
            exp_page = case.get("expected_page")
            exp_doc = case.get("expected_document_title")
            exp_section = case.get("expected_section")
            exp_url = case.get("expected_source_url")
            exp_date = date_by_title.get(exp_doc) if exp_doc else None

            hit_title = bool(exp_doc and exp_doc in titles)
            hit_section = bool(exp_section and any(
                exp_section in (h.section_path or h.section_title or h.document_title or "")
                for h in hits))
            hit_url = bool(exp_url and any(h.source_url == exp_url for h in hits))
            hit_date = bool(exp_date and any(
                _iso(h.published_at).startswith(exp_date) for h in hits))

            ans = svc.ask(question, top_k=args.top_k)
            cits = ans.citations or []
            cit_rows = [{
                "index": c.index,
                "document_title": c.document_title,
                "page_number": c.page_number,
                "section_title": c.section_title,
                "section_path": c.section_path,
                "source_url": c.source_url,
                "published_at": c.published_at,
                "category": c.category,
            } for c in cits]
            cit_title = (any(c.document_title == exp_doc for c in cits)
                         if exp_doc else None)
            cit_page = (any(c.page_number == exp_page for c in cits)
                        if exp_page is not None else None)
            cit_section = (any(exp_section in _section_of(c) for c in cits)
                           if exp_section else None)
            cit_url = (any(c.source_url == exp_url for c in cits)
                       if exp_url else None)
            cit_date = (any(_iso(c.published_at).startswith(exp_date) for c in cits)
                        if exp_date else None)
            markers = {int(m) for m in re.findall(r"\[(\d+)\]", ans.answer or "")}
            cit_indexes = {c.index for c in cits}
            # Every [n] marker in the answer must resolve to a returned
            # citation (the citation list may legitimately be a superset of
            # the markers the LLM chose to use).
            index_coverage = bool(cit_indexes) and bool(markers) and markers <= cit_indexes

            # Groundedness: live = answer text only (English facts; known
            # false-negatives on ml answers). Offline the FakeLLM echoes the
            # top excerpt, so also check the retrieved evidence text.
            facts_expected = case.get("expected_facts") or []
            facts_in_answer = None
            facts_in_evidence = None
            if facts_expected and not case.get("must_not_answer"):
                low = (ans.answer or "").lower()
                facts_in_answer = all(f.lower() in low for f in facts_expected)
                ev = " ".join(h.content for h in hits).lower()
                facts_in_evidence = all(f.lower() in ev for f in facts_expected)
            facts_ok = facts_in_answer if live else (
                bool(facts_in_answer or facts_in_evidence) if facts_expected else None)

            conflict_alt_seen = None
            if case.get("expected_facts_alternatives"):
                low = (ans.answer or "").lower()
                conflict_alt_seen = any(f.lower() in low for f in case["expected_facts_alternatives"])

            rows.append({
                "id": case["id"],
                "topic": case.get("topic"),
                "language_expected": case["language"],
                "language_detected": detect_language(question),
                "answer_language_field": ans.language,
                "expected_category": case.get("expected_category"),
                "detected_category": ans.query_category,
                "category_correct": _category_ok(case.get("expected_category"), ans.query_category),
                "expected_live": case.get("expected_live"),
                "requires_live_check": ans.requires_live_check,
                "live_correct": (ans.requires_live_check == case.get("expected_live"))
                    if case.get("expected_live") is not None else None,
                "expected_gk": case.get("expected_gk"),
                "is_general_knowledge": ans.is_general_knowledge,
                "gk_correct": (ans.is_general_knowledge == case.get("expected_gk"))
                    if case.get("expected_gk") is not None else None,
                "ambiguous": cl.ambiguous,
                "live_check_status": ans.live_check_status,
                "expected_page": exp_page,
                "retrieved_pages": pages,
                "retrieved_titles": titles,
                # None (excluded from rates) for HTML cases with no page.
                "top1_hit": (bool(pages and pages[0] == exp_page) if exp_page is not None else None),
                "recall_at_k": (bool(exp_page in pages) if exp_page is not None else None),
                "retrieval_title_hit": hit_title if exp_doc else None,
                "retrieval_section_hit": hit_section if exp_section else None,
                "retrieval_url_hit": hit_url if exp_url else None,
                "retrieval_date_hit": hit_date if exp_date else None,
                "best_semantic_score": best_sem,
                "abstained": ans.abstained,
                "declined_in_text": _declines(ans.answer or ""),
                "facts_present": facts_ok,
                "facts_in_answer": facts_in_answer,
                "facts_in_evidence": facts_in_evidence,
                "conflict_alternative_seen": conflict_alt_seen,
                "citations": cit_rows,
                "citation_title_correct": cit_title,
                "citation_page_correct": cit_page,
                "citation_section_correct": cit_section,
                "citation_url_correct": cit_url,
                "citation_date_correct": cit_date,
                "citation_index_coverage": index_coverage if cits else None,
                "must_not_answer": bool(case.get("must_not_answer")),
                "answer_preview": (ans.answer or "")[:200],
            })

        # --- summary -----------------------------------------------------
        answerable = [r for r in rows if not r["must_not_answer"]]
        unanswerable = [r for r in rows if r["must_not_answer"]]

        def by_topic() -> dict:
            out: dict[str, dict] = {}
            for r in rows:
                out.setdefault(r["topic"] or "?", []).append(r)
            return {k: {"cases": len(v),
                        "language_accuracy": _rate(v, "language_detected") if False else
                          round(sum(1 for x in v if x["language_detected"] == x["language_expected"]) / len(v), 4),
                        "category_accuracy": _rate(v, "category_correct"),
                        "live_accuracy": _rate(v, "live_correct"),
                        "gk_accuracy": _rate(v, "gk_correct"),
                        "recall_at_k": _rate(v, "recall_at_k"),
                        "unanswerable_abstain_or_decline":
                            _rate([x for x in v if x["must_not_answer"]], "abstained")
                            if any(x["must_not_answer"] for x in v) else None}
                    for k, v in sorted(out.items())}

        def by_language() -> dict:
            out: dict[str, dict] = {}
            for r in rows:
                out.setdefault(r["language_expected"], []).append(r)
            return {k: {"cases": len(v),
                        "language_accuracy":
                          round(sum(1 for x in v if x["language_detected"] == x["language_expected"]) / len(v), 4),
                        "category_accuracy": _rate(v, "category_correct"),
                        "live_accuracy": _rate(v, "live_correct"),
                        "gk_accuracy": _rate(v, "gk_correct")}
                    for k, v in sorted(out.items())}

        summary = {
            "mode": "live" if live else "offline",
            "model": settings.gemini_model,
            "cases": len(rows),
            "answerable_cases": len(answerable),
            "unanswerable_cases": len(unanswerable),
            "cases_by_topic": {t: sum(1 for c in cases if c.get("topic") == t)
                               for t in sorted({c.get("topic") for c in cases})},
            "cases_by_language": {lg: sum(1 for c in cases if c["language"] == lg)
                                  for lg in sorted({c["language"] for c in cases})},
            "language_detection_accuracy":
                round(sum(1 for r in rows if r["language_detected"] == r["language_expected"]) / len(rows), 4),
            "answer_language_field_accuracy":
                round(sum(1 for r in rows if r["answer_language_field"] == r["language_expected"]) / len(rows), 4),
            "classification_category_accuracy": _rate(rows, "category_correct"),
            "live_check_flag_accuracy": _rate(rows, "live_correct"),
            "general_knowledge_flag_accuracy": _rate(rows, "gk_correct"),
            "recall_at_k_answerable": _rate(answerable, "recall_at_k"),
            "top1_answerable": _rate(answerable, "top1_hit"),
            "correct_non_abstain_answerable":
                (round(1 - _rate(answerable, "abstained"), 4)
                 if _rate(answerable, "abstained") is not None else None),
            "unanswerable_abstain_or_decline": (
                round(sum(1 for r in unanswerable if r["abstained"] or r["declined_in_text"])
                      / len(unanswerable), 4) if unanswerable else None
            ),
            "facts_present_answerable": _rate(answerable, "facts_present"),
            "citation_title_accuracy_answerable": _rate(answerable, "citation_title_correct"),
            "citation_page_accuracy_answerable": _rate(answerable, "citation_page_correct"),
            "citation_section_accuracy_answerable": _rate(answerable, "citation_section_correct"),
            "citation_url_accuracy_answerable": _rate(answerable, "citation_url_correct"),
            "citation_date_accuracy_answerable": _rate(answerable, "citation_date_correct"),
            "citation_index_coverage_rate": _rate(rows, "citation_index_coverage"),
            "retrieval_title_hit_answerable": _rate(answerable, "retrieval_title_hit"),
            "retrieval_section_hit_answerable": _rate(answerable, "retrieval_section_hit"),
            "retrieval_url_hit_answerable": _rate(answerable, "retrieval_url_hit"),
            "retrieval_date_hit_answerable": _rate(answerable, "retrieval_date_hit"),
            "best_semantic_answerable_min": min(
                (r["best_semantic_score"] for r in answerable if r["best_semantic_score"] is not None),
                default=None),
            "best_semantic_unanswerable_max": max(
                (r["best_semantic_score"] for r in unanswerable if r["best_semantic_score"] is not None),
                default=None),
            "by_topic": by_topic(),
            "by_language": by_language(),
            "notes": (
                "Offline: FakeLLM echoes top evidence and semantic floor is 0, "
                "so unanswerable abstention is expected near 0; semantic scores "
                "are hash-embedding noise. Live: English fact check has known "
                "ml false-negatives."
            ),
        }

        RESULTS.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")

        print(json.dumps(summary, indent=2, ensure_ascii=False))
        print(f"\nWrote {RESULTS}")
        for r in rows:
            print(f"  {r['id']:<34} lang={r['language_detected']:<9} cat={r['detected_category']} "
                  f"live={r['requires_live_check']} gk={r['is_general_knowledge']} "
                  f"exp_page={r['expected_page']} pages={r['retrieved_pages']} "
                  f"cit_title={r['citation_title_correct']} abst={r['abstained']} decl={r['declined_in_text']}")
        return 0
    finally:
        if live:
            for seeded in seeded_ids:
                try:
                    repo.archive_document(seeded)
                except Exception:
                    pass
            print(f"eval documents archived ({len(seeded_ids)} synthetic docs, corpus clean)")


if __name__ == "__main__":
    raise SystemExit(main())
