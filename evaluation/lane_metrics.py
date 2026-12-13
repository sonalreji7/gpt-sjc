"""Lane-isolated retrieval metrics + threshold sweep (Phase 1 / Phase 4).

Pure functions over plain data (page numbers / scores) so they unit-test
without network, DB, or LLM. Used by ``run_evaluation.py`` to measure the
semantic, keyword and hybrid (RRF) lanes independently, and to sweep the
semantic abstention floor.

Definitions (per case, against ``expected_page``):
- Recall@K: expected page appears in the top-k retrieved pages.
- Precision@K: (retrieved chunks on the expected page within the top K)
  / K, always in [0, 1]. The list is sliced to K before counting, so
  duplicate retrieved documents (or an untruncated list longer than K)
  can never push it above 1. Denominator is K itself (not
  len(retrieved)): when fewer than K results come back, missing slots
  count as non-relevant. Empty results → 0.0. When ``k`` is omitted it
  defaults to ``len(pages)`` (precision over what was actually
  returned); pass the evaluation cut-off explicitly when known.
- MRR: 1/(rank of first expected-page hit), 0 if absent.
- Citation correctness: for an answered case, the cited pages contain the
  expected page; every cited index must resolve to a citation whose page
  matches the expected page.
- Threshold sweep: for each candidate floor, count answerable cases that
  would be (correctly) kept and unanswerable cases that would be
  (incorrectly) kept, using each case's best semantic score. Cases with no
  semantic score (keyword-only) are never floored out.
"""

from __future__ import annotations

FLOOR_SWEEP = [round(0.40 + 0.025 * i, 3) for i in range(11)]  # 0.40..0.65


def pages_of(chunks) -> list[int | None]:
    return [getattr(c, "page_number", None) for c in chunks]


def recall_at_k(pages: list, expected: int | None) -> bool | None:
    if expected is None:
        return None
    return expected in pages


def precision_at_k(
    pages: list, expected: int | None, *, k: int | None = None
) -> float | None:
    """Precision@K in [0, 1]: relevant chunks in top K / K.

    ``k`` defaults to ``len(pages)``. The candidate list is sliced to
    the first ``k`` entries and the result clamped to 1.0, so duplicate
    retrieved documents or an over-long list can never yield a value
    above 1. Empty results → 0.0; fewer than K results keep denominator
    K (missing slots are non-relevant).
    """
    if expected is None:
        return None
    if not pages:
        return 0.0
    denom = k if k is not None else len(pages)
    if denom <= 0:
        return 0.0
    top = pages[:denom]
    hits = sum(1 for p in top if p == expected)
    return min(hits / denom, 1.0)


def reciprocal_rank(pages: list, expected: int | None) -> float | None:
    if expected is None:
        return None
    for i, p in enumerate(pages, start=1):
        if p == expected:
            return 1.0 / i
    return 0.0


def lane_metrics(pages: list, expected: int | None, *, k: int | None = None) -> dict:
    return {
        "recall_at_k": recall_at_k(pages, expected),
        "precision_at_k": precision_at_k(pages, expected, k=k),
        "mrr": reciprocal_rank(pages, expected),
        "top1_hit": bool(expected is not None and pages and pages[0] == expected),
    }


def citation_correct(
    cited_pages: list[int | None],
    expected: int | None,
    *,
    abstained: bool = False,
) -> bool | None:
    """Citation correctness.

    - Unanswerable case (expected None): correct iff nothing was cited
      (abstained answers must carry zero citations).
    - Answerable: correct iff at least one page was cited and every cited
      page equals the expected page.
    """
    if expected is None:
        return len(cited_pages) == 0
    if abstained or not cited_pages:
        return False
    return all(p == expected for p in cited_pages)


def aggregate(rows: list[dict], key: str) -> float | None:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return (sum(vals) / len(vals)) if vals else None


def threshold_sweep(cases: list[dict]) -> list[dict]:
    """Sweep candidate floors over cases with best_semantic_score.

    Each case: {"answerable": bool, "best_semantic_score": float|None}.
    A case is *kept* (answered) iff score is None (keyword-only, never
    floored) or score >= floor. Returns per-floor counts so a calibrator
    can pick a floor balancing answerable-keep vs unanswerable-keep.
    """
    out: list[dict] = []
    for floor in FLOOR_SWEEP:
        ans_kept = ans_total = unans_kept = unans_total = 0
        for c in cases:
            score = c.get("best_semantic_score")
            kept = score is None or score >= floor
            if c.get("answerable"):
                ans_total += 1
                ans_kept += int(kept)
            else:
                unans_total += 1
                unans_kept += int(kept)
        out.append(
            {
                "floor": floor,
                "answerable_kept": ans_kept,
                "answerable_total": ans_total,
                "answerable_keep_rate": (ans_kept / ans_total) if ans_total else None,
                "unanswerable_kept": unans_kept,
                "unanswerable_total": unans_total,
                "unanswerable_keep_rate": (
                    unans_kept / unans_total if unans_total else None
                ),
            }
        )
    return out
