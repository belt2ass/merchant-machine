"""Review gaps: what buyers in a niche complain about = what our version must do better.

Contract:
    mine(reviews) -> list[Gap] (gap key, count, up to 3 short quotes), sorted
      by count. Rule-based (no LLM): each gap is a list of regexes in GAPS.
      Quotes are trimmed to 120 chars and never include reviewer identity
      (the API doesn't give it, and pasted text is stripped of "- Name" sign-offs).
    Reviews come from Etsy's API (only when enabled) or from a text file you
    paste reviews into (one per line), which needs no API at all.
    advice(gap) -> what to change in our product (shown by `mm intel`).

Failure modes: none; text that matches nothing just isn't counted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

GAPS = {
    "hard_to_read": (r"hard to read|too small|tiny|blurr|pixel|faint|light print|low quality|fuzzy",
                     "Bigger fonts, thicker lines, 300 DPI; QA already checks thumbnails, check print size too"),
    "too_few": (r"only \d+|wish (there|it) (were|was|had) more|not enough|too short|more pages|more cards|more variety",
                "Include more pieces than the top listings (count theirs) and say the number in the title"),
    "too_hard_or_easy": (r"too (hard|difficult|easy)|too advanced|age appropriate|for younger|for older",
                         "Offer levels (easy/medium/hard) and state ages in the listing"),
    "errors": (r"typo|misspell|spelling|mistake|wrong answer|error|duplicate",
               "Our word lists and answer keys are generated and checked by code: say 'answer keys checked'"),
    "no_answer_key": (r"no answer|answer key|without answers|solutions",
                      "Always include answer keys and say so in the listing"),
    "download_trouble": (r"(couldn'?t|could not|can'?t|cannot|unable to|hard to) (download|open|print)|file (was|is) (corrupt|broken)|zip",
                         "Single PDF, no zip, under 20 MB, plain 'how to download' line in the description"),
    "sizing_print": (r"didn'?t fit|cut off|margin|wrong size|\ba4\b|letter size|print(ed)? (out )?(too|wrong)",
                     "State US Letter + A4, keep a safe margin (QA checks 0.25in), offer an A4 file"),
    "not_editable": (r"(not|wasn'?t|isn'?t) editable|couldn'?t (edit|change)|wish (i|you) could (edit|change|add)",
                     "Offer personalization (names) or an editable version"),
    "color_ink": (r"ink|too much color|black and white|b&w|colou?r version",
                  "Include a black & white / low-ink version"),
    "slow_seller": (r"slow (response|reply|delivery)|took (days|forever|a week)|never (got|received|heard)",
                    "Personalized orders: our queue targets 1 business day; say so"),
}
_SIGNOFF = re.compile(r"\s+[-–—]\s*[A-Z][a-z]+(\s[A-Z]\.?)?\s*$")


@dataclass
class Gap:
    key: str
    count: int
    quotes: list[str] = field(default_factory=list)
    advice: str = ""


def clean(review: str) -> str:
    return _SIGNOFF.sub("", " ".join(review.split()))


def mine(reviews: list[str]) -> list[Gap]:
    found: dict[str, Gap] = {}
    for raw in reviews:
        r = clean(raw)
        if not r:
            continue
        for key, (rx, adv) in GAPS.items():
            m = re.search(rx, r, re.I)
            if m:
                g = found.setdefault(key, Gap(key, 0, [], adv))
                g.count += 1
                if len(g.quotes) < 3:
                    start = max(0, m.start() - 50)
                    q = r[start:start + 120]
                    g.quotes.append(("…" if start else "") + q + ("…" if start + 120 < len(r) else ""))
    return sorted(found.values(), key=lambda g: -g.count)


def advice(key: str) -> str:
    return GAPS.get(key, ("", ""))[1]
