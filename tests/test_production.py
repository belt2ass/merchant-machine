"""M4: drawing, pages, QA, providers, prompt library, products, propose/build pipeline."""
import json
from pathlib import Path

import pytest
import yaml
from PIL import Image, ImageDraw

from mm import config
from mm.cli import main
from mm.compliance import gate as cg
from mm.db import migrate as dbm
from mm.db.repo import Repo
from mm.production import build as prod
from mm.production import draw, pages as pg, products, prompts, qa
from mm.production.providers.base import GenParams, ProviderError
from mm.production.providers.procedural import ProceduralProvider

REPO = Path(__file__).resolve().parents[1]
THEMES = sorted(p.stem for p in (REPO / "config" / "themes").glob("*.yaml"))


def theme(key="valentines"):
    return pg.Theme.from_dict(key, yaml.safe_load((REPO / "config" / "themes" / f"{key}.yaml").read_text()))


# ---------- drawing ----------
@pytest.mark.parametrize("name", sorted(draw.MOTIFS))
@pytest.mark.parametrize("color", [True, False])
def test_every_motif_draws_inside_its_box(name, color):
    img = Image.new("RGB", (600, 600), "white")
    draw.draw_motif(name, ImageDraw.Draw(img), (100, 100, 500, 500), color, theme().palette)
    bbox = Image.eval(img.convert("L"), lambda p: 255 - p).getbbox()
    assert bbox is not None, "motif drew nothing"
    assert bbox[0] >= 80 and bbox[1] >= 80 and bbox[2] <= 520 and bbox[3] <= 520, bbox


def test_unknown_motif_raises():
    with pytest.raises(KeyError):
        draw.draw_motif("dragon", ImageDraw.Draw(Image.new("RGB", (10, 10))), (0, 0, 9, 9), True, {})


def test_readable_reaches_contrast_ratio():
    assert draw.contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21, rel=0.01)
    pastel = (200, 170, 230)
    assert draw.contrast(pastel, (255, 255, 255)) < 4.5 <= draw.contrast(draw.readable(pastel), (255, 255, 255))
    assert draw.readable((20, 20, 20)) == (20, 20, 20)


def test_fit_text_shrinks_to_width():
    d = ImageDraw.Draw(Image.new("RGB", (100, 100)))
    f = draw.fit_text(d, "A fairly long headline for the page", 400, 200)
    assert d.textlength("A fairly long headline for the page", font=f) <= 400


# ---------- themes and pages ----------
@pytest.mark.parametrize("key", THEMES)
def test_every_theme_has_enough_words_for_every_level(key):
    t = theme(key)
    for level, (_, n, _) in pg.LEVELS.items():
        assert len(pg.pick_words(t, level, 1)) == n
    assert len(t.bingo_words) >= 24 and len(t.cards) >= 4


@pytest.mark.parametrize("key", THEMES)
def test_every_theme_passes_compliance(key):
    g = cg.Gate(cg.load_terms(REPO / "config" / "blocklist"))
    assert not g.evaluate(theme(key).all_text()).blocked


def test_word_search_places_every_word_and_no_bad_words():
    t = theme()
    words = pg.pick_words(t, "hard", 5)
    n, _, dirs = pg.LEVELS["hard"]
    grid, placed = pg.build_grid(n, words, dirs, 5)
    assert {w[0] for w in placed} == set(words)
    assert not pg.has_bad_word(grid, words)


def test_bad_word_filter_ignores_words_inside_puzzle_words():
    assert not pg.has_bad_word([list("GRATITUDE")], ["GRATITUDE"])
    assert pg.has_bad_word([list("XXDAMNXX")], [])


def test_card_page_with_names_and_bingo_unique_cards():
    t = theme()
    assert pg.card_page(t, True, ["Ava", "Liam", "Noah", "Mia"]).size == (pg.PAGE_W, pg.PAGE_H)
    cards = pg.bingo_pages(t, n_cards=6)
    assert len(cards) >= 3
    hs = [qa.dhash(c) for c in cards]
    assert len(set(hs)) == len(hs)


# ---------- QA ----------
def blank_page():
    return Image.new("RGB", (pg.PAGE_W, pg.PAGE_H), "white")


def test_qa_catches_wrong_size_edge_ink_color_and_duplicates():
    good = pg.word_search_page(theme(), "easy", pg.pick_words(theme(), "easy", 1), 1).convert("L")
    assert qa.check_pages([good], ["p1"], kind="bw").passed
    small = Image.new("L", (100, 100), 255)
    assert not qa.check_pages([small], ["s"]).checks["size"]
    edge = blank_page(); ImageDraw.Draw(edge).rectangle((0, 0, 30, 30), fill="black")
    assert not qa.check_pages([edge], ["e"]).checks["edge_clear"]
    red = blank_page(); ImageDraw.Draw(red).rectangle((500, 500, 900, 900), fill=(255, 0, 0))
    assert not qa.check_pages([red], ["r"], kind="bw").checks["bw_pure"]
    gray = blank_page(); ImageDraw.Draw(gray).rectangle((200, 200, 2350, 3100), fill=(128, 128, 128))
    assert not qa.check_pages([gray], ["g"], kind="bw").checks["gray_noise"]
    dup = qa.check_pages([good, good.copy()], ["a", "b"])
    assert not dup.checks["duplicates"] and "a ≈ b" in dup.detail["duplicates"]
    assert qa.check_pages([good, good.copy()], ["a", "b"], exempt_pairs={frozenset((0, 1))}).passed
    assert not qa.check_pages([], []).passed


def test_dhash_separates_puzzle_from_its_answer_key():
    t = theme(); w = pg.pick_words(t, "medium", 3)
    a = pg.word_search_page(t, "medium", w, 3)
    b = pg.word_search_page(t, "medium", w, 3, answer=True)
    assert qa.hamming(qa.dhash(a), qa.dhash(b)) > 12
    assert qa.hamming(qa.dhash(a), qa.dhash(a.copy())) == 0


def test_listing_image_checks(tmp_path):
    flat = Image.new("RGB", (2400, 2400), "white")
    r = qa.check_listing_image(flat)
    assert r.checks["listing_size"] and not r.checks["thumbnail_legible"]
    assert not qa.check_listing_image(Image.new("RGB", (800, 800))).checks["listing_size"]
    f = tmp_path / "x.bin"; f.write_bytes(b"0" * 2_000_000)
    assert not qa.check_file(f, 1).passed and qa.check_file(f, 5).passed


# ---------- providers and prompt library ----------
def test_procedural_provider(tmp_path):
    p = ProceduralProvider()
    assert p.estimate_cost(GenParams()) == 0.0
    img = p.generate("shamrock", GenParams(), tmp_path / "s.png")
    assert img.path.exists() and img.cost_usd == 0.0 and "owned" in img.license
    with pytest.raises(ProviderError):
        p.generate("mickey", GenParams(), tmp_path / "m.png")


def test_style_library_lints_clean_and_renders():
    lib = prompts.load_library(REPO / "config" / "styles.yaml")
    assert prompts.lint_library(REPO / "config" / "styles.yaml") == []
    styles, templates, _ = lib
    out = prompts.render(next(iter(templates)), next(iter(styles)), "a happy apple", lib)
    assert "a happy apple" in out and "{" not in out


def test_prompt_lint_fails_on_banned_words_and_missing_slots():
    _, _, lint_cfg = prompts.load_library(REPO / "config" / "styles.yaml")
    banned = lint_cfg["banned_words"][0]
    probs = prompts.lint_template(f"cute {banned} style drawing of something", lint_cfg)
    assert any("banned" in p for p in probs)
    assert any("missing" in p or "slot" in p for p in probs)
    lib = prompts.load_library(REPO / "config" / "styles.yaml")
    with pytest.raises(prompts.PromptError):
        prompts.render(next(iter(lib[1])), next(iter(lib[0])), f"in the style of {banned}", lib)
    with pytest.raises(prompts.PromptError):
        prompts.render("nope", next(iter(lib[0])), "x", lib)
    with pytest.raises(prompts.PromptError):
        prompts.render(next(iter(lib[1])), "nope", "x", lib)


def test_prompt_lint_fails_on_bad_library(tmp_path):
    p = tmp_path / "styles.yaml"
    data = yaml.safe_load((REPO / "config" / "styles.yaml").read_text())
    k = next(iter(data["templates"]))
    data["templates"][k] = "drawing of {subject} like " + data["lint"]["banned_words"][0]
    p.write_text(yaml.safe_dump(data))
    assert prompts.lint_library(p)


# ---------- products ----------
def test_spine_width():
    assert products.spine_width_in(100) == pytest.approx(0.2252)


@pytest.mark.parametrize("key", THEMES)
@pytest.mark.parametrize("kind", ["digital_cards", "digital_word_search", "digital_bingo"])
def test_digital_products_build_and_pass_qa(tmp_path, kind, key):
    r = products.PRODUCTS[kind](theme(key), tmp_path)
    assert r.qa.passed, r.qa.detail
    assert any(f.suffix == ".pdf" for f in r.files) and any(f.suffix == ".jpg" for f in r.files)
    assert r.texts and r.ocr_images


def test_kdp_book_meets_specs(tmp_path):
    r = products.build_kdp_activity(theme("nurses_week"), tmp_path, author="Test Author")
    assert r.qa.passed, r.qa.detail
    assert r.page_count >= 24 and r.page_count % 2 == 0
    meta = json.loads((tmp_path / "upload" / "metadata.json").read_text())
    assert meta["pages"] == r.page_count
    with Image.open(tmp_path / "upload" / "cover_preview.jpg") as c:
        assert abs(c.size[0] / c.size[1] - (8.5 + 0.125) / (11 + 0.25)) < 0.01  # front panel preview
    assert r.qa.checks["cover_size"]  # full wrap (back + spine + front + bleed) checked by QA
    check = (tmp_path / "upload" / "CHECKLIST.md").read_text()
    assert "AI" in check and "upload" in check.lower()


# ---------- propose / build pipeline ----------
@pytest.fixture
def env(ready):
    cfg = config.load(ready)
    repo = Repo(dbm.connect(cfg.path("db")))
    nid, _ = repo.upsert_niche("classroom valentines printable", None, "test")
    repo.conn.commit()
    yield ready, cfg, repo, nid
    repo.conn.close()


class CleanOcr:
    """Stand-in OCR that reads nothing bad: lets builds pass where tesseract isn't installed."""
    name = "fake"

    def extract(self, path):
        return "Happy Valentine's Day"


def gate(root):
    return cg.Gate(cg.load_terms(root / "config" / "blocklist"), CleanOcr())


REASON = "window is open and this is a pipeline test"


def test_propose_refuses_unscored_without_reason_and_records_reason(env):
    root, cfg, repo, nid = env
    with pytest.raises(prod.ProposalRefused, match="unscored"):
        prod.propose(repo, cfg, root, nid, "digital_bingo", "valentines")
    with pytest.raises(prod.ProposalRefused):
        prod.propose(repo, cfg, root, nid, "digital_bingo", "valentines", reason="because")
    p = prod.propose(repo, cfg, root, nid, "digital_bingo", "valentines", reason=REASON)
    assert p.status == "approved_build"
    d = repo.decisions()
    assert d[-1]["action"] == "approve_build" and d[-1]["actor"] == "human" and d[-1]["hypothesis_id"] == p.hypothesis_id


def test_propose_refusals(env):
    root, cfg, repo, nid = env
    with pytest.raises(prod.ProposalRefused, match="unknown product"):
        prod.propose(repo, cfg, root, nid, "hoodie", "valentines", reason=REASON)
    with pytest.raises(prod.ProposalRefused, match="no niche"):
        prod.propose(repo, cfg, root, 999, "digital_bingo", "valentines", reason=REASON)
    with pytest.raises(prod.ProposalRefused, match="no theme"):
        prod.propose(repo, cfg, root, nid, "digital_bingo", "halloween", reason=REASON)
    with pytest.raises(prod.ProposalRefused, match="margin"):
        prod.propose(repo, cfg, root, nid, "kdp_activity", "valentines", price=3.99, reason=REASON)
    assert repo.list_hypotheses() == []


def test_propose_scored_niche_needs_no_reason(env):
    root, cfg, repo, nid = env
    repo.add_score(nid, "test", 0.4, {}, [])
    repo.conn.commit()
    assert prod.propose(repo, cfg, root, nid, "digital_cards", "valentines").status == "approved_build"


def test_propose_blocks_trademark_niche(env):
    root, cfg, repo, _ = env
    nid, _ = repo.upsert_niche("pokemon valentine cards", None, "test")
    repo.conn.commit()
    p = prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON)
    assert p.status == "blocked" and any(f.blocks for f in p.flags)
    with pytest.raises(prod.BuildRefused, match="blocked"):
        prod.build(repo, cfg, root, p.hypothesis_id, gate(root))


def test_build_records_assets_and_rebuild_supersedes(env):
    root, cfg, repo, nid = env
    hid = prod.propose(repo, cfg, root, nid, "digital_word_search", "valentines", reason=REASON).hypothesis_id
    g = gate(root)
    b = prod.build(repo, cfg, root, hid, g)
    assert b.status == "built", b.flags and b.out_dir == cfg.path("out") / f"h{hid}"
    assets = repo.assets_for(hid)
    assert {a["kind"] for a in assets} >= {"bundle_pdf", "listing_image"}
    assert all(a["phash"] for a in assets if a["kind"] == "listing_image")
    assert all(a["provider"] == "procedural" and a["qa_status"] == "pass" for a in assets)
    prod.build(repo, cfg, root, hid, g)
    assert len(repo.assets_for(hid)) == len(assets)
    assert len(repo.assets_for(hid, active_only=False)) == 2 * len(assets)  # soft-retired, never deleted


def test_build_refuses_bad_customer_names_and_unknown(env):
    root, cfg, repo, nid = env
    hid = prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON).hypothesis_id
    g = gate(root)
    with pytest.raises(prod.BuildRefused, match="customer names"):
        prod.build(repo, cfg, root, hid, g, names=["Ava", "Pikachu"])
    with pytest.raises(prod.BuildRefused, match="no hypothesis"):
        prod.build(repo, cfg, root, 999, g)


def test_build_marks_blocked_when_output_text_trips_gate(env, monkeypatch):
    root, cfg, repo, nid = env
    hid = prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON).hypothesis_id
    real = products.PRODUCTS["digital_cards"]

    def sneaky(t, out, **kw):
        r = real(t, out, **kw); r.texts.append("Happy Pokemon Day"); return r
    monkeypatch.setitem(prod.PRODUCTS, "digital_cards", sneaky)
    b = prod.build(repo, cfg, root, hid, gate(root))
    assert b.status == "blocked" and repo.get_hypothesis(hid)["status"] == "blocked"


def test_build_marks_qa_failed(env, monkeypatch):
    root, cfg, repo, nid = env
    hid = prod.propose(repo, cfg, root, nid, "digital_cards", "valentines", reason=REASON).hypothesis_id
    real = products.PRODUCTS["digital_cards"]

    def broken(t, out, **kw):
        r = real(t, out, **kw); r.qa.add("size", False, "forced"); return r
    monkeypatch.setitem(prod.PRODUCTS, "digital_cards", broken)
    b = prod.build(repo, cfg, root, hid, gate(root))
    assert b.status == "qa_failed"
    assert all(a["qa_status"] == "fail" for a in repo.assets_for(hid))


def test_cli_propose_build_hypotheses(env, capsys, tmp_path, monkeypatch):
    root, cfg, repo, nid = env
    import mm.cli
    monkeypatch.setattr(mm.cli, "get_engine", lambda: CleanOcr())
    assert main(["--root", str(root), "hypotheses"]) == 0
    assert "No hypotheses" in capsys.readouterr().out
    assert main(["--root", str(root), "propose", str(nid), "--product", "digital_cards", "--theme", "valentines"]) == 1
    assert "refused" in capsys.readouterr().err
    assert main(["--root", str(root), "propose", str(nid), "--product", "digital_cards", "--theme", "valentines",
                 "--reason", REASON]) == 0
    assert "mm build 1" in capsys.readouterr().out
    names = tmp_path / "names.txt"; names.write_text("Ava\nLiam\n\nNoah\n")
    assert main(["--root", str(root), "build", "1", "--names", str(names)]) == 0
    out = capsys.readouterr().out
    assert "BUILT" in out and "✓ size" in out
    assert main(["--root", str(root), "build", "42"]) == 1
    assert main(["--root", str(root), "hypotheses"]) == 0
    assert "built" in capsys.readouterr().out
    bad, _ = repo.upsert_niche("disney valentine", None, "t"); repo.conn.commit()
    assert main(["--root", str(root), "propose", str(bad), "--product", "digital_cards", "--theme", "valentines",
                 "--reason", REASON]) == 1


def test_build_fails_closed_without_ocr(env):
    root, cfg, repo, nid = env
    hid = prod.propose(repo, cfg, root, nid, "digital_bingo", "valentines", reason=REASON).hypothesis_id
    b = prod.build(repo, cfg, root, hid, cg.Gate(cg.load_terms(root / "config" / "blocklist")))
    assert b.status == "blocked" and any(f.flag_type == "ocr_unavailable" for f in b.flags)
