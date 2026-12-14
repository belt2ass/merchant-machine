import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from mm.cli import main
from mm.db import migrate as dbm
from mm.db.repo import Repo
from mm.sensing import csv_import as ci
from mm.sensing import ingest as ing
from mm.sensing.base import SourceError

REPO = Path(__file__).resolve().parents[1]
FORMATS = yaml.safe_load((REPO / "config" / "csv_formats.yaml").read_text())["formats"]


@pytest.mark.parametrize("raw,expected", [
    ("1,234", 1234), ("$12.99", 12.99), ("45%", 0.45), ("12.3k", 12300), ("2M", 2_000_000),
    ("", None), ("N/A", None), (None, None), ("  -  ", None), ("-3.5", -3.5), ("€9", 9)])
def test_parse_number(raw, expected):
    assert ci.parse_number(raw) == (pytest.approx(expected) if expected is not None else None)


def test_parse_number_rejects_text():
    with pytest.raises(ValueError):
        ci.parse_number("lots")


def test_detect_format():
    assert ci.detect_format(["Seed Term", "Demand"], FORMATS) == "generic"
    assert ci.detect_format(["Keyword", "Searches", "Competition"], FORMATS) == "erank_keyword_tool"
    assert ci.detect_format(["Keyword Phrase", "Search Volume"], FORMATS) == "helium10_cerebro"
    assert ci.detect_format(["foo", "bar"], FORMATS) is None


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_load_generic_with_messy_rows(tmp_path):
    p = write(tmp_path, "n.csv",
              "Seed Term,Persona,Demand Proxy,Listing Count,Median Price\n"
              "  NICU   nurse gift ,Nurses,\"1,200\",4.2k,$19.99\n"
              ",nurses,5,5,5\n"
              "dispatcher mug,,lots,10,$15\n"
              "teacher tote,Teachers,N/A,,\n")
    r = ci.load(p, FORMATS)
    assert r.format == "generic" and r.rows_read == 4 and not r.unverified_format
    assert [x.seed_term for x in r.records] == ["NICU nurse gift", "teacher tote"]
    first = r.records[0]
    assert first.persona == "Nurses"
    assert first.features == {"demand_proxy": 1200, "listing_count": 4200, "median_price": 19.99}
    assert r.records[1].features["demand_proxy"] is None
    assert [row for row, _ in r.skipped] == [3, 4]
    assert "demand_proxy" in r.skipped[1][1]


def test_unverified_format_flagged(tmp_path):
    p = write(tmp_path, "e.csv", "Keyword,Searches,Competition,Trend\nbee logbook,120,800,5%\n")
    r = ci.load(p, FORMATS)
    assert r.format == "erank_keyword_tool" and r.unverified_format
    assert r.records[0].features == {"demand_proxy": 120, "listing_count": 800, "trend_slope": 0.05}


def test_load_errors(tmp_path):
    with pytest.raises(SourceError, match="no known format.*'foo'"):
        ci.load(write(tmp_path, "a.csv", "foo,bar\n1,2\n"), FORMATS)
    with pytest.raises(SourceError, match="no header"):
        ci.load(write(tmp_path, "b.csv", ""), FORMATS)
    with pytest.raises(SourceError, match="unknown format"):
        ci.load(write(tmp_path, "c.csv", "seed_term\nx\n"), FORMATS, "nope")
    with pytest.raises(SourceError, match="needs a seed-term"):
        ci.load(write(tmp_path, "d.csv", "foo\nx\n"), FORMATS, "generic")
    with pytest.raises(SourceError, match="can't read"):
        ci.load(tmp_path / "missing.csv", FORMATS)


def test_ingest_writes_db_and_blocks_duplicates(ready, tmp_path):
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    p = write(tmp_path, "n.csv", "seed_term,persona,demand_proxy\nA gift,nurses,10\nb gift,,20\n")
    asof = datetime(2026, 12, 1, tzinfo=timezone.utc)
    res = ing.ingest_file(repo, p, FORMATS, None, as_of=asof)
    assert (res.niches_created, res.features_added) == (2, 2)
    with pytest.raises(ing.AlreadyImported, match="--force"):
        ing.ingest_file(repo, p, FORMATS, None)
    res = ing.ingest_file(repo, p, FORMATS, None, force=True)
    assert (res.niches_created, res.features_added) == (0, 2)  # same niches, new observations
    rows = repo.niches_with_latest_features()
    assert [(r["seed_term"], r["persona"]) for r in rows] == [("A gift", "nurses"), ("b gift", None)]
    f = repo.latest_features(rows[0]["id"])
    assert json.loads(f["raw_json"])["seed_term"] == "A gift"
    counts = repo.row_counts()
    assert counts["niche_features"] == 4 and counts["personas"] == 1


def test_ingest_failure_is_logged_and_writes_nothing(ready, tmp_path):
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    with pytest.raises(SourceError):
        ing.ingest_file(repo, write(tmp_path, "x.csv", "foo\n1\n"), FORMATS, None)
    counts = repo.row_counts()
    assert counts["niches"] == 0 and counts["fetch_log"] == 1


def test_ingest_rolls_back_midway(ready, tmp_path, monkeypatch):
    repo = Repo(dbm.connect(ready / "data" / "mm.db"))
    calls = {"n": 0}
    orig = repo.add_niche_features

    def boom(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk full")
        return orig(*a, **k)
    monkeypatch.setattr(repo, "add_niche_features", boom)
    with pytest.raises(RuntimeError):
        ing.ingest_file(repo, write(tmp_path, "n.csv", "seed_term\na\nb\n"), FORMATS)
    assert repo.row_counts()["niches"] == 0  # all-or-nothing


def test_cli_ingest_niches_calendar(ready, tmp_path, capsys):
    p = write(tmp_path, "e.csv", "Keyword,Searches,Competition\nbee logbook,120,800\n")
    assert main(["--root", str(ready), "ingest", str(p), "--as-of", "2026-12-01"]) == 0
    out = capsys.readouterr().out
    assert "new niches 1" in out and "unverified" in out
    assert main(["--root", str(ready), "ingest", str(p)]) == 1
    assert "already imported" in capsys.readouterr().err
    assert main(["--root", str(ready), "niches"]) == 0
    out = capsys.readouterr().out
    assert "bee logbook" in out and "2026-12-01" in out
    assert main(["--root", str(ready), "calendar", "--today", "2026-12-14"]) == 0
    out = capsys.readouterr().out
    assert "LIST NOW  Valentine's Day" in out and "Nurses Week" in out
    assert "Halloween" not in out
    assert main(["--root", str(ready), "calendar", "--all", "--today", "2026-12-14"]) == 0
    assert "Halloween" in capsys.readouterr().out
    conn = dbm.connect(ready / "data" / "mm.db")
    assert "Nurses Week" in Repo(conn).event_names()


def test_cli_needs_init(root, capsys):
    p = write(root, "n.csv", "seed_term\nx\n")
    assert main(["--root", str(root), "ingest", str(p)]) == 1
    assert "mm init" in capsys.readouterr().err
    assert main(["--root", str(root), "niches"]) == 1


def test_cli_niches_empty(ready, capsys):
    assert main(["--root", str(ready), "niches"]) == 0
    assert "No niches yet" in capsys.readouterr().out
