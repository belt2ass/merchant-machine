import json
import subprocess

from mm import secrets_check as sc
from mm.log import start_run


def test_blocked_names():
    for bad in (".env", "sub/.env.local", "data/mm.db", "x.sqlite", "backups/mm-1.db.gz", "logs/2026.jsonl",
                "data/mm.db-wal"):
        assert sc.blocked_name(bad), bad
    for ok in (".env.example", "src/mm/db/repo.py", "config/settings.yaml", "docs/database.md"):
        assert sc.blocked_name(ok) is None, ok


def test_content_patterns():
    files = {
        "a.py": "x = 1\nkey = '-----BEGIN RSA " + "PRIVATE KEY-----'\n",
        "b.txt": "token ghp_" + "a" * 36,
        "c.yaml": "ETSY_API_KEY: " + "abcdefghijklmnop1234",
        "d.md": "set ETSY_API_KEY in your .env file",  # mention, not a value
        "e.txt": "AKIA" + "B" * 16,
    }
    found = {(f.path, f.reason) for f in sc.scan(files)}
    assert ("a.py", "private key") in found
    assert ("b.txt", "GitHub token") in found
    assert ("c.yaml", "assigned secret") in found
    assert ("e.txt", "AWS access key") in found
    assert not any(p == "d.md" for p, _ in found)


def test_check_staged_real_git(root):
    (root / "ok.txt").write_text("hello")
    (root / ".env").write_text("ETSY_API_KEY=" + "abcdefghijklmnopqrstu")
    subprocess.run(["git", "add", "-f", "ok.txt", ".env"], cwd=root, check=True)
    findings = sc.check_staged(root)
    assert [f.path for f in findings] == [".env"]


def test_hook_blocks_commit(ready):
    (ready / "leak.py").write_text("ANTHROPIC = 'sk-ant-" + "x" * 30 + "'\n")
    subprocess.run(["git", "add", "leak.py"], cwd=ready, check=True)
    r = subprocess.run(["git", "commit", "-qm", "leak"], cwd=ready, capture_output=True, text=True)
    assert r.returncode != 0 and "Anthropic key" in r.stderr


def test_log_jsonl_and_redaction(tmp_path):
    log = start_run(tmp_path / "logs", "doctor")
    log.info("hello", api_key="hidden", count=3)
    log.warn("w")
    log.error("e")
    lines = [json.loads(l) for l in log.path.read_text().splitlines()]
    assert [l["level"] for l in lines] == ["info", "warn", "error"]
    assert all(l["run_id"] == log.run_id for l in lines)
    assert lines[0]["api_key"] == "[redacted]" and "hidden" not in log.path.read_text() and lines[0]["count"] == 3
