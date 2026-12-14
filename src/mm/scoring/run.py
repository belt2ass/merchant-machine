"""Glue between the DB and the pure scoring function.

Contract:
    score_all(repo, cfg, events, today, persist=True) -> list[Scored], best
    first (unscored last). Builds each niche's ScoringContext (data age,
    matched event window) and stores every result in `scores` with the
    feature row it used, so any score can be back-tested later. Unscored
    niches are stored with score -1 and the reason in components_json.

Failure modes:
    Never raises for missing data (that's an unscored result). DB errors
    propagate; all score rows for one run are written in one transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from ..calendar import events as cal
from ..config import Config
from ..db.repo import Repo
from .scoring import ScoreResult, ScoringContext, score

FEATURE_COLS = ("demand_proxy", "listing_count", "median_price", "median_review_count", "top10_review_share",
                "review_velocity", "trend_slope", "gap_ratio", "cross_platform_gap", "est_monthly_revenue")


@dataclass
class Scored:
    niche_id: int
    seed_term: str
    persona: str | None
    result: ScoreResult
    event: str | None
    event_open: bool
    tested: bool
    feature_id: int | None = None
    feature_ids: tuple = ()


MIN_GAP_MENTIONS = 2  # a complaint counts as a gap once 2+ reviews say it


def merge_features(rows, max_age_days: dict[str, int], today: date) -> tuple[dict, list[int], str | None]:
    """Newest non-null value per field across sources (rows newest first).

    A row older than its source's max age is ignored entirely, so stale data
    never fills a hole. Returns (features, feature row ids used, oldest ts used).
    """
    feats: dict = {k: None for k in FEATURE_COLS}
    used: list[int] = []
    oldest = None
    for r in rows:
        src = r["source"].split(":")[0]
        limit = max_age_days.get(src, max_age_days.get("default", 30))
        if (today - datetime.fromisoformat(r["ts"]).date()).days > limit:
            continue
        took = False
        for k in FEATURE_COLS:
            if feats[k] is None and r[k] is not None:
                feats[k] = r[k]
                took = True
        if took:
            used.append(r["id"])
            oldest = r["ts"] if oldest is None or r["ts"] < oldest else oldest
    return feats, used, oldest


def build_context(row, today: date, events: list[cal.Event], min_lead: int, product_type: str,
                  ts: str | None = None, review_gaps: int = 0) -> tuple[ScoringContext, cal.EventWindow | None]:
    age = 0.0
    ts = ts if ts is not None else row["ts"]
    if ts:
        age = max(0, (today - datetime.fromisoformat(ts).date()).days)
    ev = cal.match_event(row["seed_term"], events)
    w = cal.window_for(ev, today, min_lead) if ev else None
    ctx = ScoringContext(today=today, product_type=product_type, data_age_days=age,
                         days_until_window_open=w.days_until_open if w else None,
                         event_status=w.status if w else None,
                         days_to_peak=(w.start - today).days if w else None, review_gap_count=review_gaps)
    return ctx, w


def score_all(repo: Repo, cfg: Config, events: list[cal.Event], today: date, min_lead: int = 21,
              persist: bool = True) -> list[Scored]:
    weights = cfg.scoring
    ptype = weights.get("products", {}).get("default_type", "digital_bundle")
    out = []
    ages = {"default": int(weights.get("data", {}).get("max_age_days", 30)),
            **{"csv" if k == "csv_import" else "etsy_api" if k == "etsy_api" else k: int(v.get("max_age_days", 30))
               for k, v in (cfg.get("sources", {}) or {}).items()}}
    for row in repo.scoring_inputs():
        feats, used, oldest = merge_features(repo.feature_rows(row["niche_id"]), ages, today)
        gaps = sum(1 for g in repo.review_gaps_for(row["niche_id"]) if g["count"] >= MIN_GAP_MENTIONS)
        ctx, w = build_context(row, today, events, min_lead, ptype, ts=oldest or "", review_gaps=gaps)
        res = score(feats, ctx, weights)
        out.append(Scored(row["niche_id"], row["seed_term"], row["persona"], res,
                          w.event.name if w else None, bool(w and w.status == "open"), bool(row["tested"]),
                          used[0] if used else None, tuple(used)))
    if persist and out:
        repo.begin()
        try:
            for s in out:
                comps = dict(s.result.components)
                if s.result.blocked_reason:
                    comps["unscored_reason"] = s.result.blocked_reason
                if s.event:
                    comps["event"] = s.event
                repo.add_score(s.niche_id, s.result.model_version, s.result.score, comps, list(s.feature_ids))
            repo.commit()
        except Exception:
            repo.rollback()
            raise
    return sorted(out, key=lambda s: (s.result.score is None, -(s.result.score or 0)))
