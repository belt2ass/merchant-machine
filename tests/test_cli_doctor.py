import subprocess

from mm import config, doctor
from mm.cli import main
from mm.db import migrate as dbm
from mm.db.repo import Repo


def statuses(root):
    return {c.name: c.status for c in doctor.run_checks(root)}


def test_doctor_fails_before_init_passes_after(root):
    s = statuses(root)
    assert s["directories"] == "FAIL" and s["database"] == "FAIL"
    doctor.init(root)
    s = statuses(root)
    assert "FAIL" not in s.values(), s
    assert s["git hook"] == "OK" and s["backup"] == "WARN"


def test_cli_end_to_end(root, capsys):
    assert main(["--root", str(root), "doctor"]) == 1
    assert main(["--root", str(root), "init"]) == 0
    assert main(["--root", str(root), "backup"]) == 0
    assert main(["--root", str(root), "doctor"]) == 0
    out = capsys.readouterr().out
    assert "PASSED" in out and "customer text purged" in out
    conn = dbm.connect(root / "data" / "mm.db")
    cmds = [r["command"] for r in conn.execute("SELECT command, status FROM runs")]
    assert cmds == ["backup", "doctor"]
    assert (root / "logs").exists()


def test_cli_restore_refuses_existing(ready, capsys):
    assert main(["--root", str(ready), "backup"]) == 0
    f = next((ready / "backups").iterdir())
    assert main(["--root", str(ready), "restore", str(f)]) == 1
    assert "move it aside" in capsys.readouterr().err


def test_doctor_bad_config(root, capsys):
    (root / "config" / "scoring.yaml").write_text("{}")
    assert main(["--root", str(root), "doctor"]) == 1
    assert "model_version" in capsys.readouterr().out
    assert main(["--root", str(root), "backup"]) == 1


def test_tracked_env_is_fail(ready):
    (ready / ".env").write_text("X=1")
    subprocess.run(["git", "add", "-f", ".env"], cwd=ready, check=True)
    assert statuses(ready)["secrets"] == "FAIL"


def test_enabled_source_without_key_fails(ready):
    p = ready / "config" / "settings.yaml"
    p.write_text(p.read_text().replace("etsy_api:   {enabled: false", "etsy_api:   {enabled: true"))
    assert statuses(ready)["data sources"] == "FAIL"
    (ready / ".env").write_text("ETSY_API_KEY=abc")
    assert statuses(ready)["data sources"] == "OK"


def test_spend_over_ceiling_fails(ready):
    cfg = config.load(ready)
    Repo(dbm.connect(cfg.path("db"))).add_spend("llm", 60, None, None)
    assert statuses(ready)["spend"] == "FAIL"


def test_old_backup_warns(ready):
    from datetime import datetime, timedelta, timezone
    from mm import backup
    backup.make_backup(ready / "data" / "mm.db", ready / "backups",
                       now=datetime.now(timezone.utc) - timedelta(days=10))
    c = [c for c in doctor.run_checks(ready) if c.name == "backup"][0]
    assert c.status == "WARN" and "10." in c.detail
