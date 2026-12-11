"""Query classification — routes retrieval strategy per question (§8).

Offline, deterministic, dependency-free (same philosophy as language
detection): token/phrase heuristics over English + transliterated
Malayalam (Manglish) + Malayalam script keywords. The classifier decides:

- ``category`` — the document category filter to apply (None = all)
- ``requires_live_check`` — time-sensitive queries (latest/current/
  deadline/timetable language) trigger bounded live verification
- ``ambiguous`` — unsupported/underspecified questions where a scoped
  clarification beats a guess (still answered from evidence when present)

It never blocks retrieval outright: classification biases filters and
freshness handling, while the approved-only + semantic-floor gates in
AnswerService remain the safety net.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Categories mirror the admin dashboard / documents.category values.
CATEGORIES = ("admissions", "examinations", "notices", "syllabus", "events", "general")

_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "admissions": (
        "admission", "admissions", "apply", "application", "enroll", "enrolment",
        "eligibility", "prospectus", "merit", "quota", "cap ", "allotment",
        "പ്രവേശന", "അപേക്ഷ", "യോഗ്യത", "praveshanam", "admissionu", "apply cheyyuka",
    ),
    "examinations": (
        "exam", "examination", "timetable", "hall ticket", "result",
        "semester", "valuation", "revaluation", "exam notification",
        "പരീക്ഷ", "ടൈംടേബിൾ", "hall ticket", "pariksha", "exam timetable",
    ),
    "notices": (
        "notice", "circular", "announcement", "notification",
        "അറിയിപ്പ്", "വിജ്ഞാപനം", "ariyippu", "notice board",
    ),
    "syllabus": (
        "syllabus", "curriculum", "scheme", "regulation", "credits",
        "course structure", "programme structure", "program structure",
        "പാഠ്യക്രമം", "പദ്ധതി", "syllabusinu", "curriculum",
    ),
    "events": (
        "event", "fest", "seminar", "workshop", "conference", "celebration",
        "arts day", "sports day", "christmas", "onam",
        "പരിപാടി", "ആഘോഷം", "paripadi", "eventinte",
    ),
}

# Departments / programmes (also routed to 'general' documents with a
# department filter when metadata exists; category stays None here).
_DEPARTMENT_KEYWORDS = (
    "department", "dept", "bcom", "b.com", "bba", "bsc", "b.sc", "ba ",
    "mcom", "mba", "msc", "m.sc", "ma ", "computer", "commerce", "english",
    "malayalam", "mathematics", "chemistry", "physics", "zoology", "botany",
    "history", "political science", "economics",
)

_LIVE_KEYWORDS = (
    "latest", "current", "currently", "today", "tomorrow", "recent",
    "recently", "new notice", "new notification", "updated", "deadline",
    "last date", "closing date", "when will", "when is", "upcoming",
    "next week", "this week", "announced", "just now",
    "ഏറ്റവും പുതിയ", "ഇന്ന്", "നാളെ", "അവസാന തീയതി", "പുതിയ അറിയിപ്പ്",
    "latest ariyippu", "enthaanu latest", "ippol", "new update",
)

_AMBIGUOUS_PATTERNS = (
    r"^\s*(hi|hello|hey|namaste|good (morning|afternoon|evening))\s*[!.?]*\s*$",
    r"^\s*(who are you|what are you|are you (a )?bot|help)\s*[!.?]*\s*$",
)


@dataclass(frozen=True)
class QueryClassification:
    category: str | None
    requires_live_check: bool
    is_general_knowledge: bool
    ambiguous: bool
    matched_keywords: tuple[str, ...] = ()


def _fold(text: str) -> str:
    """Lowercase + strip accents so keyword matching is forgiving.

    Note: NFKD + dropping combining marks also strips Malayalam vowel
    signs, so keywords MUST be folded with this same function — comparing
    folded query text against unfolded Malayalam keywords never matches.
    """
    folded = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


# Fold keywords identically to query text (see _fold note above).
_FOLDED_CATEGORY_KEYWORDS: dict[str, tuple[tuple[str, str], ...]] = {
    cat: tuple((_fold(k), k) for k in kws) for cat, kws in _CATEGORY_KEYWORDS.items()
}
_FOLDED_LIVE_KEYWORDS: tuple[tuple[str, str], ...] = tuple(
    (_fold(k), k) for k in _LIVE_KEYWORDS
)


def classify_query(question: str) -> QueryClassification:
    text = _fold(question)
    tokens = set(re.findall(r"[a-z0-9_]+|[ഀ-ൿ]+", text))

    matched: list[str] = []
    best_category: str | None = None
    best_hits = 0
    for category, keywords in _FOLDED_CATEGORY_KEYWORDS.items():
        hits = [orig for folded_k, orig in keywords if folded_k in text]
        matched.extend(hits)
        if len(hits) > best_hits:
            best_hits = len(hits)
            best_category = category

    live_hits = [orig for folded_k, orig in _FOLDED_LIVE_KEYWORDS if folded_k in text]
    ambiguous = any(re.match(p, text) for p in _AMBIGUOUS_PATTERNS)
    has_department = any(k in text for k in _DEPARTMENT_KEYWORDS)

    # General knowledge: no college signals at all and question-shaped like
    # a general fact question. Conservative: only when zero category hits.
    is_general = best_hits == 0 and not has_department and not live_hits and len(tokens) >= 3

    return QueryClassification(
        category=best_category if best_hits > 0 else None,
        requires_live_check=bool(live_hits),
        is_general_knowledge=is_general and not ambiguous,
        ambiguous=ambiguous,
        matched_keywords=tuple(sorted(set(matched + live_hits))),
    )
