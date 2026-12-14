"""M6: multi-source feature merge, Etsy market research, patterns, review gaps, outcomes, fan-out, bulk."""
import ast
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import yaml

from mm import config
from mm.cli import main
from mm.intel import patterns as pt
from mm.intel import review_gaps as rg
from mm.learning import outcomes as oc
from mm.production import build as prod
from mm.publish import orders as od
from mm.publish import service as svc
from mm.scoring import run as srun
from mm.sensing import etsy_market as em
from mm.sensing.base import SourceError
from test_publish import REASON, FakeEtsy, Response, _ready_to_publish, _receipt, client_for, shop  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
NOW = 1_765_000_000


class MarketEtsy(FakeEtsy):
    """FakeEtsy plus the public search, reviews and batch endpoints."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.market = [
            {"listing_id": 11, "title": "Personalized Teacher Valentine Cards Bundle, Cute Retro",
             "tags": ["classroom"], "price": {"amount": 499, "divisor": 100}, "num_favorers": 900,
             "is_personalizable": True, "original_creation_timestamp": NOW - 800 * 86400},
            {"listing_id": 12, "title": "Valentine Word Search Printable Kids Activity", "tags": [],
             "price": {"amount": 299, "divisor": 100}, "num_favorers": 50,
             "is_personalizable": False, "original_creation_timestamp": NOW - 40 * 86400},
            {"listing_id": 13, "title": "Funny Valentine Shirt", "tags": [], "price": {"amount": 0, "divisor": 100}}]
        self.favs = {}

    def send(self, method, url, headers, body, timeout):
        import urllib.parse
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/v3/application/listings/active":
            assert "Authorization" not in headers and q["keywords"]
            return self._json(200, {"count": 48211, "results": self.market[: int(q["limit"][0])]})
        if u.path.endswith("/reviews"):
            return self._json(200, {"results": [{"review": "Too small to read - Ann"},
                                                {"review": "Wish there were more cards"},
                                                {"review": "tiny print"}, {"review": None}]})
        if u.path == "/v3/application/listings/batch":
            return self._json(200, {"results": [{"listing_id": int(i), "num_favorers": self.favs.get(int(i), 2)}
                                                for i in q["listing_ids"]]})
        return super().send(method, url, headers, body, timeout)


def _enable_etsy(root):
    p = root / "config" / "settings.yaml"
    d = yaml.safe_load(p.read_text())
    d["sources"]["etsy_api"].update(enabled=True, tos_confirmed=True, pause_seconds=0)
    p.write_text(yaml.safe_dump(d, sort_keys=False))


# ---------------------------------------------------------------- architecture
def test_generation_code_never_imports_competitor_intel():
    """Patterns may guide WHAT we make; nothing that makes or writes may read them."""
    for d in ("production", "listing"):
        for f in (REPO / "src" / "mm" / d).rglob("*.py"):
            tree = ast.parse(f.read_text())
            mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
                   {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            bad = {m for m in mods if "intel" in m or "etsy_market" in m}
            assert not bad, f"{f} imports {bad}"


# ---------------------------------------------------------------- feature merge + scoring
def _row(i, ts, source, **f):
    base = {k: None for k in srun.FEATURE_COLS}
    base.update(f)
    return {"id": i, "ts": ts, "source": source, **base}


def test_merge_takes_newest_non_null_per_field_and_skips_stale():
    rows = [_row(3, "2026-12-13T00:00:00", "etsy_api:search", listing_count=40000, median_price=4.5),
            _row(2, "2026-12-01T00:00:00", "csv:erank:x.csv", demand_proxy=900, listing_count=99999),
            _row(1, "2026-06-01T00:00:00", "csv:erank:old.csv", trend_slope=0.5)]
    f, used, oldest = srun.merge_features(rows, {"etsy_api": 7, "csv": 30, "default": 30}, date(2026, 12, 14))
    assert f["listing_count"] == 40000 and f["demand_proxy"] == 900 and f["trend_slope"] is None
    assert used == [3, 2] and oldest == "2026-12-01T00:00:00"
    f, used, _ = srun.merge_features(rows, {"etsy_api": 0, "csv": 30}, date(2026, 12, 14))
    assert f["listing_count"] == 99999 and used == [2]


def test_score_uses_both_sources_and_review_gaps(ready):
    cfg = config.load(ready)
    from mm.db import migrate as dbm
    from mm.db.repo import Repo
    repo = Repo(dbm.connect(cfg.path("db")))
    nid, _ = repo.upsert_niche("nicu nurse week gift", None, "t")
    today = datetime.now(timezone.utc).replace(microsecond=0)
    repo.add_niche_features(nid, today.isoformat(), "csv:generic:x", {"demand_proxy": 800, "median_price": 6.0}, {})
    repo.add_niche_features(nid, today.isoformat(), "etsy_api:search",
                            {"listing_count": 3000, "median_price": 5.5}, {})
    repo.conn.commit()
    events, _ = __import__("mm.calendar.events", fromlist=["x"]).load_events(ready / "config" / "events.yaml")
    a = [s for s in srun.score_all(repo, cfg, events, today.date()) if s.niche_id == nid][0]
    assert a.result.score is not None and len(a.feature_ids) == 2
    repo.add_review_gap(nid, "hard_to_read", 5, ["tiny"], "manual")
    repo.add_review_gap(nid, "too_few", 3, ["more"], "manual")
    repo.add_review_gap(nid, "errors", 1, ["typo"], "manual")  # 1 mention isn't a gap yet
    repo.conn.commit()
    b = [s for s in srun.score_all(repo, cfg, events, today.date()) if s.niche_id == nid][0]
    assert b.result.score > a.result.score
    repo.conn.close()


# ---------------------------------------------------------------- market source + intel
def test_research_refuses_until_terms_confirmed(ready):
    cfg = config.load(ready)
    with pytest.raises(SourceError, match="legal/api"):
        em.require_enabled(cfg)


def test_summarize_keeps_no_titles():
    rec = em.summarize("valentine cards", {"count": 5, "results": MarketEtsy().market},
                       datetime.fromtimestamp(NOW, timezone.utc))
    assert rec.features == {"listing_count": 5, "median_price": 3.99}
    assert "Personalized" not in json.dumps(rec.raw) and rec.raw["sample"][0]["age_days"] == 800


def test_patterns_extract_abstractions_only():
    pat, ref = pt.extract(MarketEtsy().market[0], NOW)
    assert pat["format"] == "bundle,cards" and "personalized" in pat["angle"] and pat["personalized"] == 1
    assert pat["style_tags"] == "cute,retro" and pat["price_point"] == 4.99 and pat["longevity_days"] == 800
    assert ref == {"listing_id": 11, "favorers": 900}
    empty, _ = pt.extract({"price": 3}, NOW)
    assert empty["format"] is None and empty["longevity_days"] is None and empty["price_point"] == 3
    rows = [dict(format="cards", angle="gift", price_point=p, personalized=i % 2, style_tags=None,
                 longevity_days=d) for i, (p, d) in enumerate([(3, 400), (5, 500), (4, 10)])]
    s = pt.summarize(rows)
    assert s.median_price == 4 and s.price_range == (3, 5) and s.old_winners == 2 and s.formats == [("cards", 3)]
    assert pt.summarize([]).n == 0


def test_review_gaps_mining():
    gaps = rg.mine(["Way too small to read - Jen", "wish there were more cards", "No answer key",
                    "Could not download it", "tiny font " + "x" * 300, "", "Perfect!"])
    keys = {g.key: g for g in gaps}
    assert keys["hard_to_read"].count == 2 and gaps[0].key == "hard_to_read"
    assert "Jen" not in json.dumps([g.quotes for g in gaps])
    assert all(len(q) <= 122 for g in gaps for q in g.quotes)
    assert {"too_few", "no_answer_key", "download_trouble"} <= set(keys)
    assert rg.advice("errors") and rg.advice("nope") == ""


def test_research_stores_features_patterns_gaps(ready, tmp_path):
    _enable_etsy(ready)
    cfg = config.load(ready)
    from mm.db import migrate as dbm
    from mm.db.repo import Repo
    repo = Repo(dbm.connect(cfg.path("db")))
    nid, _ = repo.upsert_niche("valentine cards", None, "t")
    repo.conn.commit()
    res = em.research(repo, cfg, client_for(tmp_path, MarketEtsy()), [nid], with_reviews=2, sleep=lambda s: None)
    assert res[0]["listing_count"] == 48211 and res[0]["patterns"] == 3 and res[0]["reviews"] == 6
    pats = repo.patterns_for(nid)
    assert len(pats) == 3 and all("title" not in json.loads(p["raw_json"]) for p in pats)
    assert {g["gap"] for g in repo.review_gaps_for(nid)} >= {"hard_to_read", "too_few"}
    assert repo.feature_rows(nid)[0]["listing_count"] == 48211
    with pytest.raises(SourceError, match="no niche"):
        em.research(repo, cfg, client_for(tmp_path, MarketEtsy()), [999], sleep=lambda s: None)
    repo.conn.close()


# ---------------------------------------------------------------- outcomes
@pytest.fixture
def live(shop, tmp_path):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    lid = svc.draft(repo, cfg, root, hid, g).listing_id
    svc.approve(repo, cfg, lid, REASON)
    fake = MarketEtsy()
    svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)
    return root, cfg, repo, hid, g, lid, fake, tmp_path


def test_publish_marks_hypothesis_published_then_measuring(live):
    root, cfg, repo, hid, g, lid, fake, tmp = live
    assert repo.get_hypothesis(hid)["status"] == "published"
    fake.favs = {901: 7}
    fake.receipts = [_receipt(1, 901), _receipt(2, 901), _receipt(3, 555)]
    fake.receipts[0]["transactions"][0].update(quantity=2, price={"amount": 349, "divisor": 100})
    r = oc.pull_etsy(repo, cfg, client_for(tmp, fake))
    assert (r.listings, r.receipts, r.snapshots) == (1, 3, 1)
    m = oc.merged(repo.outcome_rows(lid))
    assert m["favorites"] == 7 and m["orders"] == 2 and m["units"] == 3 and m["revenue"] == pytest.approx(6.98)
    assert m["views"] is None
    assert repo.get_hypothesis(hid)["status"] == "measuring"


def test_outcomes_csv_and_manual(live, tmp_path):
    root, cfg, repo, hid, g, lid, fake, tmp = live
    f = tmp_path / "stats.csv"
    f.write_text("Listing,Date,Views,Favorites,Orders,Revenue\n901,2026-12-10,120,4,1,$3.49\n"
                 f"#{lid},,130,,,\n999,,5,,,\n901,,abc,,,\n901,,,,,\n901,2026-13-40,1,,,\n")
    r = oc.import_csv(repo, f)
    assert r.added == 2 and [x[0] for x in r.skipped] == [4, 5, 6, 7]
    oc.add_manual(repo, "901", views=150)
    m = oc.merged(repo.outcome_rows(lid))
    assert m["views"] == 150 and m["orders"] == 1 and m["favorites"] == 4
    with pytest.raises(oc.OutcomeError, match="no listing"):
        oc.add_manual(repo, "nope", views=1)
    with pytest.raises(oc.OutcomeError, match="at least one"):
        oc.add_manual(repo, "901")
    with pytest.raises(oc.OutcomeError, match="negative"):
        oc.add_manual(repo, "901", views=-1)
    bad = tmp_path / "bad.csv"
    bad.write_text("id,views\n1,2\n")
    with pytest.raises(oc.OutcomeError, match="listing"):
        oc.import_csv(repo, bad)
    rows = oc.table(repo, cfg)
    assert rows[0].conversion == pytest.approx(1 / 150) and rows[0].verdict == "too_early"
    assert oc.orders_for_hypothesis(repo, hid) == 1


def test_verdicts(ready):
    cfg = config.load(ready)
    assert oc.verdict({"orders": 3}, 1, cfg) == "winner"
    assert oc.verdict({"orders": 0, "views": 500}, 10, cfg) == "too_early"
    assert oc.verdict({"orders": 0, "views": 500}, 30, cfg) == "no_traction"
    assert oc.verdict({"orders": 1, "views": 500}, 30, cfg) == "measuring"


# ---------------------------------------------------------------- fan-out + bulk
def test_fanout_needs_proof_or_reason(shop):
    root, cfg, repo, hid, g = shop
    with pytest.raises(prod.ProposalRefused, match="0 order"):
        prod.fanout(repo, cfg, root, hid, orders=0)
    with pytest.raises(prod.ProposalRefused, match="no hypothesis"):
        prod.fanout(repo, cfg, root, 99)
    plan = prod.fanout(repo, cfg, root, hid, reason=REASON)
    assert set(plan.candidates) == {("digital_word_search", None), ("digital_bingo", None),
                                    ("kdp_activity", None), ("digital_cards", "grade"), ("digital_cards", "school")}
    assert plan.created == [] and not plan.qualified


def test_fanout_winner_creates_children_with_system_reason(shop):
    root, cfg, repo, hid, g = shop
    plan = prod.fanout(repo, cfg, root, hid, create=True, orders=5)
    assert plan.qualified and len(plan.created) == 5 and repo.get_hypothesis(hid)["status"] == "winner"
    kids = repo.children_of(hid)
    assert len(kids) == 5 and all(k["status"] == "approved_build" for k in kids)
    assert {k["bulk_tier"] for k in kids} == {None, "grade", "school"}
    grade = next(k for k in kids if k["bulk_tier"] == "grade")
    assert grade["price"] == 12.99 and grade["personalized"] == 1
    d = {r["action"]: r["actor"] for r in repo.decisions()}
    assert d["mark_winner"] == "system"
    assert all(r["actor"] == "system" for r in repo.decisions() if r["hypothesis_id"] in {k["id"] for k in kids})
    assert prod.fanout(repo, cfg, root, hid, orders=5).candidates == []
    with pytest.raises(prod.ProposalRefused, match="built or selling"):
        prod.fanout(repo, cfg, root, kids[0]["id"], orders=9)


def test_bulk_propose_rules(shop):
    root, cfg, repo, hid, g = shop
    nid = repo.get_hypothesis(hid)["niche_id"]
    with pytest.raises(prod.ProposalRefused, match="unknown bulk"):
        prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON, bulk_tier="planet")
    with pytest.raises(prod.ProposalRefused, match="cards only"):
        prod.propose(repo, cfg, root, nid, "digital_bingo", "valentines", reason=REASON, bulk_tier="grade")


def test_bulk_listing_and_orders(shop, tmp_path):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    nid = repo.get_hypothesis(hid)["niche_id"]
    bid = prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON,
                       bulk_tier="grade").hypothesis_id
    prod.build(repo, cfg, root, bid, g)
    r = svc.draft(repo, cfg, root, bid, g)
    assert "Whole Grade Pack" in r.draft.title and repo.get_listing(r.listing_id)["personalized"] == 1
    svc.approve(repo, cfg, r.listing_id, REASON)
    fake = FakeEtsy()
    svc.publish(repo, cfg, root, r.listing_id, client_for(tmp_path, fake), live=True)
    pz = [c for c in fake.calls if c[1].endswith("/personalization")]
    assert pz
    many = "\n".join(f"Kid{i}" for i in range(130))
    fake.receipts = [_receipt(1, 901, "LIST"), _receipt(2, 901, many)]
    q = od.pull(repo, cfg, root, client_for(tmp_path, fake)).queued
    status, pdf, notes = od.render(repo, cfg, root, q[0], g)
    assert status == "needs_review" and "mm orders names" in notes[0]
    assert od.set_names(repo, q[0], "Ava\nLiam\nNoah") == 3
    assert od.render(repo, cfg, root, q[0], g)[0] == "rendered"
    status, pdf, notes = od.render(repo, cfg, root, q[1], g)
    assert status == "rendered" and any("first 120" in n for n in notes)
    with pytest.raises(od.OrderError, match="no names"):
        od.set_names(repo, q[1], "\n\n")
    with pytest.raises(od.OrderError, match="no order"):
        od.set_names(repo, 99, "A")


# ---------------------------------------------------------------- CLI
def test_cli_m6(live, capsys, monkeypatch):
    root, cfg, repo, hid, g, lid, fake, tmp = live
    import mm.cli_publish as cp
    monkeypatch.setattr(cp, "CLIENT_FACTORY", lambda c: client_for(tmp, fake))
    R = ["--root", str(root)]
    nid = repo.get_hypothesis(hid)["niche_id"]
    assert main(R + ["research", str(nid)]) == 1 and "legal/api" in capsys.readouterr().err
    _enable_etsy(root)
    assert main(R + ["research", str(nid), "--reviews", "1"]) == 0
    assert "48,211 listings" in capsys.readouterr().out
    assert main(R + ["intel", str(nid)]) == 0
    out = capsys.readouterr().out
    assert "median $3.99" in out and "personalized" in out and "hard_to_read" in out and "never stored" in out
    assert main(R + ["intel", "999"]) == 1
    revs = tmp / "r.txt"
    revs.write_text("Too small\nno answer key\n\n")
    assert main(R + ["gaps", str(nid), "--file", str(revs)]) == 0 and "2 reviews read" in capsys.readouterr().out
    assert main(R + ["gaps", "999", "--file", str(revs)]) == 1
    fake.receipts = [_receipt(i, 901) for i in range(1, 4)]
    assert main(R + ["outcomes", "pull"]) == 0 and "3 order(s)" in capsys.readouterr().out
    assert main(R + ["outcomes", "add", "901", "--views", "90"]) == 0
    csvf = tmp / "s.csv"
    csvf.write_text("listing,views\n901,100\nzzz,1\n")
    assert main(R + ["outcomes", "import", str(csvf)]) == 0 and "skipped line 3" in capsys.readouterr().out
    assert main(R + ["outcomes"]) == 0
    out = capsys.readouterr().out
    assert "winner" in out and "3.0%" in out and "mm fanout" in out
    assert main(R + ["outcomes", "add", "nope", "--views", "1"]) == 1
    assert main(R + ["fanout", str(hid)]) == 0 and "kdp_activity" in capsys.readouterr().out
    assert main(R + ["fanout", str(hid), "--create"]) == 0 and "approved_build" in capsys.readouterr().out
    assert main(R + ["fanout", str(hid)]) == 0 and "nothing left" in capsys.readouterr().out
    assert main(R + ["fanout", "999"]) == 1
    assert main(R + ["propose", str(nid), "--product", "digital_cards", "--theme", "easter", "--bulk", "school",
                     "--reason", REASON]) == 0 and "$29.99" in capsys.readouterr().out


def test_cli_outcomes_empty(ready, capsys):
    assert main(["--root", str(ready), "outcomes"]) == 0 and "No live listings" in capsys.readouterr().out


def test_cli_orders_names(shop, capsys, tmp_path, monkeypatch):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    lid = svc.draft(repo, cfg, root, hid, g, personalized=True).listing_id
    svc.approve(repo, cfg, lid, REASON)
    fake = FakeEtsy()
    svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)
    fake.receipts = [_receipt(1, 901, "LIST")]
    import mm.cli_publish as cp
    monkeypatch.setattr(cp, "CLIENT_FACTORY", lambda c: client_for(tmp_path, fake))
    monkeypatch.setattr(cp, "get_engine", lambda: __import__("test_publish").CleanOcr())
    R = ["--root", str(root)]
    main(R + ["orders", "pull"])
    assert main(R + ["orders", "render", "1"]) == 0 and "mm orders names 1" in capsys.readouterr().out
    assert main(R + ["orders", "names", "1"]) == 1
    names = tmp_path / "list.txt"
    names.write_text("Ava\nLiam\n")
    assert main(R + ["orders", "names", "1", "--file", str(names)]) == 0 and "2 names" in capsys.readouterr().out
    assert main(R + ["orders", "render", "1"]) == 0 and "rendered" in capsys.readouterr().out
