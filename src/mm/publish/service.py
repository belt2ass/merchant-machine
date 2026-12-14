"""Draft -> approve -> publish, with every gate in front of Etsy.

Contract:
    draft(repo, cfg, root, hyp_id, gate, personalized) -> DraftResult
        Hypothesis must be 'built' with QA-passed assets and no open blocking
        flags. Copy is written, then compliance-checked (title, tags,
        description). Same copy + same file CONTENTS -> same idempotency key -> the
        existing draft comes back (no duplicate). New copy supersedes old
        unpublished drafts (soft: status 'superseded'). A rebuild that changes
        any file therefore needs a fresh approval.
    approve(repo, cfg, listing_id, reason): your decision, tied to this exact
        listing row (any rewrite makes a new row that needs a new approval).
    publish(repo, cfg, root, listing_id, client, live) -> PublishReport
        Gates, in order, all fail closed: approval exists; no open blocking
        flags; disclosure confirmed; Etsy category set; daily cap; monthly
        spend ceiling covers the $0.20 fee; files exist and are small enough.
        live=False (default) prints the exact requests and changes nothing.
        live=True runs: create draft -> images -> files -> personalization
        -> activate, saving progress after every step, so a crash or error
        resumes where it stopped and never creates a second Etsy listing.

Failure modes:
    PublishRefused (a gate said no: nothing sent), EtsyError (Etsy said no:
    listing marked 'failed' with the error; re-run to resume).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .. import cost
from ..compliance import gate as cg
from ..config import Config
from ..db.repo import Repo
from ..listing import writer
from ..log import utcnow
from ..http import HttpError
from .etsy import EtsyClient, EtsyError

STOREFRONT = "etsy"
LISTING_FEE = 0.20
MAX_FILE_MB = 20
MIN_REASON = 15
LISTABLE = ("built", "published", "measuring", "winner")
MAX_PERSONALIZATION_CHARS = 1024  # Etsy's real limit isn't in the spec; stay conservative


class PublishRefused(Exception):
    pass


@dataclass
class DraftResult:
    listing_id: int
    created: bool
    draft: writer.Draft
    flags: list = field(default_factory=list)


@dataclass
class PublishReport:
    listing_id: int
    status: str
    steps: list[str] = field(default_factory=list)
    url: str | None = None


def load_listing_cfg(root: Path) -> dict:
    return yaml.safe_load((root / "config" / "listing.yaml").read_text())


def _assets(repo: Repo, cfg: Config, hyp_id: int) -> tuple[list[Path], list[Path]]:
    files, images = [], []
    for a in repo.assets_for(hyp_id):
        p = Path(a["path"])
        p = p if p.is_absolute() else cfg.root / p
        if a["kind"] == "bundle_pdf":
            files.append(p)
        elif a["kind"] == "listing_image":
            images.append(p)
    return sorted(files), sorted(images)


def draft(repo: Repo, cfg: Config, root: Path, hyp_id: int, gate: cg.Gate, personalized: bool = False) -> DraftResult:
    h = repo.get_hypothesis(hyp_id)
    if h is None:
        raise PublishRefused(f"no hypothesis #{hyp_id}")
    if h["status"] not in LISTABLE:
        raise PublishRefused(f"hypothesis #{hyp_id} is '{h['status']}': only built (or already selling) "
                             f"products can be listed")
    if h["product_type"] == "kdp_activity":
        raise PublishRefused("KDP books are uploaded on kdp.amazon.com by hand (see the CHECKLIST.md in the build)")
    if cg.is_blocked(repo, hyp_id):
        raise PublishRefused(f"hypothesis #{hyp_id} has open compliance flags: see  mm flags")
    assets = repo.assets_for(hyp_id)
    if any(a["qa_status"] != "pass" for a in assets):
        raise PublishRefused("some files failed QA: rebuild first")
    tier = None
    if h["bulk_tier"]:
        from ..production.build import bulk_tiers
        tier = bulk_tiers(root).get(h["bulk_tier"])
        if tier is None:
            raise PublishRefused(f"bulk tier '{h['bulk_tier']}' is no longer in config/listing.yaml")
        personalized = True
    if personalized and h["product_type"] != "digital_cards":
        raise PublishRefused("only cards can be personalized right now")
    files, images = _assets(repo, cfg, hyp_id)
    if not files or not images:
        raise PublishRefused("the build has no PDF or no listing image")
    lcfg = load_listing_cfg(root)
    niche = repo.get_niche(h["niche_id"])
    feats = repo.latest_features(h["niche_id"])
    try:
        d = writer.write(lcfg, h["product_type"], h["theme"], niche["seed_term"],
                         dict(feats) if feats else None, h["price"], personalized, tier)
    except writer.WriterError as e:
        raise PublishRefused(str(e))
    check = gate.evaluate([d.title, d.description, *d.tags, d.alt_text])
    if check.blocked:
        repo.begin()
        cg.record(repo, hyp_id, check)
        repo.commit()
        raise PublishRefused("listing copy failed compliance: " + ", ".join(f.term for f in check.flags if f.blocks))
    payload = json.dumps([STOREFRONT, hyp_id, d.title, d.description, d.tags, h["price"], personalized,
                          [hashlib.sha256(p.read_bytes()).hexdigest() for p in files + images]], sort_keys=True)
    key = f"{STOREFRONT}-h{hyp_id}-" + hashlib.sha256(payload.encode()).hexdigest()[:16]
    existing = repo.listing_by_key(key)
    if existing is not None:
        return DraftResult(existing["id"], False, d, check.flags)
    repo.begin()
    try:
        for old in repo.open_drafts(hyp_id, STOREFRONT):
            if json.loads(old["progress_json"]).get("listing_id") is None:
                repo.set_listing(old["id"], status="superseded")
        lid = repo.add_listing(hyp_id, STOREFRONT, key, d.title, d.description, d.tags, d.keyword_set,
                               lcfg["disclosure"].strip(), h["price"], personalized)
        cg.record(repo, hyp_id, check)
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return DraftResult(lid, True, d, check.flags)


def approve(repo: Repo, cfg: Config, listing_id: int, reason: str) -> int:
    l = repo.get_listing(listing_id)
    if l is None:
        raise PublishRefused(f"no listing #{listing_id}")
    if l["status"] not in ("draft", "failed"):
        raise PublishRefused(f"listing #{listing_id} is '{l['status']}'")
    if not reason or len(reason.strip()) < MIN_REASON:
        raise PublishRefused(f"give a real reason ({MIN_REASON}+ characters): it's your sign-off, kept forever")
    repo.begin()
    did = repo.add_decision(l["hypothesis_id"], "approve_publish", reason.strip(), cfg.scoring.get("model_version"),
                            "human", listing_id)
    repo.commit()
    return did


def _gates(repo: Repo, cfg: Config, root: Path, l, lcfg: dict, h) -> tuple[dict, list[Path], list[Path]]:
    if l["status"] in ("live",):
        raise PublishRefused(f"listing #{l['id']} is already live: {l['url']}")
    if l["status"] not in ("draft", "failed", "publishing"):
        raise PublishRefused(f"listing #{l['id']} is '{l['status']}'")
    if repo.listing_decision(l["id"], "approve_publish") is None:
        raise PublishRefused(f"no approval for listing #{l['id']}: review it ( mm listing {l['id']} ) then "
                             f"mm approve {l['id']} --reason \"...\"")
    if cg.is_blocked(repo, l["hypothesis_id"]):
        raise PublishRefused("open compliance flags on this product: see  mm flags")
    if not lcfg.get("disclosure_confirmed"):
        raise PublishRefused("confirm your disclosure text first: read Etsy's Creativity Standards, check "
                             "`disclosure` in config/listing.yaml, then set disclosure_confirmed: true")
    et = lcfg["etsy"]
    tax = (et.get("taxonomy_id") or {}).get(h["product_type"])
    if not tax:
        raise PublishRefused(f"no Etsy category for {h['product_type']}: find one with  mm etsy taxonomy \"...\" "
                             f"and put its id under etsy.taxonomy_id in config/listing.yaml")
    cap = int(cfg.get("publishing.caps_per_day.etsy", 0))
    today = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00")
    if l["status"] != "publishing" and repo.published_since(STOREFRONT, today) >= cap:
        raise PublishRefused(f"daily Etsy cap reached ({cap}): try tomorrow or change publishing.caps_per_day")
    if cost.remaining(repo, cfg) < LISTING_FEE:
        raise PublishRefused("monthly spend ceiling reached: the $0.20 listing fee would exceed it")
    files, images = _assets(repo, cfg, l["hypothesis_id"])
    for p in files + images:
        if not p.exists():
            raise PublishRefused(f"missing file {p}: rebuild with  mm build {l['hypothesis_id']}")
    big = [p.name for p in files if p.stat().st_size > MAX_FILE_MB * 1024 * 1024]
    if big:
        raise PublishRefused(f"files over {MAX_FILE_MB} MB: {big}")
    fields = {"quantity": et["quantity"], "title": l["title"], "description": l["description"],
              "price": f"{l['price']:.2f}", "who_made": et["who_made"], "when_made": et["when_made"],
              "is_supply": str(bool(et["is_supply"])).lower(), "taxonomy_id": tax, "type": "download",
              "tags": ",".join(json.loads(l["tags_json"])),
              "should_auto_renew": str(bool(et.get("should_auto_renew", True))).lower()}
    return fields, files, images


def publish(repo: Repo, cfg: Config, root: Path, listing_id: int, client: EtsyClient | None,
            live: bool = False, run_id: str | None = None) -> PublishReport:
    l = repo.get_listing(listing_id)
    if l is None:
        raise PublishRefused(f"no listing #{listing_id}")
    h = repo.get_hypothesis(l["hypothesis_id"])
    lcfg = load_listing_cfg(root)
    fields, files, images = _gates(repo, cfg, root, l, lcfg, h)
    prog = json.loads(l["progress_json"])
    alt = writer.write(lcfg, h["product_type"], h["theme"], "", None, l["price"]).alt_text
    plan = []
    if not prog.get("listing_id"):
        plan.append(("create", f"create draft listing: \"{l['title']}\" ${l['price']:.2f}, {len(json.loads(l['tags_json']))} tags"))
    plan += [("image", f"upload image {i + 1}: {p.name}", i, p) for i, p in enumerate(images)
             if str(i + 1) not in prog.get("images", {})]
    plan += [("file", f"upload file {i + 1}: {p.name}", i, p) for i, p in enumerate(files)
             if str(i + 1) not in prog.get("files", {})]
    if l["personalized"] and not prog.get("personalization"):
        plan.append(("personalize", "add personalization question (names)"))
    plan.append(("activate", f"activate (publishes on etsy.com; Etsy charges ${LISTING_FEE:.2f})"))
    rep = PublishReport(listing_id, "dry_run", [p[1] for p in plan])
    if not live:
        return rep
    if client is None:
        raise PublishRefused("no Etsy client")
    rep.steps = []

    def save(**kw):
        repo.set_listing(listing_id, progress_json=json.dumps(prog), **kw)
        repo.conn.commit()

    save(status="publishing", last_error=None)
    try:
        for step in plan:
            kind = step[0]
            if kind == "create":
                r = client.create_draft(fields)
                prog["listing_id"] = r["listing_id"]
                save(external_id=str(r["listing_id"]))
            elif kind == "image":
                r = client.upload_image(prog["listing_id"], step[3], step[2] + 1, alt)
                prog.setdefault("images", {})[str(step[2] + 1)] = r.get("listing_image_id")
                save()
            elif kind == "file":
                r = client.upload_file(prog["listing_id"], step[3], step[2] + 1)
                prog.setdefault("files", {})[str(step[2] + 1)] = r.get("listing_file_id")
                save()
            elif kind == "personalize":
                pz = lcfg["personalization"]
                instr, chars = pz["instructions"], pz["max_chars"]
                if h["bulk_tier"]:
                    t = lcfg["bulk"]["tiers"][h["bulk_tier"]]
                    instr = (f"One name per line, up to {t['max_names']}. Long list? Type LIST here and send "
                             f"it in Etsy Messages.")
                    chars = MAX_PERSONALIZATION_CHARS
                client.set_personalization(prog["listing_id"], pz["question"], instr, min(chars, MAX_PERSONALIZATION_CHARS))
                prog["personalization"] = True
                save()
            elif kind == "activate":
                r = client.activate(prog["listing_id"])
                cost.charge(repo, cfg, "etsy_listing_fee", LISTING_FEE, f"listing {listing_id}", run_id)
                rep.url = r.get("url") or f"https://www.etsy.com/listing/{prog['listing_id']}"
                if h["status"] == "built":
                    repo.set_hypothesis_status(h["id"], "published")
                save(status="live", published_at=utcnow(), url=rep.url)
            rep.steps.append(step[1])
    except (EtsyError, HttpError) as e:
        save(status="failed", last_error=str(e))
        rep.status = "failed"
        rep.steps.append(f"FAILED: {e}")
        return rep
    rep.status = "live"
    return rep
