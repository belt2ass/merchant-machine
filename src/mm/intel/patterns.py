"""Winner patterns: what the top listings for a niche have in COMMON, as abstractions.

Contract:
    extract(listing) -> dict of winner_patterns columns: format, angle,
      price_point, personalized, style_tags (our own vocabulary, matched from
      their title/tags), longevity_days. raw is only {listing_id} so you can
      look a listing up by hand. Titles, descriptions, tags and images are
      NEVER stored or passed anywhere: this module learns "60% of winners are
      personalized bundles around $5", not anyone's words or art.
    summarize(patterns) -> Summary for `mm intel`.
    The production and listing code never import this module (a test enforces it).

Failure modes: none; unknown listings just produce empty tags.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field

FORMATS = {
    "bundle": r"\bbundle|\bset of\b|\bpack\b", "cards": r"\bcards?\b|\bvalentines?\b(?=.*\bclass)",
    "word_search": r"word ?search|word ?find", "bingo": r"\bbingo\b", "coloring": r"colou?ring",
    "worksheet": r"worksheet|activit(y|ies)", "svg": r"\bsvg\b|\bpng\b|cricut|sublimation",
    "shirt": r"\bshirt|\btee\b|sweatshirt|hoodie", "mug": r"\bmug\b|tumbler", "sticker": r"sticker",
    "sign": r"\bsign\b|wall art|poster|print\b", "book": r"\bbook\b|journal|planner|log ?book",
}
ANGLES = {
    "personalized": r"personali[sz]ed|custom|\bname\b", "funny": r"funny|humou?r|sarcas|pun\b",
    "gift": r"\bgift", "teacher": r"teacher|classroom|\bclass\b|school|student",
    "retirement": r"retire", "appreciation": r"appreciation|thank you|week\b",
    "kids": r"\bkids?\b|children|toddler|preschool", "editable": r"editable|canva|template",
    "instant": r"instant|digital download|printable", "bulk": r"\bbulk|\bclass set|whole (class|team|grade)",
}
STYLES = {"cute": r"cute|kawaii", "retro": r"retro|vintage|groovy", "minimal": r"minimal|simple|modern",
          "boho": r"boho", "watercolor": r"watercolou?r", "rainbow": r"rainbow", "neutral": r"neutral|beige"}


def _match(text: str, table: dict) -> list[str]:
    return [k for k, rx in table.items() if re.search(rx, text, re.I)]


def extract(listing: dict, now_ts: float) -> tuple[dict, dict]:
    text = " ".join([listing.get("title") or "", " ".join(listing.get("tags") or [])])
    p = listing.get("price") or {}
    price = p.get("amount", 0) / (p.get("divisor") or 100) if isinstance(p, dict) else float(p or 0)
    created = listing.get("original_creation_timestamp") or listing.get("creation_timestamp")
    fmts = _match(text, FORMATS)
    angles = _match(text, ANGLES)
    pattern = {"format": ",".join(fmts) or None, "angle": ",".join(angles) or None,
               "price_point": round(price, 2) if price else None,
               "personalized": int(bool(listing.get("is_personalizable")) or "personalized" in angles),
               "style_tags": ",".join(_match(text, STYLES)) or None,
               "longevity_days": int((now_ts - created) / 86400) if created else None}
    return pattern, {"listing_id": listing.get("listing_id"), "favorers": listing.get("num_favorers")}


@dataclass
class Summary:
    n: int
    median_price: float | None
    price_range: tuple[float, float] | None
    personalized_share: float
    formats: list[tuple[str, int]] = field(default_factory=list)
    angles: list[tuple[str, int]] = field(default_factory=list)
    styles: list[tuple[str, int]] = field(default_factory=list)
    median_age_days: float | None = None
    old_winners: int = 0            # listings > 1 year old still on page one: durable demand


def _count(rows, key) -> list[tuple[str, int]]:
    c = Counter(x for r in rows for x in (r[key] or "").split(",") if x)
    return c.most_common(6)


def summarize(rows) -> Summary:
    prices = sorted(r["price_point"] for r in rows if r["price_point"])
    ages = [r["longevity_days"] for r in rows if r["longevity_days"] is not None]
    n = len(rows)
    return Summary(n, statistics.median(prices) if prices else None,
                   (prices[0], prices[-1]) if prices else None,
                   sum(r["personalized"] or 0 for r in rows) / n if n else 0.0,
                   _count(rows, "format"), _count(rows, "angle"), _count(rows, "style_tags"),
                   statistics.median(ages) if ages else None, sum(1 for a in ages if a > 365))
