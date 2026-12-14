"""`mm` command-line entry point.

Contract:
    main(argv) -> exit code. Every command runs inside a logged run (run_id
    in logs/ and, once the DB exists, in the runs table).

Commands: init, doctor, backup, restore (M0); ingest, niches, calendar (M1); check, flags, override (M2); score, plan (M3); propose, build, hypotheses (M4); list, approve, publish, etsy, orders (M5);
research, intel, gaps, outcomes, fanout (M6).

Failure modes:
    Known errors (config, migration, backup) print one clear line and exit 1;
    unexpected exceptions are logged with the run_id and re-raised.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from datetime import date, datetime, timezone

import yaml

from . import __version__, backup, config, doctor
from .calendar import events as cal
from .compliance import gate as cg
from .compliance.ocr import get_engine
from . import cli_intel, cli_publish
from .production import build as prod
from .scoring import allocator as alloc
from .scoring import run as scoring_run
from .db import migrate as dbm
from .sensing import ingest as ing
from .sensing.base import SourceError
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


def _open_db(root: Path, cfg) -> Repo:
    db = cfg.path("db")
    if not db.exists():
        raise config.ConfigError("no database yet: run  mm init")
    conn = dbm.connect(db)
    if dbm.pending(conn, root / "migrations"):
        conn.close()
        raise config.ConfigError("database needs migrating: run  mm init")
    return Repo(conn)


def cmd_ingest(root: Path, args, log) -> int:
    cfg = config.load(root)
    formats = yaml.safe_load((root / "config" / "csv_formats.yaml").read_text())["formats"]
    as_of = (datetime.strptime(args.as_of, "%Y-%m-%d").replace(tzinfo=timezone.utc)
             if args.as_of else None)
    repo = _open_db(root, cfg)
    rc = 0
    try:
        for f in args.files:
            try:
                res = ing.ingest_file(repo, Path(f), formats, log.run_id, args.format, as_of, args.force)
            except SourceError as e:
                print(f"✗ {Path(f).name}: {e}", file=sys.stderr)
                log.error("ingest_failed", file=str(f), error=str(e))
                rc = 1
                continue
            r = res.report
            print(f"✓ {Path(f).name}  [format: {r.format}]")
            print(f"    rows read {r.rows_read} · imported {res.features_added} · "
                  f"new niches {res.niches_created} · skipped {len(r.skipped)}")
            print("    columns used: " + ", ".join(f"{k}←'{v}'" for k, v in r.columns_used.items()))
            if r.unverified_format:
                print("    ! this format mapping is unverified: check the columns above, then set "
                      "verified: true in config/csv_formats.yaml")
            for row, why in r.skipped[:10]:
                print(f"    skipped row {row}: {why}")
            if len(r.skipped) > 10:
                print(f"    ... and {len(r.skipped) - 10} more skipped")
            log.info("ingest_ok", file=str(f), format=r.format, imported=res.features_added,
                     created=res.niches_created, skipped=len(r.skipped))
    finally:
        repo.conn.close()
    return rc


def cmd_niches(root: Path, args, log) -> int:
    cfg = config.load(root)
    repo = _open_db(root, cfg)
    rows = repo.niches_with_latest_features()
    repo.conn.close()
    if not rows:
        print("No niches yet. Import some:  mm ingest templates/niches_template.csv")
        return 0
    print(f"{'id':>4}  {'seed term':42s} {'persona':13s} {'demand':>8} {'listings':>9} {'price':>7}  as of")
    for r in rows:
        fmt = lambda v, p="": "-" if v is None else f"{p}{v:,.0f}" if p == "" else f"{p}{v:.2f}"
        print(f"{r['id']:>4}  {r['seed_term'][:42]:42s} {(r['persona'] or '-')[:13]:13s} "
              f"{fmt(r['demand_proxy']):>8} {fmt(r['listing_count']):>9} {fmt(r['median_price'], '$'):>7}  "
              f"{(r['ts'] or '-')[:10]}")
    return 0


STATUS_LABEL = {"open": "LIST NOW", "late": "LATE", "upcoming": "soon", "underway": "underway"}


def cmd_calendar(root: Path, args, log) -> int:
    cfg = config.load(root)
    events, defaults = cal.load_events(root / "config" / "events.yaml")
    today = date.fromisoformat(args.today) if args.today else date.today()
    ws = cal.windows(events, today, defaults["min_lead_days"])
    shown = ws if args.all else cal.actionable(ws, args.days)
    if cfg.path("db").exists():
        repo = _open_db(root, cfg)
        for e in events:
            repo.upsert_event(e.name, e.rule, e.category, e.onset_days, e.lead_days, "config/events.yaml")
        repo.conn.close()
    print(f"Seasonal calendar · today {today} · "
          f"{'all events' if args.all else f'actionable within {args.days} days'}\n")
    print(f"  {'status':9s} {'event':38s} {'event date':23s} {'buyers start':12s}  listing window")
    for w in shown:
        when = f"{w.start}" + (f" → {w.end}" if w.end != w.start else "")
        flag = " (verify date)" if w.event.verify else ""
        extra = f"  opens in {w.days_until_open}d" if w.status == "upcoming" else ""
        print(f"  {STATUS_LABEL[w.status]:9s} {w.event.name[:38]:38s} {when:23s} {str(w.onset):12s}  "
              f"{w.window_open} → {w.window_close}{extra}{flag}")
    if not shown:
        print("  nothing actionable in this horizon")
    print("\nLIST NOW = inside the window · LATE = past the ideal window but before the event")
    return 0


def _print_result(label: str, res: "cg.GateResult") -> None:
    verdict = "BLOCKED" if res.blocked else ("REVIEW " if res.flags else "PASS   ")
    print(f"{verdict} {label}")
    for f in res.flags:
        sym = "✗" if f.blocks else "!"
        how = f" (near-miss: '{f.matched}')" if f.flag_type == "fuzzy" else ""
        where = "" if f.where == "text" else f" in {f.where}"
        print(f"    {sym} {f.severity:8s} {f.flag_type:15s} '{f.term}'{how}{where}")


def cmd_check(root: Path, args, log) -> int:
    gate = cg.Gate(cg.load_terms(root / "config" / "blocklist"), get_engine())
    items: list[tuple[str, list[str], list[Path]]] = []
    if args.file:
        for line in Path(args.file).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append((line, [line], []))
    if args.text or args.image:
        items.append((" / ".join(args.text) or "(images)", list(args.text), [Path(i) for i in args.image]))
    if not items:
        print("nothing to check: give text, --file, or --image", file=sys.stderr)
        return 1
    blocked = 0
    for label, texts, images in items:
        res = gate.evaluate(texts, images)
        blocked += res.blocked
        _print_result(label[:90], res)
        log.info("compliance_check", label=label[:200], blocked=res.blocked, flags=len(res.flags))
    if len(items) > 1:
        print(f"\n{blocked} of {len(items)} blocked")
    return 1 if blocked else 0


def cmd_flags(root: Path, args, log) -> int:
    repo = _open_db(root, config.load(root))
    rows = repo.unresolved_flags()
    repo.conn.close()
    if not rows:
        print("No unresolved compliance flags.")
        return 0
    print(f"{'flag':>5}  {'hyp':>5}  {'severity':8s} {'type':15s} term")
    for r in rows:
        print(f"{r['id']:>5}  {r['hypothesis_id'] or '-':>5}  {r['severity']:8s} {r['flag_type']:15s} {r['term']}")
    print("\nClear one (only if you're sure):  mm override FLAG --reason \"why this is safe\"")
    return 0


def cmd_override(root: Path, args, log) -> int:
    repo = _open_db(root, config.load(root))
    try:
        did = cg.override(repo, args.flag_id, args.reason)
    except cg.OverrideRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    log.info("compliance_override", flag_id=args.flag_id, decision_id=did)
    print(f"Flag #{args.flag_id} cleared. Decision #{did} records who, when, and why.")
    return 0


def _score(root: Path, args, persist: bool):
    cfg = config.load(root)
    events, defaults = cal.load_events(root / "config" / "events.yaml")
    today = date.fromisoformat(args.today) if args.today else date.today()
    repo = _open_db(root, cfg)
    try:
        return cfg, scoring_run.score_all(repo, cfg, events, today, defaults["min_lead_days"], persist=persist)
    finally:
        repo.conn.close()


def cmd_score(root: Path, args, log) -> int:
    cfg, results = _score(root, args, persist=True)
    if not results:
        print("No niches yet. Import some:  mm ingest FILE.csv")
        return 0
    good = [r for r in results if r.result.scored]
    bad = [r for r in results if not r.result.scored]
    thr = cfg.scoring["threshold"]["min_score"]
    print(f"Niche scores · model {cfg.scoring['model_version']} · threshold {thr}\n")
    if good:
        print(f"  {'#':>3} {'score':>6}  {'seed term':40s} {'demand':>6} {'compet':>6} {'margin':>6} "
              f"{'timing':>6} {'risk':>5}  event")
        for i, r in enumerate(good[:args.top], 1):
            c = r.result.components
            mark = "" if r.result.score >= thr else "  (below threshold)"
            print(f"  {i:>3} {r.result.score:6.3f}  {r.seed_term[:40]:40s} {c['demand']:6.2f} {c['competition']:6.2f} "
                  f"{c['margin']:6.2f} {c['timing']:6.2f} {c['risk']:5.2f}  {r.event or '-'}{mark}")
    if bad:
        print(f"\n  {len(bad)} niche(s) not scored:")
        reasons: dict[str, int] = {}
        for r in bad:
            reasons[r.result.blocked_reason] = reasons.get(r.result.blocked_reason, 0) + 1
        for why, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
            print(f"    {n:>3} × {why}")
    log.info("score_run", scored=len(good), unscored=len(bad))
    return 0


def cmd_plan(root: Path, args, log) -> int:
    cfg, results = _score(root, args, persist=False)
    cands = [alloc.Candidate(r.niche_id, r.seed_term, r.result.score, r.tested, r.event_open)
             for r in results if r.result.scored and r.result.score >= cfg.scoring["threshold"]["min_score"]]
    plan = alloc.allocate(cands, args.hours, cfg.scoring["allocation"])
    print(f"Weekly plan · {args.hours:g} design hours\n")
    if not plan.rows:
        print(f"  {plan.note or 'no niches above the score threshold'}")
        return 0
    print(f"  {'hours':>5}  {'score':>6}  {'seed term':44s} why")
    for row in plan.rows:
        print(f"  {row.hours:5.1f}  {row.score:6.3f}  {row.label[:44]:44s} {' + '.join(row.slices)}")
    print(f"\n  allocated {plan.allocated:g} of {args.hours:g} hours")
    log.info("plan", hours=args.hours, rows=len(plan.rows))
    return 0


def cmd_propose(root: Path, args, log) -> int:
    cfg = config.load(root)
    repo = _open_db(root, cfg)
    try:
        p = prod.propose(repo, cfg, root, args.niche_id, args.product, args.theme, args.price, args.reason,
                         bulk_tier=args.bulk)
    except prod.ProposalRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    print(f"Hypothesis #{p.hypothesis_id}: {p.status}")
    for n in p.notes:
        print(f"  · {n}")
    for f in p.flags:
        print(f"  {'✗' if f.blocks else '!'} {f.severity} {f.flag_type} '{f.term}'")
    if p.status == "approved_build":
        print(f"\nNext:  mm build {p.hypothesis_id}")
    log.info("propose", hypothesis=p.hypothesis_id, status=p.status)
    return 0 if p.status != "blocked" else 1


def cmd_build(root: Path, args, log) -> int:
    cfg = config.load(root)
    names = None
    if args.names:
        names = [l.strip() for l in Path(args.names).read_text().splitlines() if l.strip()]
    gate = cg.Gate(cg.load_terms(root / "config" / "blocklist"), get_engine())
    repo = _open_db(root, cfg)
    try:
        b = prod.build(repo, cfg, root, args.hypothesis_id, gate, names, log.run_id)
    except prod.BuildRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    print(f"Hypothesis #{b.hypothesis_id}: {b.status.upper()}  ·  {b.page_count} pages  ·  {b.out_dir}")
    for name, ok in b.qa.checks.items():
        extra = f"  {b.qa.detail[name]}" if name in b.qa.detail else ""
        print(f"  {'✓' if ok else '✗'} {name}{extra}")
    for f in b.flags:
        print(f"  {'✗' if f.blocks else '!'} compliance {f.severity} {f.flag_type} '{f.term}' in {f.where}")
    print("  files:")
    for f in b.files:
        print(f"    {f}")
    log.info("build", hypothesis=b.hypothesis_id, status=b.status, pages=b.page_count)
    return 0 if b.status == "built" else 1


def cmd_hypotheses(root: Path, args, log) -> int:
    repo = _open_db(root, config.load(root))
    rows = repo.list_hypotheses()
    repo.conn.close()
    if not rows:
        print("No hypotheses yet:  mm propose NICHE_ID --product TYPE --theme THEME")
        return 0
    print(f"{'id':>4}  {'status':15s} {'product':20s} {'theme':12s} {'price':>6}  niche")
    for r in rows:
        print(f"{r['id']:>4}  {r['status']:15s} {r['product_type']:20s} {r['theme'] or '-':12s} "
              f"${r['price']:>5.2f}  {r['seed_term']}")
    return 0


COMMANDS = {**cli_publish.COMMANDS, **cli_intel.COMMANDS, "propose": cmd_propose, "build": cmd_build, "hypotheses": cmd_hypotheses, "score": cmd_score, "plan": cmd_plan, "check": cmd_check, "flags": cmd_flags, "override": cmd_override,
            "init": cmd_init, "doctor": cmd_doctor, "backup": cmd_backup, "restore": cmd_restore,
            "ingest": cmd_ingest, "niches": cmd_niches, "calendar": cmd_calendar}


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
    i = sub.add_parser("ingest", help="import CSV exports into niches + niche_features")
    i.add_argument("files", nargs="+")
    i.add_argument("--format", help="force a format from config/csv_formats.yaml")
    i.add_argument("--as-of", help="date the data was exported (YYYY-MM-DD); default now")
    i.add_argument("--force", action="store_true", help="re-import an identical file")
    sub.add_parser("niches", help="list niches with their latest data")
    c = sub.add_parser("calendar", help="events whose listing windows are open or opening soon")
    c.add_argument("--days", type=int, default=120, help="horizon for upcoming windows (default 120)")
    c.add_argument("--today", help="pretend today is YYYY-MM-DD")
    c.add_argument("--all", action="store_true", help="show every event")
    sc = sub.add_parser("score", help="score every niche and show the component breakdown")
    sc.add_argument("--today", help="pretend today is YYYY-MM-DD")
    sc.add_argument("--top", type=int, default=50)
    pl = sub.add_parser("plan", help="this week's allocation of design hours")
    pl.add_argument("--hours", type=float, default=10.0)
    pl.add_argument("--today", help="pretend today is YYYY-MM-DD")
    pr = sub.add_parser("propose", help="turn a niche into a product hypothesis (score + margin + compliance gates)")
    pr.add_argument("niche_id", type=int)
    pr.add_argument("--product", required=True, help="digital_cards | digital_word_search | digital_bingo | kdp_activity")
    pr.add_argument("--theme", required=True, help="a file in config/themes/ (e.g. valentines)")
    pr.add_argument("--price", type=float)
    pr.add_argument("--reason", help="required if the niche is unscored or below threshold; recorded")
    pr.add_argument("--bulk", help="personalized cards pack size: grade | school (see config/listing.yaml)")
    bu = sub.add_parser("build", help="build a hypothesis's files, then QA + compliance them")
    bu.add_argument("hypothesis_id", type=int)
    bu.add_argument("--names", help="text file, one name per line, for personalized cards")
    sub.add_parser("hypotheses", help="list hypotheses and their status")
    cli_publish.add_parsers(sub)
    cli_intel.add_parsers(sub)
    k = sub.add_parser("check", help="run the compliance gate on text, a file of lines, or images")
    k.add_argument("text", nargs="*", default=[])
    k.add_argument("--file", help="check each line of a text file separately")
    k.add_argument("--image", action="append", default=[], help="image to OCR-check (repeatable)")
    sub.add_parser("flags", help="list unresolved compliance flags")
    o = sub.add_parser("override", help="clear a compliance flag (human decision, recorded forever)")
    o.add_argument("flag_id", type=int)
    o.add_argument("--reason", required=True)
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
    except (dbm.MigrationError, backup.BackupError, config.ConfigError, cal.RuleError) as e:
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
