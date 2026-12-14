import gzip
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from mm import backup
from mm.db import migrate as dbm
from tests.test_db import _seed_fulfillment


def test_backup_purges_copy_not_original(ready, tmp_path):
    db = ready / "data" / "mm.db"
    conn = dbm.connect(db)
    _seed_fulfillment(conn, "Secret Customer Name")
    conn.close()
    dest = backup.make_backup(db, tmp_path / "b")
    raw = gzip.decompress(dest.read_bytes())
    assert b"Secret Customer Name" not in raw
    restored = tmp_path / "r.db"
    restored.write_bytes(raw)
    assert sqlite3.connect(restored).execute("SELECT personalization FROM fulfillments").fetchone()[0] == "[purged]"
    orig = sqlite3.connect(db).execute("SELECT personalization FROM fulfillments").fetchone()[0]
    assert orig == "Secret Customer Name"


def test_prune_and_age(ready, tmp_path):
    db = ready / "data" / "mm.db"
    bdir = tmp_path / "b"
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for i in range(5):
        backup.make_backup(db, bdir, keep=3, now=t0 + timedelta(days=i))
    names = [p.name for p in backup.list_backups(bdir)]
    assert len(names) == 3 and names[-1] == "mm-20261205T000000Z.db.gz"
    age = backup.latest_backup_age_days(bdir, now=t0 + timedelta(days=6))
    assert age == pytest.approx(2.0)
    assert backup.latest_backup_age_days(tmp_path / "none") is None


def test_restore(ready, tmp_path):
    db = ready / "data" / "mm.db"
    dest = backup.make_backup(db, tmp_path / "b")
    with pytest.raises(backup.BackupError, match="exists"):
        backup.restore(dest, db)
    target = tmp_path / "new" / "mm.db"
    backup.restore(dest, target)
    assert "runs" in {r[0] for r in sqlite3.connect(target).execute("SELECT name FROM sqlite_master")}


def test_missing_db(tmp_path):
    with pytest.raises(backup.BackupError, match="not found"):
        backup.make_backup(tmp_path / "nope.db", tmp_path / "b")
