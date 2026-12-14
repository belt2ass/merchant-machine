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

    def feature_rows(self, niche_id: int) -> list[sqlite3.Row]:
        """All feature rows for a niche, newest first (scoring merges them field by field)."""
        return self.conn.execute("SELECT * FROM niche_features WHERE niche_id = ? ORDER BY ts DESC, id DESC",
                                 (niche_id,)).fetchall()

    # ---- intel (M6)
    def add_winner_pattern(self, niche_id: int, source: str, pattern: dict, raw: dict) -> int:
        cols = ["niche_id", "source", *pattern.keys(), "raw_json", "created_at"]
        vals = [niche_id, source, *pattern.values(), json.dumps(raw, default=str), utcnow()]
        return self.conn.execute(f"INSERT INTO winner_patterns({', '.join(cols)}) VALUES "
                                 f"({', '.join('?' * len(cols))})", vals).lastrowid

    def patterns_for(self, niche_id: int, since: str | None = None) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM winner_patterns WHERE niche_id = ? AND created_at >= ? ORDER BY id",
                                 (niche_id, since or "")).fetchall()

    def add_review_gap(self, niche_id: int, gap: str, count: int, quotes: list[str], source: str) -> int:
        return self.conn.execute(
            "INSERT INTO review_gaps(niche_id, gap, count, example_quotes_json, ts, source) VALUES (?, ?, ?, ?, ?, ?)",
            (niche_id, gap, count, json.dumps(quotes), utcnow(), source)).lastrowid

    def review_gaps_for(self, niche_id: int) -> list[sqlite3.Row]:
        """Latest count per gap (most recent mining run wins)."""
        return self.conn.execute(
            "SELECT g.* FROM review_gaps g WHERE g.niche_id = ? AND g.id = (SELECT id FROM review_gaps WHERE "
            "niche_id = g.niche_id AND gap = g.gap ORDER BY ts DESC, id DESC LIMIT 1) ORDER BY g.count DESC",
            (niche_id,)).fetchall()

    # ---- outcomes (M6). Cumulative snapshots; the learning layer computes deltas.
    def add_outcome(self, listing_id: int, ts: str, source: str, values: dict, raw: dict) -> int:
        cols = ["listing_id", "ts", "source", *values.keys(), "raw_json"]
        return self.conn.execute(f"INSERT INTO outcomes({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 [listing_id, ts, source, *values.values(), json.dumps(raw, default=str)]).lastrowid

    def outcome_rows(self, listing_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM outcomes WHERE listing_id = ? ORDER BY ts DESC, id DESC",
                                 (listing_id,)).fetchall()

    def live_listings(self, storefront: str | None = None) -> list[sqlite3.Row]:
        sql = ("SELECT l.*, h.product_type, h.theme, h.niche_id FROM listings l JOIN hypotheses h "
               "ON h.id = l.hypothesis_id WHERE l.status IN ('live', 'inactive')")
        args: tuple = ()
        if storefront:
            sql += " AND l.storefront = ?"
            args = (storefront,)
        return self.conn.execute(sql + " ORDER BY l.id", args).fetchall()

    def listings_for_hypothesis(self, hyp_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM listings WHERE hypothesis_id = ? ORDER BY id", (hyp_id,)).fetchall()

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

    # --- hypotheses + assets -------------------------------------------------
    def get_niche(self, niche_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM niches WHERE id = ?", (niche_id,)).fetchone()

    def latest_score(self, niche_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM scores WHERE niche_id = ? ORDER BY ts DESC, id DESC LIMIT 1",
                                 (niche_id,)).fetchone()

    def add_hypothesis(self, niche_id: int, persona_id: int | None, event_id: int | None, product_type: str,
                       theme: str, price: float, cost_estimate: float, personalized: bool,
                       score_id: int | None, status: str, parent_id: int | None = None,
                       bulk_tier: str | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO hypotheses(niche_id, persona_id, event_id, product_type, theme, art_style_id, price, "
            "cost_estimate, personalized, score_id, status, created_at, parent_id, bulk_tier) "
            "VALUES (?, ?, ?, ?, ?, 'procedural', ?, ?, ?, ?, ?, ?, ?, ?)",
            (niche_id, persona_id, event_id, product_type, theme, price, cost_estimate, int(personalized),
             score_id, status, utcnow(), parent_id, bulk_tier)).lastrowid

    def children_of(self, hyp_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM hypotheses WHERE parent_id = ? ORDER BY id", (hyp_id,)).fetchall()

    def get_hypothesis(self, hyp_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM hypotheses WHERE id = ?", (hyp_id,)).fetchone()

    def list_hypotheses(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT h.*, n.seed_term FROM hypotheses h JOIN niches n ON n.id = h.niche_id ORDER BY h.id").fetchall()

    def set_hypothesis_status(self, hyp_id: int, status: str) -> None:
        self.conn.execute("UPDATE hypotheses SET status = ? WHERE id = ?", (status, hyp_id))

    def add_asset(self, hypothesis_id: int, kind: str, path: str, provider: str | None, provider_license: str | None,
                  prompt: str | None, cost_usd: float, phash: str | None, qa_status: str, qa_detail: str | None) -> int:
        return self.conn.execute(
            "INSERT INTO assets(hypothesis_id, kind, path, provider, provider_license, prompt, cost_usd, phash, "
            "qa_status, qa_detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (hypothesis_id, kind, path, provider, provider_license, prompt, cost_usd, phash, qa_status, qa_detail,
             utcnow())).lastrowid

    def retire_assets(self, hypothesis_id: int) -> None:
        """Soft-retire earlier assets when a hypothesis is rebuilt (never deleted)."""
        self.conn.execute("UPDATE assets SET status = 'superseded' WHERE hypothesis_id = ? AND status = 'active'",
                          (hypothesis_id,))

    def assets_for(self, hypothesis_id: int, active_only: bool = True) -> list[sqlite3.Row]:
        sql = "SELECT * FROM assets WHERE hypothesis_id = ?" + (" AND status = 'active'" if active_only else "")
        return self.conn.execute(sql + " ORDER BY id", (hypothesis_id,)).fetchall()

    def phash_exists_elsewhere(self, phash: str, hypothesis_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM assets WHERE phash = ? AND hypothesis_id != ? AND status = 'active' "
                                 "LIMIT 1", (phash, hypothesis_id)).fetchone()

    def event_id(self, name: str) -> int | None:
        row = self.conn.execute("SELECT id FROM events WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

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
                     model_version: str | None, actor: str, listing_id: int | None = None) -> int:
        return self.conn.execute(
            "INSERT INTO decisions(ts, hypothesis_id, action, reason, model_version, actor, listing_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (utcnow(), hypothesis_id, action, reason, model_version, actor, listing_id)).lastrowid

    def listing_decision(self, listing_id: int, action: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM decisions WHERE listing_id = ? AND action = ? ORDER BY id DESC LIMIT 1",
                                 (listing_id, action)).fetchone()

    # ---- listings (M5)
    def add_listing(self, hypothesis_id: int, storefront: str, key: str, title: str, description: str,
                    tags: list[str], keyword_set: dict, ai_disclosure: str, price: float, personalized: bool) -> int:
        return self.conn.execute(
            "INSERT INTO listings(hypothesis_id, storefront, owner_system, idempotency_key, title, description, "
            "tags_json, keyword_set_json, ai_disclosure, price, personalized, created_at, status) "
            "VALUES (?, ?, 'mm', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft')",
            (hypothesis_id, storefront, key, title, description, json.dumps(tags), json.dumps(keyword_set),
             ai_disclosure, price, int(personalized), utcnow())).lastrowid

    def get_listing(self, listing_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()

    def listing_by_key(self, key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM listings WHERE idempotency_key = ?", (key,)).fetchone()

    def listing_by_external(self, storefront: str, external_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM listings WHERE storefront = ? AND external_id = ?",
                                 (storefront, str(external_id))).fetchone()

    def list_listings(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT l.*, h.product_type, h.theme FROM listings l "
                                 "JOIN hypotheses h ON h.id = l.hypothesis_id ORDER BY l.id").fetchall()

    def open_drafts(self, hypothesis_id: int, storefront: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM listings WHERE hypothesis_id = ? AND storefront = ? AND status = 'draft'",
                                 (hypothesis_id, storefront)).fetchall()

    def set_listing(self, listing_id: int, **fields) -> None:
        allowed = {"status", "external_id", "url", "progress_json", "last_error", "published_at"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"not settable: {bad}")
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE listings SET {cols} WHERE id = ?", (*fields.values(), listing_id))

    def published_since(self, storefront: str, since_iso: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM listings WHERE storefront = ? AND published_at >= ?",
                                 (storefront, since_iso)).fetchone()[0]

    # ---- fulfillments (M5)
    def add_fulfillment(self, listing_id: int, order_id: str, received_at: str, personalization: str | None,
                        names_count: int | None, due_by: str, routed_to: str) -> int | None:
        """Returns the new id, or None if this order line was already queued (idempotent)."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO fulfillments(listing_id, external_order_id, received_at, personalization, "
            "names_count, due_by, routed_to) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (listing_id, order_id, received_at, personalization, names_count, due_by, routed_to))
        return cur.lastrowid if cur.rowcount else None

    def get_fulfillment(self, fid: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM fulfillments WHERE id = ?", (fid,)).fetchone()

    def list_fulfillments(self, open_only: bool = True) -> list[sqlite3.Row]:
        sql = ("SELECT f.*, l.title, l.hypothesis_id FROM fulfillments f JOIN listings l ON l.id = f.listing_id"
               + (" WHERE f.status NOT IN ('sent', 'delivered')" if open_only else "") + " ORDER BY f.due_by")
        return self.conn.execute(sql).fetchall()

    def set_fulfillment(self, fid: int, **fields) -> None:
        allowed = {"status", "compliance_status", "output_asset_id", "personalization", "names_count"}
        if set(fields) - allowed:
            raise ValueError(f"not settable: {set(fields) - allowed}")
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE fulfillments SET {cols} WHERE id = ?", (*fields.values(), fid))

    def latest_order_received(self) -> str | None:
        return self.conn.execute("SELECT MAX(received_at) FROM fulfillments").fetchone()[0]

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
