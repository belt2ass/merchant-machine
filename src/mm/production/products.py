"""Product adapters: build(theme, out_dir, ...) -> BuildResult.

Contract:
    PRODUCTS maps a product type to its builder:
      digital_cards        8 classroom cards/page, color + color-your-own
                           (or personalized: one card per name, color)
      digital_word_search  easy/medium/hard + answer keys
      digital_bingo        30 unique cards + calling cards + instructions
      kdp_activity         KDP paperback: title, copyright, N word searches,
                           coloring pages, answer keys (B&W interior, 8.5x11,
                           no bleed, >= 24 pages, even count) + full-wrap
                           cover PDF with spine sized from the page count,
                           plus metadata.json and an upload checklist
    Every BuildResult carries the printed text (for the compliance gate), the
    images to OCR, the files written, and a QAResult. Nothing here decides
    whether to publish.

Failure modes:
    RuntimeError from page builders (theme too small) propagates; nothing
    partial is reported as passed. KDP specs below are from memory and are
    marked VERIFY in the checklist: confirm against KDP's current guide.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from . import pages as pg
from . import qa
from .draw import INK, WHITE, center_text, draw_motif, fit_text, font, heart, readable, script

ETSY_MAX_FILE_MB = 20          # VERIFY: Etsy digital file size limit
KDP_MAX_INTERIOR_MB = 650      # VERIFY
KDP_MIN_PAGES = 24
KDP_SPINE_PER_PAGE_WHITE = 0.002252   # inches per page, B&W on white paper (VERIFY)
KDP_BLEED = 0.125
KDP_SPINE_TEXT_MIN_PAGES = 79         # VERIFY


@dataclass
class BuildResult:
    product_type: str
    files: list[Path] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    ocr_images: list[Path] = field(default_factory=list)
    qa: qa.QAResult = field(default_factory=qa.QAResult)
    page_count: int = 0
    metadata: dict = field(default_factory=dict)


def save_pdf(pages: list[Image.Image], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=pg.DPI)
    return path


def listing_image(pages: list[Image.Image], title: str, sub: str, badge: str, theme: pg.Theme, path: Path) -> Path:
    W, H = 3000, 2250
    p = theme.palette
    # a tint deep enough that white pages stand out in Etsy's small search thumbnails
    bg = tuple(int(0.8 * l + 0.2 * c) for l, c in zip(p["light"], p["primary"]))
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    rnd = random.Random(len(title))
    for _ in range(40):
        heart(d, rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(50, 140),
              fill=tuple(min(255, c + 14) for c in bg), outline=None, width=0)
    shown = (pages * 3)[:3]
    for pgimg, (angle, cx) in zip(shown, [(-6, 330), (0, 1050), (6, 1770)]):
        t = pgimg.convert("RGB").copy()
        t.thumbnail((1350, 1350))
        sh = Image.new("RGBA", (t.width + 80, t.height + 80), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle([40, 40, t.width + 40, t.height + 40], fill=(60, 40, 60, 90))
        layer = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        layer.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18)), (12, 18))
        layer.paste(t, (40, 40))
        layer = layer.rotate(angle, expand=True, resample=Image.BICUBIC)
        img.paste(layer, (int(cx - layer.width / 2 + 400), 740), layer)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([120, 90, W - 120, 640], radius=60, fill=WHITE)
    ink = readable(p["primary"])  # pastel palettes still read at thumbnail size
    center_text(d, W / 2, 110, title, fit_text(d, title, W - 400, 230, script), fill=ink)
    center_text(d, W / 2, 470, sub, fit_text(d, sub, W - 400, 110))
    bf = font(80, "Bold")
    bw = d.textlength(badge, font=bf) + 120
    d.rounded_rectangle([W / 2 - bw / 2, H - 230, W / 2 + bw / 2, H - 90], radius=70, fill=ink)
    center_text(d, W / 2, H - 213, badge, bf, fill=WHITE)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, quality=92)
    return path


def _finish_digital(res: BuildResult, pages, labels, theme, out: Path, stem: str, title, sub, exempt=frozenset()):
    pdf = save_pdf(pages, out / f"{stem}.pdf")
    li = listing_image(pages, title, sub, "INSTANT DOWNLOAD", theme, out / f"{stem}_listing_1.jpg")
    res.files += [pdf, li]
    res.ocr_images.append(li)
    res.page_count = len(pages)
    res.qa.merge(qa.check_pages(pages, labels, exempt_pairs=exempt))
    res.qa.merge(qa.check_listing_image(Image.open(li)))
    res.qa.merge(qa.check_file(pdf, ETSY_MAX_FILE_MB))
    res.texts += theme.all_text() + [title, sub]
    return res


def build_cards(theme: pg.Theme, out: Path, names: list[str] | None = None, **_) -> BuildResult:
    res = BuildResult("digital_cards")
    if names:
        chunks = [names[i:i + 8] for i in range(0, len(names), 8)]
        pages = [pg.card_page(theme, True, chunk) for chunk in chunks]
        labels = [f"cards {i + 1}" for i in range(len(pages))]
        res.texts += names
        exempt = frozenset(frozenset((i, j)) for i in range(len(pages)) for j in range(len(pages)))
        res.metadata["names"] = len(names)
        return _finish_digital(res, pages, labels, theme, out, f"{theme.key}_personalized_cards",
                               f"{theme.title} Cards", "Personalized with your class list", exempt)
    pages = [pg.card_page(theme, True), pg.card_page(theme, False)]
    return _finish_digital(res, pages, ["color cards", "color-your-own cards"], theme, out,
                           f"{theme.key}_classroom_cards", f"Classroom {theme.title}",
                           "Printable cards  •  Color + Color-Your-Own")


def build_word_search(theme: pg.Theme, out: Path, seed: int = 100, **_) -> BuildResult:
    res = BuildResult("digital_word_search")
    puzzles, keys = [], []
    for i, level in enumerate(("easy", "medium", "hard")):
        words = pg.pick_words(theme, level, seed + i)
        puzzles.append(pg.word_search_page(theme, level, words, seed + i))
        keys.append(pg.word_search_page(theme, level, words, seed + i, answer=True))
    pages = puzzles + keys
    labels = [f"{l} puzzle" for l in ("easy", "medium", "hard")] + [f"{l} key" for l in ("easy", "medium", "hard")]
    exempt = frozenset(frozenset((i, i + 3)) for i in range(3))
    return _finish_digital(res, pages, labels, theme, out, f"{theme.key}_word_search",
                           f"{theme.title} Word Search", "3 levels  •  Easy, Medium, Hard  •  Answer keys", exempt)


def build_bingo(theme: pg.Theme, out: Path, seed: int = 2027, **_) -> BuildResult:
    res = BuildResult("digital_bingo")
    pages = pg.bingo_pages(theme, 30, seed)
    labels = ["instructions", "calling cards"] + [f"bingo page {i}" for i in range(1, len(pages) - 1)]
    # card pages share a layout by design; uniqueness of cards is guaranteed by construction
    exempt = frozenset(frozenset((i, j)) for i in range(2, len(pages)) for j in range(2, len(pages)))
    return _finish_digital(res, pages, labels, theme, out, f"{theme.key}_bingo", f"{theme.title} Bingo",
                           "30 unique cards  •  Calling cards  •  Instructions", exempt)


# ------------------------------------------------------------------- KDP
def spine_width_in(page_count: int) -> float:
    return round(page_count * KDP_SPINE_PER_PAGE_WHITE, 4)


def build_cover(theme: pg.Theme, title: str, subtitle: str, author: str, page_count: int,
                blurb: str) -> Image.Image:
    spine = spine_width_in(page_count)
    W = round((KDP_BLEED * 2 + 8.5 * 2 + spine) * pg.DPI)
    H = round((11 + KDP_BLEED * 2) * pg.DPI)
    p = theme.palette
    img = Image.new("RGB", (W, H), p["light"])
    d = ImageDraw.Draw(img)
    bleed = round(KDP_BLEED * pg.DPI)
    front_x0 = round((KDP_BLEED + 8.5 + spine) * pg.DPI)
    safe = round(0.375 * pg.DPI)  # keep text well inside trim
    rnd = random.Random(title)
    for _ in range(60):
        heart(d, rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(60, 160), fill=p["secondary"], outline=None, width=0)
    # front
    fx0, fx1 = front_x0 + safe, W - bleed - safe
    fcx = (fx0 + fx1) / 2
    tf = fit_text(d, title, fx1 - fx0 - 160, 260, script)
    sf = fit_text(d, subtitle, fx1 - fx0 - 200, 90)
    title_h = tf.getbbox(title)[3]
    box_bottom = bleed + safe + 90 + title_h + 30 + sf.size * 1.3 + 70
    d.rounded_rectangle([fx0, bleed + safe, fx1, box_bottom], radius=80, fill=WHITE)
    center_text(d, fcx, bleed + safe + 90, title, tf, fill=p["primary"])
    center_text(d, fcx, bleed + safe + 90 + title_h + 30, subtitle, sf)
    d.ellipse([fcx - 700, H * 0.42, fcx + 700, H * 0.42 + 1400], fill=WHITE)
    motif = theme.cards[0]["motif"] if theme.cards else "heart"
    draw_motif(motif, d, (fcx - 520, H * 0.42 + 180, fcx + 520, H * 0.42 + 1220), True, p)
    af = font(70, "Medium")
    aw = d.textlength(author, font=af)
    d.rounded_rectangle([fcx - aw / 2 - 50, H - bleed - safe - 150, fcx + aw / 2 + 50, H - bleed - safe - 20],
                        radius=60, fill=WHITE)
    center_text(d, fcx, H - bleed - safe - 130, author, af)
    # back
    bx0, bx1 = bleed + safe, round((KDP_BLEED + 8.5) * pg.DPI) - safe
    words = blurb.split()
    lines, cur = [], ""
    bf = font(58, "Regular")
    for w in words:
        if d.textlength(cur + " " + w, font=bf) > bx1 - bx0 - 160:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    lines.append(cur)
    lines = lines[:16]
    d.rounded_rectangle([bx0, bleed + safe, bx1, bleed + safe + 160 + len(lines) * 86], radius=60, fill=WHITE)
    for i, line in enumerate(lines):
        d.text((bx0 + 80, bleed + safe + 80 + i * 86), line, font=bf, fill=INK)
    # barcode area: KDP prints the barcode here; leave it blank white (2 x 1.2 in, bottom right of back)
    bc_w, bc_h = round(2 * pg.DPI), round(1.2 * pg.DPI)
    d.rectangle([bx1 - bc_w, H - bleed - safe - bc_h, bx1, H - bleed - safe], fill=WHITE)
    # spine: only colored band; text only for thick books
    sx0 = round((KDP_BLEED + 8.5) * pg.DPI)
    sx1 = sx0 + round(spine * pg.DPI)
    d.rectangle([sx0, 0, sx1, H], fill=p["primary"])
    if page_count >= KDP_SPINE_TEXT_MIN_PAGES:
        sp = Image.new("RGB", (H - 2 * bleed - 2 * safe, sx1 - sx0), p["primary"])
        sd = ImageDraw.Draw(sp)
        sfnt = fit_text(sd, title, sp.width - 100, max(20, int(sp.height * 0.6)))
        center_text(sd, sp.width / 2, (sp.height - sfnt.size) / 2, title, sfnt, fill=WHITE)
        img.paste(sp.rotate(-90, expand=True), (sx0, bleed + safe))
    return img


def build_kdp_activity(theme: pg.Theme, out: Path, n_puzzles: int = 20, author: str = "Your Shop Name",
                       year: int | None = None, seed: int = 500, **_) -> BuildResult:
    res = BuildResult("kdp_activity")
    year = year or date.today().year
    book_title = f"{theme.title} Activity Book"
    subtitle = f"{n_puzzles} Word Searches, Coloring Pages & Answer Keys"
    pages, labels, exempt = [pg.title_page(theme, book_title, subtitle, author),
                             pg.copyright_page(book_title, author, year)], ["title", "copyright"], set()
    levels = ["easy", "medium", "hard"]
    puzzle_idx = {}
    answers = []
    for i in range(n_puzzles):
        level = levels[i * 3 // n_puzzles] if n_puzzles >= 3 else "easy"
        words = pg.pick_words(theme, level, seed + i)
        puzzle_idx[i] = len(pages)
        pages.append(pg.word_search_page(theme, level, words, seed + i, number=i + 1, color=False))
        labels.append(f"puzzle {i + 1}")
        answers.append(pg.word_search_page(theme, level, words, seed + i, answer=True, number=i + 1, color=False))
    for c in theme.coloring:
        pages.append(pg.coloring_page(theme, c["motif"], c["caption"]))
        labels.append(f"coloring: {c['caption']}")
    for i, a in enumerate(answers):
        exempt.add(frozenset((puzzle_idx[i], len(pages))))
        pages.append(a)
        labels.append(f"answers {i + 1}")
    while len(pages) < KDP_MIN_PAGES or len(pages) % 2:
        pages.append(pg.blank_page("Notes"))
        labels.append(f"notes {len(pages)}")
    notes = [i for i, l in enumerate(labels) if l.startswith("notes")]
    exempt |= {frozenset((a, b)) for a in notes for b in notes}
    pages = [p.convert("L") for p in pages]   # true grayscale: B&W interiors must have no color
    interior = save_pdf(pages, out / "upload" / "interior.pdf")
    blurb = (f"A fun, screen-free {theme.title} activity book! Inside you'll find {n_puzzles} original word "
             f"search puzzles in three levels (easy, medium, and hard), coloring pages, and a full answer key. "
             f"Large 8.5 x 11 inch pages are easy to read. Great for classrooms, road trips, and quiet time.")
    cover = build_cover(theme, book_title, subtitle, author, len(pages), blurb)
    cover_pdf = out / "upload" / "cover.pdf"
    cover.save(cover_pdf, resolution=pg.DPI)
    cover_png = out / "upload" / "cover_preview.jpg"
    front = cover.crop((cover.width - round((8.5 + KDP_BLEED) * pg.DPI), 0, cover.width, cover.height))
    front.convert("RGB").save(cover_png, quality=90)
    res.files += [interior, cover_pdf, cover_png]
    res.ocr_images += [cover_png]
    res.page_count = len(pages)
    res.qa.merge(qa.check_pages(pages, labels, kind="bw", exempt_pairs=exempt))
    res.qa.merge(qa.check_file(interior, KDP_MAX_INTERIOR_MB))
    exp_w = round((KDP_BLEED * 2 + 17 + spine_width_in(len(pages))) * pg.DPI)
    res.qa.add("cover_size", cover.size == (exp_w, round(11.25 * pg.DPI)), f"cover {cover.size}, expected width {exp_w}")
    res.qa.add("kdp_page_count", len(pages) >= KDP_MIN_PAGES and len(pages) % 2 == 0, f"{len(pages)} pages")
    res.texts += theme.all_text() + [book_title, subtitle, blurb, author]
    res.metadata = {
        "title": book_title, "subtitle": subtitle, "author": author, "description": blurb,
        "trim": "8.5 x 11 in", "bleed": "no bleed (interior)", "interior": "black & white, white paper",
        "pages": len(pages), "spine_in": spine_width_in(len(pages)),
        "cover_in": f"{17 + 2 * KDP_BLEED + spine_width_in(len(pages)):.4f} x {11 + 2 * KDP_BLEED} (with bleed)",
        "ai_content": "AI-assisted (puzzles and art generated by software tools)",
        "categories_hint": ["Juvenile Nonfiction > Games & Activities > Word Games",
                            "Juvenile Nonfiction > Holidays & Celebrations"],
    }
    (out / "upload").mkdir(parents=True, exist_ok=True)
    meta = out / "upload" / "metadata.json"
    meta.write_text(json.dumps(res.metadata, indent=2))
    checklist = out / "upload" / "CHECKLIST.md"
    checklist.write_text(kdp_checklist(res.metadata))
    res.files += [meta, checklist]
    return res


def kdp_checklist(m: dict) -> str:
    return f"""# KDP upload checklist: {m['title']}

Upload at kdp.amazon.com → Create → Paperback. The machine does NOT upload for you.

## 1. Paperback details
- [ ] Title: **{m['title']}**
- [ ] Subtitle: **{m['subtitle']}**
- [ ] Author: **{m['author']}**
- [ ] Description: paste from metadata.json
- [ ] Keywords (7 slots): use the keyword list from `mm` listing writer (M5) or your research
- [ ] Categories: {', '.join(m['categories_hint'])}
- [ ] AI-generated content question: answer **Yes**, {m['ai_content']}

## 2. Paperback content
- [ ] Print options: **{m['interior']}**, trim **{m['trim']}**, **{m['bleed']}**, matte cover
- [ ] Manuscript: upload `interior.pdf` ({m['pages']} pages)
- [ ] Cover: "Upload a cover you already have" → `cover.pdf` ({m['cover_in']} in, spine {m['spine_in']} in)
- [ ] Open the **Print Previewer** and page through every page before approving

## 3. Pricing
- [ ] Set price so royalty covers printing (the previewer shows printing cost)

## VERIFY before your first upload (from memory, confirm in KDP's current help pages)
- Spine width formula ({m['spine_in']} in = pages × 0.002252 for white paper)
- Minimum page count (24) and spine-text threshold (79 pages)
- Cover bleed 0.125 in and barcode area
"""


PRODUCTS = {
    "digital_cards": build_cards,
    "digital_word_search": build_word_search,
    "digital_bingo": build_bingo,
    "kdp_activity": build_kdp_activity,
}
DEFAULT_PRICE = {"digital_cards": 3.49, "digital_word_search": 2.99, "digital_bingo": 4.49, "kdp_activity": 7.99}
PRICE_COGS = {"digital_cards": 0.0, "digital_word_search": 0.0, "digital_bingo": 0.0, "kdp_activity": 3.0}
