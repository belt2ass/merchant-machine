"""SQLite connection + forward-only migrations.

Contract:
    connect(path) -> sqlite3.Connection with foreign keys ON, WAL mode,
    Row factory. migrate(conn, migrations_dir) applies every *.sql file whose
    stem isn't in schema_migrations, in filename order, each in its own
    transaction, and returns the list of versions applied.

Failure modes:
    A failing migration raises MigrationError naming the file; that file's
    changes are rolled back and later files are not applied. Migrations are
    never edited after they ship: add a new numbered file instead.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..log import utcnow


class MigrationError(Exception):
    pass


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)  # explicit transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def applied_versions(conn: sqlite3.Connection) -> set[str]:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
    if not exists:
        return set()
    return {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}


def pending(conn: sqlite3.Connection, migrations_dir: Path) -> list[Path]:
    done = applied_versions(conn)
    return [p for p in sorted(migrations_dir.glob("*.sql")) if p.stem not in done]


def _statements(sql: str) -> list[str]:
    """Split a script into statements, dropping PRAGMAs (set per-connection instead)."""
    out, buf = [], []
    for line in sql.splitlines():
        buf.append(line)
        if line.rstrip().endswith(";"):
            stmt = "\n".join(buf).strip()
            buf = []
            body = "\n".join(l for l in stmt.splitlines() if not l.strip().startswith("--")).strip()
            if body and not body.upper().startswith("PRAGMA"):
                out.append(stmt)
    if "\n".join(buf).strip():
        raise MigrationError("trailing SQL without a terminating ';'")
    return out


def migrate(conn: sqlite3.Connection, migrations_dir: Path) -> list[str]:
    applied = []
    for path in pending(conn, migrations_dir):
        try:
            stmts = _statements(path.read_text())
            conn.execute("BEGIN")
            for s in stmts:
                conn.execute(s)
            conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                         (path.stem, utcnow()))
            conn.execute("COMMIT")
        except Exception as e:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"{path.name}: {e}") from e
        applied.append(path.stem)
    return applied
