"""M6 isolated corpus retrieval evaluation (staging/local ONLY).

Loads the M5 final corpus (1,592 ready chunks) into the production
InMemoryRepository + RetrievalService, with documents flagged
approved+current *in memory only* so the real eligibility filter path is
exercised. This grants NO production eligibility: corpus approval is a
separate, human decision (CLAUDE.md milestone discipline).

Embedding policy -- user-authorized option (b), 2026-12-12:
NO embedding generation. Semantic lane is therefore unavailable and is
reported as N/A; the semantic-quality check from the task list is
explicitly deferred, not faked. Keyword lane is measured for real.
Hybrid is measured exactly as RetrievalService behaves when the
embedder fails: it degrades to keyword-only via RRF (semantic lane empty),
and that degradation is reported as such. Fake embeddings are NOT used
for any semantic claim (provider.py: "Not semantic -- never used for
real search").

Usage:
  .venv/bin/python evaluation/run_evaluation_m6.py
Writes evaluation/evaluation_results_m6.json; prints summary.
No Supabase, no OCR, no corpus mutation (M5 artifacts read-only).
"""
from __future__ import annotations

import json
import sys
import uuid
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "apps" / "api"))

DATASET = REPO / "evaluation" / "evaluation_dataset_m6.json"
RESULTS = REPO / "evaluation" / "evaluation_results_m6.json"
CHUNKS = REPO / "corpus-staging" / "chunks_final.jsonl"
DOCS = REPO / "corpus-staging" / "documents_final.json"


class NoEmbedder:
    """Embedder that always fails -> RetrievalService degrades to keyword-only.

    This is the user-authorized (b) path: no quota spend, no fake vectors.
    """

    dim = 1024

    def embed_texts(self, texts):  # noqa: ANN001 - provider protocol
        raise RuntimeError("M6 option (b): embedding generation not authorized")


def chunk_id(document_id: str, idx: int) -> str:
    return f"{document_id}#{idx}"


def recall_at(ranked: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return len(set(ranked[:k]) & relevant) / len(relevant)


def precision_at(ranked: list[str], relevant: set[str], k: int) -> float:
    if k == 0:
        return 0.0
    return len(set(ranked[:k]) & relevant) / k


def rr_at(ranked: list[str], relevant: set[str]) -> float:
    for i, cid in enumerate(ranked, start=1):
        if cid in relevant:
            return 1.0 / i
    return 0.0


def cohort_of(chunk: dict) -> str:
    flags = chunk.get("flags") or []
    size = chunk.get("chunk_size") or len(chunk.get("content") or "")
    if "oversized_gt1200" in flags:
        return "oversized"
    if "heading_only" in flags:
        return "heading_only"
    if "incomplete_fragment_lt60" in flags:
        return "incomplete_lt60"
    if size < 120:
        return "short_lt120"
    return "standard"


def main() -> int:
    from app.db.models import Document, DocumentContent, DocumentStatus, SourceType
    from app.db.repositories import InMemoryRepository
    from app.services.retrieval import RetrievalService

    cases = json.loads(DATASET.read_text(encoding="utf-8"))["cases"]
    docs_final = {d["document_id"]: d for d in json.loads(DOCS.read_text(encoding="utf-8"))}
    all_chunks = [json.loads(l) for l in CHUNKS.read_text(encoding="utf-8").splitlines() if l.strip()]
    ready = [c for c in all_chunks if c.get("status") == "ready"]
    by_id = {chunk_id(c["document_id"], c["chunk_index"]): c for c in ready}
    # Cross-document duplicate hashes (M5: 116) for cohort analysis.
    hash_docs: dict[str, set] = defaultdict(set)
    for c in ready:
        hash_docs[c.get("content_sha256")].add(c["document_id"])
    dup_hashes = {h for h, ds in hash_docs.items() if len(ds) > 1}

    # --- Load into in-memory repo (approved+current in-memory ONLY) -----
    repo = InMemoryRepository()
    doc_objs: dict[str, uuid.UUID] = {}
    for d in docs_final.values():
        if d.get("status_final") != "extracted":
            continue
        doc = Document(
            id=uuid.UUID(d["document_id"]),
            title=d.get("title") or "Untitled",
            source_url=d.get("canonical_url"),
            source_type=SourceType.CRAWL,
            status=DocumentStatus.APPROVED,  # in-memory only, see module docstring
            is_current=True,
            content_hash=d.get("content_sha256"),
            metadata={"m5_status_final": d.get("status_final")},
        )
        repo.create_document(doc)
        doc_objs[d["document_id"]] = doc.id
    contents = []
    for c in ready:
        if c["document_id"] not in doc_objs:
            continue
        contents.append(DocumentContent(
            id=uuid.uuid5(uuid.NAMESPACE_URL, chunk_id(c["document_id"], c["chunk_index"])),
            document_id=doc_objs[c["document_id"]],
            page_number=c.get("page_number"),
            section_title=c.get("section_title"),
            section_path=c.get("section_path"),
            content=c.get("content") or "",
            chunk_index=c["chunk_index"],
            embedding=None,  # option (b): no embeddings generated
            chunk_size=c.get("chunk_size"),
            metadata={"m5_flags": c.get("flags") or [], "cohort": cohort_of(c),
                      "content_sha256": c.get("content_sha256"),
                      "duplicate_cross_doc": c.get("content_sha256") in dup_hashes},
        ))
    repo.add_contents(contents)
    print(f"Loaded {len(doc_objs)} extracted docs, {len(contents)} ready chunks (in-memory)")

    retrieval = RetrievalService(repository=repo, embedding_provider=NoEmbedder())

    # --- Run lanes ---------------------------------------------------------
    rows = []
    for case in cases:
        relevant = set(case["relevant_chunk_ids"])
        # Hybrid (production path, semantic lane degraded) + keyword lane.
        hybrid = retrieval.search(case["question"], top_k=10)
        keyword = repo.search_keyword(case["question"], top_k=10)
        h_ids = [chunk_id(str(h.document_id), h.chunk_index) for h in hybrid]
        k_ids = [chunk_id(str(h.document_id), h.chunk_index) for h in keyword]
        # Provenance + eligibility verification for every hybrid hit.
        prov_ok, elig_ok = 0, 0
        for h in hybrid:
            src = docs_final.get(str(h.document_id), {})
            if h.source_url and src.get("canonical_url") == h.source_url and h.content:
                prov_ok += 1
            if src.get("status_final") == "extracted":
                elig_ok += 1
        rows.append({
            "id": case["id"], "language": case["language"], "category": case["category"],
            "question": case["question"], "answerable": case["answerable"],
            "n_relevant": len(relevant),
            "hybrid_ids": h_ids, "keyword_ids": k_ids,
            "hybrid_recall@1": recall_at(h_ids, relevant, 1),
            "hybrid_recall@5": recall_at(h_ids, relevant, 5),
            "hybrid_recall@10": recall_at(h_ids, relevant, 10),
            "hybrid_precision@5": precision_at(h_ids, relevant, 5),
            "hybrid_rr": rr_at(h_ids, relevant),
            "keyword_recall@1": recall_at(k_ids, relevant, 1),
            "keyword_recall@5": recall_at(k_ids, relevant, 5),
            "keyword_recall@10": recall_at(k_ids, relevant, 10),
            "keyword_precision@5": precision_at(k_ids, relevant, 5),
            "keyword_rr": rr_at(k_ids, relevant),
            "top_hit_cohort_hybrid": cohort_of(by_id.get(h_ids[0], {})) if h_ids else None,
            "top_hit_is_duplicate_hybrid": bool(
                h_ids and by_id.get(h_ids[0], {}).get("content_sha256") in dup_hashes),
            "provenance_ok_hybrid": prov_ok, "n_hits_hybrid": len(h_ids),
            "eligibility_ok_hybrid": elig_ok,
            "semantic_lane": "N/A (option b: embeddings not authorized)",
        })

    ans = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]

    def mean(items, key):
        return sum(r[key] for r in items) / len(items) if items else None

    def agg(items, prefix):
        return {
            f"{prefix}_recall@1": mean(items, f"{prefix}_recall@1"),
            f"{prefix}_recall@5": mean(items, f"{prefix}_recall@5"),
            f"{prefix}_recall@10": mean(items, f"{prefix}_recall@10"),
            f"{prefix}_precision@5": mean(items, f"{prefix}_precision@5"),
            f"{prefix}_mrr": mean(items, f"{prefix}_rr"),
        }

    def by_dim(rows_, key):
        groups: dict[str, list] = defaultdict(list)
        for r in rows_:
            groups[r[key]].append(r)
        return {g: {"n": len(its), **agg(its, "hybrid")} for g, its in sorted(groups.items())}

    # Cohort / duplicate degradation (retrieved-hit cohorts over answerable).
    cohort_counter = Counter(r["top_hit_cohort_hybrid"] for r in ans)
    dup_top = sum(1 for r in ans if r["top_hit_is_duplicate_hybrid"])
    dup_rows = [r for r in ans if r["top_hit_is_duplicate_hybrid"]]
    nondup_rows = [r for r in ans if not r["top_hit_is_duplicate_hybrid"]]

    # Citation correctness: every non-abstaining retrieval must trace to a
    # real source chunk with valid provenance. Proxy: provenance_ok == hits.
    citation_ok = sum(1 for r in rows if r["n_hits_hybrid"] == 0 or r["provenance_ok_hybrid"] == r["n_hits_hybrid"])
    # False-answer rate: unanswerable cases returning any hits (would feed LLM).
    false_answer = sum(1 for r in unans if r["n_hits_hybrid"] > 0)

    summary = {
        "mode": "M6 isolated, in-memory repo, NO embeddings (user option b)",
        "semantic_lane": "not_run",
        "hybrid_note": "RetrievalService with failing embedder -> keyword-degraded RRF (production fallback path)",
        "cases": len(rows), "answerable": len(ans), "unanswerable": len(unans),
        "hybrid": agg(ans, "hybrid"),
        "keyword": agg(ans, "keyword"),
        "by_language_hybrid": by_dim(ans, "language"),
        "by_category_hybrid": by_dim(ans, "category"),
        "unanswerable_false_answer_rate": (false_answer / len(unans)) if unans else None,
        "unanswerable_cases_with_hits": [r["id"] for r in unans if r["n_hits_hybrid"] > 0],
        "citation_provenance_ok_cases": f"{citation_ok}/{len(rows)}",
        "eligibility_ok_hits": f"{sum(r['eligibility_ok_hybrid'] for r in rows)}/{sum(r['n_hits_hybrid'] for r in rows)}",
        "top_hit_cohorts_answerable": dict(cohort_counter),
        "duplicate_top_hit_cases": dup_top,
        "duplicate_top_hybrid": agg(dup_rows, "hybrid") if dup_rows else None,
        "nondup_top_hybrid": agg(nondup_rows, "hybrid") if nondup_rows else None,
        "threshold_sensitivity": "N/A -- requires real semantic scores (embeddings not authorized); production floor 0.60 unchanged",
        "ready_chunks_loaded": len(contents),
        "duplicate_cross_doc_hashes": len(dup_hashes),
    }

    out = {"summary": summary, "rows": rows,
           "baseline_comparison": {
               "source": "evaluation/results.json (live, 9-case fixture corpus, real Gemini embeddings)",
               "baseline_recall@5": 1.0, "baseline_top1": 1.0,
               "baseline_language_accuracy": 1.0,
               "baseline_unanswerable_abstain_or_decline": 0.667,
               "note": "NOT directly comparable: baseline used a 2-page fixture corpus with real embeddings; M6 uses the full 1,592-chunk corpus with keyword lane only (option b).",
           }}
    RESULTS.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"\nWrote {RESULTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
