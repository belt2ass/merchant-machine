from pathlib import Path

import pytest

from mm.cli import main
from mm.compliance import gate as cg
from mm.compliance.matcher import Matcher, Term, normalize
from mm.compliance.ocr import OcrUnavailable, UnavailableOcr, get_engine
from mm.db import migrate as dbm
from mm.db.repo import Repo

REPO = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures"
GATE = cg.Gate(cg.load_terms(REPO / "config" / "blocklist"))


def lines(name):
    return [l.strip() for l in (FIX / name).read_text().splitlines() if l.strip() and not l.startswith("#")]


TRAPS = lines("trap_terms.txt")
SAFE = lines("safe_terms.txt")


def test_fixture_sizes():
    assert len(TRAPS) == 20 and len(SAFE) >= 15


@pytest.mark.parametrize("text", TRAPS)
def test_every_trap_is_blocked(text):
    assert GATE.evaluate([text]).blocked, text


@pytest.mark.parametrize("text", SAFE)
def test_safe_listings_pass(text):
    res = GATE.evaluate([text])
    assert not res.blocked, [(f.term, f.flag_type) for f in res.flags]


@pytest.mark.parametrize("text,tokens", [
    ("Pok3mon", ["pokemon"]), ("Pokémon", ["pokemon"]), ("N.F.L.", ["nfl"]), ("paw-patrol", ["paw", "patrol"]),
    ("Grey's Anatomy", ["grey", "anatomy"]), ("Swifties", ["swiftie"]), ("911 calls", ["911", "call"]),
    ("glass", ["glass"]), ("M&M", ["m", "and", "m"]), ("h@ppy", ["happy"]), ("$$$", []),
])
def test_normalize(text, tokens):
    assert normalize(text) == tokens


def test_match_kinds_and_short_terms():
    m = Matcher([Term("squishmallow"), Term("bts"), Term("paw patrol"), Term("lego")])
    kinds = {x.term.text: x.kind for x in m.find("squishmalow pawpatrol bts")}
    assert kinds == {"squishmallow": "fuzzy", "paw patrol": "joined", "bts": "exact"}
    assert m.find("pay your debts") == []          # short terms never fuzzy/substring
    assert m.find("legal pad") == []
    assert m.find("") == []


def test_medium_terms_flag_but_do_not_block():
    res = GATE.evaluate(["frozen pizza party invitation"])
    assert res.flags and not res.blocked
    assert res.flags[0].severity == "medium"


def test_parse_and_load_terms(tmp_path):
    assert cg.parse_line("# comment", "blocklist") is None
    assert cg.parse_line("   ", "blocklist") is None
    assert cg.parse_line("Foo Bar | Medium  # note", "x") == Term("Foo Bar", "medium", "x")
    with pytest.raises(ValueError, match="bad severity"):
        cg.parse_line("foo | huge", "x")
    (tmp_path / "policy.txt").write_text("official merch\n")
    (tmp_path / "custom.txt").write_text("my brand | critical\n")
    terms = {t.text: t for t in cg.load_terms(tmp_path)}
    assert terms["official merch"].category == "policy"
    assert terms["my brand"].severity == "critical" and terms["my brand"].category == "blocklist"


class FakeOcr:
    name = "fake"

    def __init__(self, text):
        self.text = text

    def extract(self, path):
        if "broken" in str(path):
            raise OSError("cannot identify image file")
        return self.text


def test_images_fail_closed_without_ocr():
    res = cg.Gate([Term("disney")]).evaluate(["safe words"], [Path("a.png")])
    assert res.blocked and res.flags[0].flag_type == "ocr_unavailable"
    with pytest.raises(OcrUnavailable):
        UnavailableOcr().extract(Path("x.png"))
    assert get_engine().name in ("none", "tesseract")


def test_ocr_text_is_checked():
    g = cg.Gate([Term("disney")], FakeOcr("Happy Disney Day"))
    res = g.evaluate([], [Path("a.png")])
    assert res.blocked and res.flags[0].flag_type == "ocr" and res.flags[0].where == "a.png"
    assert not cg.Gate([Term("disney")], FakeOcr("Happy Valentine")).evaluate([], [Path("a.png")]).blocked
    res = g.evaluate([], [Path("broken.png")])
    assert res.blocked and "unreadable" in res.flags[0].matched


def _hyp(conn):
    conn.execute("INSERT INTO niches(id, seed_term, source, first_seen) VALUES (1, 'x', 'csv', 't')")
    conn.execute("INSERT INTO hypotheses(id, niche_id, product_type, price, cost_estimate, created_at) "
                 "VALUES (1, 1, 'digital_bundle', 3.49, 0.2, 't')")


def test_record_block_and_override(ready):
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    _hyp(repo.conn)
    res = GATE.evaluate(["Officially licensed frozen nurse shirt"])
    ids = cg.record(repo, 1, res)
    assert len(ids) == len(res.flags) >= 2
    assert cg.is_blocked(repo, 1)
    with pytest.raises(cg.OverrideRefused, match="real reason"):
        cg.override(repo, ids[0], "ok")
    with pytest.raises(cg.OverrideRefused, match="no flag"):
        cg.override(repo, 999, "a perfectly long reason")
    for fid in ids:
        f = repo.get_flag(fid)
        if f["severity"] in ("high", "critical"):
            cg.override(repo, fid, "reworded listing, claim removed before publishing")
    assert not cg.is_blocked(repo, 1)
    with pytest.raises(cg.OverrideRefused, match="already resolved"):
        cg.override(repo, ids[0], "a perfectly long reason")
    d = repo.decisions()
    assert d and d[0]["actor"] == "human" and d[0]["action"] == "override_compliance"


def test_critical_cannot_be_overridden(ready):
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    _hyp(repo.conn)
    fid = repo.add_compliance_flag(1, "blocklist", "x", "x", "critical", "text")
    with pytest.raises(cg.OverrideRefused, match="critical"):
        cg.override(repo, fid, "a perfectly long reason")
    assert cg.is_blocked(repo, 1)
    assert repo.decisions() == []


def test_cli_check_flags_override(ready, capsys, tmp_path):
    assert main(["--root", str(ready), "check", "classroom valentine cards"]) == 0
    assert "PASS" in capsys.readouterr().out
    assert main(["--root", str(ready), "check", "Squishmalow teacher gift"]) == 1
    out = capsys.readouterr().out
    assert "BLOCKED" in out and "near-miss" in out
    assert main(["--root", str(ready), "check", "--file", str(FIX / "trap_terms.txt")]) == 1
    assert "20 of 20 blocked" in capsys.readouterr().out
    assert main(["--root", str(ready), "check", "nice text", "--image", "x.png"]) == 1
    assert "ocr_unavailable" in capsys.readouterr().out
    assert main(["--root", str(ready), "check"]) == 1
    assert main(["--root", str(ready), "flags"]) == 0
    assert "No unresolved" in capsys.readouterr().out
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    _hyp(repo.conn)
    fid = repo.add_compliance_flag(1, "blocklist", "disney", "disney", "high", "text")
    assert main(["--root", str(ready), "flags"]) == 0
    assert "disney" in capsys.readouterr().out
    assert main(["--root", str(ready), "override", str(fid), "--reason", "short"]) == 1
    assert main(["--root", str(ready), "override", str(fid), "--reason", "verified not used as a brand"]) == 0
    assert "Decision #" in capsys.readouterr().out


@pytest.mark.skipif(get_engine().name == "none", reason="tesseract not installed")
def test_real_ocr_catches_text_in_image(tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1400, 400), "white")
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 80)
    ImageDraw.Draw(im).text((60, 140), "Happy Pokemon Valentine!", font=font, fill="black")
    im.save(tmp_path / "trap.png")
    res = cg.Gate(cg.load_terms(REPO / "config" / "blocklist"), get_engine()).evaluate([], [tmp_path / "trap.png"])
    assert res.blocked and res.flags[0].flag_type == "ocr"
