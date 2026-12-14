"""Automated asset QA. A build that fails any check is never offered for upload.

Contract:
    check_pages(pages, labels, *, kind, exempt_pairs) -> QAResult covering:
      size        every page is exactly 8.5x11 in at 300 DPI
      edge_clear  nothing printed within 0.25 in of the edge (KDP no-bleed rule)
      bw_pure     (kind="bw") no colored pixels in black-and-white interiors
      gray_noise  (kind="bw") few mid-gray pixels: crisp line art, no shading
      duplicates  no two pages near-identical (16x16 difference hash),
                  except declared pairs such as a puzzle and its answer key
    check_listing_image(img) -> size >= 2000 px short side, readable as a
    small thumbnail (contrast + edge density at 300x300).
    check_file(path, max_mb) -> file exists and is under the platform limit.
    dhash(img) -> 256-bit perceptual hash as hex.

Failure modes:
    Never raises for bad content; returns failed checks with details.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from .pages import DPI, PAGE_H, PAGE_W

EDGE_CLEAR_PX = int(0.25 * DPI)


@dataclass
class QAResult:
    checks: dict[str, bool] = field(default_factory=dict)
    detail: dict[str, str] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(self.checks.values())

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks[name] = self.checks.get(name, True) and ok
        if detail and not ok:
            self.detail[name] = (self.detail.get(name, "") + "; " if name in self.detail else "") + detail

    def merge(self, other: "QAResult") -> "QAResult":
        for k, v in other.checks.items():
            self.add(k, v, other.detail.get(k, ""))
        return self


def dhash(img: Image.Image, size: int = 16) -> str:
    g = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(g.tobytes())
    bits = 0
    for r in range(size):
        for c in range(size):
            bits = (bits << 1) | (px[r * (size + 1) + c] > px[r * (size + 1) + c + 1])
    return f"{bits:0{size * size // 4}x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _edge_clear(img: Image.Image) -> bool:
    g = img.convert("L")
    w, h = g.size
    e = EDGE_CLEAR_PX
    for box in ((0, 0, w, e), (0, h - e, w, h), (0, 0, e, h), (w - e, 0, w, h)):
        if g.crop(box).getextrema()[0] < 245:
            return False
    return True


def _has_color(img: Image.Image) -> bool:
    if img.mode == "L":
        return False
    small = img.convert("RGB").resize((425, 550))
    b = small.tobytes()
    return any(max(b[i:i + 3]) - min(b[i:i + 3]) > 12 for i in range(0, len(b), 3))


def _gray_fraction(img: Image.Image) -> float:
    g = img.convert("L").resize((850, 1100))
    hist = g.histogram()
    return sum(hist[60:200]) / (850 * 1100)


def check_pages(pages: list[Image.Image], labels: list[str], *, kind: str = "color",
                exempt_pairs: set[frozenset[int]] = frozenset(), dup_threshold: int = 12) -> QAResult:
    res = QAResult()
    hashes = []
    for i, (img, label) in enumerate(zip(pages, labels)):
        res.add("size", img.size == (PAGE_W, PAGE_H), f"{label}: {img.size}")
        res.add("edge_clear", _edge_clear(img), f"{label}: ink within 0.25in of the edge")
        if kind == "bw":
            res.add("bw_pure", not _has_color(img), f"{label}: colored pixels in a B&W interior")
            frac = _gray_fraction(img)
            res.add("gray_noise", frac < 0.06, f"{label}: {frac:.1%} mid-gray pixels")
        hashes.append(dhash(img))
    res.add("duplicates", True)
    for i in range(len(hashes)):
        for j in range(i + 1, len(hashes)):
            if frozenset((i, j)) in exempt_pairs:
                continue
            if hamming(hashes[i], hashes[j]) <= dup_threshold:
                res.add("duplicates", False, f"{labels[i]} ≈ {labels[j]}")
    if not pages:
        res.add("size", False, "no pages")
    return res


def check_listing_image(img: Image.Image, label: str = "listing image") -> QAResult:
    res = QAResult()
    res.add("listing_size", min(img.size) >= 2000, f"{label}: {img.size}, need >= 2000px short side")
    thumb = img.convert("L").resize((300, 300))
    contrast = ImageStat.Stat(thumb).stddev[0]
    edges = thumb.filter(ImageFilter.FIND_EDGES)
    density = sum(1 for p in edges.tobytes() if p > 40) / (300 * 300)
    res.add("thumbnail_legible", contrast > 35 and density > 0.02,
            f"{label}: contrast {contrast:.0f}, edge density {density:.3f} at 300x300")
    return res


def check_file(path: Path, max_mb: float) -> QAResult:
    res = QAResult()
    p = Path(path)
    ok = p.exists() and p.stat().st_size <= max_mb * 1024 * 1024
    size = f"{p.stat().st_size / 1024 / 1024:.1f} MB" if p.exists() else "missing"
    res.add("file_size", ok, f"{p.name}: {size} (limit {max_mb} MB)")
    return res
