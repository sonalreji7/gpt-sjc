"""Unit tests for evaluation lane metrics (pure, offline)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "evaluation"))

from lane_metrics import (  # noqa: E402
    FLOOR_SWEEP,
    aggregate,
    citation_correct,
    lane_metrics,
    precision_at_k,
    reciprocal_rank,
    threshold_sweep,
)


def test_lane_metrics_hit_rank_2() -> None:
    m = lane_metrics([1, 2, 2], 2)
    assert m["recall_at_k"] is True
    assert m["top1_hit"] is False
    assert m["precision_at_k"] == 2 / 3
    assert m["mrr"] == 0.5


def test_lane_metrics_miss_and_unanswerable() -> None:
    assert lane_metrics([1], 2)["recall_at_k"] is False
    assert lane_metrics([], 2)["precision_at_k"] == 0.0
    assert lane_metrics([1], None)["recall_at_k"] is None


def test_citation_correct_answerable() -> None:
    assert citation_correct([2], 2) is True
    assert citation_correct([2, 2], 2) is True
    assert citation_correct([1], 2) is False
    assert citation_correct([], 2) is False
    assert citation_correct([2], 2, abstained=True) is False


def test_citation_correct_unanswerable_requires_no_citations() -> None:
    assert citation_correct([], None) is True
    assert citation_correct([1], None) is False


def test_threshold_sweep_separates() -> None:
    cases = [
        {"answerable": True, "best_semantic_score": 0.62},
        {"answerable": True, "best_semantic_score": 0.55},
        {"answerable": False, "best_semantic_score": 0.48},
        {"answerable": False, "best_semantic_score": None},  # keyword-only: never floored
    ]
    sweep = {round(r["floor"], 3): r for r in threshold_sweep(cases)}
    assert FLOOR_SWEEP[0] == 0.40 and FLOOR_SWEEP[-1] == 0.65
    # floor 0.50: both answerable kept; unanswerable keyword-only kept, scored dropped
    assert sweep[0.5]["answerable_keep_rate"] == 1.0
    assert sweep[0.5]["unanswerable_keep_rate"] == 0.5
    # floor 0.60: only 0.62 answerable kept
    assert sweep[0.6]["answerable_keep_rate"] == 0.5


# --- Precision consistency remediation (K-denominator) --------------------


def test_precision_empty_results() -> None:
    assert precision_at_k([], 2, k=5) == 0.0
    assert precision_at_k([], 2) == 0.0
    m = lane_metrics([], 2, k=5)
    assert m["recall_at_k"] is False
    assert m["precision_at_k"] == 0.0
    assert m["mrr"] == 0.0
    assert m["top1_hit"] is False


def test_precision_fewer_than_k_uses_k_denominator() -> None:
    # Missing slots count as non-relevant: 1 hit in top-2 of K=5 -> 1/5.
    assert precision_at_k([2, 1], 2, k=5) == 0.2
    # Without explicit k, denominator is the returned length (legacy mode).
    assert precision_at_k([2, 1], 2) == 0.5
    assert precision_at_k([2, 2], 2, k=5) == 0.4


def test_precision_duplicates_counted_but_clamped() -> None:
    # Duplicates count per occurrence within top K, never exceeding 1.
    assert precision_at_k([2, 2, 2], 2, k=3) == 1.0
    assert precision_at_k([2, 2, 2, 2], 2, k=3) == 1.0
    assert precision_at_k([2, 2, 1], 2, k=5) == 0.4


def test_precision_more_than_k_sliced() -> None:
    # Only the first K entries count; hits beyond K are ignored...
    assert precision_at_k([1, 1, 2, 2], 2, k=2) == 0.0
    # ...and a >K list can never exceed 1.
    assert precision_at_k([2, 2, 2, 2], 2, k=2) == 1.0
    assert precision_at_k([2, 1, 2], 2, k=2) == 0.5


def test_unanswerable_metrics_are_none() -> None:
    m = lane_metrics([1, 2], None, k=5)
    assert m["recall_at_k"] is None
    assert m["precision_at_k"] is None
    assert m["mrr"] is None
    assert m["top1_hit"] is False
    assert precision_at_k([1, 2], None, k=5) is None
    assert reciprocal_rank([1, 2], None) is None
    # None expected page must never "match" a None retrieved page.
    assert precision_at_k([None, None], None, k=2) is None


def test_citation_correct_unanswerable_and_invalid() -> None:
    # Unanswerable: correct only when nothing was cited.
    assert citation_correct([], None) is True
    assert citation_correct([2], None) is False
    # An unresolved/out-of-range [n] resolves to None -> fails answerable.
    assert citation_correct([None], 2) is False
    assert citation_correct([2, None], 2) is False


def test_aggregation_consistency_overall_vs_per_language() -> None:
    rows = [
        {"language_expected": "en", "expected_page": 2, "precision_at_k": 0.2, "mrr": 1.0},
        {"language_expected": "en", "expected_page": 1, "precision_at_k": 0.4, "mrr": 0.5},
        {"language_expected": "ml", "expected_page": 2, "precision_at_k": 0.0, "mrr": 0.0},
        {"language_expected": "ml", "expected_page": None, "precision_at_k": None, "mrr": None},
    ]
    answerable = [r for r in rows if r["expected_page"] is not None]
    overall_p = aggregate(answerable, "precision_at_k")
    overall_mrr = aggregate(answerable, "mrr")
    assert abs(overall_p - 0.2) < 1e-9
    assert overall_mrr == 0.5          # (1.0 + 0.5 + 0.0) / 3
    per_lang_p = {
        lang: aggregate(
            [r for r in answerable if r["language_expected"] == lang],
            "precision_at_k",
        )
        for lang in ("en", "ml")
    }
    assert abs(per_lang_p["en"] - 0.3) < 1e-9 and per_lang_p["ml"] == 0.0
    # Overall is the case-weighted mean of the per-language means.
    weighted = (per_lang_p["en"] * 2 + per_lang_p["ml"] * 1) / 3
    assert overall_p == weighted
    # Empty / all-None aggregations stay None (not 0.0).
    assert aggregate([], "precision_at_k") is None
    assert aggregate([{"precision_at_k": None}], "precision_at_k") is None


def test_precision_bounds_always_within_unit_interval() -> None:
    cases = [
        ([], 2), ([2], 2), ([2, 2, 2, 2, 2], 2), ([1, 2], 2),
        ([None, 2], 2), ([2, None], 2),
    ]
    for pages, expected in cases:
        for k in (1, 2, 5, None):
            v = precision_at_k(pages, expected, k=k)
            assert v is not None and 0.0 <= v <= 1.0, (pages, expected, k, v)
