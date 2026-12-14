"""Repository layer: the ONLY module allowed to contain SQL.

Contract:
    Repo(conn) exposes typed methods per use case. M0 covers runs, spend,
    and table introspection; later milestones add methods here rather than
    writing SQL anywhere else (a test enforces this).

Failure modes:
    sqlite3 errors propagate unchanged; callers decide whether to retry.
    Nothing here deletes rows: soft-delete via status columns only
    (a test enforces that no DELETE statements exist in this file).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from ..log import utcnow


class Repo:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # --- runs --------------------------------------------------------------
    def start_run(self, run_id: str, command: str) -> None:
        self.conn.execute("INSERT INTO runs(run_id, command, started_at) VALUES (?, ?, ?)",
                          (run_id, command, utcnow()))

    def finish_run(self, run_id: str, status: str) -> None:
        self.conn.execute("UPDATE runs SET finished_at = ?, status = ? WHERE run_id = ?",
                          (utcnow(), status, run_id))

    def get_run(self, run_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()

    # --- spend -------------------------------------------------------------
    def add_spend(self, category: str, amount_usd: float, ref: str | None, run_id: str | None) -> None:
        self.conn.execute("INSERT INTO spend(ts, category, amount_usd, ref, run_id) VALUES (?, ?, ?, ?, ?)",
                          (utcnow(), category, amount_usd, ref, run_id))

    def spend_this_month(self, now: datetime | None = None) -> float:
        now = now or datetime.now(timezone.utc)
        prefix = now.strftime("%Y-%m")
        row = self.conn.execute("SELECT COALESCE(SUM(amount_usd), 0) FROM spend WHERE substr(ts, 1, 7) = ?",
                                (prefix,)).fetchone()
        return float(row[0])

    # --- introspection -----------------------------------------------------
    def table_names(self) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]

    def row_counts(self) -> dict[str, int]:
        return {t: self.conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in self.table_names()}

    # --- privacy -----------------------------------------------------------
    def purge_personalization(self) -> int:
        """Blank all customer personalization text (used on backup copies)."""
        cur = self.conn.execute(
            "UPDATE fulfillments SET personalization = '[purged]', purged_at = ? "
            "WHERE personalization IS NOT NULL AND personalization != '[purged]'", (utcnow(),))
        return cur.rowcount
