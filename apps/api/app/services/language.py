"""User-language detection — English / Malayalam / Manglish.

CLAUDE.md requires preserving the user's preferred language. Detection is
deliberately simple and offline (no extra dependency, no network):

- Malayalam script (U+0D00–U+0D7F) anywhere in the question → ``"ml"``.
- Otherwise, Manglish (Malayalam written in Latin script) is detected via
  a small set of high-signal function words / suffix patterns that do not
  occur in ordinary English. This is a heuristic, not a classifier: when
  unsure we fall back to English, which is the corpus' dominant language.
- Everything else → ``"en"``.

The detected code is surfaced on the answer result and used to make the
system instruction explicit ("reply in Malayalam script" /
"reply in Manglish") instead of leaving it to the model's inference.
"""

from __future__ import annotations

import re
import unicodedata

Language = str  # "en" | "ml" | "manglish"

_MALAYALAM_SCRIPT = re.compile(r"[ഀ-ൿ]")

# High-signal Manglish function words (Latin-script Malayalam). Chosen to
# be rare/absent in English text. Checked on whole tokens.
_MANGLISH_TOKENS = frozenset(
    {
        "evide", "evideyaanu", "eppodu", "eppol", "enthokke", "enthinu",
        "enthaanu", "enthanu", "engane", "enginya", "avide", "ivide",
        "ethra", "ethrayaanu", "yendha", "endhaanu", "enthu", "kurichu", "paathicha", "padikuka",
        "padikkuka", "classil", "oru", "innu", "naale", "kazhinja",
        "varum", "varilla", "undo", "unnum", "illa", "undu", "aano",
        "ano", "alle", "pora", "pokumo", "poda", "cheythathu", "cheyyuka",
        "cheyya", "cheyyam", "seyyam", "seyyuka", "kittum", "kittilla",
        "vendathu", "venadathu", "venda", "venam", "vendaathathu", "enthuvaanu",
        "aanu",
        "evidunnu", "evideyundu", "eppazhum", "epozhum", "pazhaya",
        "puthiya", "valiya", "cheriya", "nalla", "nannayi", "sari",
        "shari", "theerchayayum",
        # Common short-query Manglish words (question words & verbs)
        "epzhaa", "epzha", "eppo", "eppoya", "evda", "evideya",
        "thurakkum", "adaykkum", "nadakkum", "nadakku", "varumo", "kittumo",
        "vendayo", "parayu", "parayamo", "nanni", "sugham",
        "entha", "enth", "enganeya", "aaru", "aarudeya",
        "evidenn", "ariyam", "ariyumo", "cheyyanam", "cheyyendathu",
        "enna", "ennanu", "ennu", "aara", "aaranu", "aaraanu", "ethanu",
        "ethaanu", "ethokke", "eppozha", "eppozanu", "evideyanu", "undoo",
        "ille", "ariyaamo", "parayoo", "cheyyande", "thudangum", "thudangunne",
        "thurakkunne", "adaykkunne", "kazhinju",
    }
)

# Need at least this many distinct Manglish tokens (or one very specific
# question/function word) before we switch away from English — a single
# borrowed word in an otherwise English sentence should not flip the reply.
_MANGLISH_MIN_TOKENS = 2
_MANGLISH_STRONG_TOKENS = frozenset(
    {
        "evideyaanu", "evideyanu", "enthaanu", "enthanu", "ethra", "epzhaa",
        "epzha", "eppo", "eppoya", "eppozha", "eppozanu", "thurakkum",
        "thurakkunne", "thudangunne", "adaykkunne", "venadathu", "evideya",
        "enganeya", "cheyyendathu", "namaskaram",
        "enna", "ennanu", "aara", "aaranu", "aaraanu", "ethanu", "ethaanu",
        "ethokke", "kittumo", "thudangum", "kazhinju", "ariyaamo",
    }
)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def detect_language(text: str) -> Language:
    """Return ``"en"``, ``"ml"`` (Malayalam script) or ``"manglish"``."""
    if not text:
        return "en"
    if _MALAYALAM_SCRIPT.search(text):
        return "ml"
    # Normalize Latin text (strip accents) so tokens compare cleanly.
    ascii_text = (
        unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    )
    tokens = set(_tokens(ascii_text))
    hits = tokens & _MANGLISH_TOKENS
    if (tokens & _MANGLISH_STRONG_TOKENS) or len(hits) >= _MANGLISH_MIN_TOKENS:
        return "manglish"
    return "en"


LANGUAGE_INSTRUCTION: dict[str, str] = {
    "en": "Reply in English.",
    "ml": "Reply in Malayalam script (മലയാളം).",
    "manglish": (
        "The student wrote in Manglish (Malayalam in Latin script). "
        "Reply in Manglish (Latin-script Malayalam), keeping English "
        "technical terms as-is."
    ),
}
