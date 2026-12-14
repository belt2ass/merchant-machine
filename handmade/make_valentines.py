"""Generate the first hand-off products: Valentine's classroom printables.

Outputs (US Letter, 300 DPI, print-ready PDFs + listing images) to
./valentines/. Everything is drawn with code: no copyrighted characters,
no brand names, no competitor assets. Fonts: Fredoka and Pacifico
(SIL Open Font License, which allows commercial use and embedding).

Run:  python3 make_valentines.py
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).parent
OUT = HERE / "valentines"
FONTS = HERE / "fonts"
DPI = 300
PAGE_W, PAGE_H = int(8.5 * DPI), int(11 * DPI)
MARGIN = int(0.5 * DPI)

INK = (58, 42, 58)
PINK = (242, 92, 138)
RED = (230, 57, 80)
LIGHT = (255, 214, 227)
PURPLE = (155, 107, 211)
YELLOW = (255, 201, 74)
TEAL = (60, 195, 181)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


def font(size: int, weight: str = "SemiBold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / "Fredoka-var.ttf"), size)
    f.set_variation_by_name(weight)
    return f


def script(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / "pacifico-Pacifico-Regular.ttf"), size)


# ---------------------------------------------------------------- primitives
def heart_pts(cx: float, cy: float, size: float, n: int = 120):
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * size / 32, cy - y * size / 32))
    return pts


def heart(d, cx, cy, size, fill=None, outline=INK, width=8):
    pts = heart_pts(cx, cy, size)
    d.polygon(pts, fill=fill)
    if outline and width:
        d.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def star_pts(cx, cy, r, inner=0.45, n=5, rot=-90):
    pts = []
    for i in range(n * 2):
        rr = r if i % 2 == 0 else r * inner
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts


def star(d, cx, cy, r, fill=None, outline=INK, width=6):
    pts = star_pts(cx, cy, r)
    d.polygon(pts, fill=fill)
    d.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def dashed_rect(d, box, dash=30, gap=18, fill=(170, 170, 170), width=3):
    x0, y0, x1, y1 = box
    for (ax, ay, bx, by) in [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]:
        length = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        pos = 0.0
        while pos < length:
            e = min(pos + dash, length)
            d.line([(ax + ux * pos, ay + uy * pos), (ax + ux * e, ay + uy * e)], fill=fill, width=width)
            pos += dash + gap


def fit_text(d, text, max_w, start, maker=font, min_size=20):
    size = start
    while size > min_size:
        f = maker(size)
        if d.textlength(text, font=f) <= max_w:
            return f
        size -= 2
    return maker(min_size)


def center_text(d, cx, y, text, f, fill=INK, stroke=0, stroke_fill=WHITE):
    w = d.textlength(text, font=f)
    d.text((cx - w / 2, y), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)


# ------------------------------------------------------------------ motifs
# Each motif draws into box (x0,y0,x1,y1). color=False -> line art to color in.
def motif_smiling_heart(d, box, color):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = min(x1 - x0, y1 - y0) * 0.95
    heart(d, cx, cy + s * 0.02, s, fill=PINK if color else WHITE, width=10)
    e = s * 0.06
    for dx in (-0.16, 0.16):
        d.ellipse([cx + dx * s - e / 2, cy - s * 0.12 - e / 2, cx + dx * s + e / 2, cy - s * 0.12 + e / 2], fill=INK)
    d.arc([cx - s * 0.17, cy - s * 0.14, cx + s * 0.17, cy + s * 0.12], 20, 160, fill=INK, width=9)
    for dx in (-0.27, 0.27):
        d.ellipse([cx + dx * s - e, cy - e * 0.6, cx + dx * s + e, cy + e * 0.6],
                  fill=(255, 150, 180) if color else None, outline=None if color else INK, width=4)


def motif_planet(d, box, color):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = min(x1 - x0, y1 - y0) * 0.30
    ring = [cx - r * 1.75, cy - r * 0.45, cx + r * 1.75, cy + r * 0.45]
    d.arc(ring, 180, 360, fill=INK, width=9)  # back of ring
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=PURPLE if color else WHITE, outline=INK, width=10)
    heart(d, cx, cy - r * 0.05, r * 0.9, fill=PINK if color else WHITE, width=7)
    d.arc(ring, 0, 180, fill=YELLOW if color else INK, width=16 if color else 9)
    rnd = random.Random(7)
    for _ in range(6):
        sx = rnd.uniform(x0 + 20, x1 - 20)
        sy = rnd.uniform(y0 + 10, y1 - 10)
        if abs(sx - cx) < r * 1.9 and abs(sy - cy) < r * 1.2:
            continue
        star(d, sx, sy, r * 0.17, fill=YELLOW if color else WHITE, width=5)


def motif_lollipop(d, box, color):
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    r = min(x1 - x0, y1 - y0) * 0.30
    cy = y0 + r + 10
    d.rounded_rectangle([cx - 12, cy, cx + 12, y1 - 5], radius=10, fill=WHITE, outline=INK, width=6)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=LIGHT if color else WHITE, outline=INK, width=10)
    pts = []
    for i in range(300):  # spiral
        t = i / 300 * 4 * math.pi
        rr = r * 0.92 * i / 300
        pts.append((cx + rr * math.cos(t), cy + rr * math.sin(t)))
    d.line(pts, fill=RED if color else INK, width=14 if color else 8, joint="curve")
    # bow
    for sgn in (-1, 1):
        tri = [(cx, cy + r + 18), (cx + sgn * r * 0.55, cy + r - 15), (cx + sgn * r * 0.55, cy + r + 55)]
        d.polygon(tri, fill=TEAL if color else WHITE, outline=INK, width=6)
    d.ellipse([cx - 14, cy + r + 4, cx + 14, cy + r + 32], fill=TEAL if color else WHITE, outline=INK, width=6)


def motif_rainbow(d, box, color):
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    w = (x1 - x0) * 0.68
    base = (y0 + y1) / 2 + w * 0.28
    bands = [RED, PINK, YELLOW, TEAL, PURPLE]
    bw = w * 0.07
    for i, c in enumerate(bands):
        rr = w / 2 - i * bw
        d.pieslice([cx - rr, base - rr, cx + rr, base + rr], 180, 360,
                   fill=c if color else WHITE, outline=INK, width=6)
    rr = w / 2 - len(bands) * bw
    d.pieslice([cx - rr, base - rr, cx + rr, base + rr], 180, 360, fill=WHITE, outline=INK, width=6)
    for sx in (cx - w / 2 + bw * 1.3, cx + w / 2 - bw * 1.3):  # clouds
        for dx, dy, cr in ((-45, 0, 42), (0, -20, 52), (45, 0, 42)):
            d.ellipse([sx + dx - cr, base + dy - cr, sx + dx + cr, base + dy + cr], fill=WHITE, outline=INK, width=6)
        d.rectangle([sx - 90, base + 20, sx + 90, base + 70], fill=WHITE)
        d.line([(sx - 82, base + 20), (sx + 82, base + 20)], fill=INK, width=6)
    heart(d, cx, base - rr * 0.45, rr * 0.85, fill=PINK if color else WHITE, width=7)


CARDS = [
    ("You make my", "heart smile!", motif_smiling_heart),
    ("You're out of", "this world!", motif_planet),
    ("Friends like you", "are so sweet!", motif_lollipop),
    ("So glad we're", "classmates!", motif_rainbow),
]


def draw_card(d, box, line1, line2, motif, color):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    pad = 40
    if color:
        d.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=40, fill=LIGHT)
        d.rounded_rectangle([x0 + 34, y0 + 34, x1 - 34, y1 - 34], radius=30, fill=WHITE)
    else:
        d.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=40, outline=INK, width=5)
    tx0 = x0 + w * 0.44
    tw = x1 - pad - 20 - tx0
    f1 = fit_text(d, line1, tw, 72, font)
    f2 = fit_text(d, line2, tw, 92, script)
    tcx = tx0 + tw / 2
    center_text(d, tcx, y0 + h * 0.13, line1, f1, fill=INK)
    center_text(d, tcx, y0 + h * 0.13 + f1.size * 1.15, line2, f2, fill=RED if color else INK)
    lf = font(46, "Medium")
    ly = y0 + h * 0.62
    for label in ("To:", "From:"):
        d.text((tx0, ly), label, font=lf, fill=INK)
        lx = tx0 + d.textlength(label, font=lf) + 14
        d.line([(lx, ly + 52), (x1 - pad - 20, ly + 52)], fill=INK, width=4)
        ly += 105
    motif(d, (x0 + pad + 10, y0 + pad + 20, x0 + w * 0.42, y1 - pad - 20), color)


def card_page(color: bool) -> Image.Image:
    img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
    d = ImageDraw.Draw(img)
    cw = (PAGE_W - 2 * MARGIN) / 2
    ch = (PAGE_H - 2 * MARGIN) / 4
    order = CARDS * 2
    for i, (l1, l2, m) in enumerate(order):
        col, row = i % 2, i // 2
        box = (MARGIN + col * cw, MARGIN + row * ch, MARGIN + (col + 1) * cw, MARGIN + (row + 1) * ch)
        dashed_rect(d, box)
        draw_card(d, box, l1, l2, m, color)
    f = font(30, "Regular")
    center_text(d, PAGE_W / 2, PAGE_H - MARGIN + 40, "Cut along the dashed lines.  Print on cardstock for best results.", f, fill=(140, 140, 140))
    return img


# --------------------------------------------------------- decorated pages
def border_page(title: str, subtitle: str | None = None, color=True, name_line=True) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
    d = ImageDraw.Draw(img)
    # heart border
    step = 150
    for x in range(MARGIN, PAGE_W - MARGIN + 1, step):
        for y in (MARGIN - 40, PAGE_H - MARGIN + 40):
            heart(d, x, y, 60, fill=PINK if color else WHITE, width=4)
    for y in range(MARGIN + step, PAGE_H - MARGIN, step):
        for x in (MARGIN - 40 + 20, PAGE_W - MARGIN + 40 - 20):
            heart(d, x, y, 60, fill=PINK if color else WHITE, width=4)
    tf = fit_text(d, title, PAGE_W - 4 * MARGIN, 150, script)
    center_text(d, PAGE_W / 2, MARGIN + 60, title, tf, fill=RED if color else INK)
    y = MARGIN + 60 + tf.getbbox(title)[3] + 35
    if subtitle:
        sf = font(54, "Medium")
        center_text(d, PAGE_W / 2, y, subtitle, sf, fill=INK)
        y += 100
    if name_line:
        nf = font(44, "Medium")
        d.text((MARGIN + 120, y), "Name: ______________________", font=nf, fill=INK)
        y += 70
    return img, d, y + 60


# ------------------------------------------------------------ word search
WS_WORDS = {
    "easy": (10, ["HEART", "LOVE", "HUG", "CARD", "KIND", "PINK", "RED", "FRIEND"], [(0, 1), (1, 0)]),
    "medium": (13, ["VALENTINE", "CUPID", "CANDY", "ROSES", "SWEET", "FRIENDS", "CARING",
                    "SHARE", "HEARTS", "COOKIE", "LETTER", "SMILE"], [(0, 1), (1, 0), (1, 1)]),
    "hard": (15, ["VALENTINE", "FRIENDSHIP", "KINDNESS", "CHOCOLATE", "CLASSMATE", "COMPLIMENT",
                  "GRATITUDE", "SPRINKLES", "ENVELOPE", "CUPCAKE", "BALLOON", "TEACHER",
                  "SPARKLE", "ADMIRE", "CHEERFUL"],
             [(0, 1), (1, 0), (1, 1), (0, -1), (-1, 0), (-1, 1)]),
}


BAD_WORDS = ["FUCK", "SHIT", "CUNT", "DICK", "COCK", "PISS", "SLUT", "WHORE", "RAPE", "PORN",
             "BOOB", "ANUS", "NAZI", "KKK", "FAG", "CUM", "TIT", "DAMN", "HELL", "BITCH",
             "PENIS", "PUSSY", "KILL", "DIE", "DEAD", "HATE", "GUN", "DRUG", "BUTT", "POOP"]


def has_bad_word(grid, words=()) -> bool:
    """Scan all 8 directions for words a teacher wouldn't want on a kids' worksheet."""
    n = len(grid)
    lines = ["".join(r) for r in grid] + ["".join(grid[r][c] for r in range(n)) for c in range(n)]
    for k in range(-n + 1, n):
        lines.append("".join(grid[r][r - k] for r in range(n) if 0 <= r - k < n))
        lines.append("".join(grid[r][n - 1 - r + k] for r in range(n) if 0 <= n - 1 - r + k < n))
    text = "|".join(lines + [l[::-1] for l in lines])
    # skip a bad word only if it's inside one of the puzzle's own words (TIT in GRATITUDE)
    bad = [b for b in BAD_WORDS if not any(b in w or b in w[::-1] for w in words)]
    return any(b in text for b in bad)


def build_grid(n, words, dirs, seed):
    rnd = random.Random(seed)
    for _attempt in range(500):
        grid = [[""] * n for _ in range(n)]
        placed = []
        ok = True
        for w in sorted(words, key=len, reverse=True):
            for _ in range(800):
                dr, dc = rnd.choice(dirs)
                r, c = rnd.randrange(n), rnd.randrange(n)
                er, ec = r + dr * (len(w) - 1), c + dc * (len(w) - 1)
                if not (0 <= er < n and 0 <= ec < n):
                    continue
                if all(grid[r + dr * i][c + dc * i] in ("", w[i]) for i in range(len(w))):
                    for i, ch in enumerate(w):
                        grid[r + dr * i][c + dc * i] = ch
                    placed.append((w, r, c, dr, dc))
                    break
            else:
                ok = False
                break
        if ok:
            letters = "ABCDEFGHIJKLMNOPRSTUVWY"
            for _fill in range(200):
                g2 = [[ch or rnd.choice(letters) for ch in row] for row in grid]
                if not has_bad_word(g2, words):
                    return g2, placed
            ok = False
    raise RuntimeError("could not place words")


def word_search_page(level, grid, placed, words, answer=False):
    title = "Valentine Word Search" + (" (Answer Key)" if answer else "")
    img, d, y = border_page(title, f"Level: {level.title()}", color=True)
    n = len(grid)
    gw = PAGE_W - 2 * MARGIN - 300
    cell = gw / n
    gx = (PAGE_W - gw) / 2
    gy = y + 20
    d.rounded_rectangle([gx - 25, gy - 25, gx + gw + 25, gy + gw + 25], radius=40, outline=PINK, width=8)
    lf = font(int(cell * 0.55), "SemiBold")
    if answer:
        for (w, r, c, dr, dc) in placed:
            x0 = gx + c * cell + cell / 2
            y0 = gy + r * cell + cell / 2
            x1 = gx + (c + dc * (len(w) - 1)) * cell + cell / 2
            y1 = gy + (r + dr * (len(w) - 1)) * cell + cell / 2
            d.line([(x0, y0), (x1, y1)], fill=(255, 190, 210), width=int(cell * 0.7))
            for (px, py) in ((x0, y0), (x1, y1)):
                rr = cell * 0.35
                d.ellipse([px - rr, py - rr, px + rr, py + rr], fill=(255, 190, 210))
    for r in range(n):
        for c in range(n):
            ch = grid[r][c]
            tw = d.textlength(ch, font=lf)
            d.text((gx + c * cell + (cell - tw) / 2, gy + r * cell + cell * 0.18), ch, font=lf, fill=INK)
    # word bank
    by = gy + gw + 80
    bf = font(46 if len(words) <= 12 else 42, "Medium")
    cols = 3
    colw = (PAGE_W - 2 * MARGIN - 160) / cols
    for i, w in enumerate(sorted(words)):
        cx = MARGIN + 80 + (i % cols) * colw
        cy = by + (i // cols) * 72
        heart(d, cx + 18, cy + 30, 34, fill=PINK, width=3)
        d.text((cx + 50, cy), w, font=bf, fill=INK)
    return img


# ------------------------------------------------------------------ bingo
BINGO_WORDS = ["HEART", "CUPID", "ROSE", "CANDY", "CARD", "HUG", "KISS", "SMILE", "FRIEND",
               "CUPCAKE", "BALLOON", "LETTER", "STAR", "RAINBOW", "COOKIE", "BEAR", "BOW",
               "GIFT", "PINK", "RED", "KIND", "SHARE", "LOVE", "SWEET", "LOLLIPOP", "SPARKLE",
               "TEACHER", "CLASS", "PARTY", "FLOWER"]


def bingo_card(d, box, words, seed_label):
    x0, y0, x1, y1 = box
    w = x1 - x0
    hf = script(120)
    head = "BINGO"
    cell = w / 5
    head_h = 190
    rh = (y1 - y0 - head_h - 50) / 5
    for i, ch in enumerate(head):
        cx = x0 + i * cell + cell / 2
        heart(d, cx, y0 + 85, 190, fill=[RED, PINK, PURPLE, TEAL, YELLOW][i], width=6)
        f = font(92, "Bold")
        tw = d.textlength(ch, font=f)
        d.text((cx - tw / 2, y0 + 22), ch, font=f, fill=WHITE, stroke_width=4, stroke_fill=INK)
    gy = y0 + head_h
    for r in range(5):
        for c in range(5):
            bx = [x0 + c * cell, gy + r * rh, x0 + (c + 1) * cell, gy + (r + 1) * rh]
            d.rectangle(bx, outline=INK, width=4)
            if r == 2 and c == 2:
                heart(d, (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2, rh * 0.8, fill=PINK, width=4)
                f = font(34, "Bold")
                center_text(d, (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2 - 22, "FREE", f, fill=WHITE)
                continue
            word = words[r * 5 + c - (1 if r * 5 + c > 12 else 0)]
            f = fit_text(d, word, cell - 30, 44, font)
            center_text(d, (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2 - f.size * 0.6, word, f)
    sf = font(24, "Regular")
    d.text((x1 - 120, gy + 5 * rh + 8), seed_label, font=sf, fill=(150, 150, 150))


def bingo_pages(n_cards=30):
    rnd = random.Random(2027)
    seen = set()
    cards = []
    while len(cards) < n_cards:
        ws = tuple(rnd.sample(BINGO_WORDS, 24))
        if ws not in seen:
            seen.add(ws)
            cards.append(ws)
    pages = []
    for p in range(0, n_cards, 2):
        img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
        d = ImageDraw.Draw(img)
        half = (PAGE_H - 2 * MARGIN) / 2
        for k in range(2):
            y0 = MARGIN + k * half
            box = (MARGIN + 60, y0 + 40, PAGE_W - MARGIN - 60, y0 + half - 50)
            bingo_card(d, box, cards[p + k], f"Card {p + k + 1}")
        dashed_rect(d, (MARGIN, MARGIN + half - 2, PAGE_W - MARGIN, MARGIN + half + 2), fill=(190, 190, 190))
        pages.append(img)
    # calling cards
    img, d, y = border_page("Bingo Calling Cards", "Cut apart, put in a bag, draw one at a time!", name_line=False)
    cols, rows = 5, 6
    cw = (PAGE_W - 2 * MARGIN - 120) / cols
    ch = (PAGE_H - y - MARGIN - 80) / rows
    for i, w in enumerate(BINGO_WORDS):
        c, r = i % cols, i // cols
        bx = (MARGIN + 60 + c * cw, y + r * ch, MARGIN + 60 + (c + 1) * cw, y + (r + 1) * ch)
        dashed_rect(d, bx, dash=18, gap=12)
        f = fit_text(d, w, cw - 40, 48, font)
        heart(d, (bx[0] + bx[2]) / 2, bx[1] + ch * 0.32, ch * 0.32, fill=LIGHT, width=3)
        center_text(d, (bx[0] + bx[2]) / 2, bx[1] + ch * 0.55, w, f)
    pages.insert(0, img)
    # instructions
    img, d, y = border_page("Valentine Bingo", "How to play", name_line=False)
    lines = ["1. Print one card per student (30 unique cards included).",
             "2. Cut out the calling cards and put them in a bag or bowl.",
             "3. Draw a calling card and read the word out loud.",
             "4. Players cover the matching word with a candy heart or marker.",
             "5. First to get 5 in a row (any direction) calls out BINGO!",
             "",
             "Tip: print on cardstock or laminate to reuse every year."]
    f = font(52, "Regular")
    for i, line in enumerate(lines):
        d.text((MARGIN + 140, y + 80 + i * 100), line, font=f, fill=INK)
    heart(d, PAGE_W / 2, PAGE_H - MARGIN - 500, 600, fill=LIGHT, width=8)
    star(d, PAGE_W / 2 - 330, PAGE_H - MARGIN - 650, 70, fill=YELLOW)
    star(d, PAGE_W / 2 + 330, PAGE_H - MARGIN - 650, 70, fill=YELLOW)
    pages.insert(0, img)
    return pages


# ----------------------------------------------------------- listing images
def listing_image(pages: list[Image.Image], title: str, sub: str, badge: str, path: Path):
    W, H = 3000, 2250
    img = Image.new("RGB", (W, H), (255, 232, 240))
    d = ImageDraw.Draw(img)
    rnd = random.Random(len(title))
    for _ in range(40):
        heart(d, rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(50, 140), fill=(255, 210, 225), outline=None, width=0)
    shown = pages[:3]
    th = 1350
    positions = [(-6, 330), (0, 1050), (6, 1770)] if len(shown) == 3 else [(0, W / 2)]
    for pg, (angle, cx) in zip(shown, positions):
        t = pg.copy()
        t.thumbnail((th, th))
        sh = Image.new("RGBA", (t.width + 80, t.height + 80), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle([40, 40, t.width + 40, t.height + 40], fill=(120, 40, 70, 90))
        sh = sh.filter(ImageFilter.GaussianBlur(18))
        layer = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        layer.alpha_composite(sh, (12, 18))
        layer.paste(t, (40, 40))
        layer = layer.rotate(angle, expand=True, resample=Image.BICUBIC)
        img.paste(layer, (int(cx - layer.width / 2 + 400), int(780 - 40)), layer)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([120, 90, W - 120, 640], radius=60, fill=WHITE)
    tf = fit_text(d, title, W - 400, 230, script)
    center_text(d, W / 2, 110, title, tf, fill=RED)
    sf = fit_text(d, sub, W - 400, 110, font)
    center_text(d, W / 2, 470, sub, sf, fill=INK)
    bf = font(80, "Bold")
    bw = d.textlength(badge, font=bf) + 120
    d.rounded_rectangle([W / 2 - bw / 2, H - 230, W / 2 + bw / 2, H - 90], radius=70, fill=RED)
    center_text(d, W / 2, H - 213, badge, bf, fill=WHITE)
    img.save(path, quality=92)


def save_pdf(pages, path):
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=DPI)


def main():
    OUT.mkdir(exist_ok=True)

    # A) classroom valentine cards
    cards = [card_page(color=True), card_page(color=True), card_page(color=False), card_page(color=False)]
    # page 2 of each set is the same 8 cards; keep one of each to avoid duplicate pages
    cards = [cards[0], cards[2]]
    save_pdf(cards, OUT / "A_classroom_valentine_cards.pdf")
    listing_image([cards[0], cards[1], cards[0]], "Classroom Valentines",
                  "Printable cards  •  Color + Color-Your-Own", "INSTANT DOWNLOAD",
                  OUT / "A_listing_1.jpg")

    # B) word search pack
    ws_pages, keys = [], []
    for i, (level, (n, words, dirs)) in enumerate(WS_WORDS.items()):
        grid, placed = build_grid(n, words, dirs, seed=100 + i)
        ws_pages.append(word_search_page(level, grid, placed, words))
        keys.append(word_search_page(level, grid, placed, words, answer=True))
    save_pdf(ws_pages + keys, OUT / "B_valentine_word_search.pdf")
    listing_image(ws_pages, "Valentine Word Search", "3 levels  •  Easy, Medium, Hard  •  Answer keys",
                  "PRINTABLE PDF", OUT / "B_listing_1.jpg")

    # C) bingo
    bp = bingo_pages(30)
    save_pdf(bp, OUT / "C_valentine_bingo_30_cards.pdf")
    listing_image([bp[2], bp[1], bp[3]], "Valentine Bingo", "30 unique cards  •  Calling cards  •  Instructions",
                  "CLASSROOM PARTY GAME", OUT / "C_listing_1.jpg")

    for p in sorted(OUT.iterdir()):
        print(f"{p.name:40s} {p.stat().st_size / 1024:8.0f} KB")


if __name__ == "__main__":
    main()
