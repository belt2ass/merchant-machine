"""Listing writer: hypothesis + built assets -> Etsy-ready copy (no LLM yet).

Contract:
    write(cfg_listing, product_type, theme_key, seed_term, features, price, personalized) -> Draft
      Title <= 140 chars made from the niche seed term + product phrases,
      only characters Etsy's spec allows, with % : & + used at most once.
      Up to 13 tags, each <= 20 chars, only allowed characters, de-duplicated.
      The description always ends with the digital-download note and your
      disclosure text. keyword_set records which demand data the copy used.
    Compliance is NOT checked here: the publish service gates every draft.

Failure modes:
    WriterError: unknown product/theme, or a product that can't be sold on Etsy
    (KDP books are uploaded to KDP by hand).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

TITLE_MAX, TAGS_MAX, TAG_LEN = 140, 13, 20
_TITLE_BAD = re.compile(r"[^0-9A-Za-zÀ-ÿ\s!\"#$%&'()*+,\-./:;<=>?@\[\]^_`{|}~™©®]")
_TAG_BAD = re.compile(r"[^0-9A-Za-zÀ-ÿ\s\-'™©®]")


class WriterError(Exception):
    pass


@dataclass
class Draft:
    title: str
    description: str
    tags: list[str]
    alt_text: str
    keyword_set: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def clean_title(t: str) -> str:
    t = _TITLE_BAD.sub("", t)
    for ch in "%:&+":
        first = t.find(ch)
        if first >= 0:
            t = t[:first + 1] + t[first + 1:].replace(ch, " and " if ch in "&+" else "")
    return re.sub(r"\s+", " ", t).strip(" ,")


def clean_tag(t: str) -> str | None:
    t = re.sub(r"\s+", " ", _TAG_BAD.sub("", t.lower())).strip()
    return t if 0 < len(t) <= TAG_LEN else None


def _stems(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2 and w not in ("for", "and", "the", "with")}


def build_title(parts: list[str]) -> str:
    """Join phrases until 140 chars, skipping any phrase whose words are all already in the title."""
    out = ""
    for p in parts:
        new = _stems(p)
        if out and new and new <= _stems(out):
            continue
        cand = f"{out}, {p}" if out else p
        if len(clean_title(cand)) > TITLE_MAX:
            break
        out = cand
    return clean_title(out)[:TITLE_MAX]


def build_tags(candidates: list[str]) -> list[str]:
    seen, out = set(), []
    for c in candidates:
        t = clean_tag(c)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) == TAGS_MAX:
            break
    return out


WEAK_START = {"day", "week", "gift", "gifts", "for", "and", "the", "of", "a", "to", "with", "in"}
ACRONYMS = {"nicu", "picu", "icu", "er", "or", "ems", "emt", "rn", "lpn", "cna", "np", "pa", "diy", "usa", "abc"}


def seed_phrases(seed: str) -> list[str]:
    """Shorter tag candidates from a long seed term: its 2- and 3-word runs, longest first."""
    w = seed.lower().split()
    out = [w[i:i + n] for n in (3, 2) for i in range(len(w) - n + 1)]
    return [" ".join(p) for p in out if p[0] not in WEAK_START and len(" ".join(p)) <= TAG_LEN]


def _titlecase(s: str) -> str:
    return " ".join(w.upper() if w.lower() in ACRONYMS else w if w.isupper() else w[:1].upper() + w[1:]
                    for w in s.split())


def write(lcfg: dict, product_type: str, theme_key: str, seed_term: str, features: dict | None,
          price: float, personalized: bool = False, tier: dict | None = None) -> Draft:
    if product_type == "kdp_activity":
        raise WriterError("KDP books are uploaded on kdp.amazon.com by hand (see the CHECKLIST.md in the build)")
    prod = lcfg["products"].get(product_type)
    if prod is None:
        raise WriterError(f"no listing copy for product '{product_type}' in config/listing.yaml")
    th = lcfg["themes"].get(theme_key)
    if th is None:
        raise WriterError(f"no listing settings for theme '{theme_key}' in config/listing.yaml")
    holiday, day = th["holiday"], th.get("day", th["holiday"])
    fill = lambda s: s.replace("{holiday}", holiday).replace("{day}", day)  # noqa: E731
    parts = [_titlecase(seed_term)] + [fill(p) for p in prod["title"]]
    personalized = personalized or tier is not None
    if personalized:
        parts.insert(1, "Personalized with Names")
    if tier:
        parts.insert(2, f"{tier['label']} for up to {tier['max_names']} Kids")
    title = build_title(parts)
    tag_cands = [seed_term, *seed_phrases(seed_term)] + (["personalized"] if personalized else []) + \
        (["bulk class cards", tier["label"].lower()] if tier else []) + th.get("tags", []) + prod["tags"]
    tags = build_tags(tag_cands)
    pz = lcfg["personalization"]
    names_note = (pz["names_note"].replace("{turnaround}", str(pz["turnaround_days"])) if personalized else "")
    if tier:
        names_note += (f"• {tier['label'].upper()}: up to {tier['max_names']} names. Long list? Type LIST in the "
                       f"personalization box and send it to us in Etsy Messages after you order.\n")
    desc = fill(prod["description"]).replace("{names_note}", names_note)
    desc = desc.rstrip() + "\n" + lcfg["footer"].replace("{disclosure}", lcfg["disclosure"].strip())
    warnings = []
    if len(tags) < TAGS_MAX:
        warnings.append(f"only {len(tags)} tags (Etsy allows {TAGS_MAX}): add more to config/listing.yaml")
    if seed_term.lower() not in title.lower():
        warnings.append("seed term didn't fit in the title")
    kw = {"seed_term": seed_term, "features": features or {}, "price": price}
    return Draft(title, desc.strip() + "\n", tags, fill(prod.get("alt", "")), kw, warnings)
