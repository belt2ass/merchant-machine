"""`mm doctor`: environment health check.

Contract:
    run_checks(root) -> list[Check]. Each Check has a status (OK, WARN, FAIL),
    a name, and a human-readable detail with a fix hint. Never modifies
    anything. `mm init` applies the safe fixes (dirs, migrations, git hook).

Failure modes:
    A check that crashes is reported as FAIL with the exception text; one
    broken check never hides the others.
"""
from __future__ import annotations

import importlib
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import backup, config
from .db import migrate as dbm
from .db.repo import Repo

OK, WARN, FAIL = "OK", "WARN", "FAIL"

# which secret each source needs before it can be enabled
SOURCE_SECRETS = {"etsy_api": ["ETSY_API_KEY"]}


@dataclass
class Check:
    status: str
    name: str
    detail: str


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def check_python(_root, _cfg) -> Check:
    v = sys.version_info
    ok = v >= (3, 11)
    return Check(OK if ok else FAIL, "python", f"{v.major}.{v.minor}.{v.micro}" + ("" if ok else " (need 3.11+)"))


def check_deps(_root, _cfg) -> Check:
    missing = []
    for mod in ("yaml", "PIL"):
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        return Check(FAIL, "dependencies", f"missing {', '.join(missing)}: run  pip install -e .")
    return Check(OK, "dependencies", "PyYAML, Pillow")


def check_dirs(_root, cfg) -> Check:
    bad = []
    for key in ("logs", "out", "cache"):
        p = cfg.path(key)
        if not p.is_dir():
            bad.append(f"{key} missing ({p})")
    db_dir = cfg.path("db").parent
    if not db_dir.is_dir():
        bad.append(f"data dir missing ({db_dir})")
    if bad:
        return Check(FAIL, "directories", "; ".join(bad) + ": run  mm init")
    return Check(OK, "directories", "data, logs, out, cache present")


def check_db(root, cfg) -> Check:
    db = cfg.path("db")
    if not db.exists():
        return Check(FAIL, "database", f"{db} not found: run  mm init")
    conn = dbm.connect(db)
    try:
        pend = dbm.pending(conn, root / "migrations")
        if pend:
            return Check(FAIL, "database", f"{len(pend)} pending migration(s): run  mm init")
        n = len(Repo(conn).table_names())
        return Check(OK, "database", f"{db.relative_to(root) if db.is_relative_to(root) else db}: "
                                     f"schema current, {n} tables")
    finally:
        conn.close()


def check_env(root, cfg) -> Check:
    env = root / ".env"
    tracked = _git(root, "ls-files", "--error-unmatch", ".env").returncode == 0
    if tracked:
        return Check(FAIL, "secrets", ".env is tracked by git! run  git rm --cached .env  and rotate every key in it")
    if not env.exists():
        return Check(WARN, "secrets", "no .env yet (fine until you add API keys; copy .env.example)")
    names = cfg.secret_names_present
    return Check(OK, "secrets", f".env present, not tracked; keys set: {', '.join(names) if names else 'none'}")


def check_hook(root, _cfg) -> Check:
    hooks_dir = _git(root, "rev-parse", "--git-path", "hooks").stdout.strip()
    if not hooks_dir:
        return Check(WARN, "git hook", "not a git repo")
    hook = (root / hooks_dir / "pre-commit")
    src = root / "hooks" / "pre-commit"
    if hook.exists() and src.exists() and hook.read_text() == src.read_text():
        return Check(OK, "git hook", "pre-commit secrets check installed")
    return Check(WARN, "git hook", "secrets check not installed: run  mm init")


def check_backup(_root, cfg) -> Check:
    bdir = cfg.path("backup_dir")
    age = backup.latest_backup_age_days(bdir)
    limit = cfg.get("backup.max_age_days")
    if age is None:
        return Check(WARN, "backup", f"no backups in {bdir}: run  mm backup  "
                                     "(point paths.backup_dir at a synced folder)")
    if age > limit:
        return Check(WARN, "backup", f"newest backup is {age:.1f} days old (limit {limit}): run  mm backup")
    return Check(OK, "backup", f"newest backup {age:.1f} days old")


def check_spend(_root, cfg) -> Check:
    db = cfg.path("db")
    if not db.exists():
        return Check(WARN, "spend", "database missing; skipped")
    conn = dbm.connect(db)
    try:
        spent = Repo(conn).spend_this_month()
    finally:
        conn.close()
    ceiling = cfg.get("cost.monthly_ceiling_usd")
    status = FAIL if spent >= ceiling else WARN if spent >= 0.8 * ceiling else OK
    return Check(status, "spend", f"${spent:.2f} of ${ceiling:.2f} monthly ceiling")


def check_ocr(_root, _cfg) -> Check:
    from .compliance.ocr import get_engine
    if get_engine().name == "none":
        return Check(WARN, "ocr", "no OCR: every image will be BLOCKED by the compliance gate. Install "
                                  "tesseract (mac: brew install tesseract) and  pip install -e '.[ocr]'")
    return Check(OK, "ocr", "tesseract available: text inside images is checked")


def check_sources(_root, cfg) -> Check:
    sources = cfg.get("sources", {})
    enabled = sorted(k for k, v in sources.items() if isinstance(v, dict) and v.get("enabled"))
    missing = [f"{s} needs {k}" for s in enabled for k in SOURCE_SECRETS.get(s, []) if not cfg.secret(k)]
    if missing:
        return Check(FAIL, "data sources", "; ".join(missing))
    return Check(OK, "data sources", f"enabled: {', '.join(enabled) or 'none'}")


CHECKS: list[Callable] = [check_python, check_deps, check_dirs, check_db, check_env,
                          check_hook, check_backup, check_spend, check_ocr, check_sources]


def run_checks(root: Path) -> list[Check]:
    try:
        cfg = config.load(root)
    except config.ConfigError as e:
        return [check_python(root, None), Check(FAIL, "config", str(e))]
    results = [Check(OK, "config", f"settings.yaml + scoring.yaml valid (model {cfg.scoring['model_version']})")]
    for fn in CHECKS:
        try:
            results.append(fn(root, cfg))
        except Exception as e:  # one broken check must not hide the others
            results.append(Check(FAIL, fn.__name__.removeprefix("check_"), f"check crashed: {e}"))
    return results


def init(root: Path) -> list[str]:
    """Apply safe fixes: create dirs, run migrations, install the git hook."""
    cfg = config.load(root)
    done = []
    for key in ("logs", "out", "cache"):
        cfg.path(key).mkdir(parents=True, exist_ok=True)
    conn = dbm.connect(cfg.path("db"))
    try:
        applied = dbm.migrate(conn, root / "migrations")
    finally:
        conn.close()
    done.append(f"migrations applied: {', '.join(applied) if applied else 'none pending'}")
    hooks_dir = _git(root, "rev-parse", "--git-path", "hooks").stdout.strip()
    src = root / "hooks" / "pre-commit"
    if hooks_dir and src.exists():
        dest = root / hooks_dir / "pre-commit"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(src.read_text())
        dest.chmod(0o755)
        done.append("git pre-commit hook installed")
    done.append("directories ready")
    return done
