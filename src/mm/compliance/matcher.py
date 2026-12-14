"""Fuzzy term matching for the compliance gate.

Contract:
    normalize(text) -> list of tokens: lowercased, accents stripped,
    apostrophes and dots removed, other punctuation -> spaces, leetspeak
    decoded inside mixed letter/digit tokens ("pok3mon" -> "pokemon"), simple
    plurals/possessives folded ("swifties" -> "swiftie", "disney's" -> "disney").
    Pure numbers are left alone ("911" stays "911").

    Matcher(terms).find(text) -> list[Match]. A term matches when:
      exact  - the term's tokens appear consecutively in the text;
      joined - spacing/hyphen variants ("paw-patrol", "pawpatrol", "PawPatrol");
      fuzzy  - near-miss spelling ("squishmalow"), only for terms whose joined
               form is >= 6 chars, same first letter, similarity >= threshold.
    Short terms (joined <= 4 chars, e.g. "nfl", "bts", "lego") match exactly
    only, so "debts" never matches "bts".

Failure modes:
    Designed to over-match (fail closed): a false positive costs one niche, a
    false negative can cost the account. It cannot know whether a word is
    used as a brand; that judgment is the human override's job.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"})
FUZZY_MIN_LEN = 6
SHORT_MAX_LEN = 4


def _fold_plural(tok: str) -> str:
    if tok.endswith("ies") and len(tok) > 5:
        return tok[:-1]                       # swifties -> swiftie
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _deleet(tok: str) -> str:
    has_alpha = any(c.isalpha() for c in tok)
    has_leet = any(c in "0134578@$" for c in tok)
    return tok.translate(LEET) if has_alpha and has_leet else tok


def normalize(text: str) -> list[str]:
    s = unicodedata.normalize("NFKD", text)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"['’`]s\b", "", s)            # possessive
    s = re.sub(r"['’`.]", "", s)               # n.f.l -> nfl, don't -> dont
    raw = re.split(r"[^a-z0-9@$]+", s)
    toks = []
    for t in raw:
        if not t:
            continue
        t = _deleet(t)
        t = re.sub(r"[@$]", "", t)
        if t:
            toks.append(_fold_plural(t))
    return toks


@dataclass(frozen=True)
class Term:
    text: str
    severity: str = "high"
    category: str = "blocklist"


@dataclass(frozen=True)
class Match:
    term: Term
    kind: str          # exact | joined | fuzzy
    matched: str       # the text span that matched
    score: float


class Matcher:
    def __init__(self, terms: list[Term], threshold: float = 0.88):
        self.threshold = threshold
        self.terms = []
        for t in terms:
            toks = normalize(t.text)
            if toks:
                self.terms.append((t, toks, "".join(toks)))

    def find(self, text: str) -> list[Match]:
        toks = normalize(text)
        found: dict[str, Match] = {}
        for term, ttoks, joined in self.terms:
            m = self._match_one(toks, ttoks, joined, term)
            if m and (term.text not in found or m.score > found[term.text].score):
                found[term.text] = m
        return sorted(found.values(), key=lambda m: (-_rank(m.term.severity), m.term.text))

    def _match_one(self, toks, ttoks, joined, term) -> Match | None:
        n = len(ttoks)
        for i in range(len(toks) - n + 1):                       # exact
            if toks[i:i + n] == ttoks:
                return Match(term, "exact", " ".join(toks[i:i + n]), 1.0)
        for size in range(1, n + 2):                             # joined spacing variants
            for i in range(len(toks) - size + 1):
                window = toks[i:i + size]
                if "".join(window) == joined:
                    return Match(term, "joined", " ".join(window), 1.0)
        if len(joined) < FUZZY_MIN_LEN:
            return None
        best = None
        for size in {max(1, n - 1), n, n + 1}:                   # fuzzy near-misses
            for i in range(len(toks) - size + 1):
                cand = "".join(toks[i:i + size])
                if cand[:1] != joined[:1] or abs(len(cand) - len(joined)) > 3:
                    continue
                score = SequenceMatcher(None, cand, joined).ratio()
                if score >= self.threshold and (best is None or score > best.score):
                    best = Match(term, "fuzzy", " ".join(toks[i:i + size]), round(score, 3))
        return best


SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def _rank(sev: str) -> int:
    return SEVERITY_RANK.get(sev, 2)
