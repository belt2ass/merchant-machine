import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mm import config, cost
from mm.db import migrate as dbm
from mm.db.repo import Repo

SRC = Path(__file__).resolve().parents[1] / "src" / "mm"
EXPECTED_TABLES = {
    "schema_migrations", "runs", "fetch_log", "personas", "niches", "niche_features", "events",
    "winner_patterns", "review_gaps", "lexicon", "scores", "hypotheses", "assets", "listings",
    "outcomes", "fulfillments", "samples", "pins", "decisions", "compliance_flags", "spend",
    "model_versions"}


def test_migrate_creates_schema_and_is_idempotent(root):
    conn = dbm.connect(root / "data" / "mm.db")
    assert dbm.migrate(conn, root / "migrations") == sorted(p.stem for p in (root / "migrations").glob("*.sql"))
    assert set(Repo(conn).table_names()) == EXPECTED_TABLES
    assert dbm.migrate(conn, root / "migrations") == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_failed_migration_rolls_back(root):
    conn = dbm.connect(root / "data" / "mm.db")
    dbm.migrate(conn, root / "migrations")
    (root / "migrations" / "0002_bad.sql").write_text(
        "CREATE TABLE ok_table (id INTEGER);\nCREATE TABLE broken (;\n")
    with pytest.raises(dbm.MigrationError, match="0002_bad"):
        dbm.migrate(conn, root / "migrations")
    assert "ok_table" not in Repo(conn).table_names()
    assert "0002_bad" not in dbm.applied_versions(conn)


def test_trailing_sql_rejected():
    with pytest.raises(dbm.MigrationError, match="terminating"):
        dbm._statements("CREATE TABLE a (id INTEGER);\nCREATE TABLE b (id INTEGER)")


def test_niche_uniqueness_handles_null_persona(ready):
    conn = dbm.connect(ready / "data" / "mm.db")
    ins = "INSERT INTO niches(seed_term, source, first_seen) VALUES (?, 'csv', '2026-12-14')"
    conn.execute(ins, ("Dispatcher Gift",))
    with pytest.raises(Exception, match="UNIQUE"):
        conn.execute(ins, ("dispatcher gift",))


def test_runs_and_spend(ready):
    conn = dbm.connect(ready / "data" / "mm.db")
    repo = Repo(conn)
    repo.start_run("r1", "doctor")
    repo.finish_run("r1", "ok")
    assert repo.get_run("r1")["status"] == "ok"
    repo.add_spend("image_gen", 1.25, "x", "r1")
    conn.execute("INSERT INTO spend(ts, category, amount_usd) VALUES ('2020-01-01T00:00:00+00:00', 'llm', 99)")
    assert repo.spend_this_month() == pytest.approx(1.25)
    assert repo.spend_this_month(datetime(2020, 1, 5, tzinfo=timezone.utc)) == 99
    assert repo.row_counts()["spend"] == 2


def test_cost_ceiling(ready):
    cfg = config.load(ready)
    repo = Repo(dbm.connect(cfg.path("db")))
    cost.charge(repo, cfg, "llm", 49.0)
    assert cost.remaining(repo, cfg) == pytest.approx(1.0)
    with pytest.raises(cost.SpendCeilingExceeded, match="only \\$1.00 left"):
        cost.charge(repo, cfg, "image_gen", 2.0)
    assert repo.spend_this_month() == pytest.approx(49.0)  # refusal recorded nothing
    cost.charge(repo, cfg, "llm", 1.0)  # exactly at the ceiling is allowed
    with pytest.raises(ValueError):
        cost.charge(repo, cfg, "llm", -1)


def test_purge_personalization(ready):
    conn = dbm.connect(ready / "data" / "mm.db")
    _seed_fulfillment(conn)
    assert Repo(conn).purge_personalization() == 1
    assert conn.execute("SELECT personalization FROM fulfillments").fetchone()[0] == "[purged]"
    assert Repo(conn).purge_personalization() == 0


def _seed_fulfillment(conn, text="Nurse Jessica NICU"):
    conn.execute("INSERT INTO niches(id, seed_term, source, first_seen) VALUES (1, 'x', 'csv', 't')")
    conn.execute("INSERT INTO hypotheses(id, niche_id, product_type, price, cost_estimate, created_at) "
                 "VALUES (1, 1, 'pod_mug', 18, 7, 't')")
    conn.execute("INSERT INTO listings(id, hypothesis_id, storefront, owner_system, idempotency_key, title, "
                 "tags_json, keyword_set_json, ai_disclosure) VALUES (1, 1, 'etsy', 'printify', 'k1', 't', "
                 "'[]', '[]', 'AI-assisted')")
    conn.execute("INSERT INTO fulfillments(listing_id, external_order_id, received_at, personalization, due_by) "
                 "VALUES (1, 'o1', 't', ?, 't')", (text,))


SQL = re.compile(r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.I)


def test_no_sql_outside_db_package():
    offenders = [p.name for p in SRC.rglob("*.py") if "db" not in p.relative_to(SRC).parts
                 and SQL.search(p.read_text())]
    assert offenders == []


def test_repo_never_deletes():
    assert not re.search(r"\bDELETE\s+FROM\b", (SRC / "db" / "repo.py").read_text(), re.I)
