"""M5: listing writer, HTTP client, Etsy client (fake server), publish gates, order queue, CLI."""
import base64
import hashlib
import json
import os
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from mm import config, cost
from mm.cli import main
from mm.compliance import gate as cg
from mm.db import migrate as dbm
from mm.db.repo import Repo
from mm.http import Http, HttpError, Response, multipart
from mm.listing import writer
from mm.production import build as prod
from mm.publish import etsy as et
from mm.publish import orders as od
from mm.publish import service as svc

REPO = Path(__file__).resolve().parents[1]
LCFG = yaml.safe_load((REPO / "config" / "listing.yaml").read_text())
REASON = "read every word and opened the PDF"


# ---------------------------------------------------------------- writer
def test_writer_respects_etsy_limits_and_rules():
    d = writer.write(LCFG, "digital_cards", "valentines", "classroom valentines printable", None, 3.49)
    assert len(d.title) <= 140 and d.title.startswith("Classroom Valentines Printable")
    assert len(d.tags) == 13 and all(len(t) <= 20 for t in d.tags) and len(set(d.tags)) == 13
    assert all(writer._TAG_BAD.search(t) is None for t in d.tags)
    assert "DIGITAL DOWNLOAD" in d.description and LCFG["disclosure"].split()[0] in d.description
    assert "{" not in d.description and "Valentine's Day" in d.description
    assert d.keyword_set["seed_term"] == "classroom valentines printable"


def test_writer_skips_redundant_title_phrases_and_keeps_acronyms():
    t = writer.build_title(["Classroom Valentine Cards", "Valentine Cards", "Kids Fun"])
    assert t == "Classroom Valentine Cards, Kids Fun"
    d = writer.write(LCFG, "digital_word_search", "nurses_week", "nicu nurse week gift", None, 2.99)
    assert d.title.startswith("NICU Nurse Week Gift")
    assert "week gift" not in d.tags


def test_clean_title_and_tags():
    assert writer.clean_title("A % B % C: D: E & F & G") == "A % B  C: D E & F and G".replace("  ", " ")
    assert writer.clean_title("Cute ♥ cards ★") == "Cute cards"
    assert writer.clean_tag("Kid's Cards!") == "kid's cards"
    assert writer.clean_tag("x" * 21) is None and writer.clean_tag("!!!") is None
    long = writer.build_title(["word " * 20, "more " * 20])
    assert len(long) <= 140


def test_writer_personalized_and_errors():
    d = writer.write(LCFG, "digital_cards", "valentines", "valentine cards", None, 5.99, personalized=True)
    assert "Personalized" in d.title and "personalized" in d.tags and "PERSONALIZED" in d.description
    with pytest.raises(writer.WriterError, match="KDP"):
        writer.write(LCFG, "kdp_activity", "valentines", "x", None, 7.99)
    with pytest.raises(writer.WriterError, match="product"):
        writer.write(LCFG, "mug", "valentines", "x", None, 7.99)
    with pytest.raises(writer.WriterError, match="theme"):
        writer.write(LCFG, "digital_cards", "halloween", "x", None, 7.99)
    few = dict(LCFG, products={"digital_cards": dict(LCFG["products"]["digital_cards"], tags=[])},
               themes={"valentines": {"holiday": "Valentine", "tags": []}})
    assert any("tags" in w for w in writer.write(few, "digital_cards", "valentines", "cards", None, 3).warnings)


# ---------------------------------------------------------------- http
class Script:
    """Transport that replays canned responses and records requests."""

    def __init__(self, *responses):
        self.responses, self.sent = list(responses), []

    def send(self, method, url, headers, body, timeout):
        self.sent.append((method, url, headers, body))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_http_retries_429_with_retry_after_then_succeeds():
    waits = []
    t = Script(Response(429, {"retry-after": "3"}), Response(503), Response(200, {}, b'{"ok": 1}'))
    r = Http(t, sleep=waits.append).request("GET", "https://x/y", params={"a": 1})
    assert r.json() == {"ok": 1} and r.ok and waits[0] == 3 and len(waits) == 2
    assert t.sent[0][1] == "https://x/y?a=1"


def test_http_gives_up_and_returns_client_errors():
    t = Script(*[Response(500)] * 3)
    with pytest.raises(HttpError) as e:
        Http(t, sleep=lambda s: None, retries=2).request("GET", "https://x/y")
    assert e.value.status == 500
    t = Script(urllib.error.URLError("down"), Response(404, {}, b"nope"))
    assert Http(t, sleep=lambda s: None).request("GET", "https://x").status == 404
    t = Script(Response(429, {"retry-after": "soon"}), Response(200))
    assert Http(t, sleep=lambda s: None).request("POST", "https://x", form={"a": "b"}).ok
    assert t.sent[0][2]["Content-Type"] == "application/x-www-form-urlencoded" and t.sent[0][3] == b"a=b"


def test_multipart_and_json_bodies(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1")
    body, ctype = multipart({"rank": 1}, {"file": f})
    assert b'name="rank"\r\n\r\n1' in body and b'filename="a.pdf"' in body and b"application/pdf" in body
    assert ctype.startswith("multipart/form-data; boundary=")
    t = Script(Response(200))
    Http(t).request("POST", "https://x", json_body={"q": [1]})
    assert json.loads(t.sent[0][3]) == {"q": [1]}


# ---------------------------------------------------------------- fake Etsy
class FakeEtsy:
    """A tiny in-memory Etsy: enough of the v3 API to exercise our client."""

    def __init__(self, fail_on=None):
        self.calls, self.listings, self.fail_on, self.receipts = [], {}, fail_on, []
        self.next_id = 900

    def send(self, method, url, headers, body, timeout):
        u = urllib.parse.urlparse(url)
        path, q = u.path, urllib.parse.parse_qs(u.query)
        self.calls.append((method, path, headers))
        if path.endswith("/oauth/token"):
            form = urllib.parse.parse_qs(body.decode())
            return self._json(200, {"access_token": "123.acc" + form["grant_type"][0][:3],
                                    "refresh_token": "123.ref", "expires_in": 3600})
        if headers.get("x-api-key") != "KEY:SECRET":
            return self._json(403, {"error": "bad api key"})
        if self.fail_on and self.fail_on in path and method == "POST":
            self.fail_on = None
            return self._json(400, {"error": "file rejected"})
        if path == "/v3/application/seller-taxonomy/nodes":
            assert "Authorization" not in headers
            return self._json(200, {"count": 1, "results": [{"id": 1, "name": "Paper & Party Supplies", "children": [
                {"id": 1250, "name": "Greeting Cards", "children": []}]}]})
        if headers.get("Authorization", "").split(" ")[-1].startswith("123.expired"):
            return self._json(401, {"error": "expired"})
        if path == "/v3/application/users/me":
            return self._json(200, {"user_id": 123, "shop_id": 555})
        if method == "POST" and path == "/v3/application/shops/555/listings":
            self.next_id += 1
            self.listings[self.next_id] = {"form": urllib.parse.parse_qs(body.decode()), "state": "draft"}
            return self._json(201, {"listing_id": self.next_id, "state": "draft", "url": None})
        if path.endswith("/images"):
            return self._json(201, {"listing_image_id": 7})
        if path.endswith("/files"):
            return self._json(201, {"listing_file_id": 8})
        if path.endswith("/personalization"):
            return self._json(200, json.loads(body))
        if method == "PATCH":
            lid = int(path.rsplit("/", 1)[1])
            self.listings[lid]["state"] = "active"
            return self._json(200, {"listing_id": lid, "state": "active", "url": f"https://www.etsy.com/listing/{lid}"})
        if path.endswith("/receipts"):
            off, lim = int(q["offset"][0]), int(q["limit"][0])
            return self._json(200, {"count": len(self.receipts), "results": self.receipts[off:off + lim]})
        return self._json(404, {"error": f"no route {method} {path}"})

    @staticmethod
    def _json(status, obj):
        return Response(status, {}, json.dumps(obj).encode())


def client_for(tmp_path, fake, tok=None, clock=lambda: 1_000_000.0):
    store = et.TokenStore(tmp_path / "data" / "etsy_token.json")
    if tok is not False:
        store.save(tok or {"access_token": "123.acc", "refresh_token": "123.ref", "expires_at": 2_000_000,
                           "refresh_expires_at": 9_000_000, "user_id": 123})
    return et.EtsyClient("KEY", "SECRET", store, Http(fake, sleep=lambda s: None), clock=clock)


# ---------------------------------------------------------------- etsy client
def test_pkce_is_s256_of_verifier():
    v, c = et.pkce()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def test_authorize_url_and_redirect_parsing():
    url = et.authorize_url("KEY", "https://localhost/cb", "st8", "chal")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert url.startswith("https://www.etsy.com/oauth/connect?")
    assert q["code_challenge_method"] == ["S256"] and q["client_id"] == ["KEY"] and "listings_w" in q["scope"][0]
    with pytest.raises(et.EtsyError, match="https"):
        et.authorize_url("KEY", "http://localhost/cb", "s", "c")
    assert et.parse_redirect("https://localhost/cb?code=abc&state=st8", "st8") == "abc"
    with pytest.raises(et.EtsyError, match="state"):
        et.parse_redirect("https://localhost/cb?code=abc&state=other", "st8")
    with pytest.raises(et.EtsyError, match="denied"):
        et.parse_redirect("https://localhost/cb?error=access_denied&state=st8", "st8")
    with pytest.raises(et.EtsyError, match="code"):
        et.parse_redirect("https://localhost/cb?state=st8", "st8")


def test_exchange_code_and_token_file_is_private(tmp_path):
    tok = et.exchange_code(Http(FakeEtsy()), "KEY", "https://localhost/cb", "c", "v", now=1000.0)
    assert tok["user_id"] == 123 and tok["expires_at"] == 1000 + 3600 - 60
    store = et.TokenStore(tmp_path / "t.json")
    store.save(tok)
    assert os.stat(tmp_path / "t.json").st_mode & 0o777 == 0o600 and store.load() == tok
    bad = Script(Response(400, {}, b'{"error": "invalid_grant"}'))
    with pytest.raises(et.EtsyError, match="invalid_grant"):
        et.exchange_code(Http(bad), "KEY", "https://localhost/cb", "c", "v")


def test_client_sends_key_and_secret_and_caches_shop(tmp_path):
    fake = FakeEtsy()
    c = client_for(tmp_path, fake)
    assert c.shop_id() == 555 and c.shop_id() == 555
    assert [x[1] for x in fake.calls].count("/v3/application/users/me") == 1
    assert fake.calls[0][2]["x-api-key"] == "KEY:SECRET"
    assert fake.calls[0][2]["Authorization"] == "Bearer 123.acc"
    assert c.taxonomy_nodes()[0]["children"][0]["id"] == 1250


def test_client_refreshes_expired_and_401(tmp_path):
    fake = FakeEtsy()
    c = client_for(tmp_path, fake, clock=lambda: 3_000_000.0)  # past expires_at
    c.shop_id()
    assert c.store.load()["access_token"] == "123.accref"
    fake2 = FakeEtsy()
    c2 = client_for(tmp_path / "b", fake2, tok={"access_token": "123.expired", "refresh_token": "r",
                                                 "expires_at": 2_000_000, "refresh_expires_at": 9_000_000,
                                                 "user_id": 123})
    assert c2.shop_id() == 555
    with pytest.raises(et.EtsyNotConnected, match="90 days"):
        client_for(tmp_path / "c", FakeEtsy(), clock=lambda: 9_999_999.0).shop_id()
    with pytest.raises(et.EtsyNotConnected, match="connect"):
        client_for(tmp_path / "d", FakeEtsy(), tok=False).shop_id()
    with pytest.raises(et.EtsyNotConnected):
        et.EtsyClient(None, "s", et.TokenStore(tmp_path / "x.json"))


def test_client_errors_and_receipts_paging(tmp_path):
    fake = FakeEtsy()
    c = client_for(tmp_path, fake)
    with pytest.raises(et.EtsyError, match="no route"):
        c.call("GET", "/v3/application/nothing")
    fake.receipts = [{"receipt_id": i, "transactions": []} for i in range(5)]
    assert len(c.receipts(0, limit=2)) == 5
    c.secret = "WRONG"
    with pytest.raises(et.EtsyError, match="bad api key"):
        c.call("GET", "/v3/application/users/me")


# ---------------------------------------------------------------- publish service
def _set_listing_cfg(root, **kw):
    p = root / "config" / "listing.yaml"
    d = yaml.safe_load(p.read_text())
    d.update(kw)
    p.write_text(yaml.safe_dump(d, sort_keys=False))


class CleanOcr:
    name = "fake"

    def extract(self, path):
        return "Happy Valentine's Day"


@pytest.fixture
def shop(ready):
    """A ready root with one built Valentine cards product (hypothesis #1)."""
    cfg = config.load(ready)
    repo = Repo(dbm.connect(cfg.path("db")))
    nid, _ = repo.upsert_niche("classroom valentines printable", None, "test")
    repo.conn.commit()
    g = cg.Gate(cg.load_terms(ready / "config" / "blocklist"), CleanOcr())
    hid = prod.propose(repo, cfg, ready, nid, "digital_cards", "valentines", reason=REASON).hypothesis_id
    assert prod.build(repo, cfg, ready, hid, g).status == "built"
    yield ready, cfg, repo, hid, g
    repo.conn.close()


def _ready_to_publish(root):
    tax = {"digital_cards": 1250, "digital_word_search": 1250, "digital_bingo": 1250}
    _set_listing_cfg(root, disclosure_confirmed=True,
                     etsy=dict(LCFG["etsy"], taxonomy_id=tax))


def test_draft_is_idempotent_and_rewrites_supersede(shop):
    root, cfg, repo, hid, g = shop
    a = svc.draft(repo, cfg, root, hid, g)
    b = svc.draft(repo, cfg, root, hid, g)
    assert a.created and not b.created and a.listing_id == b.listing_id
    img = next(Path(x["path"]) for x in repo.assets_for(hid) if x["kind"] == "listing_image")
    img = img if img.is_absolute() else cfg.root / img
    img.write_bytes(img.read_bytes() + b"changed")  # same path, different picture
    assert svc.draft(repo, cfg, root, hid, g).created
    c = svc.draft(repo, cfg, root, hid, g, personalized=True)
    assert c.created and repo.get_listing(a.listing_id)["status"] == "superseded"
    assert repo.get_listing(c.listing_id)["personalized"] == 1


def test_draft_refusals(shop, monkeypatch):
    root, cfg, repo, hid, g = shop
    with pytest.raises(svc.PublishRefused, match="no hypothesis"):
        svc.draft(repo, cfg, root, 99, g)
    bingo = _other_hyp(repo, cfg, root, g, "digital_bingo")
    with pytest.raises(svc.PublishRefused, match="only cards"):
        svc.draft(repo, cfg, root, bingo, g, personalized=True)
    real = writer.write

    def bad(*a, **k):
        d = real(*a, **k)
        d.title = "Pokemon " + d.title
        return d
    monkeypatch.setattr(svc.writer, "write", bad)
    with pytest.raises(svc.PublishRefused, match="compliance"):
        svc.draft(repo, cfg, root, hid, g)
    assert cg.is_blocked(repo, hid)
    with pytest.raises(svc.PublishRefused, match="flags"):
        svc.draft(repo, cfg, root, hid, g)


def _other_hyp(repo, cfg, root, g, product, build=True):
    nid, _ = repo.upsert_niche(f"{product} test niche", None, "test")
    repo.conn.commit()
    hid = prod.propose(repo, cfg, root, nid, product, "valentines", reason=REASON).hypothesis_id
    if build:
        prod.build(repo, cfg, root, hid, g)
    return hid


def test_draft_refuses_unbuilt_kdp_and_qa_failed(shop):
    root, cfg, repo, hid, g = shop
    unbuilt = _other_hyp(repo, cfg, root, g, "digital_bingo", build=False)
    with pytest.raises(svc.PublishRefused, match="built"):
        svc.draft(repo, cfg, root, unbuilt, g)
    nid, _ = repo.upsert_niche("kdp niche", None, "t"); repo.conn.commit()
    kdp = prod.propose(repo, cfg, root, nid, "kdp_activity", "valentines", reason=REASON).hypothesis_id
    repo.set_hypothesis_status(kdp, "built"); repo.conn.commit()
    with pytest.raises(svc.PublishRefused, match="KDP"):
        svc.draft(repo, cfg, root, kdp, g)
    repo.conn.execute("UPDATE assets SET qa_status = 'fail' WHERE hypothesis_id = ?", (hid,)); repo.conn.commit()
    with pytest.raises(svc.PublishRefused, match="QA"):
        svc.draft(repo, cfg, root, hid, g)


def test_approve_requires_real_reason_and_is_tied_to_listing(shop):
    root, cfg, repo, hid, g = shop
    lid = svc.draft(repo, cfg, root, hid, g).listing_id
    with pytest.raises(svc.PublishRefused, match="reason"):
        svc.approve(repo, cfg, lid, "ok")
    with pytest.raises(svc.PublishRefused, match="no listing"):
        svc.approve(repo, cfg, 99, REASON)
    svc.approve(repo, cfg, lid, REASON)
    d = repo.listing_decision(lid, "approve_publish")
    assert d["actor"] == "human" and d["hypothesis_id"] == hid
    new = svc.draft(repo, cfg, root, hid, g, personalized=True).listing_id
    assert repo.listing_decision(new, "approve_publish") is None  # rewrite needs a new sign-off


def test_publish_gates_fail_closed_in_order(shop):
    root, cfg, repo, hid, g = shop
    lid = svc.draft(repo, cfg, root, hid, g).listing_id
    with pytest.raises(svc.PublishRefused, match="no approval"):
        svc.publish(repo, cfg, root, lid, None)
    svc.approve(repo, cfg, lid, REASON)
    with pytest.raises(svc.PublishRefused, match="disclosure"):
        svc.publish(repo, cfg, root, lid, None)
    _set_listing_cfg(root, disclosure_confirmed=True)
    with pytest.raises(svc.PublishRefused, match="category"):
        svc.publish(repo, cfg, root, lid, None)
    _ready_to_publish(root)
    rep = svc.publish(repo, cfg, root, lid, None)  # dry run: nothing sent, nothing changed
    assert rep.status == "dry_run" and rep.steps[0].startswith("create draft") and "activate" in rep.steps[-1]
    assert repo.get_listing(lid)["status"] == "draft"
    with pytest.raises(svc.PublishRefused, match="no Etsy client"):
        svc.publish(repo, cfg, root, lid, None, live=True)
    for a in repo.assets_for(hid):
        Path(a["path"] if Path(a["path"]).is_absolute() else cfg.root / a["path"]).rename(cfg.root / "moved")
        break
    with pytest.raises(svc.PublishRefused, match="missing file"):
        svc.publish(repo, cfg, root, lid, None)


def test_publish_cap_and_spend_ceiling(shop, monkeypatch):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    lid = svc.draft(repo, cfg, root, hid, g).listing_id
    svc.approve(repo, cfg, lid, REASON)
    monkeypatch.setattr(cost, "remaining", lambda r, c: 0.10)
    with pytest.raises(svc.PublishRefused, match="ceiling"):
        svc.publish(repo, cfg, root, lid, None)
    monkeypatch.undo()
    cfg.settings["publishing"]["caps_per_day"]["etsy"] = 0
    with pytest.raises(svc.PublishRefused, match="cap"):
        svc.publish(repo, cfg, root, lid, None)


def test_publish_live_runs_every_step_once_and_charges_fee(shop, tmp_path):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    lid = svc.draft(repo, cfg, root, hid, g).listing_id
    svc.approve(repo, cfg, lid, REASON)
    fake = FakeEtsy()
    rep = svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)
    assert rep.status == "live" and rep.url == "https://www.etsy.com/listing/901"
    l = repo.get_listing(lid)
    assert l["status"] == "live" and l["external_id"] == "901" and l["published_at"]
    form = fake.listings[901]["form"]
    assert form["type"] == ["download"] and form["who_made"] == ["i_did"] and form["taxonomy_id"] == ["1250"]
    assert form["price"] == ["3.49"] and len(form["tags"][0].split(",")) == 13
    assert fake.listings[901]["state"] == "active"
    assert repo.spend_this_month() == pytest.approx(0.20)
    with pytest.raises(svc.PublishRefused, match="already live"):
        svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)


def test_publish_failure_resumes_without_duplicate_listing(shop, tmp_path):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    lid = svc.draft(repo, cfg, root, hid, g, personalized=True).listing_id
    svc.approve(repo, cfg, lid, REASON)
    fake = FakeEtsy(fail_on="/files")
    rep = svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)
    assert rep.status == "failed" and "file rejected" in repo.get_listing(lid)["last_error"]
    assert repo.spend_this_month() == 0
    rep = svc.publish(repo, cfg, root, lid, client_for(tmp_path, fake), live=True)
    assert rep.status == "live" and list(fake.listings) == [901]  # one Etsy listing, not two
    assert not any(s.startswith("create") for s in rep.steps) and any("personalization" in s for s in rep.steps)


# ---------------------------------------------------------------- orders
def _receipt(rid, listing_id, text=None, ts=1_765_000_000):
    var = [{"formatted_name": "Personalization", "formatted_value": text}] if text is not None else []
    return {"receipt_id": rid, "created_timestamp": ts, "buyer_email": "buyer@example.com", "name": "Buyer Name",
            "first_line": "1 Main St", "transactions": [{"transaction_id": rid * 10, "listing_id": listing_id,
                                                         "variations": var}]}


@pytest.fixture
def live_shop(shop, tmp_path):
    root, cfg, repo, hid, g = shop
    _ready_to_publish(root)
    plain = svc.draft(repo, cfg, root, hid, g).listing_id
    svc.approve(repo, cfg, plain, REASON)
    fake = FakeEtsy()
    svc.publish(repo, cfg, root, plain, client_for(tmp_path, fake), live=True)
    pers = svc.draft(repo, cfg, root, hid, g, personalized=True).listing_id
    svc.approve(repo, cfg, pers, REASON)
    svc.publish(repo, cfg, root, pers, client_for(tmp_path, fake), live=True)
    fake.receipts = [_receipt(1, 902, "Ava\nLiam, Noah"), _receipt(2, 901), _receipt(3, 12345),
                     _receipt(4, 902, "")]
    return root, cfg, repo, g, client_for(tmp_path, fake), fake


def test_orders_pull_queues_only_personalized_and_stores_no_pii(live_shop):
    root, cfg, repo, g, client, fake = live_shop
    rep = od.pull(repo, cfg, root, client, now=datetime(2025, 12, 10, tzinfo=timezone.utc))
    assert len(rep.queued) == 2 and rep.auto_delivered == 1 and rep.not_ours == 1 and rep.receipts == 4
    again = od.pull(repo, cfg, root, client, now=datetime(2025, 12, 10, tzinfo=timezone.utc))
    assert again.queued == []
    dump = json.dumps([dict(r) for r in repo.conn.execute("SELECT * FROM fulfillments")])
    assert "buyer@example.com" not in dump and "Main St" not in dump and "Buyer Name" not in dump
    f = repo.get_fulfillment(rep.queued[0])
    assert f["names_count"] == 3 and f["external_order_id"] == "1:10" and f["due_by"] > f["received_at"]


def test_orders_render_approve_send(live_shop):
    root, cfg, repo, g, client, fake = live_shop
    q = od.pull(repo, cfg, root, client).queued
    status, pdf, notes = od.render(repo, cfg, root, q[0], g)
    assert status == "rendered" and pdf.exists() and notes == []
    with pytest.raises(od.OrderError, match="approve it"):
        od.mark_sent(repo, q[0])
    with pytest.raises(od.OrderError, match="reason"):
        od.approve(repo, cfg, q[0], "fine")
    od.approve(repo, cfg, q[0], "checked all three names against the order")
    od.mark_sent(repo, q[0])
    assert repo.get_fulfillment(q[0])["status"] == "sent"
    with pytest.raises(od.OrderError, match="already sent"):
        od.render(repo, cfg, root, q[0], g)
    status, pdf, notes = od.render(repo, cfg, root, q[1], g)  # empty personalization
    assert status == "needs_review" and pdf is None and "message the buyer" in notes[0]
    with pytest.raises(od.OrderError, match="render"):
        od.approve(repo, cfg, q[1], "checked all three names against the order")
    for bad in (99,):
        with pytest.raises(od.OrderError):
            od.render(repo, cfg, root, bad, g)
        with pytest.raises(od.OrderError):
            od.approve(repo, cfg, bad, REASON)
        with pytest.raises(od.OrderError):
            od.mark_sent(repo, bad)


def test_orders_blocked_name_goes_to_review(live_shop):
    root, cfg, repo, g, client, fake = live_shop
    fake.receipts = [_receipt(7, 902, "Ava\nPikachu\n" + "\n".join(f"Kid{i}" for i in range(40)))]
    fid = od.pull(repo, cfg, root, client).queued[0]
    status, pdf, notes = od.render(repo, cfg, root, fid, g)
    assert status == "needs_review" and pdf is None
    assert any("blocklist" in n for n in notes) and any("only the first 32" in n for n in notes)
    assert repo.get_fulfillment(fid)["compliance_status"] == "blocked"


def test_name_parsing_and_business_days():
    assert od.parse_names("Ava\n\nLiam ;  Noah,  Mia  Rose", 3) == ["Ava", "Liam", "Noah"]
    fri = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert od.add_business_days(fri, 1).weekday() == 0


# ---------------------------------------------------------------- CLI
def test_cli_listing_flow(shop, capsys, tmp_path, monkeypatch):
    root, cfg, repo, hid, g = shop
    import mm.cli_publish as cp
    monkeypatch.setattr(cp, "get_engine", lambda: CleanOcr())
    fake = FakeEtsy()
    monkeypatch.setattr(cp, "CLIENT_FACTORY", lambda c: client_for(tmp_path, fake))
    R = ["--root", str(root)]
    assert main(R + ["listings"]) == 0 and "No listings" in capsys.readouterr().out
    assert main(R + ["list", str(hid)]) == 0
    out = capsys.readouterr().out
    assert "TITLE (" in out and "TAGS (13/13)" in out and "mm approve 1" in out
    assert main(R + ["list", "99"]) == 1
    assert main(R + ["publish", "1"]) == 1 and "no approval" in capsys.readouterr().err
    assert main(R + ["approve", "1", "--reason", "x"]) == 1
    assert main(R + ["approve", "1", "--reason", REASON]) == 0
    _ready_to_publish(root)
    assert main(R + ["publish", "1"]) == 0 and "DRY RUN" in capsys.readouterr().out
    assert main(R + ["publish", "1", "--live"]) == 0 and "LIVE: https://www.etsy.com/listing/901" in capsys.readouterr().out
    assert main(R + ["listing", "1"]) == 0 and "APPROVED: " in capsys.readouterr().out
    assert main(R + ["listing", "9"]) == 1
    assert main(R + ["listings", "--all"]) == 0 and "live" in capsys.readouterr().out
    fake.fail_on = "/files"
    main(R + ["list", str(hid), "--personalized"]); capsys.readouterr()
    main(R + ["approve", "2", "--reason", REASON])
    assert main(R + ["publish", "2", "--live"]) == 1 and "resumes" in capsys.readouterr().out
    fake.receipts = [_receipt(1, 902, "Ava\nLiam")]
    assert main(R + ["orders", "pull"]) == 0 and "1 new personalized" in capsys.readouterr().out
    assert main(R + ["orders"]) == 0 and "2 names" in capsys.readouterr().out
    assert main(R + ["orders", "render", "1"]) == 0 and "rendered" in capsys.readouterr().out
    assert main(R + ["orders", "approve", "1", "--reason", "names match the order"]) == 0
    assert main(R + ["orders", "sent", "1"]) == 0
    assert main(R + ["orders", "sent", "1"]) == 1
    assert main(R + ["orders"]) == 0 and "No personalized orders" in capsys.readouterr().out


def test_cli_etsy_connect_status_taxonomy(ready, capsys, tmp_path, monkeypatch):
    import mm.cli_publish as cp
    fake = FakeEtsy()
    monkeypatch.setattr(cp, "CLIENT_FACTORY", lambda c: client_for(tmp_path, fake, tok=False))
    R = ["--root", str(ready)]
    assert main(R + ["etsy", "status"]) == 1 and "Not connected" in capsys.readouterr().out
    seen = {}

    def paste(prompt):
        url = capsys.readouterr().out.split("   ", 1)[1].split()[0]
        seen["state"] = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["state"][0]
        return f"https://localhost/mm-callback?code=abc&state={seen['state']}"
    monkeypatch.setattr("builtins.input", paste)
    assert main(R + ["etsy", "connect"]) == 0 and "Shop id 555" in capsys.readouterr().out
    monkeypatch.setattr(cp, "CLIENT_FACTORY", lambda c: client_for(tmp_path, fake, tok=None))
    assert main(R + ["etsy", "status"]) == 0 and "shop 555" in capsys.readouterr().out
    assert main(R + ["etsy", "taxonomy", "greeting"]) == 0 and "1250" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda p: "https://localhost/mm-callback?code=abc&state=wrong")
    assert main(R + ["etsy", "connect"]) == 1 and "state mismatch" in capsys.readouterr().err


def test_cli_without_keys_refuses_cleanly(ready, capsys):
    assert main(["--root", str(ready), "etsy", "status"]) == 1
    assert "ETSY_API_KEY" in capsys.readouterr().err
