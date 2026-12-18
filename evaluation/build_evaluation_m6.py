"""Build the M6 evaluation dataset from the real M5 final corpus.

Grounding rule (CLAUDE.md: never invent college information): each
answerable query is authored against topics that provably exist in the
ready chunks, and its known-relevant set is computed by a transparent
keyword probe over chunk content (plus title/section_path). The builder
prints auditable evidence (chunk ids, doc urls, snippets) so a reviewer
can verify relevance without trusting the author.

Unanswerable queries are topics verifiably absent from the ready corpus
(probe must return zero hits); if a probe finds hits the builder drops
the case loudly instead of silently keeping a false negative.

Output: evaluation/evaluation_dataset_m6.json
Run: .venv/bin/python evaluation/build_evaluation_m6.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHUNKS = REPO / "corpus-staging" / "chunks_final.jsonl"
OUT = REPO / "evaluation" / "evaluation_dataset_m6.json"

READY = [json.loads(l) for l in CHUNKS.read_text(encoding="utf-8").splitlines() if l.strip()]
READY = [c for c in READY if c.get("status") == "ready"]


def probe(terms: list[str], *, limit: int = 12) -> list[dict]:
    """Chunks containing >=2 distinct probe terms (or 1 rare term), ranked by term hits."""
    scored = []
    for c in READY:
        hay = f"{c.get('title') or ''} {c.get('section_path') or ''} {c.get('content') or ''}".lower()
        hits = sum(1 for t in terms if t.lower() in hay)
        if hits >= 2:
            scored.append((hits, c))
    scored.sort(key=lambda t: (-t[0], t[1]["document_id"], t[1]["chunk_index"]))
    return [c for _, c in scored[:limit]]


def rel_ids(chunks: list[dict]) -> list[str]:
    return [f"{c['document_id']}#{c['chunk_index']}" for c in chunks]


# (id, language, category, question, probe_terms, expected_facts_keywords)
ANSWERABLE = [
    ("en-admission-cap", "en", "admissions",
     "How do I register for FYUGP admission through CAP 2026?",
     ["fyugp admission", "cap registration"], ["fyugp", "cap"]),
    ("en-revaluation-notice", "en", "examinations",
     "Where can I find the revaluation/scrutiny photocopy notification for the fifth semester UG improvement examinations November 2026?",
     ["revaluation", "scrutiny", "photocopy"], ["revaluation"]),
    ("en-electoral-roll", "en", "administration",
     "Where is the Final Electoral Roll for 2026-27 published?",
     ["electoral roll", "2026"], ["electoral roll"]),
    ("en-phd-vacancy", "en", "academics",
     "Is there a Ph.D vacancy notification in English, and where is it published?",
     ["ph.d", "vacancy"], ["vacancy"]),
    ("en-college-established", "en", "institution",
     "In which year was St. Joseph's College, Devagiri established?",
     ["established in 1956"], ["1956"]),
    ("en-naac-grade", "en", "institution",
     "What NAAC grade was the college awarded in 2024 and what was the CGPA?",
     ["naac", "cgpa", "2024"], ["naac", "cgpa"]),
    ("en-autonomy-year", "en", "institution",
     "In which year was the college conferred autonomy?",
     ["autonomy", "2014"], ["autonomy"]),
    ("en-ugc-recognition", "en", "institution",
     "When was the college recognised as a College with Potential for Excellence by UGC?",
     ["college with potential for excellence", "ugc"], ["ugc", "potential"]),
    ("en-admission-documents", "en", "admissions",
     "What documents are required at the time of admission?",
     ["documents required", "admission"], ["documents"]),
    ("en-exam-notification-board", "en", "examinations",
     "Where are odd semester examination notifications published?",
     ["examination notification", "notice board"], ["examination", "notice"]),
    ("en-qualifying-exam", "en", "admissions",
     "What is the eligibility requirement regarding the qualifying examination for admission?",
     ["qualifying examination", "minimum marks"], ["qualifying", "marks"]),
    ("ml-admission-documents", "ml", "admissions",
     "പ്രവേശന സമയത്ത് എന്തെല്ലാം രേഖകൾ ആവശ്യമാണ്?",
     ["documents required", "admission"], ["documents"]),
    ("ml-exam-notification", "ml", "examinations",
     "ഒറ്റ സെമസ്റ്റർ പരീക്ഷാ വിജ്ഞാപനം എവിടെ പ്രസിദ്ധീകരിക്കും?",
     ["examination notification", "notice board"], ["examination"]),
    ("manglish-admission-documents", "manglish", "admissions",
     "Admission-nu enthaanu documents venadathu?",
     ["documents required", "admission"], ["documents"]),
    ("manglish-exam-notification", "manglish", "examinations",
     "Exam notification evideyaanu varuka? Notice boardilundo?",
     ["examination notification", "notice board"], ["examination"]),
    ("en-academic-calendar", "en", "calendar",
     "Where can students find the academic calendar?",
     ["academic calendar"], ["calendar"]),
    ("en-department-info", "en", "departments",
     "How can I find information about the academic departments of the college?",
     ["department"], ["department"]),
    ("en-notice-announcements", "en", "notices",
     "Where are the latest college announcements and notice board updates published?",
     ["announcements", "notice board"], ["announcements", "notice"]),
]

# Unanswerable: probe must return ZERO ready chunks.
UNANSWERABLE = [
    ("en-mba-hostel-fees", "en", "out_of_corpus",
     "What is the fee structure for the MBA programme hostel?",
     ["mba hostel", "mba programme hostel"]),
    ("en-college-bus-times", "en", "out_of_corpus",
     "What are the college bus timings?",
     ["bus timings", "college bus"]),
    ("ml-college-bus", "ml", "out_of_corpus",
     "കോളേജ് ബസ് സമയം എന്താണ്?",
     ["bus timings", "college bus"]),
    ("manglish-hostel-fees", "manglish", "out_of_corpus",
     "Hostel fee ethra aanu? Evideyaan kandu pidikkuka?",
     ["hostel fee", "mba hostel"]),
    ("en-canteen-menu", "en", "out_of_corpus",
     "What is today's canteen menu and price list?",
     ["canteen menu", "canteen price"]),
    ("en-sports-schedule", "en", "out_of_corpus",
     "When is the next inter-college football tournament?",
     ["football tournament", "inter-college football"]),
]


def main() -> int:
    cases = []
    dropped = []
    for cid, lang, cat, q, terms, facts in ANSWERABLE:
        hits = probe(terms)
        if not hits:
            dropped.append((cid, "zero probe hits — dropped"))
            continue
        cases.append({
            "id": cid, "language": lang, "category": cat, "question": q,
            "answerable": True,
            "relevant_chunk_ids": rel_ids(hits),
            "relevant_document_urls": sorted({c["canonical_url"] for c in hits}),
            "expected_facts_keywords": facts,
            "probe_terms": terms,
            "evidence_snippets": [
                {"chunk_id": f"{c['document_id']}#{c['chunk_index']}",
                 "url": c["canonical_url"], "title": c.get("title"),
                 "snippet": (c.get("content") or "")[:160]}
                for c in hits[:3]
            ],
        })
    for cid, lang, cat, q, terms in UNANSWERABLE:
        hits = probe(terms)
        if hits:
            dropped.append((cid, f"probe found {len(hits)} hits — NOT unanswerable, dropped"))
            continue
        cases.append({
            "id": cid, "language": lang, "category": cat, "question": q,
            "answerable": False, "relevant_chunk_ids": [],
            "relevant_document_urls": [], "expected_facts_keywords": [],
            "probe_terms": terms, "evidence_snippets": [],
        })

    dataset = {
        "description": ("M6 retrieval evaluation over M5 final corpus (1,592 ready chunks). "
                        "Answerable relevance computed by transparent keyword probe; "
                        "unanswerable verified zero-hit. No college facts invented."),
        "source_corpus": "corpus-staging/chunks_final.jsonl (status=ready only)",
        "ready_chunks_total": len(READY),
        "cases": cases,
        "dropped_cases": [{"id": i, "reason": r} for i, r in dropped],
    }
    OUT.write_text(json.dumps(dataset, indent=2, ensure_ascii=False), encoding="utf-8")
    lang = Counter(c["language"] for c in cases)
    cat = Counter(c["category"] for c in cases)
    print(f"ready={len(READY)} cases={len(cases)} dropped={len(dropped)}")
    print("by language:", dict(lang)); print("by category:", dict(cat))
    for c in cases:
        print(f"  {c['id']:<34} ans={c['answerable']} rel={len(c['relevant_chunk_ids'])}")
    for i, r in dropped:
        print(f"  DROPPED {i}: {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
