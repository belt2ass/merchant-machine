"""`mm ingest`: load CSV files into niches + niche_features.

Contract:
    ingest_file(repo, path, formats, run_id, format_name, as_of, force)
    -> IngestResult. All rows of one file are written in ONE transaction:
    either the whole file lands or none of it does. Every attempt is logged
    in fetch_log with the file's sha256 as request_key.

Failure modes:
    AlreadyImported if the identical file was imported before (pass
    force=True to import again, e.g. with a different --as-of).
    SourceError from the parser propagates; the DB is unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..db.repo import Repo
from . import csv_import
from .base import ImportReport, SourceError


class AlreadyImported(SourceError):
    pass


@dataclass
class IngestResult:
    report: ImportReport
    niches_created: int
    features_added: int


def ingest_file(repo: Repo, path: Path, formats: dict, run_id: str | None = None,
                format_name: str | None = None, as_of: datetime | None = None,
                force: bool = False) -> IngestResult:
    digest = "sha256:" + csv_import.file_digest(path)
    if not force and (prev := repo.fetch_seen(digest)):
        raise AlreadyImported(f"{Path(path).name} was already imported on {prev['fetched_at'][:10]} "
                              "(identical file). Use --force to import it again.")
    try:
        report = csv_import.load(path, formats, format_name, as_of)
    except SourceError as e:
        repo.log_fetch(run_id, f"csv:{Path(path).name}", digest, "error", str(e))
        raise
    created = added = 0
    repo.begin()
    try:
        for rec in report.records:
            pid = repo.upsert_persona(rec.persona) if rec.persona else None
            nid, new = repo.upsert_niche(rec.seed_term, pid, rec.source)
            created += new
            repo.add_niche_features(nid, rec.fetched_at.isoformat(timespec="seconds"), rec.source,
                                    rec.features, rec.raw)
            added += 1
        repo.log_fetch(run_id, report.source, digest, "ok",
                       f"{added} rows, {len(report.skipped)} skipped")
        repo.commit()
    except Exception:
        repo.rollback()
        raise
    return IngestResult(report, created, added)
