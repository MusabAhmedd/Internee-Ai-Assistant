"""Lexical normalisation for retrieval: abbreviations, Roman-Urdu and common synonyms.

This is *retrieval-only* help. It never changes the answer text and never injects
policy: it just widens the query so that the correct chunk is retrieved for inputs
like "task ki last date kya hai" or "chutti kaise lein". The LLM prompt still forbids
using anything outside the retrieved context.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

_TOKEN = re.compile(r"[a-z0-9]+")

# canonical concept -> surface forms (lower-case, may be multi-word)
CONCEPTS: dict[str, tuple[str, ...]] = {
    "deadline": ("due", "due date", "last date", "kab tak", "submission date", "when due"),
    "stipend": ("salary", "payment", "pay", "paisay", "paise", "tankhwah", "stipend", "payout"),
    "leave": ("chutti", "chhutti", "off", "vacation", "holiday", "leave"),
    "attendance": ("hazri", "haziri", "present", "check in", "checkin", "attendance"),
    "certificate": ("degree", "completion letter", "sanad", "certificate"),
    "mentor": ("guide", "supervisor", "mentor"),
    "grade": ("marks", "grading", "score", "rubric", "grade"),
    "submit": ("upload", "jama", "jamaa", "submit", "turn in"),
    "task": ("assignment", "kaam", "deliverable", "task"),
    "portal": ("dashboard", "website", "site", "portal"),
    "plagiarism": ("copy", "copying", "cheating", "plagiarism"),
    "extension": ("extend", "more time", "extra time", "extension"),
    "format": ("pdf", "zip", "file type", "naming", "format"),
    "feedback": ("review", "remarks", "feedback"),
    "hours": ("timing", "work hours", "kitne ghante", "hours"),
    "loading": ("not loading", "not working", "broken", "crash", "page error"),
    "response": ("turnaround", "response time", "reply time", "how long to reply"),
    "checklist": ("day 1", "first day", "day one", "orientation checklist"),
}

_ALIAS_TO_CONCEPT: dict[str, str] = {}
for _concept, _aliases in CONCEPTS.items():
    for _alias in _aliases:
        _ALIAS_TO_CONCEPT[_alias] = _concept


# Roman-Urdu / colloquial filler that carries no retrieval signal.
FILLER = {
    "kya",
    "kyaa",
    "hai",
    "ha",
    "hain",
    "ka",
    "ki",
    "ke",
    "kaise",
    "kaisay",
    "kab",
    "kahan",
    "mujhe",
    "mera",
    "meri",
    "mere",
    "main",
    "mein",
    "kar",
    "karna",
    "krna",
    "karni",
    "lein",
    "lena",
    "leni",
    "chahiye",
    "chahiyay",
    "hota",
    "hoti",
    "aur",
    "se",
    "ko",
    "par",
    "nahi",
    "haan",
    "koi",
    "kuch",
    "batao",
    "bata",
    "dein",
    "dena",
    "ho",
    "gaya",
    "karne",
    "kro",
    "please",
    "plz",
    "pls",
    "sir",
    "madam",
    "thanks",
    "thank",
}


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def fuzzy_ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, left.lower().strip(), right.lower().strip()).ratio()


def expand_query(text: str, max_extra_terms: int = 14) -> str:
    """Return the original query plus canonical concept words it triggers."""
    lowered = text.lower()
    extras: list[str] = []
    seen: set[str] = set()

    # multi-word aliases first
    for alias, concept in _ALIAS_TO_CONCEPT.items():
        if " " in alias and alias in lowered and concept not in seen:
            extras.append(concept)
            seen.add(concept)

    for token in tokens(text):
        concept = _ALIAS_TO_CONCEPT.get(token)
        if concept is None and len(token) > 3:
            # tolerate typos in either an alias or a concept name ("dedline", "certifcate")
            for alias, candidate in _ALIAS_TO_CONCEPT.items():
                if " " in alias:
                    continue
                if fuzzy_ratio(token, alias) >= 0.84:
                    concept = candidate
                    break
            if concept is None:
                for candidate in CONCEPTS:
                    if fuzzy_ratio(token, candidate) >= 0.84:
                        concept = candidate
                        break
        if concept and concept not in seen:
            extras.append(concept)
            seen.add(concept)
        if len(extras) >= max_extra_terms:
            break

    content_tokens = [tok for tok in tokens(text) if tok not in FILLER]
    cleaned = " ".join(content_tokens)
    if not extras:
        return cleaned or text
    return f"{cleaned} {' '.join(extras)}"


_STEMMER = None


def _stemmer():
    global _STEMMER
    if _STEMMER is None:
        import snowballstemmer

        _STEMMER = snowballstemmer.stemmer("english")
    return _STEMMER


def retrieval_preprocessor(text: str) -> str:
    """Lowercase, drop stopwords/filler, stem. Used identically at ingest and query time."""
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

    kept = [
        token
        for token in tokens(text)
        if token not in ENGLISH_STOP_WORDS and token not in FILLER and len(token) > 1
    ]
    if not kept:
        return " ".join(tokens(text))
    return " ".join(_stemmer().stemWords(kept))
