"""Drawing primitives, fonts, and the procedural motif library.

Contract:
    Pure drawing helpers on Pillow ImageDraw. MOTIFS maps a motif name to
    draw(d, box, color: bool, palette) and is what the procedural image
    provider renders. color=False produces clean line art (for coloring pages
    and black-and-white KDP interiors).

Failure modes:
    Unknown motif -> KeyError naming the known motifs. Fonts ship inside the
    package (SIL Open Font License, commercial use allowed); a missing font
    file raises OSError at first use.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PIL import ImageDraw, ImageFont

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
INK = (58, 42, 58)
WHITE = (255, 255, 255)
GRID_GRAY = (170, 170, 170)


def _lum(c) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in c[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(color, bg=(255, 255, 255), ratio: float = 4.5):
    """Darken `color` step by step until it reaches the WCAG contrast `ratio` against `bg`."""
    c = tuple(color[:3])
    while contrast(c, bg) < ratio and any(c):
        c = tuple(int(x * 0.92) for x in c)
    return c


def font(size: int, weight: str = "SemiBold") -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT_DIR / "Fredoka-var.ttf"), size)
    f.set_variation_by_name(weight)
    return f


def script(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / "pacifico-Pacifico-Regular.ttf"), size)


def fit_text(d: ImageDraw.ImageDraw, text: str, max_w: float, start: int, maker=font, min_size: int = 18):
    size = start
    while size > min_size:
        f = maker(size)
        if d.textlength(text, font=f) <= max_w:
            return f
        size -= 2
    return maker(min_size)


def center_text(d, cx, y, text, f, fill=INK):
    d.text((cx - d.textlength(text, font=f) / 2, y), text, font=f, fill=fill)


def dashed_rect(d, box, dash=30, gap=18, fill=GRID_GRAY, width=3):
    x0, y0, x1, y1 = box
    for ax, ay, bx, by in ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)):
        length = math.hypot(bx - ax, by - ay)
        if length == 0:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        pos = 0.0
        while pos < length:
            e = min(pos + dash, length)
            d.line([(ax + ux * pos, ay + uy * pos), (ax + ux * e, ay + uy * e)], fill=fill, width=width)
            pos += dash + gap


# ----------------------------------------------------------------- shapes
def heart_pts(cx, cy, size, n=120):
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


def star(d, cx, cy, r, fill=None, outline=INK, width=6, inner=0.45):
    pts = []
    for i in range(10):
        rr = r if i % 2 == 0 else r * inner
        a = math.radians(-90 + i * 36)
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(pts, fill=fill)
    d.line(pts + [pts[0]], fill=outline, width=width, joint="curve")


def _c(color, palette, key, default=WHITE):
    return palette.get(key, default) if color else WHITE


# ----------------------------------------------------------------- motifs
def m_heart(d, box, color, p):
    x0, y0, x1, y1 = box
    s = min(x1 - x0, y1 - y0) * 0.95
    heart(d, (x0 + x1) / 2, (y0 + y1) / 2, s, fill=_c(color, p, "primary"), width=10)


def m_smiling_heart(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = min(x1 - x0, y1 - y0) * 0.95
    heart(d, cx, cy, s, fill=_c(color, p, "primary"), width=10)
    e = s * 0.06
    for dx in (-0.16, 0.16):
        d.ellipse([cx + dx * s - e / 2, cy - s * 0.12 - e / 2, cx + dx * s + e / 2, cy - s * 0.12 + e / 2], fill=INK)
    d.arc([cx - s * 0.17, cy - s * 0.14, cx + s * 0.17, cy + s * 0.12], 20, 160, fill=INK, width=9)


def m_planet(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = min(x1 - x0, y1 - y0) * 0.30
    ring = [cx - r * 1.75, cy - r * 0.45, cx + r * 1.75, cy + r * 0.45]
    d.arc(ring, 180, 360, fill=INK, width=9)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_c(color, p, "secondary"), outline=INK, width=10)
    heart(d, cx, cy - r * 0.05, r * 0.9, fill=_c(color, p, "primary"), width=7)
    d.arc(ring, 0, 180, fill=p.get("accent", INK) if color else INK, width=16 if color else 9)
    rnd = random.Random(7)
    for _ in range(6):
        sx, sy = rnd.uniform(x0 + 20, x1 - 20), rnd.uniform(y0 + 10, y1 - 10)
        if abs(sx - cx) < r * 1.9 and abs(sy - cy) < r * 1.2:
            continue
        star(d, sx, sy, r * 0.17, fill=_c(color, p, "accent"), width=5)


def m_lollipop(d, box, color, p):
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    r = min(x1 - x0, y1 - y0) * 0.30
    cy = y0 + r + 10
    d.rounded_rectangle([cx - 12, cy, cx + 12, y1 - 5], radius=10, fill=WHITE, outline=INK, width=6)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_c(color, p, "light"), outline=INK, width=10)
    pts = [(cx + r * 0.92 * i / 300 * math.cos(i / 300 * 4 * math.pi),
            cy + r * 0.92 * i / 300 * math.sin(i / 300 * 4 * math.pi)) for i in range(300)]
    d.line(pts, fill=p.get("primary", INK) if color else INK, width=14 if color else 8, joint="curve")


def m_rainbow(d, box, color, p):
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2
    w = (x1 - x0) * 0.68
    base = (y0 + y1) / 2 + w * 0.28
    bands = p.get("rainbow", [(230, 57, 80), (242, 92, 138), (255, 201, 74), (60, 195, 181), (155, 107, 211)])
    bw = w * 0.07
    for i, c in enumerate(bands):
        rr = w / 2 - i * bw
        d.pieslice([cx - rr, base - rr, cx + rr, base + rr], 180, 360, fill=tuple(c) if color else WHITE,
                   outline=INK, width=6)
    rr = w / 2 - len(bands) * bw
    d.pieslice([cx - rr, base - rr, cx + rr, base + rr], 180, 360, fill=WHITE, outline=INK, width=6)
    for sx in (cx - w / 2 + bw * 1.3, cx + w / 2 - bw * 1.3):
        for dx, dy, cr in ((-45, 0, 42), (0, -20, 52), (45, 0, 42)):
            d.ellipse([sx + dx - cr, base + dy - cr, sx + dx + cr, base + dy + cr], fill=WHITE, outline=INK, width=6)
        d.rectangle([sx - 90, base + 20, sx + 90, base + 70], fill=WHITE)
        d.line([(sx - 82, base + 20), (sx + 82, base + 20)], fill=INK, width=6)


def m_shamrock(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = min(x1 - x0, y1 - y0) * 0.42
    d.line([(cx, cy + s * 0.1), (cx + s * 0.25, cy + s * 1.0)], fill=INK, width=12)
    for ang in (-90, 30, 150):  # three heart-shaped leaves pointing to the center
        a = math.radians(ang)
        lx, ly = cx + math.cos(a) * s * 0.45, cy + math.sin(a) * s * 0.45
        pts = heart_pts(0, 0, s * 0.85)
        rot = math.radians(ang + 90)
        rp = [(lx + x * math.cos(rot) - y * math.sin(rot), ly + x * math.sin(rot) + y * math.cos(rot)) for x, y in pts]
        d.polygon(rp, fill=_c(color, p, "primary"))
        d.line(rp + [rp[0]], fill=INK, width=8, joint="curve")


def m_egg(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    rx, ry = min(x1 - x0, y1 - y0) * 0.32, min(x1 - x0, y1 - y0) * 0.42
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=_c(color, p, "light"), outline=INK, width=10)
    for k, key in ((-0.25, "primary"), (0.2, "secondary")):
        yy = cy + ry * k
        half = rx * math.sqrt(1 - (k + 0.08) ** 2) * 0.82   # stay inside the shell
        amp = ry * 0.05
        pts = [(cx - half + i * half / 5, yy + (amp if i % 2 else -amp)) for i in range(11)]
        d.line(pts, fill=p.get(key, INK) if color else INK, width=10 if color else 6, joint="curve")
    for dx, dy in ((-0.4, 0.5), (0.35, -0.55), (0.0, 0.62)):
        rr = rx * 0.1
        d.ellipse([cx + dx * rx - rr, cy + dy * ry - rr, cx + dx * rx + rr, cy + dy * ry + rr],
                  fill=_c(color, p, "accent"), outline=INK, width=4)


def m_chick(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + 10
    r = min(x1 - x0, y1 - y0) * 0.33
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_c(color, p, "accent"), outline=INK, width=10)
    e = r * 0.12
    for dx in (-0.35, 0.35):
        d.ellipse([cx + dx * r - e, cy - r * 0.25 - e, cx + dx * r + e, cy - r * 0.25 + e], fill=INK)
    d.polygon([(cx - r * 0.15, cy), (cx + r * 0.15, cy), (cx, cy + r * 0.22)],
              fill=p.get("secondary", INK) if color else WHITE, outline=INK, width=5)
    d.arc([cx - r * 0.3, cy - r * 1.25, cx + r * 0.1, cy - r * 0.85], 180, 360, fill=INK, width=8)


def m_coin(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = min(x1 - x0, y1 - y0) * 0.36
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_c(color, p, "accent"), outline=INK, width=10)
    d.ellipse([cx - r * 0.75, cy - r * 0.75, cx + r * 0.75, cy + r * 0.75], outline=INK, width=6)
    star(d, cx, cy, r * 0.45, fill=_c(color, p, "light"), width=6)


def m_stethoscope_heart(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = min(x1 - x0, y1 - y0)
    heart(d, cx, cy - s * 0.08, s * 0.55, fill=_c(color, p, "primary"), width=9)
    d.arc([cx - s * 0.38, cy - s * 0.42, cx + s * 0.38, cy + s * 0.3], 200, 340, fill=INK, width=10)
    for sx in (-0.36, 0.36):
        d.ellipse([cx + sx * s - 14, cy - s * 0.2 - 14, cx + sx * s + 14, cy - s * 0.2 + 14], fill=INK)
    d.line([(cx, cy + s * 0.22), (cx, cy + s * 0.3)], fill=INK, width=10)
    r = s * 0.08
    d.ellipse([cx - r, cy + s * 0.3, cx + r, cy + s * 0.3 + 2 * r], fill=_c(color, p, "secondary"), outline=INK, width=8)


def m_headset(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    s = min(x1 - x0, y1 - y0) * 0.8
    d.arc([cx - s * 0.4, cy - s * 0.45, cx + s * 0.4, cy + s * 0.35], 180, 360, fill=INK, width=14)
    for sx in (-1, 1):
        ex = cx + sx * s * 0.4
        d.rounded_rectangle([ex - s * 0.1, cy - s * 0.12, ex + s * 0.1, cy + s * 0.18], radius=18,
                            fill=_c(color, p, "primary"), outline=INK, width=9)
    d.line([(cx + s * 0.4, cy + s * 0.15), (cx + s * 0.1, cy + s * 0.38)], fill=INK, width=9)
    d.ellipse([cx + s * 0.02, cy + s * 0.33, cx + s * 0.16, cy + s * 0.45], fill=_c(color, p, "secondary"),
              outline=INK, width=6)


def m_apple(d, box, color, p):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + 12
    r = min(x1 - x0, y1 - y0) * 0.36
    pts = []
    for k in range(200):  # one apple outline: a circle with a dimple on top
        t = 2 * math.pi * k / 200
        dimple = 0.18 * max(0.0, math.cos(t - math.pi / 2)) ** 6
        rr = r * (1 - dimple)
        pts.append((cx + rr * math.cos(t) * 1.05, cy - rr * math.sin(t) * 0.95))
    d.polygon(pts, fill=_c(color, p, "primary"))
    d.line(pts + [pts[0]], fill=INK, width=9, joint="curve")
    d.line([(cx, cy - r * 0.75), (cx + r * 0.08, cy - r * 1.2)], fill=INK, width=10)
    d.ellipse([cx + r * 0.12, cy - r * 1.28, cx + r * 0.6, cy - r * 0.98], fill=_c(color, p, "secondary"),
              outline=INK, width=6)


MOTIFS = {
    "heart": m_heart, "smiling_heart": m_smiling_heart, "planet": m_planet, "lollipop": m_lollipop,
    "rainbow": m_rainbow, "shamrock": m_shamrock, "egg": m_egg, "chick": m_chick, "coin": m_coin,
    "stethoscope_heart": m_stethoscope_heart, "headset": m_headset, "apple": m_apple,
}


def draw_motif(name: str, d, box, color: bool, palette: dict) -> None:
    if name not in MOTIFS:
        raise KeyError(f"unknown motif '{name}' (known: {', '.join(sorted(MOTIFS))})")
    MOTIFS[name](d, box, color, palette)
