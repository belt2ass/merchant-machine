"""Weekly portfolio allocation: who gets this week's design hours.

Contract:
    allocate(candidates, hours, cfg) -> WeeklyPlan. Budget is split into:
      event   (cfg.event_reserve)   niches whose event window is open now
      explore (cfg.epsilon_explore) niches never tested, so the model doesn't
                                    collapse onto known winners
      exploit (the rest)            tested niches by score; until anything
                                    has been tested, it goes to the best
                                    untested niches
    Within each slice hours are proportional to score. Results are rounded
    down to step_hours, slivers below min_hours dropped, at most max_niches
    kept, and leftover hours go to the top-scored niche in the plan.

Failure modes:
    Unscored candidates are ignored. With no scored candidates the plan is
    empty, with the reason in plan.note. Never allocates more than `hours`.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Candidate:
    niche_id: int
    label: str
    score: float | None
    tested: bool = False
    event_open: bool = False


@dataclass
class PlanRow:
    niche_id: int
    label: str
    score: float
    hours: float
    slices: list[str] = field(default_factory=list)


@dataclass
class WeeklyPlan:
    hours: float
    rows: list[PlanRow] = field(default_factory=list)
    note: str = ""

    @property
    def allocated(self) -> float:
        return sum(r.hours for r in self.rows)


def _spread(pool: list[Candidate], hours: float, limit: int) -> dict[int, float]:
    pool = sorted(pool, key=lambda c: -c.score)[:limit]
    total = sum(c.score for c in pool)
    if hours <= 0 or not pool or total <= 0:
        return {}
    return {c.niche_id: hours * c.score / total for c in pool}


def allocate(candidates: list[Candidate], hours: float, cfg: dict) -> WeeklyPlan:
    plan = WeeklyPlan(hours=hours)
    scored = [c for c in candidates if c.score is not None and c.score > 0]
    if not scored:
        plan.note = "no scored niches yet: import data with  mm ingest, then  mm score"
        return plan
    limit = cfg["max_niches"]
    events = [c for c in scored if c.event_open]
    untested = [c for c in scored if not c.tested]
    tested = [c for c in scored if c.tested]
    h_event = hours * cfg["event_reserve"] if events else 0.0
    h_explore = hours * cfg["epsilon_explore"] if untested and tested else 0.0
    h_exploit = hours - h_event - h_explore

    raw: dict[int, float] = defaultdict(float)
    why: dict[int, list[str]] = defaultdict(list)
    for name, pool, h in (("event", events, h_event), ("explore", untested, h_explore),
                          ("exploit", tested or untested, h_exploit)):
        for nid, v in _spread(pool, h, limit).items():
            raw[nid] += v
            why[nid].append(name)

    step, min_h = cfg["step_hours"], cfg["min_hours"]
    by_id = {c.niche_id: c for c in scored}
    rows = []
    for nid, v in sorted(raw.items(), key=lambda kv: -kv[1]):
        h = math.floor(v / step) * step
        if h >= min_h:
            c = by_id[nid]
            rows.append(PlanRow(nid, c.label, c.score, h, why[nid]))
    rows = rows[:limit]
    if rows:
        leftover = math.floor((hours - sum(r.hours for r in rows)) / step) * step
        top = max(rows, key=lambda r: r.score)
        top.hours += leftover
    plan.rows = sorted(rows, key=lambda r: (-r.hours, -r.score))
    return plan
