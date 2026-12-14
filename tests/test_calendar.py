from datetime import date
from pathlib import Path

import pytest

from mm.calendar import events as cal

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("rule,year,expected", [
    ("fixed:02-14", 2027, (date(2027, 2, 14),) * 2),
    ("fixed:05-06..05-12", 2027, (date(2027, 5, 6), date(2027, 5, 12))),
    ("nth:2:sun:05", 2027, (date(2027, 5, 9),) * 2),          # Mother's Day 2027
    ("nth:4:thu:11", 2026, (date(2026, 11, 26),) * 2),        # Thanksgiving 2026
    ("nth:3:sun:06", 2027, (date(2027, 6, 20),) * 2),         # Father's Day 2027
    ("last:mon:05", 2027, (date(2027, 5, 31),) * 2),          # Memorial Day 2027
    ("fullweek:1:05", 2027, (date(2027, 5, 2), date(2027, 5, 8))),
    ("fullweek:2:04", 2027, (date(2027, 4, 11), date(2027, 4, 17))),
    ("fullweek:last:04@wed", 2027, (date(2027, 4, 21),) * 2),  # Admin Professionals Day 2027
    ("fullweek:1:05@sun", 2027, (date(2027, 5, 2),) * 2),
    ("easter", 2027, (date(2027, 3, 28),) * 2),
    ("easter", 2026, (date(2026, 4, 5),) * 2),
    ("easter", 2025, (date(2025, 4, 20),) * 2),
])
def test_rules(rule, year, expected):
    assert cal.resolve_dates(rule, year) == expected


def test_full_week_when_month_starts_on_sunday():
    # Aug 2027 starts on a Sunday: Aug 1–7 is the first full week
    assert cal.full_weeks(2027, 8)[0] == date(2027, 8, 1)


@pytest.mark.parametrize("bad", ["fixed:13-01", "fixed:02-30", "nth:6:sun:05", "nth:1:funday:05",
                                 "fullweek:9:05", "fullweek:0:05", "weird:1", "easter:2", "nth:1:sun",
                                 "fixed:02-14..", "nth:x:sun:05"])
def test_bad_rules(bad):
    with pytest.raises(cal.RuleError):
        cal.resolve_dates(bad, 2027)


def ev(**kw):
    base = dict(name="E", rule="fixed:05-06", category="profession", onset_days=35, lead_days=75)
    return cal.Event(**{**base, **kw})


def test_window_math_and_statuses():
    e = ev()
    w = cal.window_for(e, date(2027, 1, 1), 21)
    assert w.onset == date(2027, 4, 1)
    assert w.window_open == date(2027, 1, 16) and w.window_close == date(2027, 3, 11)
    assert w.status == "upcoming" and w.days_until_open == 15
    assert cal.window_for(e, date(2027, 2, 1), 21).status == "open"
    assert cal.window_for(e, date(2027, 4, 20), 21).status == "late"
    assert cal.window_for(e, date(2027, 5, 6), 21).status == "underway"


def test_rolls_over_to_next_year():
    w = cal.window_for(ev(rule="fixed:02-14"), date(2026, 12, 14), 21)
    assert w.start == date(2027, 2, 14) and w.status == "open"
    # a range still in progress counts as this year's occurrence
    w = cal.window_for(ev(rule="fixed:05-01..06-15"), date(2027, 6, 1), 21)
    assert w.start.year == 2027 and w.status == "underway"


def test_actionable_filter():
    ws = cal.windows([ev(name="a"), ev(name="b", rule="fixed:12-01")], date(2027, 1, 1))
    names = [w.event.name for w in cal.actionable(ws, 30)]
    assert names == ["a"]


def test_real_events_file_loads_and_is_sane():
    events, defaults = cal.load_events(REPO / "config" / "events.yaml")
    assert len(events) >= 15 and defaults["min_lead_days"] == 21
    names = {e.name for e in events}
    assert {"Nurses Week", "Teacher Appreciation Week", "Public Safety Telecommunicators Week"} <= names
    ws = {w.event.name: w for w in cal.windows(events, date(2026, 12, 14))}
    assert ws["Valentine's Day"].status == "open"
    assert ws["Christmas"].status == "late"
    assert ws["Public Safety Telecommunicators Week"].start == date(2027, 4, 11)


def test_load_rejects_bad_files(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text("events:\n  - {name: A, rule: 'fixed:99-99', category: x}\n")
    with pytest.raises(cal.RuleError):
        cal.load_events(p)
    p.write_text("events:\n  - {name: A, rule: easter, category: x}\n  - {name: A, rule: easter, category: x}\n")
    with pytest.raises(cal.RuleError, match="duplicate"):
        cal.load_events(p)
    p.write_text("events:\n  - {name: A, category: x}\n")
    with pytest.raises(cal.RuleError, match="missing"):
        cal.load_events(p)
