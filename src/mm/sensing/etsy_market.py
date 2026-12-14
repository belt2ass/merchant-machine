"""Etsy market data via the official API: competition + prices + top-listing patterns.

What it can and can't tell us (checked against Etsy's OpenAPI spec):
    findAllListingsActive?keywords=... returns `count` (how many active
    listings match = competition) and listing objects with price,
    num_favorers, is_personalizable, tags and creation time. It does NOT
    give search volume (demand) or views: demand still comes from your
    eRank/Everbee CSVs, and our own views from your Etsy Stats.

Contract:
    EtsyMarketSource(client, cfg).fetch(terms) -> list[SignalRecord]
      One API call per term (limit = sample size). Features: listing_count,
      median_price. raw keeps ids, prices, favorers, ages and flags only:
      never titles, descriptions or images (patterns are derived separately
      and stored as abstractions).
    Refuses to run unless sources.etsy_api.enabled AND tos_confirmed are
    true in settings: you must read etsy.com/legal/api yourself first.

Failure modes:
    SourceError when disabled/unconfirmed; EtsyError from the API.
"""
from __future__ import annotations

import statistics
import time
from datetime import datetime, timezone
from typing import Sequence

from ..config import Config
from ..publish.etsy import EtsyClient
from .base import SignalRecord, SourceError

NAME = "etsy_api"


def require_enabled(cfg: Config) -> dict:
    s = cfg.get("sources.etsy_api", {}) or {}
    if not s.get("enabled") or not s.get("tos_confirmed"):
        raise SourceError("Etsy market research is off. Read Etsy's API Terms of Use (etsy.com/legal/api), and if "
                          "this use is allowed, set sources.etsy_api.enabled and tos_confirmed to true in "
                          "config/settings.yaml")
    return s


def search(client: EtsyClient, term: str, limit: int) -> dict:
    return client.call("GET", "/v3/application/listings/active", auth=False,
                       params={"keywords": term, "limit": limit, "sort_on": "score"})


def summarize(term: str, payload: dict, now: datetime) -> SignalRecord:
    results = payload.get("results") or []
    prices = []
    sample = []
    for r in results:
        p = r.get("price") or {}
        price = p.get("amount", 0) / (p.get("divisor") or 100) if isinstance(p, dict) else float(p or 0)
        if price > 0:
            prices.append(price)
        created = r.get("original_creation_timestamp") or r.get("creation_timestamp")
        sample.append({"listing_id": r.get("listing_id"), "price": round(price, 2),
                       "favorers": r.get("num_favorers"), "personalizable": bool(r.get("is_personalizable")),
                       "age_days": int((now.timestamp() - created) / 86400) if created else None})
    feats = {"listing_count": payload.get("count"),
             "median_price": round(statistics.median(prices), 2) if prices else None}
    return SignalRecord(term, f"{NAME}:search", now, feats, {"count": payload.get("count"), "sample": sample})


class EtsyMarketSource:
    name = NAME

    def __init__(self, client: EtsyClient, cfg: Config, sleep=time.sleep):
        self.client, self.cfg, self.sleep = client, cfg, sleep
        self.settings = require_enabled(cfg)

    def fetch(self, terms: Sequence[str], run_id: str | None = None) -> list[tuple[SignalRecord, dict]]:
        """Returns (record, full payload) pairs; the payload is for pattern extraction, then discarded."""
        n = int(self.settings.get("sample_size", 25))
        out = []
        for i, t in enumerate(terms):
            if i:
                self.sleep(float(self.settings.get("pause_seconds", 0.5)))  # be gentle, well under QPS limits
            payload = search(self.client, t, n)
            out.append((summarize(t, payload, datetime.now(timezone.utc)), payload))
        return out


def reviews_for(client: EtsyClient, listing_id: int, limit: int = 50) -> list[str]:
    page = client.call("GET", f"/v3/application/listings/{listing_id}/reviews", auth=False, params={"limit": limit})
    return [r["review"] for r in page.get("results", []) if r.get("review")]


def research(repo, cfg: Config, client: EtsyClient, niche_ids: Sequence[int], with_reviews: int = 0,
             run_id: str | None = None, sleep=time.sleep) -> list[dict]:
    """For each niche: market features -> niche_features, top listings -> winner_patterns,
    and (optionally) reviews of the top N listings -> review_gaps. One transaction per niche."""
    from ..intel import patterns as pt
    from ..intel import review_gaps as rg
    src = EtsyMarketSource(client, cfg, sleep)
    out = []
    for nid in niche_ids:
        niche = repo.get_niche(nid)
        if niche is None:
            raise SourceError(f"no niche #{nid}")
        [(rec, payload)] = src.fetch([niche["seed_term"]], run_id)
        listings = payload.get("results") or []
        texts = []
        for l in listings[:with_reviews]:
            sleep(float(src.settings.get("pause_seconds", 0.5)))
            texts += reviews_for(client, l["listing_id"])
        gaps = rg.mine(texts) if texts else []
        now_ts = rec.fetched_at.timestamp()
        repo.begin()
        try:
            repo.add_niche_features(nid, rec.fetched_at.isoformat(timespec="seconds"), rec.source, rec.features,
                                    rec.raw)
            for l in listings:
                pat, ref = pt.extract(l, now_ts)
                repo.add_winner_pattern(nid, NAME, pat, ref)
            for g in gaps:
                repo.add_review_gap(nid, g.key, g.count, g.quotes, NAME)
            repo.log_fetch(run_id, f"{NAME}:search", f"niche:{nid}:{rec.fetched_at.isoformat()}", "ok",
                           f"{len(listings)} listings, {len(texts)} reviews")
            repo.commit()
        except Exception:
            repo.rollback()
            raise
        out.append({"niche_id": nid, "term": niche["seed_term"], "listing_count": rec.features["listing_count"],
                    "median_price": rec.features["median_price"], "patterns": len(listings),
                    "reviews": len(texts), "gaps": len(gaps)})
    return out
