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

import unicodedata

__all__ = [
    "STOPWORDS",
    "CHITCHAT_PATTERNS",
    "tokenize",
    "plan_terms",
    "build_fts_query",
    "term_coverage",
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
    thanks thank okay ok bye goodbye
    """.split()
)

# Short greetings / small-talk / identity phrases that should take the
# conversational path instead of hitting document retrieval.
CHITCHAT_PATTERNS: frozenset[str] = frozenset(
    {
        "hi", "hello", "hey", "hii", "helo", "namaskaram", "namaste",
        "good morning", "good afternoon", "good evening", "good night",
        "thanks", "thank you", "thank u", "thx", "ty", "nanni", "ok", "okay",
        "cool", "great", "awesome", "nice", "got it", "understood",
        "bye", "goodbye", "see you", "tata",
        "who are you", "what are you", "what is this", "what can you do",
        "help", "how can you help", "how are you",
    }
)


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
