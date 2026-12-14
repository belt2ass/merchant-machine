"""`mm` command-line entry point.

Contract:
    main(argv) -> exit code. Every command runs inside a logged run (run_id
    in logs/ and, once the DB exists, in the runs table).

Commands (M0): init, doctor, backup, restore.

Failure modes:
    Known errors (config, migration, backup) print one clear line and exit 1;
    unexpected exceptions are logged with the run_id and re-raised.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, backup, config, doctor
from .db import migrate as dbm
from .db.repo import Repo
from .log import start_run

SYMBOL = {doctor.OK: "✓", doctor.WARN: "!", doctor.FAIL: "✗"}


def cmd_init(root: Path, args, log) -> int:
    for line in doctor.init(root):
        print(f"  {line}")
    print("Initialized. Next: mm doctor")
    return 0


def cmd_doctor(root: Path, args, log) -> int:
    results = doctor.run_checks(root)
    print(f"Merchant Machine {__version__}  ·  {root}\n")
    for c in results:
        print(f"  {SYMBOL[c.status]} {c.status:4s}  {c.name:13s} {c.detail}")
        log.info("doctor_check", check=c.name, status=c.status, detail=c.detail)
    fails = sum(c.status == doctor.FAIL for c in results)
    warns = sum(c.status == doctor.WARN for c in results)
    print(f"\n{'FAILED' if fails else 'PASSED'}: {fails} fail, {warns} warn")
    return 1 if fails else 0


def cmd_backup(root: Path, args, log) -> int:
    cfg = config.load(root)
    dest = backup.make_backup(cfg.path("db"), cfg.path("backup_dir"), keep=cfg.get("backup.keep"))
    log.info("backup_written", path=str(dest), bytes=dest.stat().st_size)
    print(f"Backup written: {dest}  ({dest.stat().st_size / 1024:.0f} KB, customer text purged)")
    return 0


def cmd_restore(root: Path, args, log) -> int:
    cfg = config.load(root)
    backup.restore(Path(args.file), cfg.path("db"))
    log.info("backup_restored", file=args.file)
    print(f"Restored {args.file} -> {cfg.path('db')}. Run  mm init  to apply any newer migrations.")
    return 0


COMMANDS = {"init": cmd_init, "doctor": cmd_doctor, "backup": cmd_backup, "restore": cmd_restore}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mm", description="Merchant Machine")
    p.add_argument("--root", type=Path, help="repo root (default: search upward from cwd)")
    p.add_argument("--version", action="version", version=f"mm {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create dirs, apply migrations, install git hook")
    sub.add_parser("doctor", help="check environment health")
    sub.add_parser("backup", help="write a compressed, privacy-purged DB snapshot")
    r = sub.add_parser("restore", help="restore a backup (DB must not exist)")
    r.add_argument("file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        root = args.root.resolve() if args.root else config.find_root()
        cfg = config.load(root)
    except config.ConfigError as e:
        if args.command == "doctor":  # doctor reports config problems itself
            root = args.root.resolve() if args.root else Path.cwd()
            for c in doctor.run_checks(root):
                print(f"  {SYMBOL[c.status]} {c.status:4s}  {c.name:13s} {c.detail}")
            return 1
        print(f"config error: {e}", file=sys.stderr)
        return 1

    log = start_run(cfg.path("logs"), args.command)
    log.info("run_start", argv=argv if argv is not None else sys.argv[1:])
    db_path = cfg.path("db")
    conn = None
    if db_path.exists():
        conn = dbm.connect(db_path)
        if not dbm.pending(conn, root / "migrations"):
            Repo(conn).start_run(log.run_id, args.command)
        else:
            conn.close()
            conn = None
    status = "failed"
    try:
        rc = COMMANDS[args.command](root, args, log)
        status = "ok" if rc == 0 else "failed"
        return rc
    except (dbm.MigrationError, backup.BackupError, config.ConfigError) as e:
        log.error("command_failed", error=str(e))
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        log.error("command_crashed", error=repr(e))
        raise
    finally:
        log.info("run_end", status=status)
        if conn is not None:
            Repo(conn).finish_run(log.run_id, status)
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
