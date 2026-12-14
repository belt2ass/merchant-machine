"""Page builders for printables and KDP interiors (US Letter, 300 DPI).

Contract:
    Every builder returns a PIL RGB Image of exactly PAGE_W x PAGE_H pixels
    (8.5 x 11 in at 300 DPI). Content stays inside SAFE_MARGIN (0.5 in),
    which satisfies KDP's minimum margins for books up to 150 pages.
    Builders take a Theme so one code path makes Valentine's, St. Patrick's,
    Nurses Week... packs.

Failure modes:
    build_grid raises RuntimeError if words can't be placed (too many/too
    long for the grid). Puzzle filler letters never spell anything on the
    BAD_WORDS list (it's a kids' worksheet).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from .draw import INK, WHITE, center_text, dashed_rect, draw_motif, fit_text, font, heart, script

DPI = 300
PAGE_W, PAGE_H = int(8.5 * DPI), int(11 * DPI)
SAFE_MARGIN = int(0.5 * DPI)
LEVELS = {"easy": (10, 8, [(0, 1), (1, 0)]),
          "medium": (13, 12, [(0, 1), (1, 0), (1, 1)]),
          "hard": (15, 15, [(0, 1), (1, 0), (1, 1), (0, -1), (-1, 0), (-1, 1)])}


@dataclass
class Theme:
    key: str
    title: str
    palette: dict
    border_motif: str
    cards: list[dict]
    words: list[str]
    bingo_words: list[str] = field(default_factory=list)
    coloring: list[dict] = field(default_factory=list)
    audience: str = "kids"

    @classmethod
    def from_dict(cls, key: str, d: dict) -> "Theme":
        pal = {k: tuple(v) if isinstance(v, list) and k != "rainbow" else v for k, v in d["palette"].items()}
        return cls(key=key, title=d["title"], palette=pal, border_motif=d.get("border_motif", "heart"),
                   cards=d.get("cards", []), words=[w.upper() for w in d.get("words", [])],
                   bingo_words=[w.upper() for w in d.get("bingo_words", [])], coloring=d.get("coloring", []),
                   audience=d.get("audience", "kids"))

    def all_text(self) -> list[str]:
        """Every string that ends up printed: fed to the compliance gate."""
        out = [self.title, *self.words, *self.bingo_words]
        for c in self.cards:
            out += [c.get("line1", ""), c.get("line2", "")]
        out += [c.get("caption", "") for c in self.coloring]
        return [t for t in out if t]


def blank() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGB", (PAGE_W, PAGE_H), WHITE)
    return img, ImageDraw.Draw(img)


# ------------------------------------------------------------------ cards
def card_page(theme: Theme, color: bool, names: list[str] | None = None) -> Image.Image:
    """8 cards per page. With `names`, the To: line is pre-filled (personalized)."""
    img, d = blank()
    cw = (PAGE_W - 2 * SAFE_MARGIN) / 2
    ch = (PAGE_H - 2 * SAFE_MARGIN) / 4
    p = theme.palette
    for i in range(8):
        c = theme.cards[i % len(theme.cards)]
        col, row = i % 2, i // 2
        x0, y0 = SAFE_MARGIN + col * cw, SAFE_MARGIN + row * ch
        x1, y1 = x0 + cw, y0 + ch
        dashed_rect(d, (x0, y0, x1, y1))
        if color:
            d.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=40, fill=p["light"])
            d.rounded_rectangle([x0 + 34, y0 + 34, x1 - 34, y1 - 34], radius=30, fill=WHITE)
        else:
            d.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=40, outline=INK, width=5)
        tx0 = x0 + cw * 0.44
        tw = x1 - 60 - tx0
        f1 = fit_text(d, c["line1"], tw, 72)
        f2 = fit_text(d, c["line2"], tw, 92, script)
        tcx = tx0 + tw / 2
        center_text(d, tcx, y0 + ch * 0.13, c["line1"], f1)
        center_text(d, tcx, y0 + ch * 0.13 + f1.size * 1.15, c["line2"], f2, fill=p["primary"] if color else INK)
        lf = font(46, "Medium")
        ly = y0 + ch * 0.62
        name = names[i] if names and i < len(names) else None
        for label, value in (("To:", name), ("From:", None)):
            d.text((tx0, ly), label, font=lf, fill=INK)
            lx = tx0 + d.textlength(label, font=lf) + 14
            d.line([(lx, ly + 52), (x1 - 60, ly + 52)], fill=INK, width=4)
            if value:
                vf = fit_text(d, value, x1 - 70 - lx, 52, script)
                d.text((lx + 8, ly + 40), value, font=vf, anchor="ls", fill=p["primary"] if color else INK)
            ly += 105
        draw_motif(c["motif"], d, (x0 + 50, y0 + 60, x0 + cw * 0.42, y1 - 60), color, p)
    center_text(d, PAGE_W / 2, PAGE_H - SAFE_MARGIN + 15,
                "Cut along the dashed lines.  Print on cardstock for best results.", font(30, "Regular"),
                fill=(140, 140, 140))
    return img


# --------------------------------------------------------- framed pages
def framed_page(theme: Theme, title: str, subtitle: str | None = None, name_line: bool = True,
                color: bool = True) -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    img, d = blank()
    p = theme.palette
    step = 150
    xs = range(SAFE_MARGIN, PAGE_W - SAFE_MARGIN + 1, step)
    for x in xs:
        for y in (SAFE_MARGIN - 40, PAGE_H - SAFE_MARGIN + 40):
            _border_motif(d, theme, x, y, color)
    for y in range(SAFE_MARGIN + step, PAGE_H - SAFE_MARGIN, step):
        for x in (SAFE_MARGIN - 20, PAGE_W - SAFE_MARGIN + 20):
            _border_motif(d, theme, x, y, color)
    tf = fit_text(d, title, PAGE_W - 4 * SAFE_MARGIN, 150, script)
    center_text(d, PAGE_W / 2, SAFE_MARGIN + 60, title, tf, fill=p["primary"] if color else INK)
    y = SAFE_MARGIN + 60 + tf.getbbox(title)[3] + 35
    if subtitle:
        center_text(d, PAGE_W / 2, y, subtitle, font(54, "Medium"))
        y += 100
    if name_line:
        d.text((SAFE_MARGIN + 120, y), "Name: ______________________", font=font(44, "Medium"), fill=INK)
        y += 70
    return img, d, y + 60


def _border_motif(d, theme, x, y, color):
    if theme.border_motif == "heart":
        heart(d, x, y, 60, fill=theme.palette["secondary"] if color else WHITE, width=4)
    else:
        draw_motif(theme.border_motif, d, (x - 34, y - 34, x + 34, y + 34), color, theme.palette)


# ----------------------------------------------------------- word search
BAD_WORDS = ["FUCK", "SHIT", "CUNT", "DICK", "COCK", "PISS", "SLUT", "WHORE", "RAPE", "PORN", "BOOB", "ANUS",
             "NAZI", "KKK", "FAG", "CUM", "TIT", "DAMN", "HELL", "BITCH", "PENIS", "PUSSY", "KILL", "DIE",
             "DEAD", "HATE", "GUN", "DRUG", "BUTT", "POOP", "SEX", "ASS"]


def has_bad_word(grid, words=()) -> bool:
    n = len(grid)
    lines = ["".join(r) for r in grid] + ["".join(grid[r][c] for r in range(n)) for c in range(n)]
    for k in range(-n + 1, n):
        lines.append("".join(grid[r][r - k] for r in range(n) if 0 <= r - k < n))
        lines.append("".join(grid[r][n - 1 - r + k] for r in range(n) if 0 <= n - 1 - r + k < n))
    text = "|".join(lines + [l[::-1] for l in lines])
    bad = [b for b in BAD_WORDS if not any(b in w or b in w[::-1] for w in words)]
    return any(b in text for b in bad)


def build_grid(n: int, words: list[str], dirs, seed: int):
    rnd = random.Random(seed)
    for _ in range(400):
        grid = [[""] * n for _ in range(n)]
        placed, ok = [], True
        for w in sorted(words, key=len, reverse=True):
            for _try in range(800):
                dr, dc = rnd.choice(dirs)
                r, c = rnd.randrange(n), rnd.randrange(n)
                er, ec = r + dr * (len(w) - 1), c + dc * (len(w) - 1)
                if 0 <= er < n and 0 <= ec < n and all(
                        grid[r + dr * i][c + dc * i] in ("", w[i]) for i in range(len(w))):
                    for i, ch in enumerate(w):
                        grid[r + dr * i][c + dc * i] = ch
                    placed.append((w, r, c, dr, dc))
                    break
            else:
                ok = False
                break
        if ok:
            for _fill in range(200):
                g2 = [[ch or rnd.choice("ABCDEFGHIJKLMNOPRSTUVWY") for ch in row] for row in grid]
                if not has_bad_word(g2, words):
                    return g2, placed
    raise RuntimeError(f"could not place {len(words)} words in a {n}x{n} grid")


def pick_words(theme: Theme, level: str, seed: int) -> list[str]:
    n, count, _ = LEVELS[level]
    pool = [w for w in theme.words if len(w) <= n]
    rnd = random.Random(seed)
    if len(pool) < count:
        raise RuntimeError(f"theme '{theme.key}' has only {len(pool)} words that fit a {level} grid (need {count})")
    return rnd.sample(pool, count)


def word_search_page(theme: Theme, level: str, words: list[str], seed: int, answer: bool = False,
                     number: int | None = None, color: bool = True) -> Image.Image:
    n, _, dirs = LEVELS[level]
    grid, placed = build_grid(n, words, dirs, seed)
    title = "Word Search" if number is None else f"Word Search #{number}"
    title = f"{theme.title} {title}" if number is None else title
    if answer:
        title += " (Answers)"
    img, d, y = framed_page(theme, title, f"Level: {level.title()}", name_line=not answer, color=color)
    p = theme.palette
    gw = PAGE_W - 2 * SAFE_MARGIN - 300
    cell = gw / n
    gx, gy = (PAGE_W - gw) / 2, y + 20
    d.rounded_rectangle([gx - 25, gy - 25, gx + gw + 25, gy + gw + 25], radius=40,
                        outline=p["secondary"] if color else INK, width=8)
    if answer:
        hl = p["light"] if color else (215, 215, 215)
        for (w, r, c, dr, dc) in placed:
            x0, y0 = gx + c * cell + cell / 2, gy + r * cell + cell / 2
            x1 = gx + (c + dc * (len(w) - 1)) * cell + cell / 2
            y1 = gy + (r + dr * (len(w) - 1)) * cell + cell / 2
            d.line([(x0, y0), (x1, y1)], fill=hl, width=int(cell * 0.7))
            for px, py in ((x0, y0), (x1, y1)):
                rr = cell * 0.35
                d.ellipse([px - rr, py - rr, px + rr, py + rr], fill=hl)
    lf = font(int(cell * 0.55), "SemiBold")
    for r in range(n):
        for c in range(n):
            ch = grid[r][c]
            d.text((gx + c * cell + (cell - d.textlength(ch, font=lf)) / 2, gy + r * cell + cell * 0.18), ch,
                   font=lf, fill=INK)
    by = gy + gw + 80
    bf = font(46 if len(words) <= 12 else 42, "Medium")
    colw = (PAGE_W - 2 * SAFE_MARGIN - 160) / 3
    for i, w in enumerate(sorted(words)):
        cx, cy = SAFE_MARGIN + 80 + (i % 3) * colw, by + (i // 3) * 72
        heart(d, cx + 18, cy + 30, 34, fill=p["secondary"] if color else WHITE, width=3)
        d.text((cx + 50, cy), w, font=bf, fill=INK)
    return img


# ------------------------------------------------------------------ bingo
def bingo_pages(theme: Theme, n_cards: int = 30, seed: int = 2027) -> list[Image.Image]:
    words = theme.bingo_words
    if len(words) < 24:
        raise RuntimeError(f"theme '{theme.key}' needs at least 24 bingo words (has {len(words)})")
    rnd = random.Random(seed)
    seen, cards = set(), []
    while len(cards) < n_cards:
        ws = tuple(rnd.sample(words, 24))
        if ws not in seen:
            seen.add(ws)
            cards.append(ws)
    p = theme.palette
    pages = []
    half = (PAGE_H - 2 * SAFE_MARGIN) / 2
    for k0 in range(0, n_cards, 2):
        img, d = blank()
        for k in range(2):
            if k0 + k >= n_cards:
                break
            _bingo_card(d, theme, (SAFE_MARGIN + 60, SAFE_MARGIN + k * half + 40, PAGE_W - SAFE_MARGIN - 60,
                                   SAFE_MARGIN + (k + 1) * half - 50), cards[k0 + k], f"Card {k0 + k + 1}")
        dashed_rect(d, (SAFE_MARGIN, SAFE_MARGIN + half - 2, PAGE_W - SAFE_MARGIN, SAFE_MARGIN + half + 2))
        pages.append(img)
    img, d, y = framed_page(theme, "Bingo Calling Cards", "Cut apart, put in a bag, draw one at a time!",
                            name_line=False)
    cols, rows = 5, (len(words) + 4) // 5
    cw = (PAGE_W - 2 * SAFE_MARGIN - 120) / cols
    ch = (PAGE_H - y - SAFE_MARGIN - 80) / rows
    for i, w in enumerate(words):
        bx = (SAFE_MARGIN + 60 + (i % cols) * cw, y + (i // cols) * ch)
        dashed_rect(d, (bx[0], bx[1], bx[0] + cw, bx[1] + ch), dash=18, gap=12)
        center_text(d, bx[0] + cw / 2, bx[1] + ch * 0.4, w, fit_text(d, w, cw - 40, 48))
    pages.insert(0, img)
    img, d, y = framed_page(theme, f"{theme.title} Bingo", "How to play", name_line=False)
    for i, line in enumerate([f"1. Print one card per player ({n_cards} unique cards included).",
                              "2. Cut out the calling cards and put them in a bag or bowl.",
                              "3. Draw a calling card and read the word out loud.",
                              "4. Players cover the matching word with a marker.",
                              "5. First to get 5 in a row (any direction) calls out BINGO!", "",
                              "Tip: print on cardstock or laminate to reuse every year."]):
        d.text((SAFE_MARGIN + 140, y + 80 + i * 100), line, font=font(52, "Regular"), fill=INK)
    pages.insert(0, img)
    return pages


def _bingo_card(d, theme, box, words, label):
    x0, y0, x1, y1 = box
    cell = (x1 - x0) / 5
    head_h = 190
    rh = (y1 - y0 - head_h - 50) / 5
    p = theme.palette
    colors = [p["primary"], p["secondary"], p.get("accent", p["primary"]), p["primary"], p["secondary"]]
    for i, ch in enumerate("BINGO"):
        cx = x0 + i * cell + cell / 2
        heart(d, cx, y0 + 85, 190, fill=colors[i], width=6)
        f = font(92, "Bold")
        d.text((cx - d.textlength(ch, font=f) / 2, y0 + 22), ch, font=f, fill=WHITE, stroke_width=4, stroke_fill=INK)
    gy = y0 + head_h
    for r in range(5):
        for c in range(5):
            bx = [x0 + c * cell, gy + r * rh, x0 + (c + 1) * cell, gy + (r + 1) * rh]
            d.rectangle(bx, outline=INK, width=4)
            mx, my = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
            if r == 2 and c == 2:
                heart(d, mx, my, rh * 0.8, fill=p["secondary"], width=4)
                center_text(d, mx, my - 22, "FREE", font(34, "Bold"), fill=WHITE)
                continue
            w = words[r * 5 + c - (1 if r * 5 + c > 12 else 0)]
            f = fit_text(d, w, cell - 30, 44)
            center_text(d, mx, my - f.size * 0.6, w, f)
    d.text((x1 - 120, gy + 5 * rh + 8), label, font=font(24, "Regular"), fill=(150, 150, 150))


# -------------------------------------------------------- coloring + book
def coloring_page(theme: Theme, motif: str, caption: str) -> Image.Image:
    img, d, y = framed_page(theme, caption, None, name_line=True, color=False)
    draw_motif(motif, d, (SAFE_MARGIN + 250, y + 100, PAGE_W - SAFE_MARGIN - 250, PAGE_H - SAFE_MARGIN - 250),
               False, theme.palette)
    return img


def title_page(theme: Theme, book_title: str, subtitle: str, author: str) -> Image.Image:
    img, d = blank()
    tf = fit_text(d, book_title, PAGE_W - 3 * SAFE_MARGIN, 200, script)
    center_text(d, PAGE_W / 2, PAGE_H * 0.25, book_title, tf)
    center_text(d, PAGE_W / 2, PAGE_H * 0.25 + tf.size * 1.6, subtitle, fit_text(d, subtitle, PAGE_W - 4 * SAFE_MARGIN, 70))
    motif = theme.cards[0]["motif"] if theme.cards else theme.border_motif
    draw_motif(motif, d, (PAGE_W / 2 - 450, PAGE_H * 0.45, PAGE_W / 2 + 450, PAGE_H * 0.75), False, theme.palette)
    center_text(d, PAGE_W / 2, PAGE_H * 0.82, author, font(56, "Medium"))
    return img


def copyright_page(book_title: str, author: str, year: int) -> Image.Image:
    img, d = blank()
    lines = [book_title, f"Copyright © {year} {author}. All rights reserved.", "",
             "No part of this book may be reproduced without written permission,",
             "except that the purchaser may photocopy pages for personal or classroom use.", "",
             "Puzzles and illustrations are original works created with the help of software tools."]
    f = font(40, "Regular")
    y = PAGE_H * 0.6
    for line in lines:
        center_text(d, PAGE_W / 2, y, line, f)
        y += 64
    return img


def blank_page(text: str = "") -> Image.Image:
    img, d = blank()
    if text:
        center_text(d, PAGE_W / 2, PAGE_H / 2, text, font(40, "Regular"), fill=(150, 150, 150))
    return img
