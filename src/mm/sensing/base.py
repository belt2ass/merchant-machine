"""L1 demand-sensing interface.

Contract:
    Every source (CSV import, Etsy API, Trends, ...) yields SignalRecord
    objects. A record is one observation of one seed term from one source at
    one time; `raw` keeps the original row/payload so features can be
    re-derived later without re-fetching.

Failure modes:
    Sources raise SourceError for anything that should stop the import
    (unreadable input, unknown format). Per-row problems are reported in the
    ImportReport, not raised, so one bad row never loses a whole file.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, Sequence

FEATURE_FIELDS = ("demand_proxy", "listing_count", "median_price", "median_review_count",
                  "top10_review_share", "review_velocity", "trend_slope", "est_monthly_revenue")


class SourceError(Exception):
    pass


@dataclass(frozen=True)
class SignalRecord:
    seed_term: str
    source: str
    fetched_at: datetime
    features: dict[str, float | int | None]
    raw: dict[str, Any]
    persona: str | None = None


@dataclass
class ImportReport:
    source: str
    format: str
    rows_read: int = 0
    records: list[SignalRecord] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (row number, reason)
    columns_used: dict[str, str] = field(default_factory=dict)    # our field -> their header
    unverified_format: bool = False


class SignalSource(Protocol):
    name: str

    def fetch(self, terms: Sequence[str], run_id: str) -> list[SignalRecord]: ...
