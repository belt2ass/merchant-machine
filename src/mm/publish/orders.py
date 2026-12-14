"""Fulfillment queue for personalized orders (Etsy instant downloads deliver themselves).

Contract:
    pull(repo, cfg, root, client, now) -> PullReport. Paid receipts since the
        last pull (first run: 30 days). Only order lines for OUR personalized
        listings are queued, keyed '<receipt_id>:<transaction_id>' so a re-pull
        never duplicates. Only the personalization text is stored: never the
        buyer's name, email or address. due_by = received + turnaround days.
    render(repo, cfg, root, fid, gate) -> status. Names are parsed (lines or
        commas, max_names), compliance-checked (a blocked name -> needs_review,
        nothing printed), then the named cards are built and QA'd.
    approve(fid, reason) / mark_sent(fid): your steps. Etsy's API has no way
        to send a buyer a file, so YOU attach the PDF to the order in Etsy;
        `mm orders sent ID` records that you did.

Failure modes:
    OrderError for unknown ids or out-of-order steps.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from ..compliance import gate as cg
from ..config import Config
from ..db.repo import Repo
from ..production import products
from ..production.build import load_theme
from .etsy import EtsyClient
from .service import load_listing_cfg

MIN_REASON = 15


class OrderError(Exception):
    pass


@dataclass
class PullReport:
    receipts: int = 0
    queued: list[int] = field(default_factory=list)
    auto_delivered: int = 0
    not_ours: int = 0


def parse_names(text: str, max_names: int) -> list[str]:
    parts = re.split(r"[\n,;]+", text or "")
    names = [re.sub(r"\s+", " ", p).strip()[:30] for p in parts]
    return [n for n in names if n][:max_names]


def add_business_days(d: datetime, n: int) -> datetime:
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def _personalization(tx: dict) -> str | None:
    for v in tx.get("variations") or []:
        if "personaliz" in (v.get("formatted_name") or "").lower():
            return v.get("formatted_value")
    return None


def pull(repo: Repo, cfg: Config, root: Path, client: EtsyClient, now: datetime | None = None) -> PullReport:
    now = now or datetime.now(timezone.utc)
    last = repo.latest_order_received()
    since = (datetime.fromisoformat(last.replace("Z", "+00:00")) - timedelta(days=1) if last
             else now - timedelta(days=30))
    pz = load_listing_cfg(root)["personalization"]
    rep = PullReport()
    receipts = client.receipts(int(since.timestamp()))
    rep.receipts = len(receipts)
    repo.begin()
    try:
        for r in receipts:
            created = datetime.fromtimestamp(r.get("created_timestamp") or r.get("create_timestamp"), timezone.utc)
            for tx in r.get("transactions") or []:
                l = repo.listing_by_external("etsy", str(tx.get("listing_id")))
                if l is None:
                    rep.not_ours += 1
                    continue
                if not l["personalized"]:
                    rep.auto_delivered += 1
                    continue
                text = _personalization(tx)
                names = parse_names(text or "", pz["max_names"])
                due = add_business_days(created, int(pz["turnaround_days"]))
                fid = repo.add_fulfillment(l["id"], f"{r['receipt_id']}:{tx['transaction_id']}",
                                           created.isoformat(timespec="seconds"), text, len(names),
                                           due.isoformat(timespec="seconds"), "etsy_manual_send")
                if fid:
                    rep.queued.append(fid)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return rep


def render(repo: Repo, cfg: Config, root: Path, fid: int, gate: cg.Gate) -> tuple[str, Path | None, list]:
    f = repo.get_fulfillment(fid)
    if f is None:
        raise OrderError(f"no order #{fid}")
    if f["status"] in ("sent", "delivered"):
        raise OrderError(f"order #{fid} was already sent")
    if f["personalization"] in (None, "", "[purged]"):
        repo.set_fulfillment(fid, status="needs_review")
        repo.conn.commit()
        return "needs_review", None, ["no personalization text on the order: message the buyer"]
    lcfg = load_listing_cfg(root)
    pz = lcfg["personalization"]
    l = repo.get_listing(f["listing_id"])
    h = repo.get_hypothesis(l["hypothesis_id"])
    max_names = lcfg["bulk"]["tiers"][h["bulk_tier"]]["max_names"] if h["bulk_tier"] else pz["max_names"]
    if f["personalization"].strip().upper() == "LIST":
        repo.set_fulfillment(fid, status="needs_review")
        repo.conn.commit()
        return "needs_review", None, [f"buyer will send the list in Etsy Messages: save it to a file, then "
                                      f"mm orders names {fid} --file list.txt"]
    names = parse_names(f["personalization"], max_names)
    check = gate.evaluate(names)
    notes = []
    if len(parse_names(f["personalization"], 10_000)) > max_names:
        notes.append(f"buyer sent more than {max_names} names: only the first {max_names} are printed")
    if check.blocked:
        repo.begin()
        cg.record(repo, h["id"], check)
        repo.set_fulfillment(fid, status="needs_review", compliance_status="blocked")
        repo.commit()
        return "needs_review", None, notes + ["names hit the blocklist: " +
                                              ", ".join(x.term for x in check.flags if x.blocks)]
    theme = load_theme(root, h["theme"])
    out = cfg.path("out") / "orders" / f"order_{fid}"
    res = products.build_cards(theme, out, names=names)
    pdf = next(p for p in res.files if p.suffix == ".pdf")
    status = "rendered" if res.qa.passed else "needs_review"
    if not res.qa.passed:
        notes.append(f"QA failed: {res.qa.detail}")
    repo.begin()
    aid = repo.add_asset(h["id"], "order_pdf", str(pdf), "procedural", None, f"order {fid}", 0.0, None,
                         "pass" if res.qa.passed else "fail", None)
    repo.set_fulfillment(fid, status=status, compliance_status="clear", output_asset_id=aid)
    repo.commit()
    return status, pdf, notes


def set_names(repo: Repo, fid: int, text: str) -> int:
    """Use a name list the buyer sent by message (replaces the order's text; the old text is kept in decisions)."""
    f = repo.get_fulfillment(fid)
    if f is None:
        raise OrderError(f"no order #{fid}")
    if f["status"] in ("sent", "delivered"):
        raise OrderError(f"order #{fid} was already sent")
    n = len(parse_names(text, 10_000))
    if not n:
        raise OrderError("that file has no names")
    repo.set_fulfillment(fid, personalization=text, names_count=n, status="new", compliance_status="unchecked")
    repo.conn.commit()
    return n


def approve(repo: Repo, cfg: Config, fid: int, reason: str) -> None:
    f = repo.get_fulfillment(fid)
    if f is None:
        raise OrderError(f"no order #{fid}")
    if f["status"] != "rendered":
        raise OrderError(f"order #{fid} is '{f['status']}': render it and look at the PDF first")
    if not reason or len(reason.strip()) < MIN_REASON:
        raise OrderError(f"give a reason ({MIN_REASON}+ characters), e.g. 'checked all 24 names against the order'")
    l = repo.get_listing(f["listing_id"])
    repo.begin()
    repo.add_decision(l["hypothesis_id"], "approve_fulfillment", reason.strip(), None, "human", l["id"])
    repo.set_fulfillment(fid, status="approved")
    repo.commit()


def mark_sent(repo: Repo, fid: int) -> None:
    f = repo.get_fulfillment(fid)
    if f is None:
        raise OrderError(f"no order #{fid}")
    if f["status"] != "approved":
        raise OrderError(f"order #{fid} is '{f['status']}': approve it before sending")
    repo.set_fulfillment(fid, status="sent")
    repo.conn.commit()
