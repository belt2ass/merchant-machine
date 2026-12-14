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

import json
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

    # --- personas & niches --------------------------------------------------
    def upsert_persona(self, name: str) -> int:
        key = " ".join(name.lower().split())
        row = self.conn.execute("SELECT id FROM personas WHERE name = ?", (key,)).fetchone()
        if row:
            return row[0]
        return self.conn.execute("INSERT INTO personas(name) VALUES (?)", (key,)).lastrowid

    def upsert_niche(self, seed_term: str, persona_id: int | None, source: str) -> tuple[int, bool]:
        """Returns (niche_id, created). Matching is case-insensitive per persona."""
        row = self.conn.execute(
            "SELECT id FROM niches WHERE lower(seed_term) = lower(?) AND IFNULL(persona_id, 0) = IFNULL(?, 0)",
            (seed_term, persona_id)).fetchone()
        if row:
            return row[0], False
        nid = self.conn.execute(
            "INSERT INTO niches(persona_id, seed_term, source, first_seen) VALUES (?, ?, ?, ?)",
            (persona_id, seed_term, source, utcnow())).lastrowid
        return nid, True

    def add_niche_features(self, niche_id: int, ts: str, source: str, features: dict, raw: dict) -> int:
        cols = ["niche_id", "ts", "source", *features.keys(), "raw_json"]
        vals = [niche_id, ts, source, *features.values(), json.dumps(raw, default=str)]
        sql = f"INSERT INTO niche_features({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        return self.conn.execute(sql, vals).lastrowid

    def latest_features(self, niche_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM niche_features WHERE niche_id = ? ORDER BY ts DESC, id DESC LIMIT 1",
            (niche_id,)).fetchone()

    def niches_with_latest_features(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT n.id, n.seed_term, p.name AS persona, f.ts, f.source, f.demand_proxy, f.listing_count, "
            "f.median_price FROM niches n LEFT JOIN personas p ON p.id = n.persona_id "
            "LEFT JOIN niche_features f ON f.id = (SELECT id FROM niche_features WHERE niche_id = n.id "
            "ORDER BY ts DESC, id DESC LIMIT 1) WHERE n.status != 'killed' ORDER BY n.id").fetchall()

    def scoring_inputs(self) -> list[sqlite3.Row]:
        """Every live niche with its latest feature row (or NULLs) and whether it has been tested."""
        return self.conn.execute(
            "SELECT n.id AS niche_id, n.seed_term, p.name AS persona, f.*, f.id AS feature_id, "
            "EXISTS(SELECT 1 FROM hypotheses h WHERE h.niche_id = n.id AND h.status IN "
            "('published','measuring','winner','killed')) AS tested "
            "FROM niches n LEFT JOIN personas p ON p.id = n.persona_id "
            "LEFT JOIN niche_features f ON f.id = (SELECT id FROM niche_features WHERE niche_id = n.id "
            "ORDER BY ts DESC, id DESC LIMIT 1) WHERE n.status NOT IN ('killed', 'blocked') ORDER BY n.id").fetchall()

    def add_score(self, niche_id: int, model_version: str, score: float | None, components: dict,
                  feature_row_ids: list[int]) -> int:
        return self.conn.execute(
            "INSERT INTO scores(niche_id, ts, model_version, score, components_json, feature_row_ids) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (niche_id, utcnow(), model_version, -1.0 if score is None else score,
             json.dumps(components), json.dumps(feature_row_ids))).lastrowid

    # --- fetch log -------------------------------------------------------------
    def log_fetch(self, run_id: str | None, source: str, request_key: str, status: str,
                  detail: str | None = None) -> None:
        self.conn.execute("INSERT INTO fetch_log(run_id, source, request_key, fetched_at, status, detail) "
                          "VALUES (?, ?, ?, ?, ?, ?)", (run_id, source, request_key, utcnow(), status, detail))

    def fetch_seen(self, request_key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM fetch_log WHERE request_key = ? AND status = 'ok' "
                                 "ORDER BY id DESC LIMIT 1", (request_key,)).fetchone()

    # --- events ----------------------------------------------------------------
    def upsert_event(self, name: str, date_rule: str, category: str, onset_days: int,
                     lead_days: int, source: str) -> None:
        self.conn.execute(
            "INSERT INTO events(name, date_rule, category, demand_onset_offset_days, lead_days, source) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET date_rule = excluded.date_rule, "
            "category = excluded.category, demand_onset_offset_days = excluded.demand_onset_offset_days, "
            "lead_days = excluded.lead_days, source = excluded.source",
            (name, date_rule, category, onset_days, lead_days, source))

    def event_names(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT name FROM events ORDER BY name")]

    # --- compliance + decisions -------------------------------------------------
    def add_compliance_flag(self, hypothesis_id: int | None, flag_type: str, term: str, matched: str,
                            severity: str, source_url: str | None) -> int:
        return self.conn.execute(
            "INSERT INTO compliance_flags(hypothesis_id, flag_type, term, matched, source_url, severity, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (hypothesis_id, flag_type, term, matched, source_url, severity, utcnow())).lastrowid

    def get_flag(self, flag_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM compliance_flags WHERE id = ?", (flag_id,)).fetchone()

    def unresolved_flags(self, hypothesis_id: int | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM compliance_flags WHERE resolved_by_decision_id IS NULL"
        args: tuple = ()
        if hypothesis_id is not None:
            sql += " AND hypothesis_id = ?"
            args = (hypothesis_id,)
        return self.conn.execute(sql + " ORDER BY id", args).fetchall()

    def resolve_flag(self, flag_id: int, decision_id: int) -> None:
        self.conn.execute("UPDATE compliance_flags SET resolved_by_decision_id = ? WHERE id = ?",
                          (decision_id, flag_id))

    def add_decision(self, hypothesis_id: int | None, action: str, reason: str,
                     model_version: str | None, actor: str) -> int:
        return self.conn.execute(
            "INSERT INTO decisions(ts, hypothesis_id, action, reason, model_version, actor) "
            "VALUES (?, ?, ?, ?, ?, ?)", (utcnow(), hypothesis_id, action, reason, model_version, actor)).lastrowid

    def decisions(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM decisions ORDER BY id").fetchall()

    # --- transactions ----------------------------------------------------------
    def begin(self) -> None:
        self.conn.execute("BEGIN")

    def commit(self) -> None:
        self.conn.execute("COMMIT")

    def rollback(self) -> None:
        if self.conn.in_transaction:
            self.conn.execute("ROLLBACK")

    # --- privacy -----------------------------------------------------------
    def purge_personalization(self) -> int:
        """Blank all customer personalization text (used on backup copies)."""
        cur = self.conn.execute(
            "UPDATE fulfillments SET personalization = '[purged]', purged_at = ? "
            "WHERE personalization IS NOT NULL AND personalization != '[purged]'", (utcnow(),))
        return cur.rowcount
