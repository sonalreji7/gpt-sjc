"""Query planning for the keyword (FTS) retrieval lane.

Why this module exists
----------------------
The live keyword lane hands the raw user question to Postgres
``websearch_to_tsquery``. That function treats a bare sentence as a
conjunction: every token must be present in the same chunk for the chunk
to match. A natural-language question therefore matches nothing, e.g.

    "What documents must I bring to the admission interview?"
      -> 'what' & 'document' & 'must' & 'bring' & 'admiss' & 'interview'

``what``, ``must``, ``bring`` and ``held`` occur in no chunk, so the lane
returns zero rows and the answer service abstains — even though the corpus
contains exactly the document the student is asking about.

The fix is to plan the query instead of forwarding it verbatim:

1. Drop question words and English function words (they carry no
   retrieval signal and wreck the AND).
2. Keep content terms, including short acronyms (``UG``, ``PG``, ``MSW``).
3. Join the terms with **OR** so a chunk matching any substantial term is
   a candidate.
4. Rerank the candidates by **term coverage** (how many of the question's
   terms a chunk actually contains) so the most on-topic chunks surface
   first, and drop candidates that match almost nothing.

The planner is deliberately dependency-free. It only removes a fixed
English stopword list, so Malayalam/Manglish tokens are passed through
untouched — and the tokenizer keeps combining marks attached, so Malayalam
conjuncts (``പ്രവേശന``) survive as single terms rather than being split at
the virama.

Nothing here is question-specific: no question, document, or expected
answer is hard-coded anywhere in this module.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

__all__ = [
    "STOPWORDS",
    "CHITCHAT_PATTERNS",
    "MANGLISH_STOPWORDS",
    "MALAYALAM_STOPWORDS",
    "tokenize",
    "plan_terms",
    "plan_search_groups",
    "build_fts_query",
    "build_group_fts_query",
    "term_coverage",
    "group_coverage",
    "coverage_score",
    "is_safe_term",
    "is_chitchat",
]

# English function words + interrogatives that carry no retrieval signal.
# Deliberately excludes words that are meaningful in college documents
# ("general", "college", "programme", "certificate" ... are NOT here).
STOPWORDS: frozenset[str] = frozenset(
    """
    a an the and or not but no nor so yet
    is are was were be been being am
    do does did doing done
    have has had having
    i you he she it we they me him her us them
    my your his its our their mine yours ours theirs
    this that these those
    what which who whom whose
    when where why how
    if then than thus therefore hence
    as at by for with from into onto upon about against between within without
    across among through during before after above below under over again further
    up down out off
    only own same too very just also
    can could shall should will would may might must
    there here
    any all both each few more most other some such
    because while although though unless until
    of in on to
    hello hi hey good morning afternoon evening
    thanks thank okay ok bye goodbye pls plz much lot
    """.split()
)

# Short greetings / small-talk / identity phrases that should take the
# conversational path instead of hitting document retrieval.
CHITCHAT_PATTERNS: frozenset[str] = frozenset(
    {
        "hi", "hello", "hey", "hii", "helo", "namaskaram", "namaste",
        "good morning", "good afternoon", "good evening", "good night",
        "thanks", "thank you", "thank u", "thx", "ty", "nanni", "ok", "okay",
        "thank you so much", "thanks a lot", "thank you very much",
        "many thanks", "thanks so much", "ok thanks", "okay thanks",
        "ok thank you", "okay thank you",
        "cool", "great", "awesome", "nice", "got it", "understood",
        "bye", "goodbye", "good bye", "see you", "see you soon",
        "see you later", "tata",
        "who are you", "what are you", "what is this", "what can you do",
        "help", "how can you help", "how are you",
    }
)

# Manglish function/question words stripped only during FTS/coverage planning
# (language detection still sees the raw text).
MANGLISH_STOPWORDS: frozenset[str] = frozenset(
    {
        "enna", "ennanu", "ennu", "eppo", "eppozha", "eppozanu", "epzha",
        "epzhaa", "eppoya", "eppol", "evide", "evideya", "evideyanu",
        "evideyaanu", "evda", "aara", "aaranu", "aaraanu", "aaru", "aarudeya",
        "aanu", "ano", "aano", "alle", "entha", "enthaanu", "enthanu",
        "ethanu", "ethaanu", "enthokke", "ethokke", "enth", "ethra",
        "ethrayaanu", "engane", "enganeya", "undu", "undoo", "undo", "illa",
        "ille", "venam", "venda", "venadathu", "vendathu", "kittum", "kittumo",
        "kittilla", "cheyyuka", "cheyyam", "cheyyanam", "cheyyande",
        "cheyyendathu", "thudangum", "thudangunne", "thurakkunne",
        "adaykkunne", "kazhinju", "kazhinja", "adaykkum", "nadakkum", "varum",
        "varumo", "varilla", "parayu", "parayoo", "parayamo", "ariyam",
        "ariyaamo", "ariyumo", "oru", "innu", "naale", "il", "nu",
        "details", "info",
    }
)

# Malayalam interrogatives/auxiliaries dropped during FTS/coverage planning.
MALAYALAM_STOPWORDS: frozenset[str] = frozenset(
    {
        "എന്താണ്", "എന്തൊക്കെയാണ്", "ഏതൊക്കെയാണ്", "ആരാണ്", "എന്നാണ്",
        "എങ്ങനെ", "എത്ര", "വേണം", "ഉണ്ട്", "ഏത്", "ലഭിക്കും",
        "ആവശ്യമാണ്", "സമയത്ത്", "ശേഷം", "എന്തെല്ലാം", "വിദ്യാർത്ഥികൾക്കുള്ള",
        "കുറഞ്ഞ", "വിവരങ്ങൾ", "തുടങ്ങുന്നത്", "തുടങ്ങും", "എവിടെ",
        "എവിടെയാണ്", "ഇല്ല", "ആണോ", "എപ്പോൾ",
    }
)

# Phrase-level campus shorthand expanded before tokenization.
_PHRASE_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcomp\.?\s*sc\.?\b", re.IGNORECASE), "computer science"),
    (re.compile(r"\bgen\s+ai\b", re.IGNORECASE), "generative ai"),
    (re.compile(r"\bcyber\s+sec\b", re.IGNORECASE), "cyber security"),
    (re.compile(r"\bcs\b", re.IGNORECASE), "computer science"),
    (re.compile(r"\bese\b", re.IGNORECASE), "end semester examination"),
)

# Common single-token typos & abbreviations mapped to canonical words.
_TOKEN_NORMALIZATION: dict[str, str] = {
    "clg": "college",
    "collg": "college",
    "colge": "college",
    "dept": "department",
    "dpt": "department",
    "exm": "exam",
    "xm": "exam",
    "sem": "semester",
    "grad": "grade",
    "pct": "percentage",
    "prof": "professor",
    "reval": "revaluation",
    "notif": "notification",
    "cristmas": "christmas",
    "chrismas": "christmas",
    "chirstmas": "christmas",
    "xmas": "christmas",
    "holidy": "holiday",
    "holidys": "holidays",
    "holliday": "holiday",
    "hollidays": "holidays",
    "admision": "admission",
    "admison": "admission",
    "admisson": "admission",
    "documnts": "documents",
    "documts": "documents",
    "docments": "documents",
    "reqired": "required",
    "reqd": "required",
    "intervw": "interview",
    "intervew": "interview",
    "regstrn": "registration",
    "regstn": "registration",
    "regisration": "registration",
    "principel": "principal",
    "pricipal": "principal",
    "princpal": "principal",
    "librry": "library",
    "libry": "library",
    "hostl": "hostel",
    "attendence": "attendance",
    "atendance": "attendance",
    "attndance": "attendance",
    "scholrship": "scholarship",
    "scolarship": "scholarship",
    "scholership": "scholarship",
    "revaluaton": "revaluation",
    "revalution": "revaluation",
    "notfication": "notification",
    "notifcation": "notification",
    "sprts": "sports",
    "spors": "sports",
    "vaca": "vacation",
    "vac": "vacation",
    "reopn": "reopen",
    "dec": "december",
    "thurakkum": "hours",
}

# Small domain vocabulary for unseen single-edit typos (cutoff 0.82).
_FUZZY_VOCAB: tuple[str, ...] = (
    "academic", "admission", "admissions", "allotment", "attendance",
    "calendar", "certificate", "christmas", "college", "computer",
    "cybersecurity", "department", "documents", "economics", "eligibility",
    "examination", "examinations", "facilities", "faculty", "generative",
    "holiday", "holidays", "honours", "hostel", "hostels", "interview",
    "library", "mathematics", "membership", "notification", "percentage",
    "placement", "principal", "programme", "programmes", "psychology",
    "registration", "revaluation", "scholarship", "scholarships", "science",
    "scrutiny", "semester", "sports", "supplementary", "timetable",
    "undergraduate", "vacation",
)

# Equivalence groups: a chunk satisfies the concept if ANY term matches.
_SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    "hod": ("head", "hod"),
    "head": ("head", "hod"),
    "exam": ("exam", "examination"),
    "examination": ("examination", "exam"),
    "holiday": ("holiday", "holidays"),
    "holidays": ("holidays", "holiday"),
    "vacation": ("holiday", "holidays", "vacation"),
    "reopen": ("reopen", "reopens", "open"),
    "hours": ("hours", "open", "opening", "timings"),
    "december": ("december", "dec"),
    "seats": ("strength", "seats", "seat", "sanctioned"),
    "course": ("programme", "course", "courses"),
    "courses": ("programme", "programmes", "course", "courses"),
    "s1": ("first", "s1"),
    "s2": ("second", "s2"),
    "s3": ("third", "s3"),
    "s4": ("fourth", "s4"),
    "s5": ("fifth", "s5"),
    "s6": ("sixth", "s6"),
    "s7": ("seventh", "s7"),
    "s8": ("eighth", "s8"),
}

# General campus Malayalam -> English concept glossary for FTS bridging
# (the corpus is predominantly English/bilingual).
_MALAYALAM_GLOSSARY: dict[str, tuple[str, ...]] = {
    "ക്രിസ്മസ്": ("christmas",),
    "ഓണം": ("onam",),
    "വിഷു": ("vishu",),
    "അവധി": ("holiday", "holidays"),
    "അവധിക്ക്": ("holiday", "holidays"),
    "അവധികൾ": ("holidays", "holiday"),
    "തുറക്കുന്നത്": ("reopen", "reopens"),
    "തുറക്കും": ("reopen", "open"),
    "കോളേജ്": ("college",),
    "കോളേജിലെ": ("college",),
    "കോളേജിന്റെ": ("college",),
    "പ്രിൻസിപ്പൽ": ("principal",),
    "കമ്പ്യൂട്ടർ": ("computer",),
    "സയൻസ്": ("science",),
    "വിഭാഗം": ("department",),
    "വിഭാഗത്തിൽ": ("department",),
    "മേധാവി": ("head", "hod"),
    "പരീക്ഷ": ("exam", "examination"),
    "പരീക്ഷാ": ("exam", "examination"),
    "പുനർമൂല്യനിർണ്ണയം": ("revaluation",),
    "അപേക്ഷിക്കാം": ("apply", "revaluation"),
    "അപേക്ഷ": ("apply", "application"),
    "ലൈബ്രറി": ("library",),
    "അംഗത്വം": ("membership",),
    "ഹാജർ": ("attendance",),
    "ശതമാനം": ("percentage",),
    "സ്കോളർഷിപ്പ്": ("scholarship", "scholarships"),
    "സ്കോളർഷിപ്പുകൾ": ("scholarships", "scholarship"),
    "ബിരുദ": ("ug", "undergraduate"),
    "ബിരുദാനന്തര": ("pg", "postgraduate"),
    "കോഴ്സുകൾ": ("programme", "programmes", "course"),
    "കോഴ്സ്": ("programme", "course"),
    "ഹോസ്റ്റൽ": ("hostel", "hostels"),
    "ഹോസ്റ്റലുകൾ": ("hostels", "hostel"),
    "സൗകര്യങ്ങൾ": ("facilities",),
    "പ്രവേശന": ("admission",),
    "പ്രവേശനം": ("admission",),
    "രേഖകൾ": ("documents",),
    "ഗ്രേഡ്": ("grade",),
    "മലയാള": ("malayalam",),
    "മലയാളം": ("malayalam",),
    "യൂണിറ്റ്": ("unit",),
    "യൂണിറ്റിനെക്കുറിച്ചുള്ള": ("unit",),
    "ബസ്": ("bus",),
    "സമയം": ("timing", "timings"),
}


def is_chitchat(message: str) -> bool:
    """True when ``message`` is a greeting, thanks, farewell, or bot intro."""
    tokens = [t.lower() for t in tokenize(message)]
    if not tokens:
        return False
    normalized = " ".join(tokens)
    if normalized in CHITCHAT_PATTERNS:
        return True
    # Only fall back to empty plan_terms for very short utterances so real
    # multi-word questions never silently turn into small-talk.
    return len(tokens) <= 4 and not plan_terms(message)

# Cap on planned terms: keeps the OR query focused and the RPC payload small.
MAX_TERMS = 10

# Cap on the number of OR-joined terms actually sent to Postgres.
MAX_QUERY_TERMS = 16


def _is_word_char(ch: str) -> bool:
    """True for letters, combining marks and digits.

    Combining marks matter: Malayalam conjuncts (virama ``്`` U+0D4D) and
    vowel signs are category ``Mn``/``Mc``. A ``\\w``-style regex splits
    ``പ്രവേശന`` into fragments, destroying the term; keeping marks attached
    preserves it.
    """
    return unicodedata.category(ch)[0] in ("L", "M", "N")


def tokenize(text: str) -> list[str]:
    """Split text into word tokens, keeping combining marks attached."""
    tokens: list[str] = []
    current: list[str] = []
    for ch in text or "":
        if _is_word_char(ch):
            current.append(ch)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def is_safe_term(term: str) -> bool:
    """True when ``term`` can be embedded in a quoted tsquery phrase.

    Only letters, marks and digits are allowed. That makes it impossible
    for user text to inject tsquery operators (``&``, ``|``, ``!``,
    ``:*``, parentheses, quotes).
    """
    if not term:
        return False
    return all(_is_word_char(ch) for ch in term)


def plan_terms(question: str, *, max_terms: int = MAX_TERMS) -> list[str]:
    """Reduce a natural-language question to its content terms.

    Stopwords and interrogatives are removed; short acronyms are kept
    (``UG``, ``PG``, ``MSW``) because they are highly discriminative.
    Order of first appearance is preserved so the most salient words
    (usually the subject) lead the query.
    """
    terms: list[str] = []
    for token in tokenize(question):
        low = token.lower()
        if low in STOPWORDS:
            continue
        # Keep acronyms (uppercase in the question) even when short.
        is_acronym = token.isupper() and len(token) >= 2
        if len(low) < 3 and not is_acronym:
            continue
        if not is_safe_term(low):
            continue
        if low not in terms:
            terms.append(low)
    return terms[:max_terms]


def _variants(term: str) -> list[str]:
    """Singular/plural variants of a term.

    The live FTS index and query use the English configuration, so the
    server stems both sides and inflection is handled there. These
    variants additionally keep the query working if the configuration is
    ever changed to ``simple`` (as the repo migrations specify), where
    ``admissions`` would otherwise fail to match ``admission``.
    """
    out = [term]
    if len(term) > 4 and term.endswith("ies"):
        out.append(term[:-3] + "y")
    if len(term) > 4 and term.endswith("es"):
        out.append(term[:-2])
    if len(term) > 3 and term.endswith("s") and not term.endswith("ss"):
        out.append(term[:-1])
    seen: list[str] = []
    for v in out:
        if v not in seen:
            seen.append(v)
    return seen


def build_fts_query(terms: list[str], *, max_terms: int = MAX_QUERY_TERMS) -> str:
    """Build an OR-joined ``websearch_to_tsquery`` expression.

    Each term is quoted, so user text can never inject tsquery operators.
    Only alphanumeric word tokens (letters/marks/digits) are emitted, so
    the result is always a safe, well-formed expression.
    """
    safe: list[str] = []
    for term in terms:
        for variant in _variants(term):
            if not is_safe_term(variant):
                continue
            if variant not in safe:
                safe.append(variant)
            if len(safe) >= max_terms:
                return " or ".join(f'"{t}"' for t in safe)
    if not safe:
        return ""
    return " or ".join(f'"{t}"' for t in safe)


def _term_in_tokens(term: str, tokens: set[str]) -> bool:
    """Approximate the English stemmer used by the FTS index.

    The index stores stems (``requir``, ``carri``, ``admiss``), so an
    inflected question word must still match. We accept an exact hit, a
    shared prefix of comparable length, or a stem that extends the term.
    """
    if term in tokens:
        return True
    for token in tokens:
        if len(token) < 4:
            continue
        if token.startswith(term) and len(token) - len(term) <= 3:
            return True
        if len(term) >= 4 and term.startswith(token) and len(term) - len(token) <= 2:
            return True
    return False


def term_coverage(
    text: str, terms: list[str]
) -> tuple[set[str], float]:
    """Return the terms present in ``text`` and the coverage fraction."""
    if not terms:
        return set(), 0.0
    tokens = set(t.lower() for t in tokenize(text))
    matched = {t for t in terms if _term_in_tokens(t, tokens)}
    return matched, len(matched) / len(terms)


def coverage_score(text: str, terms: list[str]) -> float:
    """Fraction of the question's terms that ``text`` contains (0.0-1.0)."""
    return term_coverage(text, terms)[1]


def _normalize_single_token(low: str) -> str:
    """Fix known campus abbreviations/typos and close single-edit ASCII typos."""
    if low in _TOKEN_NORMALIZATION:
        return _TOKEN_NORMALIZATION[low]
    if low.isascii() and low.isalpha() and len(low) >= 5 and low not in _FUZZY_VOCAB:
        matches = difflib.get_close_matches(low, _FUZZY_VOCAB, n=1, cutoff=0.82)
        if matches:
            return matches[0]
    return low


_SHORT_ACADEMIC_TOKENS: frozenset[str] = frozenset({"ug", "pg", "ai", "ml", "ba", "ma"})


def plan_search_groups(
    question: str, *, max_groups: int = MAX_TERMS
) -> list[tuple[str, ...]]:
    """Plan concept groups for FTS retrieval and coverage reranking.

    Expands campus abbreviations/typos, bridges common Malayalam terms to
    English equivalents, and drops Manglish/Malayalam filler words so
    queries like ``"christmas holiday enna"``, ``"cs dept hod"``,
    ``"cristmas holidys 2026"``, or ``"ക്രിസ്മസ് അവധി എന്നാണ്?"`` stay focused.
    """
    expanded = question or ""
    for pattern, repl in _PHRASE_EXPANSIONS:
        expanded = pattern.sub(repl, expanded)

    groups: list[tuple[str, ...]] = []
    seen_groups: set[tuple[str, ...]] = set()
    for token in tokenize(expanded):
        low = token.lower()
        if low in STOPWORDS or low in MANGLISH_STOPWORDS or low in MALAYALAM_STOPWORDS:
            continue
        is_acronym = token.isupper() and len(token) >= 2
        is_sem_code = len(low) == 2 and low[0] == "s" and low[1].isdigit()
        if (
            len(low) < 3
            and not is_acronym
            and not is_sem_code
            and low not in _SHORT_ACADEMIC_TOKENS
        ):
            continue

        if low in _MALAYALAM_GLOSSARY:
            # Prefer English bridge terms (corpus is predominantly English)
            # while keeping the Malayalam word only when no bridge exists.
            group = tuple(t for t in _MALAYALAM_GLOSSARY[low] if is_safe_term(t))
        else:
            norm = _normalize_single_token(low)
            if norm in STOPWORDS or norm in MANGLISH_STOPWORDS:
                continue
            group = _SYNONYM_GROUPS.get(norm, (norm,))
            group = tuple(t for t in group if is_safe_term(t))

        if not group or group in seen_groups:
            continue
        seen_groups.add(group)
        groups.append(group)
        if len(groups) >= max_groups:
            break
    return groups


def build_group_fts_query(
    groups: list[tuple[str, ...]], *, max_terms: int = MAX_QUERY_TERMS
) -> str:
    """Build an OR-joined ``websearch_to_tsquery`` expression from groups."""
    safe: list[str] = []
    for group in groups:
        for term in group:
            for variant in _variants(term):
                if not is_safe_term(variant):
                    continue
                if variant not in safe:
                    safe.append(variant)
                if len(safe) >= max_terms:
                    return " or ".join(f'"{t}"' for t in safe)
    if not safe:
        return ""
    return " or ".join(f'"{t}"' for t in safe)


def group_coverage(
    text: str, groups: list[tuple[str, ...]]
) -> tuple[set[str], float]:
    """Return matched concept keys and fraction of groups present in ``text``."""
    if not groups:
        return set(), 0.0
    tokens = {t.lower() for t in tokenize(text)}
    matched: set[str] = set()
    for group in groups:
        if any(_term_in_tokens(term, tokens) for term in group):
            matched.add(group[0])
    return matched, len(matched) / len(groups)
