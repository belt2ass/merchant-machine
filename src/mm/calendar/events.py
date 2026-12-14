"""L1.7 seasonal calendar: when each event happens and when to list for it.

Contract:
    resolve_dates(rule, year) -> (start, end) dates for that year.
    windows(events, today, defaults) -> list[EventWindow] for each event's
    NEXT occurrence (this year or next), with:
      onset        = start - onset_days        (buyers start searching)
      window_open  = onset - lead_days         (start listing)
      window_close = onset - min_lead_days     (after this: "late")
    and status: upcoming | open | late | underway.
    load_events(path) reads config/events.yaml.

Failure modes:
    RuleError for any rule that doesn't parse or produces an impossible date
    (e.g. a 6th Sunday). Bad entries fail loudly at load time, never at
    scheduling time.
"""
from __future__ import annotations

import calendar as _cal
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    name: str
    rule: str
    category: str
    onset_days: int
    lead_days: int
    personas: tuple[str, ...] = ()
    verify: bool = False
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventWindow:
    event: Event
    start: date
    end: date
    onset: date
    window_open: date
    window_close: date
    status: str
    days_until_open: int


def easter(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _md(s: str, year: int) -> date:
    try:
        m, d = (int(x) for x in s.split("-"))
        return date(year, m, d)
    except ValueError as e:
        raise RuleError(f"bad month-day '{s}': {e}") from None


def _month(s: str) -> int:
    m = int(s)
    if not 1 <= m <= 12:
        raise RuleError(f"bad month '{s}'")
    return m


def _day(s: str) -> int:
    if s not in DAYS:
        raise RuleError(f"bad weekday '{s}' (use {', '.join(DAYS)})")
    return DAYS[s]


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    d = first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    if d.month != month:
        raise RuleError(f"there is no #{n} weekday {weekday} in {year}-{month:02d}")
    return d


def last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month, _cal.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def full_weeks(year: int, month: int) -> list[date]:
    """Sundays that start a Sun–Sat week lying entirely inside the month."""
    out = []
    d = nth_weekday(year, month, DAYS["sun"], 1)
    while (d + timedelta(days=6)).month == month:
        out.append(d)
        d += timedelta(days=7)
    return out


def resolve_dates(rule: str, year: int) -> tuple[date, date]:
    try:
        kind, _, rest = rule.partition(":")
        if kind == "fixed":
            if ".." in rest:
                a, b = rest.split("..")
                return _md(a, year), _md(b, year)
            d = _md(rest, year)
            return d, d
        if kind == "nth":
            n, day, month = rest.split(":")
            d = nth_weekday(year, _month(month), _day(day), int(n))
            return d, d
        if kind == "last":
            day, month = rest.split(":")
            d = last_weekday(year, _month(month), _day(day))
            return d, d
        if kind == "fullweek":
            rest, _, pick = rest.partition("@")
            n, month = rest.split(":")
            weeks = full_weeks(year, _month(month))
            idx = len(weeks) - 1 if n == "last" else int(n) - 1
            if not 0 <= idx < len(weeks):
                raise RuleError(f"no full week #{n} in {year}-{int(month):02d}")
            sun = weeks[idx]
            if pick:
                d = sun + timedelta(days=(_day(pick) + 1) % 7)  # Sunday=0 offset
                return d, d
            return sun, sun + timedelta(days=6)
        if kind == "easter" and not rest:
            d = easter(year)
            return d, d
    except RuleError:
        raise
    except (ValueError, IndexError) as e:
        raise RuleError(f"can't parse rule '{rule}': {e}") from None
    raise RuleError(f"unknown rule '{rule}'")


def load_events(path: Path) -> tuple[list[Event], dict]:
    data = yaml.safe_load(Path(path).read_text()) or {}
    defaults = {"lead_days": 75, "min_lead_days": 21, **(data.get("defaults") or {})}
    events = []
    seen = set()
    for raw in data.get("events") or []:
        try:
            ev = Event(name=raw["name"], rule=raw["rule"], category=raw["category"],
                       onset_days=int(raw.get("onset_days", 30)),
                       lead_days=int(raw.get("lead_days", defaults["lead_days"])),
                       personas=tuple(raw.get("personas") or ()), verify=bool(raw.get("verify", False)),
                       keywords=tuple(raw.get("keywords") or ()))
        except KeyError as e:
            raise RuleError(f"event {raw!r} is missing {e}") from None
        if ev.name in seen:
            raise RuleError(f"duplicate event name '{ev.name}'")
        seen.add(ev.name)
        resolve_dates(ev.rule, 2027)  # fail at load time, not at scheduling time
        events.append(ev)
    return events, defaults


def window_for(ev: Event, today: date, min_lead_days: int) -> EventWindow:
    for year in (today.year, today.year + 1):
        start, end = resolve_dates(ev.rule, year)
        if end >= today:
            break
    onset = start - timedelta(days=ev.onset_days)
    w_open = onset - timedelta(days=ev.lead_days)
    w_close = onset - timedelta(days=min_lead_days)
    if today >= start:
        status = "underway"
    elif today > w_close:
        status = "late"
    elif today >= w_open:
        status = "open"
    else:
        status = "upcoming"
    return EventWindow(ev, start, end, onset, w_open, w_close, status, (w_open - today).days)


def windows(events: list[Event], today: date, min_lead_days: int = 21) -> list[EventWindow]:
    return sorted((window_for(e, today, min_lead_days) for e in events), key=lambda w: (w.onset, w.event.name))


def actionable(ws: list[EventWindow], horizon_days: int) -> list[EventWindow]:
    """Windows open now, late-but-not-started, or opening within horizon_days."""
    return [w for w in ws if w.status in ("open", "late")
            or (w.status == "upcoming" and w.days_until_open <= horizon_days)]


def match_event(seed_term: str, events: list[Event]) -> Event | None:
    """The event a seed term is about, via keyword phrases (plural/punctuation-insensitive)."""
    from ..compliance.matcher import normalize
    toks = normalize(seed_term)
    for ev in events:
        for kw in ev.keywords:
            k = normalize(kw)
            if k and any(toks[i:i + len(k)] == k for i in range(len(toks) - len(k) + 1)):
                return ev
    return None
