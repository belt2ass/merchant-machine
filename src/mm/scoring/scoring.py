"""L2 niche scoring: a pure, versioned function. No I/O.

Contract:
    score(features, ctx, weights) -> ScoreResult. `features` is a mapping of
    niche_features columns (any may be None). Every component is in [0, 1]:
      demand      = w_dp*norm(demand_proxy) + w_tr*trend          (higher = better)
      competition = weighted norm(listing_count, median reviews, top-10 share)
      margin      = (price - fees - cogs) / price
      gap         = weighted gap_ratio / cross_platform_gap / review gaps
      timing      = 1 inside an event window, decaying outside it
      risk        = w_sm*seasonality_mismatch + w_st*staleness (capped)
      score = demand^a * (1-competition)^b * margin^c
              * (1 + g*gap) * (1 + t*timing) * (1 - risk)
    Missing sub-features are dropped and the remaining weights renormalized.
    Compliance is NOT part of the score: it's a hard gate (L4).

Failure modes (never raises for bad data; returns score None + reason):
    - no demand signal at all, or no competition signal at all
      -> blocked_reason "insufficient data: ..."
    - margin below threshold.min_margin_pct -> blocked_reason "margin ..."
    ScoreResult.components always holds every component that could be
    computed, so `mm score` can show WHY.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class ScoringContext:
    today: date
    price: float | None = None             # overrides median_price
    product_type: str = "digital_bundle"
    data_age_days: float = 0.0
    days_until_window_open: int | None = None  # None = no matching event
    event_status: str | None = None             # upcoming | open | late | underway
    days_to_peak: int | None = None
    review_gap_count: int = 0


@dataclass(frozen=True)
class ScoreResult:
    score: float | None
    components: dict[str, float] = field(default_factory=dict)
    model_version: str = ""
    blocked_reason: str | None = None

    @property
    def scored(self) -> bool:
        return self.score is not None


def log_norm(v: float | None, saturation: float) -> float | None:
    """0 at v<=0, 1 at v>=saturation, log-scaled between (50k vs 500k listings are both 'saturated')."""
    if v is None:
        return None
    if v <= 0:
        return 0.0
    return min(1.0, math.log1p(v) / math.log1p(saturation))


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _weighted(parts: list[tuple[float | None, float]]) -> float | None:
    have = [(v, w) for v, w in parts if v is not None and w > 0]
    total = sum(w for _, w in have)
    if not have or total == 0:
        return None
    return sum(v * w for v, w in have) / total


def fees_for(price: float, fees: dict) -> float:
    return (fees.get("etsy_listing", 0) + price * fees.get("etsy_transaction_pct", 0)
            + price * fees.get("etsy_processing_pct", 0) + fees.get("etsy_processing_fixed", 0))


def score(features: dict, ctx: ScoringContext, w: dict) -> ScoreResult:
    f = features
    version = w["model_version"]
    comp: dict[str, float] = {}

    # demand
    d = w["demand"]
    trend = f.get("trend_slope")
    trend_n = None if trend is None else clamp(0.5 + trend / 2)
    demand = _weighted([(log_norm(f.get("demand_proxy"), d["demand_proxy_saturation"]), d["w_demand_proxy"]),
                        (trend_n, d["w_trend_slope"])])
    if f.get("demand_proxy") is None:
        demand = None  # trend alone isn't a demand signal
    # competition
    c = w["competition"]
    competition = _weighted([
        (log_norm(f.get("listing_count"), c["listing_count_saturation"]), c["w_listing_count"]),
        (log_norm(f.get("median_review_count"), c["median_reviews_saturation"]), c["w_median_reviews"]),
        (None if f.get("top10_review_share") is None else clamp(f["top10_review_share"]), c["w_top10_share"]),
    ])
    # margin
    price = ctx.price if ctx.price is not None else f.get("median_price")
    cogs = w.get("products", {}).get("types", {}).get(ctx.product_type, {}).get("cogs", 0.0)
    margin = None
    if price is not None and price > 0:
        margin = clamp((price - fees_for(price, w["fees"]) - cogs) / price, lo=-1.0)
    # gap
    g = w["gap"]
    gap_ratio = f.get("gap_ratio")
    gap = _weighted([(None if gap_ratio is None else clamp(gap_ratio), g["w_gap_ratio"]),
                     (None if f.get("cross_platform_gap") is None else clamp(f["cross_platform_gap"]),
                      g["w_cross_platform"]),
                     (clamp(ctx.review_gap_count / 5) if ctx.review_gap_count else None, g["w_review_gaps"])]) or 0.0
    # timing
    hl = w["timing"]["outside_window_half_life_days"]
    if ctx.event_status == "open":
        timing = 1.0
    elif ctx.event_status == "upcoming" and ctx.days_until_window_open is not None:
        timing = 0.5 ** (max(ctx.days_until_window_open, 0) / hl)
    else:
        timing = 0.0
    # risk
    r = w["risk"]
    # seasonality mismatch: only bites once we're past the listing window
    if ctx.event_status == "underway":
        mismatch = 1.0
    elif ctx.event_status == "late":
        too_close = ctx.days_to_peak is not None and ctx.days_to_peak < r["min_days_before_peak"]
        mismatch = 1.0 if too_close else r.get("late_mismatch", 0.6)
    else:
        mismatch = 0.0
    staleness = clamp(ctx.data_age_days / w.get("data", {}).get("max_age_days", 30))
    risk = min(r["cap"], r["w_seasonality_mismatch"] * mismatch + r["w_staleness"] * staleness)

    for k, v in (("demand", demand), ("competition", competition), ("margin", margin), ("gap", gap),
                 ("timing", timing), ("seasonality_mismatch", mismatch), ("staleness", staleness), ("risk", risk)):
        if v is not None:
            comp[k] = round(v, 4)
    if price is not None:
        comp["price_used"] = round(price, 2)

    missing = [n for n, v in (("demand (demand_proxy)", demand), ("competition (listing_count/reviews)", competition))
               if v is None]
    if missing:
        return ScoreResult(None, comp, version, "insufficient data: need " + " and ".join(missing))
    if margin is None:
        return ScoreResult(None, comp, version, "insufficient data: need a price (median_price)")
    if margin < w["threshold"]["min_margin_pct"]:
        return ScoreResult(None, comp, version,
                           f"margin {margin:.0%} below minimum {w['threshold']['min_margin_pct']:.0%}")

    e, b = w["exponents"], w["bonuses"]
    s = (demand ** e["a_demand"]) * ((1 - competition) ** e["b_competition"]) * (margin ** e["c_margin"]) \
        * (1 + b["g_gap"] * gap) * (1 + b["t_timing"] * timing) * (1 - risk)
    return ScoreResult(round(s, 4), comp, version, None)
