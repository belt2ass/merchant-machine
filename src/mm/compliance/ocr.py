"""Text-in-image extraction for the compliance gate.

Contract:
    get_engine() -> OcrEngine. TesseractOcr if pytesseract and the tesseract
    binary are installed; otherwise UnavailableOcr.
    engine.extract(path) -> str.

Failure modes:
    UnavailableOcr.extract always raises OcrUnavailable. The gate turns that
    into a HIGH flag, so images are never waved through unchecked (fail closed).
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Protocol


class OcrUnavailable(Exception):
    pass


class OcrEngine(Protocol):
    name: str

    def extract(self, path: Path) -> str: ...


class UnavailableOcr:
    name = "none"

    def extract(self, path: Path) -> str:
        raise OcrUnavailable("no OCR engine installed (tesseract + pytesseract); images can't be checked")


class TesseractOcr:  # pragma: no cover - exercised only where tesseract is installed
    name = "tesseract"

    def extract(self, path: Path) -> str:
        import pytesseract
        from PIL import Image
        with Image.open(path) as im:
            return pytesseract.image_to_string(im.convert("L"))


def get_engine() -> OcrEngine:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return UnavailableOcr()
    if shutil.which("tesseract") is None:  # pragma: no cover
        return UnavailableOcr()
    return TesseractOcr()  # pragma: no cover
