"""Outcomes: how each of OUR listings is doing (views, favorites, orders, revenue).

Sources, because no single one has everything:
    etsy_api  - favorites (getListingsByListingIds) and orders/units/revenue
                (paid receipts). The API has NO views.
    csv       - your Etsy Stats numbers in templates/outcomes_template.csv
                (Etsy's own export format isn't verified, so we use ours).
    manual    - `mm outcomes add LISTING --views 120 ...` for a quick entry.

Contract:
    Every snapshot is CUMULATIVE (totals as of ts). merged(listing) takes the
    newest non-null value of each field across sources. pull_etsy() records
    one api snapshot per live listing; import_csv()/add_manual() validate and
    record yours. Rows are never edited or deleted.
    verdict(merged, age_days, cfg) -> 'winner' | 'measuring' | 'too_early' |
    'no_traction'. Only a human or M7's learning loop acts on it; nothing
    here kills or deactivates a listing.

Failure modes:
    OutcomeError for unknown listings / bad CSV rows (reported per row).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from ..db.repo import Repo
from ..log import utcnow
from ..publish.etsy import EtsyClient

FIELDS = ("views", "favorites", "clicks", "orders", "units", "revenue", "refunds", "rating")


class OutcomeError(Exception):
    pass


@dataclass
class PullReport:
    listings: int = 0
    receipts: int = 0
    snapshots: int = 0


@dataclass
class CsvReport:
    added: int = 0
    skipped: list[tuple[int, str]] = field(default_factory=list)


def _money(m) -> float:
    if isinstance(m, dict):
        return m.get("amount", 0) / (m.get("divisor") or 100)
    return float(m or 0)


def merged(rows) -> dict:
    """rows newest first -> newest non-null per field, plus 'as_of'."""
    out = {k: None for k in FIELDS}
    out["as_of"] = rows[0]["ts"] if rows else None
    for r in rows:
        for k in FIELDS:
            if out[k] is None and r[k] is not None:
                out[k] = r[k]
    return out


def verdict(m: dict, age_days: int, cfg: Config) -> str:
    oc = cfg.get("outcomes", {}) or {}
    if (m.get("orders") or 0) >= int(oc.get("winner_min_orders", 3)):
        return "winner"
    if age_days < int(oc.get("min_age_days", 21)):
        return "too_early"
    if (m.get("views") or 0) >= int(oc.get("no_traction_views", 200)) and not m.get("orders"):
        return "no_traction"
    return "measuring"


def pull_etsy(repo: Repo, cfg: Config, client: EtsyClient, now: datetime | None = None) -> PullReport:
    now = now or datetime.now(timezone.utc)
    live = [l for l in repo.live_listings("etsy") if l["external_id"]]
    rep = PullReport(listings=len(live))
    if not live:
        return rep
    by_ext = {str(l["external_id"]): l for l in live}
    favs: dict[str, int] = {}
    ids = list(by_ext)
    for i in range(0, len(ids), 100):
        page = client.call("GET", "/v3/application/listings/batch", auth=False,
                           params={"listing_ids": [int(x) for x in ids[i:i + 100]]})
        for r in page.get("results", []):
            favs[str(r["listing_id"])] = r.get("num_favorers")
    since = min(datetime.fromisoformat(l["published_at"].replace("Z", "+00:00")) for l in live if l["published_at"])
    receipts = client.receipts(int(since.timestamp()))
    rep.receipts = len(receipts)
    orders = {k: set() for k in by_ext}
    units = {k: 0 for k in by_ext}
    revenue = {k: 0.0 for k in by_ext}
    for r in receipts:
        for tx in r.get("transactions") or []:
            k = str(tx.get("listing_id"))
            if k in by_ext:
                orders[k].add(r["receipt_id"])
                q = int(tx.get("quantity") or 1)
                units[k] += q
                revenue[k] += _money(tx.get("price")) * q
    ts = now.isoformat(timespec="seconds")
    repo.begin()
    try:
        for k, l in by_ext.items():
            vals = {"favorites": favs.get(k), "orders": len(orders[k]), "units": units[k],
                    "revenue": round(revenue[k], 2)}
            repo.add_outcome(l["id"], ts, "etsy_api", vals, {"listing_id": k})
            rep.snapshots += 1
        _advance_status(repo)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return rep


def _resolve(repo: Repo, ref: str):
    ref = str(ref).strip().lstrip("#")
    l = repo.listing_by_external("etsy", ref)
    if l is None and ref.isdigit():
        l = repo.get_listing(int(ref))
    return l


def _num(v: str | None, kind=float):
    v = (v or "").strip().replace("$", "").replace(",", "")
    if v == "":
        return None
    x = kind(float(v))
    if x < 0:
        raise ValueError("negative")
    return x


def import_csv(repo: Repo, path: Path) -> CsvReport:
    rep = CsvReport()
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if rows and "listing" not in {k.strip().lower() for k in rows[0]}:
        raise OutcomeError("the CSV needs a 'listing' column (Etsy listing id, or our listing #): "
                           "use templates/outcomes_template.csv")
    repo.begin()
    try:
        for i, raw in enumerate(rows, start=2):
            r = {k.strip().lower(): v for k, v in raw.items() if k}
            l = _resolve(repo, r.get("listing", ""))
            if l is None:
                rep.skipped.append((i, f"unknown listing '{r.get('listing')}'"))
                continue
            try:
                vals = {"views": _num(r.get("views"), int), "favorites": _num(r.get("favorites"), int),
                        "orders": _num(r.get("orders"), int), "revenue": _num(r.get("revenue"))}
                day = (r.get("date") or "").strip()
                ts = (datetime.fromisoformat(day[:10]).strftime("%Y-%m-%dT23:59:59+00:00") if day
                      else utcnow())  # undated = as of now
            except ValueError as e:
                rep.skipped.append((i, f"bad number or date ({e})"))
                continue
            if all(v is None for v in vals.values()):
                rep.skipped.append((i, "no numbers"))
                continue
            repo.add_outcome(l["id"], ts, "csv", {k: v for k, v in vals.items() if v is not None}, r)
            rep.added += 1
        _advance_status(repo)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return rep


def add_manual(repo: Repo, ref: str, **vals) -> int:
    l = _resolve(repo, ref)
    if l is None:
        raise OutcomeError(f"no listing '{ref}'")
    vals = {k: v for k, v in vals.items() if v is not None}
    if not vals:
        raise OutcomeError("give at least one number, e.g. --views 120")
    if any(v < 0 for v in vals.values()):
        raise OutcomeError("numbers can't be negative")
    repo.begin()
    oid = repo.add_outcome(l["id"], utcnow(), "manual", vals, {})
    _advance_status(repo)
    repo.commit()
    return oid


def _advance_status(repo: Repo) -> None:
    """published -> measuring once a listing has any outcome data."""
    for l in repo.live_listings():
        h = repo.get_hypothesis(l["hypothesis_id"])
        if h["status"] == "published" and repo.outcome_rows(l["id"]):
            repo.set_hypothesis_status(h["id"], "measuring")


@dataclass
class Row:
    listing_id: int
    hypothesis_id: int
    title: str
    age_days: int
    m: dict
    verdict: str

    @property
    def conversion(self) -> float | None:
        v = self.m.get("views")
        return (self.m.get("orders") or 0) / v if v else None


def table(repo: Repo, cfg: Config, now: datetime | None = None) -> list[Row]:
    now = now or datetime.now(timezone.utc)
    out = []
    for l in repo.live_listings():
        pub = datetime.fromisoformat((l["published_at"] or utcnow()).replace("Z", "+00:00"))
        age = max(0, (now - pub).days)
        m = merged(repo.outcome_rows(l["id"]))
        out.append(Row(l["id"], l["hypothesis_id"], l["title"], age, m, verdict(m, age, cfg)))
    return out


def orders_for_hypothesis(repo: Repo, hyp_id: int) -> int:
    return sum(merged(repo.outcome_rows(l["id"])).get("orders") or 0 for l in repo.listings_for_hypothesis(hyp_id))
