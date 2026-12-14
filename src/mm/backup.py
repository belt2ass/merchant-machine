"""Database backups: the moat is the data, so it must survive this machine.

Contract:
    make_backup(db_path, backup_dir, keep) -> Path. Takes a consistent
    snapshot with SQLite's online-backup API (safe while the DB is in use),
    purges customer personalization text in the COPY only, gzips it to
    backup_dir/mm-YYYYmmddTHHMMSSZ.db.gz, then prunes to the newest `keep`.
    latest_backup_age_days(backup_dir) -> float | None.

Failure modes:
    Missing DB -> BackupError. Any write failure removes the partial file
    and raises; a half-written backup is never left looking valid.
"""
from __future__ import annotations

import gzip
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .db.repo import Repo

PREFIX = "mm-"
SUFFIX = ".db.gz"


class BackupError(Exception):
    pass


def list_backups(backup_dir: Path) -> list[Path]:
    if not backup_dir.exists():
        return []
    return sorted(p for p in backup_dir.iterdir() if p.name.startswith(PREFIX) and p.name.endswith(SUFFIX))


def make_backup(db_path: Path, backup_dir: Path, keep: int = 30, now: datetime | None = None) -> Path:
    if not db_path.exists():
        raise BackupError(f"database not found: {db_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"{PREFIX}{stamp}{SUFFIX}"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "snapshot.db"
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(tmp))
        try:
            src.backup(dst)
            Repo(dst).purge_personalization()
            dst.commit()
            dst.execute("VACUUM")  # purged text must not linger in free pages
        finally:
            dst.close()
            src.close()
        try:
            with tmp.open("rb") as fi, gzip.open(dest, "wb") as fo:
                shutil.copyfileobj(fi, fo)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
    for old in list_backups(backup_dir)[:-keep] if keep > 0 else []:
        old.unlink()
    return dest


def latest_backup_age_days(backup_dir: Path, now: datetime | None = None) -> float | None:
    backups = list_backups(backup_dir)
    if not backups:
        return None
    stamp = backups[-1].name[len(PREFIX):-len(SUFFIX)]
    taken = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - taken).total_seconds() / 86400


def restore(backup_file: Path, db_path: Path) -> None:
    """Restore a backup over db_path. Refuses if db_path exists (move it aside first)."""
    if db_path.exists():
        raise BackupError(f"{db_path} exists; move it aside before restoring")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(backup_file, "rb") as fi, db_path.open("wb") as fo:
        shutil.copyfileobj(fi, fo)
