"""M6 multilingual evaluation runner.

Seeds the fixture corpus (tests/fixtures/make_pdf SAMPLE_PAGE_1/2) through
the real ingestion pipeline, approves it, then measures per case:

- language detection (expected vs detected)
- retrieval: is the expected page in the top-k? top-1 page? best semantic
  score (for floor calibration)
- abstention correctness: answerable cases must not abstain; unanswerable
  cases must abstain *or* decline in-text without stating facts
- groundedness (live LLM only): expected facts present in the answer

Modes:
  --offline   in-memory repo + Fake embedder + Fake LLM (no network/keys;
              semantic scores are meaningless here — retrieval metrics are
              keyword/fusion only. CI smoke.)
  (default)   live: settings from apps/api/.env (Supabase + Gemini).
              Seeds a "[M6 eval]" document, approves, runs, archives it.

Writes evaluation/results.json and prints a summary table. Exit code 0
always (report, not gate) unless seeding itself fails.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

DATASET = REPO_ROOT / "evaluation" / "datasets" / "multilingual_qa.json"
RESULTS = REPO_ROOT / "evaluation" / "results.json"


def _declines(answer: str) -> bool:
    low = answer.lower()
    return ("could not find" in low or "couldn't find" in low
            or "no information" in low or "not in the" in low
            or "unable to find" in low or "does not contain" in low
            or "do not contain" in low)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="in-memory + fakes")
    ap.add_argument("--top-k", type=int, default=5)
    args = ap.parse_args()

    cases = json.loads(DATASET.read_text(encoding="utf-8"))["cases"]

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
    from app.services.retrieval import RetrievalService
    from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf

    ingestion = IngestionService(
        settings=settings, repository=repo, storage=storage,
        embedding_provider=embedder,
    )
    pdf = make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])
    title = "[M6 eval] Admissions fixture" if live else "Admission notice"
    result = ingestion.ingest_pdf(
        data=pdf, filename="m6-eval-fixture.pdf", title=title, category="admissions"
    )
    doc_id = result.document.id
    try:
        doc = repo.get_document(doc_id)
        doc.status = DocumentStatus.APPROVED
        repo.update_document(doc)

        retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
        svc = AnswerService(retrieval=retrieval, llm=llm)  # floor 0: raw evidence

        rows = []
        for case in cases:
            hits = retrieval.search(case["question"], top_k=args.top_k)
            pages = [h.page_number for h in hits]
            best_sem = max((h.semantic_score for h in hits if h.semantic_score is not None), default=None)
            exp_page = case["expected_page"]
            ans = svc.ask(case["question"], top_k=args.top_k)
            facts_ok = None
            if live and not case["must_not_answer"]:
                low = ans.answer.lower()
                facts_ok = all(f.lower() in low for f in case["expected_facts"])
            rows.append({
                "id": case["id"],
                "language_expected": case["language"],
                "language_detected": detect_language(case["question"]),
                "expected_page": exp_page,
                "retrieved_pages": pages,
                "top1_hit": bool(exp_page and pages and pages[0] == exp_page),
                "recall_at_k": bool(exp_page and exp_page in pages),
                "best_semantic_score": best_sem,
                "abstained": ans.abstained,
                "declined_in_text": _declines(ans.answer),
                "answer_language_field": ans.language,
                "facts_present": facts_ok,
                "answer_preview": ans.answer[:200],
            })

        # --- summary -----------------------------------------------------
        answerable = [r for r in rows if r["expected_page"] is not None]
        unanswerable = [r for r in rows if r["expected_page"] is None]
        def rate(items, key):
            return (sum(1 for r in items if r[key]) / len(items)) if items else None

        summary = {
            "mode": "live" if live else "offline",
            "model": settings.gemini_model,
            "cases": len(rows),
            "language_detection_accuracy": rate(rows, "language_detected") if False else
                sum(1 for r in rows if r["language_detected"] == r["language_expected"]) / len(rows),
            "recall_at_k_answerable": rate(answerable, "recall_at_k"),
            "top1_answerable": rate(answerable, "top1_hit"),
            "correct_non_abstain_answerable": rate([r for r in answerable], "abstained") ,
            "unanswerable_abstain_or_decline": (
                sum(1 for r in unanswerable if r["abstained"] or r["declined_in_text"])
                / len(unanswerable) if unanswerable else None
            ),
            "best_semantic_answerable_min": min(
                (r["best_semantic_score"] for r in answerable if r["best_semantic_score"] is not None),
                default=None),
            "best_semantic_unanswerable_max": max(
                (r["best_semantic_score"] for r in unanswerable if r["best_semantic_score"] is not None),
                default=None),
        }
        # correct_non_abstain = fraction of answerable NOT abstained:
        summary["correct_non_abstain_answerable"] = 1 - summary["correct_non_abstain_answerable"] \
            if summary["correct_non_abstain_answerable"] is not None else None

        RESULTS.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")

        print(json.dumps(summary, indent=2, ensure_ascii=False))
        print(f"\nWrote {RESULTS}")
        for r in rows:
            print(f"  {r['id']:<34} lang={r['language_detected']:<9} exp_page={r['expected_page']} "
                  f"pages={r['retrieved_pages']} sem={r['best_semantic_score']} abst={r['abstained']}")
        return 0
    finally:
        if live:
            repo.archive_document(doc_id)
            print("eval document archived (corpus clean)")


if __name__ == "__main__":
    raise SystemExit(main())
