"""Multilingual evaluation runner.

Seeds the fixture corpus (tests/fixtures/make_pdf SAMPLE_PAGE_1/2) through
the real ingestion pipeline, approves it, then measures per case:

- language detection (expected vs detected)
- retrieval lanes (semantic-only, keyword-only, hybrid): Recall@K, Precision@K, MRR, top-1 hit
- abstention correctness: answerable cases must not abstain; unanswerable
  cases must abstain *or* decline in-text without stating facts
- groundedness (live LLM only): expected facts present in the answer
- citation correctness: every [n] maps to a valid citation matching expected page
- per-language breakdown (en, ml, manglish)
- threshold sweep (0.40–0.65)

Modes:
  --offline   in-memory repo + Fake embedder + Fake LLM (no network/keys;
              semantic scores are meaningless here — retrieval metrics are
              keyword/fusion only. CI smoke.)
  (default)   live: settings from apps/api/.env (Supabase + Gemini).
              Seeds a "[eval]" document, approves, runs, archives it.

Writes evaluation/results.json and prints a summary table. Exit code 0
always (report, not gate) unless seeding itself fails.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

DATASET = REPO_ROOT / "evaluation" / "datasets" / "multilingual_qa.json"
RESULTS = REPO_ROOT / "evaluation" / "results.json"


def _declines(answer: str) -> bool:
    low = answer.lower()
    en_markers = (
        "could not find", "couldn't find", "no information",
        "not in the", "unable to find", "does not contain",
        "do not contain",
    )
    ml_markers = (
        "കണ്ടെത്താനായില്ല", "വിവരങ്ങൾ ഇല്ല", "വിവരം ഇല്ല",
        "ലഭ്യമല്ല", "ഉറപ്പായ ഒരു ഉത്തരം നൽകാൻ കഴിയില്ല",
    )
    manglish_markers = (
        "kandethaan kazhinjilla", "labhyamalla", "illa",
    )
    return (
        any(m in low for m in en_markers)
        or any(m in answer for m in ml_markers)
        or any(m in low for m in manglish_markers)
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="in-memory + fakes")
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument(
        "--out",
        default=None,
        help="Output JSON path (defaults to /tmp/results_offline.json for --offline, "
        "evaluation/results.json for live).",
    )
    args = ap.parse_args()
    out_path = Path(args.out) if args.out else (
        Path("/tmp/results_offline.json") if args.offline else RESULTS
    )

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
    from app.services.retrieval import RetrievalService, _fuse
    from tests.fixtures.make_pdf import SAMPLE_PAGE_1, SAMPLE_PAGE_2, make_pdf

    # Shared lane metrics (evaluation/lane_metrics.py): single definition
    # of Recall@K / Precision@K / MRR / citation correctness and averaging.
    sys.path.insert(0, str(REPO_ROOT / "evaluation"))
    from lane_metrics import aggregate, citation_correct
    from lane_metrics import lane_metrics as lane_scores

    ingestion = IngestionService(
        settings=settings, repository=repo, storage=storage,
        embedding_provider=embedder,
    )
    pdf = make_pdf([SAMPLE_PAGE_1, SAMPLE_PAGE_2])
    title = "[eval] Admissions fixture" if live else "Admission notice"
    result = ingestion.ingest_pdf(
        data=pdf, filename="m6-eval-fixture.pdf", title=title, category="admissions"
    )
    doc_id = result.document.id
    try:
        doc = repo.get_document(doc_id)
        doc.status = DocumentStatus.APPROVED
        repo.update_document(doc)

        retrieval = RetrievalService(repository=repo, embedding_provider=embedder)
        floor = settings.min_semantic_score if live else 0.0
        svc = AnswerService(retrieval=retrieval, llm=llm, min_semantic_score=floor)

        rows = []
        case_raw_hits = {}

        for case in cases:
            exp_page = case["expected_page"]
            q = case["question"]

            # Lane evaluations — shared helpers, explicit K-denominator
            # precision (sliced to top K, clamped to [0, 1], duplicates
            # counted per occurrence but never beyond K slots). Expected
            # page None (unanswerable) → recall/precision/MRR stay None.
            lanes = {}
            for lane_name, hit_list in [
                ("semantic", retrieval.search_semantic(q, top_k=args.top_k)),
                ("keyword", retrieval.search_keyword_only(q, top_k=args.top_k)),
                ("hybrid", retrieval.search(q, top_k=args.top_k)),
            ]:
                pages = [h.page_number for h in hit_list]
                best_sem = max((h.semantic_score for h in hit_list if h.semantic_score is not None), default=None)
                metrics = lane_scores(pages, exp_page, k=args.top_k)
                lanes[lane_name] = {
                    "retrieved_pages": pages,
                    "recall_at_k": metrics["recall_at_k"],
                    "top1_hit": metrics["top1_hit"],
                    "precision_at_k": metrics["precision_at_k"],
                    "mrr": metrics["mrr"],
                    "best_semantic_score": best_sem,
                }

            # Raw hits for threshold sweep simulation (uses query planner + coverage rerank)
            sem_raw = (
                retrieval.search_semantic(q, top_k=args.top_k * 2)
                if not retrieval.last_embedding_failed
                else []
            )
            kw_raw = retrieval.search_keyword_only(q, top_k=args.top_k * 2)
            case_raw_hits[case["id"]] = _fuse(sem_raw, kw_raw)

            hybrid_data = lanes["hybrid"]
            pages = hybrid_data["retrieved_pages"]
            best_sem = hybrid_data["best_semantic_score"]

            ans = svc.ask(q, top_k=args.top_k)
            facts_ok = None
            if live and not case["must_not_answer"]:
                low = ans.answer.lower()
                facts_ok = all(f.lower() in low for f in case["expected_facts"])

            # Citation correctness via the shared helper. Every [n] marker
            # must resolve to a citation; an out-of-range marker resolves
            # to an invalid page (None) so it fails the check. Unanswerable
            # cases are correct only when nothing was cited.
            cited_indices = [int(m) for m in re.findall(r'\[(\d+)\]', ans.answer)]
            if ans.abstained:
                cited_pages = [c.page_number for c in ans.citations] if ans.citations else []
                if cited_indices:
                    cited_pages = cited_pages or [None]
                citation_ok = len(cited_pages) == 0 and not cited_indices
            else:
                cited_pages = [
                    ans.citations[i - 1].page_number
                    if 1 <= i <= len(ans.citations)
                    else None
                    for i in cited_indices
                ]
                citation_ok = citation_correct(cited_pages, exp_page, abstained=False)

            rows.append({
                "id": case["id"],
                "language_expected": case["language"],
                "language_detected": detect_language(q),
                "expected_page": exp_page,
                "retrieved_pages": pages,
                "top1_hit": hybrid_data["top1_hit"],
                "recall_at_k": hybrid_data["recall_at_k"],
                "precision_at_k": hybrid_data["precision_at_k"],
                "mrr": hybrid_data["mrr"],
                "lanes": lanes,
                "best_semantic_score": best_sem,
                "abstained": ans.abstained,
                "declined_in_text": _declines(ans.answer),
                "answer_language_field": ans.language,
                "facts_present": facts_ok,
                "citation_correct": citation_ok,
                "answer_preview": ans.answer[:200],
            })

        # --- summary -----------------------------------------------------
        answerable = [r for r in rows if r["expected_page"] is not None]
        unanswerable = [r for r in rows if r["expected_page"] is None]
        def rate(items, key):
            return (sum(1 for r in items if r[key]) / len(items)) if items else None

        # Numeric metrics are averaged via lane_metrics.aggregate (skips
        # None; unanswerable rows carry None and never enter these means).
        def lane_agg(items, lane, key):
            """Mean of a per-lane metric over rows (None values skipped)."""
            return aggregate([r["lanes"][lane] for r in items], key)

        # Per-language breakdown
        languages = sorted({r["language_expected"] for r in rows})
        language_breakdown = {}
        for lang in languages:
            lang_rows = [r for r in rows if r["language_expected"] == lang]
            lang_answerable = [r for r in lang_rows if r["expected_page"] is not None]
            language_breakdown[lang] = {
                "cases": len(lang_rows),
                "recall_at_k_answerable": rate(lang_answerable, "recall_at_k"),
                "precision_at_k_answerable": aggregate(lang_answerable, "precision_at_k"),
                "precision_by_lane": {
                    lane: lane_agg(lang_answerable, lane, "precision_at_k")
                    for lane in ("semantic", "keyword", "hybrid")
                },
                "mrr_answerable": aggregate(lang_answerable, "mrr"),
                "abstention_rate": rate(lang_rows, "abstained"),
                "citation_correctness_rate": rate(lang_rows, "citation_correct"),
            }

        # Threshold sweep (0.40 to 0.65)
        thresholds = [0.40, 0.425, 0.45, 0.475, 0.50, 0.525, 0.55, 0.575, 0.60, 0.625, 0.65]
        threshold_sweep = []
        for t in thresholds:
            ans_non_abstain_count = 0
            unans_abstain_count = 0
            for case in cases:
                raw = case_raw_hits[case["id"]]
                filtered = []
                for chunk in raw:
                    if chunk.semantic_score is not None and chunk.semantic_score >= t:
                        doc = repo.get_document(chunk.document_id)
                        status = getattr(doc.status, "value", doc.status) if doc else None
                        if doc is not None and status == "approved" and doc.is_current:
                            filtered.append(chunk)
                top_chunks = filtered[:args.top_k]
                has_hits = len(top_chunks) > 0
                if case["expected_page"] is not None:
                    if has_hits:
                        ans_non_abstain_count += 1
                else:
                    if not has_hits:
                        unans_abstain_count += 1

            ans_non_abstain_rate = (ans_non_abstain_count / len(answerable)) if answerable else None
            unans_abstain_rate = (unans_abstain_count / len(unanswerable)) if unanswerable else None
            threshold_sweep.append({
                "threshold": t,
                "answerable_non_abstain_rate": ans_non_abstain_rate,
                "unanswerable_abstain_rate": unans_abstain_rate,
            })

        summary = {
            "mode": "live" if live else "offline",
            "model": settings.gemini_model,
            "cases": len(rows),
            "language_detection_accuracy": (
                sum(1 for r in rows if r["language_detected"] == r["language_expected"]) / len(rows)
            ),
            "recall_at_k_answerable": rate(answerable, "recall_at_k"),
            "precision_at_k_answerable": aggregate(answerable, "precision_at_k"),
            "precision_by_lane": {
                lane: lane_agg(answerable, lane, "precision_at_k")
                for lane in ("semantic", "keyword", "hybrid")
            },
            "mrr_answerable": aggregate(answerable, "mrr"),
            "top1_answerable": rate(answerable, "top1_hit"),
            "correct_non_abstain_answerable": rate([r for r in answerable], "abstained"),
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
            "citation_correctness_rate": rate(rows, "citation_correct"),
            "language_breakdown": language_breakdown,
            "threshold_sweep": threshold_sweep,
        }
        # correct_non_abstain = fraction of answerable NOT abstained:
        summary["correct_non_abstain_answerable"] = 1 - summary["correct_non_abstain_answerable"] \
            if summary["correct_non_abstain_answerable"] is not None else None

        out_path.write_text(
            json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        print(json.dumps(summary, indent=2, ensure_ascii=False))
        print(f"\nWrote {out_path}")
        for r in rows:
            print(f"  {r['id']:<34} lang={r['language_detected']:<9} exp_page={r['expected_page']} "
                  f"pages={r['retrieved_pages']} sem={r['best_semantic_score']} abst={r['abstained']} "
                  f"cit_ok={r['citation_correct']}")
        return 0
    finally:
        if live:
            repo.archive_document(doc_id)
            print("eval document archived (corpus clean)")


if __name__ == "__main__":
    raise SystemExit(main())
