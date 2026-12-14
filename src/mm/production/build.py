"""Propose and build products: the only path from a niche to files on disk.

Contract:
    propose(repo, cfg, root, niche_id, product_type, theme_key, price, reason)
      -> Proposal. Enforces the operating principles BEFORE anything is made:
        1. the niche's latest score must clear the threshold, OR a human
           gives a written reason (recorded in decisions as approve_build);
        2. the price must leave at least threshold.min_margin_pct after fees;
        3. the compliance gate runs on the niche term and every theme string;
           any high flag -> status 'blocked'.
    build(repo, cfg, root, hyp_id, gate, names) -> BuildSummary. Builds into
      out/h<id>/, re-runs compliance on all printed text, customer names and
      OCR of the images, runs QA, records every asset (with perceptual hash),
      and sets status built | qa_failed | blocked.

Failure modes:
    ProposalRefused / BuildRefused with a plain-English reason; nothing is
    written to disk or DB in that case (except the recorded refusal flags).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml
from PIL import Image

from .. import cost
from ..calendar import events as cal
from ..compliance import gate as cg
from ..config import Config
from ..db.repo import Repo
from ..scoring.scoring import fees_for
from . import qa as qamod
from .pages import Theme
from .products import DEFAULT_PRICE, PRICE_COGS, PRODUCTS
from .providers.procedural import ProceduralProvider

MIN_REASON = 15


class ProposalRefused(Exception):
    pass


class BuildRefused(Exception):
    pass


@dataclass
class Proposal:
    hypothesis_id: int
    status: str
    notes: list[str] = field(default_factory=list)
    flags: list[cg.Flag] = field(default_factory=list)


@dataclass
class BuildSummary:
    hypothesis_id: int
    status: str
    out_dir: Path
    files: list[Path]
    qa: qamod.QAResult
    flags: list[cg.Flag]
    page_count: int


def load_theme(root: Path, key: str) -> Theme:
    p = root / "config" / "themes" / f"{key}.yaml"
    if not p.exists():
        known = ", ".join(sorted(x.stem for x in (root / "config" / "themes").glob("*.yaml")))
        raise ProposalRefused(f"no theme '{key}' (known: {known})")
    return Theme.from_dict(key, yaml.safe_load(p.read_text()))


def bulk_tiers(root: Path) -> dict:
    return (yaml.safe_load((root / "config" / "listing.yaml").read_text()).get("bulk") or {}).get("tiers", {})


def propose(repo: Repo, cfg: Config, root: Path, niche_id: int, product_type: str, theme_key: str,
            price: float | None = None, reason: str | None = None, gate: cg.Gate | None = None,
            parent_id: int | None = None, bulk_tier: str | None = None, actor: str = "human") -> Proposal:
    if product_type not in PRODUCTS:
        raise ProposalRefused(f"unknown product '{product_type}' (known: {', '.join(PRODUCTS)})")
    if bulk_tier is not None:
        tiers = bulk_tiers(root)
        if bulk_tier not in tiers:
            raise ProposalRefused(f"unknown bulk tier '{bulk_tier}' (known: {', '.join(tiers)})")
        if product_type != "digital_cards":
            raise ProposalRefused("bulk tiers are for personalized cards only")
        price = price if price is not None else float(tiers[bulk_tier]["price"])
    niche = repo.get_niche(niche_id)
    if niche is None:
        raise ProposalRefused(f"no niche #{niche_id}")
    theme = load_theme(root, theme_key)
    w = cfg.scoring
    thr = w["threshold"]["min_score"]
    notes = []
    sc = repo.latest_score(niche_id)
    if sc is None or sc["score"] < thr:
        why = "unscored" if sc is None or sc["score"] < 0 else f"score {sc['score']:.3f} < {thr}"
        if not reason or len(reason.strip()) < MIN_REASON:
            raise ProposalRefused(f"niche #{niche_id} is {why}. Run  mm score, or give --reason (a real one, "
                                  f"{MIN_REASON}+ characters) to build anyway; it's recorded.")
        notes.append(f"built despite {why}: {actor} reason recorded")
    price = price if price is not None else DEFAULT_PRICE[product_type]
    cogs = PRICE_COGS[product_type]
    margin = (price - fees_for(price, w["fees"]) - cogs) / price
    if margin < w["threshold"]["min_margin_pct"]:
        raise ProposalRefused(f"price ${price:.2f} leaves {margin:.0%} margin after fees and printing "
                              f"(minimum {w['threshold']['min_margin_pct']:.0%})")
    gate = gate or cg.Gate(cg.load_terms(root / "config" / "blocklist"))
    result = gate.evaluate([niche["seed_term"], *theme.all_text()])
    events, _ = cal.load_events(root / "config" / "events.yaml")
    ev = cal.match_event(niche["seed_term"], events)
    status = "blocked" if result.blocked else "approved_build"
    repo.begin()
    try:
        hid = repo.add_hypothesis(niche_id, niche["persona_id"], repo.event_id(ev.name) if ev else None,
                                  product_type, theme_key, price, cogs, bulk_tier is not None,
                                  sc["id"] if sc else None, status, parent_id, bulk_tier)
        cg.record(repo, hid, result)
        if notes:
            repo.add_decision(hid, "approve_build", reason.strip(), w["model_version"], actor)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    notes.append(f"margin {margin:.0%} at ${price:.2f}")
    return Proposal(hid, status, notes, result.flags)


FANOUT_TYPES = ("digital_cards", "digital_word_search", "digital_bingo", "kdp_activity")


@dataclass
class FanoutPlan:
    parent_id: int
    orders: int
    qualified: bool
    candidates: list[tuple[str, str | None]]   # (product_type, bulk_tier)
    created: list[Proposal] = field(default_factory=list)


def fanout(repo: Repo, cfg: Config, root: Path, hyp_id: int, create: bool = False, reason: str | None = None,
           orders: int = 0) -> FanoutPlan:
    """A proven design -> the same niche + theme in every other product (and bigger packs).

    Qualified (orders >= outcomes.winner_min_orders): the parent is marked a winner and
    the children are proposed with a recorded SYSTEM reason. Otherwise you must give a
    reason (recorded as yours). Either way children are only built, never published:
    each listing still needs your approval.
    """
    h = repo.get_hypothesis(hyp_id)
    if h is None:
        raise ProposalRefused(f"no hypothesis #{hyp_id}")
    if h["status"] in ("blocked", "killed", "qa_failed", "approved_build"):
        raise ProposalRefused(f"hypothesis #{hyp_id} is '{h['status']}': fan out from a built or selling product")
    need = int(cfg.get("outcomes.winner_min_orders", 3))
    qualified = orders >= need
    if not qualified and (not reason or len(reason.strip()) < MIN_REASON):
        raise ProposalRefused(f"#{hyp_id} has {orders} order(s); fan-out without proof needs {need}+, "
                              f"or give --reason (recorded as yours)")
    have = {(c["product_type"], c["bulk_tier"]) for c in repo.list_hypotheses()
            if c["niche_id"] == h["niche_id"] and c["theme"] == h["theme"] and c["status"] != "blocked"}
    cands = [(pt, None) for pt in FANOUT_TYPES if (pt, None) not in have]
    if h["product_type"] == "digital_cards":
        cands += [("digital_cards", t) for t in bulk_tiers(root) if ("digital_cards", t) not in have]
    plan = FanoutPlan(hyp_id, orders, qualified, cands)
    if not create:
        return plan
    why = reason.strip() if not qualified else f"fan-out of winner #{hyp_id} ({orders} orders)"
    actor = "system" if qualified else "human"
    if qualified and h["status"] != "winner":
        repo.begin()
        repo.set_hypothesis_status(hyp_id, "winner")
        repo.add_decision(hyp_id, "mark_winner", why, cfg.scoring.get("model_version"), "system")
        repo.commit()
    for pt, tier in cands:
        plan.created.append(propose(repo, cfg, root, h["niche_id"], pt, h["theme"], reason=why,
                                    parent_id=hyp_id, bulk_tier=tier, actor=actor))
    return plan


def _kind(path: Path) -> str:
    n = path.name
    if n == "interior.pdf":
        return "interior_pdf"
    if n == "cover.pdf":
        return "cover_pdf"
    if n.endswith(".pdf"):
        return "bundle_pdf"
    if "listing" in n or "cover_preview" in n:
        return "listing_image"
    return "document"


def build(repo: Repo, cfg: Config, root: Path, hyp_id: int, gate: cg.Gate, names: list[str] | None = None,
          run_id: str | None = None) -> BuildSummary:
    h = repo.get_hypothesis(hyp_id)
    if h is None:
        raise BuildRefused(f"no hypothesis #{hyp_id}")
    if h["status"] == "blocked" or cg.is_blocked(repo, hyp_id):
        raise BuildRefused(f"hypothesis #{hyp_id} is blocked by compliance: see  mm flags")
    if h["status"] not in ("approved_build", "built", "qa_failed"):
        raise BuildRefused(f"hypothesis #{hyp_id} is '{h['status']}', not buildable")
    if names:
        pre = gate.evaluate(names)
        if pre.blocked:
            cg.record(repo, hyp_id, pre)
            raise BuildRefused("customer names contain blocked terms: " +
                               ", ".join(f.term for f in pre.flags if f.blocks))
    provider = ProceduralProvider()
    est = provider.estimate_cost(None)
    if est > 0:
        cost.charge(repo, cfg, "image_gen", est, f"h{hyp_id}", run_id)
    theme = load_theme(root, h["theme"])
    out = cfg.path("out") / f"h{hyp_id}"
    kwargs = {"names": names} if names else {}
    if h["product_type"] == "kdp_activity":
        kwargs["author"] = cfg.get("shop.name", "Your Shop Name")
    res = PRODUCTS[h["product_type"]](theme, out, **kwargs)
    check = gate.evaluate(res.texts + (names or []), res.ocr_images)
    status = "blocked" if check.blocked else ("built" if res.qa.passed else "qa_failed")
    repo.begin()
    try:
        repo.retire_assets(hyp_id)
        for f in res.files:
            ph = None
            if f.suffix.lower() in (".jpg", ".png"):
                with Image.open(f) as im:
                    ph = qamod.dhash(im)
            detail = "; ".join(f"{k}: {v}" for k, v in res.qa.detail.items()) or None
            repo.add_asset(hyp_id, _kind(f), str(f.relative_to(cfg.root) if f.is_relative_to(cfg.root) else f),
                           provider.name, provider.license, h["theme"], 0.0, ph,
                           "pass" if res.qa.passed else "fail", detail)
        cg.record(repo, hyp_id, check)
        repo.set_hypothesis_status(hyp_id, status)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return BuildSummary(hyp_id, status, out, res.files, res.qa, check.flags, res.page_count)
