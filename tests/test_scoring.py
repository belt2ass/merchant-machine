import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from mm.calendar import events as cal
from mm.cli import main
from mm.db import migrate as dbm
from mm.db.repo import Repo
from mm.scoring import allocator as al
from mm.scoring.scoring import ScoringContext, log_norm, score

REPO = Path(__file__).resolve().parents[1]
W = yaml.safe_load((REPO / "config" / "scoring.yaml").read_text())
CASES = yaml.safe_load((Path(__file__).parent / "fixtures" / "scoring_cases.yaml").read_text())
TODAY = date(2026, 12, 14)
THR = W["threshold"]["min_score"]


def run(case):
    return score(case["features"], ScoringContext(today=TODAY, **case["ctx"]), W)


@pytest.mark.parametrize("case", CASES["winners"], ids=lambda c: c["name"])
def test_winners_clear_threshold(case):
    r = run(case)
    assert r.scored and r.score >= THR, (r.score, r.blocked_reason)


@pytest.mark.parametrize("case", CASES["traps"], ids=lambda c: c["name"])
def test_traps_fail(case):
    r = run(case)
    assert (not r.scored) or r.score < THR, r.score


def test_every_winner_outranks_every_trap():
    worst_winner = min(run(c).score for c in CASES["winners"])
    best_trap = max((run(c).score or 0) for c in CASES["traps"])
    assert worst_winner > 3 * best_trap


def test_log_norm():
    assert log_norm(None, 100) is None
    assert log_norm(0, 100) == 0 and log_norm(-5, 100) == 0
    assert log_norm(100, 100) == 1 and log_norm(10_000, 100) == 1
    assert 0 < log_norm(10, 100) < log_norm(50, 100) < 1


BASE = {"demand_proxy": 300, "listing_count": 2000, "median_review_count": 50, "median_price": 20.0}


def ctx(**kw):
    return ScoringContext(today=TODAY, **kw)


def test_insufficient_data_reasons():
    r = score({"median_price": 10}, ctx(), W)
    assert not r.scored and "demand" in r.blocked_reason and "competition" in r.blocked_reason
    r = score({"trend_slope": 0.5, "listing_count": 10, "median_price": 10}, ctx(), W)
    assert "demand" in r.blocked_reason  # trend alone isn't demand
    r = score({"demand_proxy": 10, "listing_count": 10}, ctx(), W)
    assert "price" in r.blocked_reason
    assert score({"demand_proxy": 10, "listing_count": 10}, ctx(price=12.0), W).scored


def test_components_monotonic():
    base = score(BASE, ctx(), W).score
    assert score({**BASE, "demand_proxy": 900}, ctx(), W).score > base
    assert score({**BASE, "listing_count": 40000}, ctx(), W).score < base
    assert score({**BASE, "trend_slope": 0.5}, ctx(), W).score > score({**BASE, "trend_slope": -0.5}, ctx(), W).score
    assert score({**BASE, "gap_ratio": 0.9}, ctx(), W).score > base


def test_timing_bonus_and_decay():
    base = score(BASE, ctx(), W).score
    open_ = score(BASE, ctx(event_status="open", days_to_peak=90), W)
    soon = score(BASE, ctx(event_status="upcoming", days_until_window_open=30, days_to_peak=150), W)
    far = score(BASE, ctx(event_status="upcoming", days_until_window_open=120, days_to_peak=240), W)
    assert open_.components["timing"] == 1.0 and soon.components["timing"] == pytest.approx(0.5)
    assert open_.score > soon.score > far.score > base


def test_late_and_underway_penalized():
    base = score(BASE, ctx(), W).score
    late = score(BASE, ctx(event_status="late", days_to_peak=45), W)
    too_late = score(BASE, ctx(event_status="late", days_to_peak=10), W)
    underway = score(BASE, ctx(event_status="underway", days_to_peak=0), W)
    assert late.components["seasonality_mismatch"] == 0.6
    assert too_late.components["seasonality_mismatch"] == underway.components["seasonality_mismatch"] == 1.0
    assert base > late.score > too_late.score


def test_staleness():
    fresh = score(BASE, ctx(data_age_days=0), W)
    stale = score(BASE, ctx(data_age_days=90), W)
    assert stale.components["staleness"] == 1.0 and stale.score < fresh.score


def test_review_gaps_bonus():
    assert score(BASE, ctx(review_gap_count=5), W).score > score(BASE, ctx(), W).score


def test_match_event():
    events, _ = cal.load_events(REPO / "config" / "events.yaml")
    assert cal.match_event("NICU Nurses Week gift", events).name == "Nurses Week"
    assert cal.match_event("valentines for class", events).name == "Valentine's Day"
    assert cal.match_event("dispatcher week snack tags", events).name == "Public Safety Telecommunicators Week"
    assert cal.match_event("beekeeper logbook", events) is None


CFG = W["allocation"]


def cands():
    return [al.Candidate(1, "a", 0.30, tested=True), al.Candidate(2, "b", 0.20, tested=True),
            al.Candidate(3, "c", 0.25, event_open=True), al.Candidate(4, "d", 0.18),
            al.Candidate(5, "e", None)]


def test_allocate_slices_and_budget():
    plan = al.allocate(cands(), 10, CFG)
    assert plan.allocated <= 10 and plan.allocated >= 9
    by = {r.niche_id: r for r in plan.rows}
    assert "event" in by[3].slices and "explore" in by[3].slices
    assert "exploit" in by[1].slices and 5 not in by
    assert all(r.hours >= CFG["min_hours"] and (r.hours / CFG["step_hours"]).is_integer() for r in plan.rows)


def test_allocate_untested_only_and_empty():
    plan = al.allocate([al.Candidate(1, "a", 0.3), al.Candidate(2, "b", 0.1)], 8, CFG)
    assert plan.allocated == 8 and plan.rows[0].niche_id == 1
    empty = al.allocate([al.Candidate(1, "a", None)], 8, CFG)
    assert not empty.rows and "mm ingest" in empty.note


def test_allocate_caps_width():
    many = [al.Candidate(i, str(i), 0.2 + i / 1000) for i in range(40)]
    plan = al.allocate(many, 100, {**CFG, "max_niches": 5})
    assert len(plan.rows) == 5 and plan.allocated <= 100


def test_score_and_plan_cli(ready, tmp_path, capsys):
    csv = tmp_path / "n.csv"
    csv.write_text("seed_term,persona,demand_proxy,listing_count,median_review_count,median_price\n"
                   "nicu nurse week gift,nurses,880,4200,85,19.99\n"
                   "911 dispatcher retirement gift,dispatchers,320,1850,40,24.99\n"
                   "funny cat shirt,,5000,480000,2400,21.99\n"
                   "bee logbook,,,,,\n")
    assert main(["--root", str(ready), "ingest", str(csv), "--as-of", "2026-12-10"]) == 0
    capsys.readouterr()
    assert main(["--root", str(ready), "score", "--today", "2026-12-14"]) == 0
    out = capsys.readouterr().out
    lines = [l for l in out.splitlines() if l.strip()[:1].isdigit()]
    assert "911 dispatcher" in lines[0] or "nicu" in lines[0]
    assert "funny cat shirt" in out and "below threshold" in out
    assert "1 × insufficient data" in out
    assert "Nurses Week" in out
    conn = dbm.connect(ready / "data" / "mm.db")
    rows = conn.execute("SELECT score, components_json, feature_row_ids FROM scores").fetchall()
    assert len(rows) == 4
    unscored = [r for r in rows if r["score"] == -1][0]
    assert "insufficient" in json.loads(unscored["components_json"])["unscored_reason"]
    assert json.loads(rows[0]["feature_row_ids"])
    assert main(["--root", str(ready), "plan", "--hours", "10", "--today", "2026-12-14"]) == 0
    out = capsys.readouterr().out
    assert "allocated" in out and "funny cat" not in out


def test_score_cli_empty(ready, capsys):
    assert main(["--root", str(ready), "score"]) == 0
    assert "No niches yet" in capsys.readouterr().out
    assert main(["--root", str(ready), "plan"]) == 0
    assert "no scored niches" in capsys.readouterr().out
