"""Manual CSV import: day-one data source (eRank, Everbee, Helium 10, your own).

Contract:
    load(path, formats, format_name=None, as_of=None) -> ImportReport.
    Detects the format from headers (or uses format_name), maps columns via
    config/csv_formats.yaml, parses messy numbers ("1,234", "$12.99", "45%",
    "12.3k", "N/A"), and returns one SignalRecord per usable row.
    file_digest(path) -> sha256, used to stop accidental double imports.

Failure modes:
    SourceError if the file can't be read, has no header, or matches no
    format (the message lists the file's headers and the closest format).
    Rows with no seed term, or with an unparseable number, are skipped and
    listed in report.skipped with the reason.
"""
from __future__ import annotations

import csv
import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

from .base import FEATURE_FIELDS, ImportReport, SignalRecord, SourceError

INT_FIELDS = {"listing_count"}


def norm(h: str) -> str:
    """Header normalization: case, spaces, punctuation don't matter."""
    return re.sub(r"[^a-z0-9]", "", h.lower())


def parse_number(v: str | None) -> float | None:
    """'1,234' -> 1234, '$12.99' -> 12.99, '45%' -> 0.45, '12.3k' -> 12300, '' / 'N/A' -> None."""
    if v is None:
        return None
    s = v.strip().lower().replace(",", "").replace("$", "").replace("£", "").replace("€", "")
    if s in ("", "n/a", "na", "-", "--", "none", "null", "?"):
        return None
    mult = 1.0
    if s.endswith("%"):
        s, mult = s[:-1], 0.01
    elif s and s[-1] in "km" and s[:-1].replace(".", "", 1).lstrip("+-").isdigit():
        s, mult = s[:-1], (1_000 if s[-1] == "k" else 1_000_000)
    try:
        return float(s) * mult
    except ValueError:
        raise ValueError(f"not a number: {v!r}") from None


def file_digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def detect_format(headers: list[str], formats: dict) -> str | None:
    have = {norm(h) for h in headers}
    # prefer the most specific match (most detect headers), verified first
    candidates = [(len(spec["detect"]), spec.get("verified", False), name)
                  for name, spec in formats.items()
                  if all(norm(d) in have for d in spec["detect"])]
    if not candidates:
        return None
    return max(candidates)[2]


def _map_columns(headers: list[str], spec: dict) -> dict[str, str]:
    by_norm = {norm(h): h for h in headers}
    used = {}
    for field_name, aliases in spec["columns"].items():
        for a in aliases:
            if norm(a) in by_norm:
                used[field_name] = by_norm[norm(a)]
                break
    return used


def load(path: Path, formats: dict, format_name: str | None = None,
         as_of: datetime | None = None) -> ImportReport:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise SourceError(f"can't read {path.name}: {e}") from None
    reader = csv.DictReader(text.splitlines())
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise SourceError(f"{path.name}: no header row")

    if format_name is None:
        format_name = detect_format(headers, formats)
        if format_name is None:
            raise SourceError(
                f"{path.name}: no known format matches these headers: {headers}. "
                "Add a mapping in config/csv_formats.yaml, or rename the columns to match "
                "templates/niches_template.csv and use --format generic.")
    elif format_name not in formats:
        raise SourceError(f"unknown format '{format_name}' (known: {', '.join(formats)})")

    spec = formats[format_name]
    cols = _map_columns(headers, spec)
    if "seed_term" not in cols:
        raise SourceError(f"{path.name}: format '{format_name}' needs a seed-term column "
                          f"(one of {spec['columns']['seed_term']})")
    when = as_of or datetime.now(timezone.utc)
    report = ImportReport(source=f"csv:{format_name}:{path.name}", format=format_name,
                          columns_used=cols, unverified_format=not spec.get("verified", False))

    for i, row in enumerate(reader, start=2):  # row 1 is the header
        report.rows_read += 1
        term = (row.get(cols["seed_term"]) or "").strip()
        if not term:
            report.skipped.append((i, "no seed term"))
            continue
        feats: dict[str, float | int | None] = {}
        try:
            for f in FEATURE_FIELDS:
                if f in cols:
                    val = parse_number(row.get(cols[f]))
                    feats[f] = int(val) if (val is not None and f in INT_FIELDS) else val
        except ValueError as e:
            report.skipped.append((i, f"{f}: {e}"))
            continue
        persona = (row.get(cols["persona"]) or "").strip() or None if "persona" in cols else None
        report.records.append(SignalRecord(
            seed_term=" ".join(term.split()), source=report.source, fetched_at=when,
            features=feats, raw={k: v for k, v in row.items() if k is not None}, persona=persona))
    return report
