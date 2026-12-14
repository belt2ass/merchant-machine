"""M6 commands: market research, intel, review gaps, outcomes, fan-out."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config
from .intel import patterns as pt
from .intel import review_gaps as rg
from .learning import outcomes as oc
from .production import build as prod
from .publish import etsy as et
from .sensing import etsy_market as em
from .sensing.base import SourceError


def _db(root, cfg):
    from .cli import _open_db
    return _open_db(root, cfg)


def _client(cfg):
    from . import cli_publish
    return cli_publish.CLIENT_FACTORY(cfg)


def cmd_research(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        em.require_enabled(cfg)
        ids = args.niche_ids or [r["id"] for r in repo.niches_with_latest_features()][: args.limit]
        res = em.research(repo, cfg, _client(cfg), ids, args.reviews, log.run_id)
    except (SourceError, et.EtsyNotConnected, et.EtsyError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    for r in res:
        print(f"#{r['niche_id']:<4} {r['term'][:40]:40s} {r['listing_count'] or 0:>8,} listings  "
              f"median ${r['median_price'] or 0:.2f}  {r['patterns']} patterns  {r['gaps']} gaps "
              f"({r['reviews']} reviews)")
    print("\nDetails:  mm intel NICHE_ID    Re-score with the new data:  mm score")
    return 0


def cmd_intel(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    n = repo.get_niche(args.niche_id)
    if n is None:
        repo.conn.close()
        print(f"no niche #{args.niche_id}", file=sys.stderr)
        return 1
    since = (datetime.now(timezone.utc) - timedelta(days=args.days)).isoformat()
    rows = repo.patterns_for(args.niche_id, since)
    gaps = repo.review_gaps_for(args.niche_id)
    repo.conn.close()
    print(f"Niche #{n['id']}: {n['seed_term']}\n")
    if rows:
        s = pt.summarize(rows)
        fmt = lambda xs: ", ".join(f"{k} {v}" for k, v in xs) or "-"  # noqa: E731
        print(f"TOP LISTINGS ({s.n}, last {args.days} days)")
        print(f"  price       median ${s.median_price:.2f}  (range ${s.price_range[0]:.2f}–${s.price_range[1]:.2f})"
              if s.median_price else "  price       -")
        print(f"  personalized {s.personalized_share:.0%}")
        print(f"  formats     {fmt(s.formats)}\n  angles      {fmt(s.angles)}\n  styles      {fmt(s.styles)}")
        if s.median_age_days is not None:
            print(f"  age         median {s.median_age_days / 30:.0f} months; {s.old_winners} over a year old "
                  f"({'durable demand' if s.old_winners >= s.n / 3 else 'young market: room for new listings'})")
        print("  (patterns only: their titles, tags and images are never stored or copied)\n")
    else:
        print("No market data yet:  mm research " + str(n["id"]) + "  (needs Etsy API), or import a CSV\n")
    if gaps:
        print("WHAT BUYERS COMPLAIN ABOUT (do this better)")
        for g in gaps:
            print(f"  {g['count']:>3}×  {g['gap']:17s} → {rg.advice(g['gap'])}")
        print()
    else:
        print(f"No review gaps yet: paste competitor reviews into a file, one per line, then\n"
              f"  mm gaps {n['id']} --file reviews.txt")
    return 0


def cmd_gaps(root, args, log) -> int:
    cfg = config.load(root)
    lines = [l for l in Path(args.file).read_text(encoding="utf-8").splitlines() if l.strip()]
    found = rg.mine(lines)
    repo = _db(root, cfg)
    try:
        if repo.get_niche(args.niche_id) is None:
            print(f"no niche #{args.niche_id}", file=sys.stderr)
            return 1
        repo.begin()
        for g in found:
            repo.add_review_gap(args.niche_id, g.key, g.count, g.quotes, "manual")
        repo.commit()
    finally:
        repo.conn.close()
    print(f"{len(lines)} reviews read, {len(found)} gap(s) found:")
    for g in found:
        print(f"  {g.count:>3}×  {g.key:17s} e.g. \"{g.quotes[0]}\"")
    return 0


def cmd_outcomes(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        if args.action == "pull":
            r = oc.pull_etsy(repo, cfg, _client(cfg))
            print(f"{r.listings} live listing(s), {r.receipts} order(s) checked, {r.snapshots} snapshot(s) saved. "
                  f"(Etsy's API has no views: add those from Shop Stats with  mm outcomes import FILE)")
        elif args.action == "import":
            r = oc.import_csv(repo, Path(args.target))
            print(f"{r.added} row(s) imported.")
            for line, why in r.skipped:
                print(f"  skipped line {line}: {why}")
        elif args.action == "add":
            oc.add_manual(repo, args.target, views=args.views, favorites=args.favorites, orders=args.orders,
                          revenue=args.revenue)
            print("Saved.")
        else:
            rows = oc.table(repo, cfg)
            if not rows:
                print("No live listings yet.")
            else:
                print(f"{'#':>4} {'age':>4} {'views':>6} {'favs':>5} {'orders':>6} {'conv':>6} {'revenue':>8}  verdict      title")
                for r in rows:
                    m = r.m
                    conv = f"{r.conversion:.1%}" if r.conversion is not None else "-"
                    print(f"{r.listing_id:>4} {r.age_days:>3}d {m['views'] if m['views'] is not None else '-':>6} "
                          f"{m['favorites'] if m['favorites'] is not None else '-':>5} {m['orders'] or 0:>6} {conv:>6} "
                          f"${m['revenue'] or 0:>7.2f}  {r.verdict:12s} {r.title[:40]}")
                if any(r.verdict == "winner" for r in rows):
                    print("\nWinners can fan out to more products:  mm fanout HYPOTHESIS_ID")
    except (oc.OutcomeError, et.EtsyNotConnected, et.EtsyError, OSError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    return 0


def cmd_fanout(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        orders = oc.orders_for_hypothesis(repo, args.hypothesis_id)
        plan = prod.fanout(repo, cfg, root, args.hypothesis_id, args.create, args.reason, orders)
    except prod.ProposalRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    head = f"#{plan.parent_id}: {plan.orders} order(s)" + (" (a winner)" if plan.qualified else "")
    if not plan.candidates:
        print(head + ": nothing left to fan out to.")
        return 0
    if not args.create:
        print(head + ". It can become:")
        for p, t in plan.candidates:
            print(f"  · {p}" + (f" ({t} pack)" if t else ""))
        print(f"\nCreate them (built later with  mm build, listed only with your approval):  "
              f"mm fanout {plan.parent_id} --create" + ("" if plan.qualified else ' --reason "..."'))
        return 0
    for p in plan.created:
        print(f"  Hypothesis #{p.hypothesis_id}: {p.status}  {'; '.join(p.notes)}")
    return 0


COMMANDS = {"research": cmd_research, "intel": cmd_intel, "gaps": cmd_gaps, "outcomes": cmd_outcomes,
            "fanout": cmd_fanout}


def add_parsers(sub) -> None:
    r = sub.add_parser("research", help="Etsy market data for niches (off until you confirm Etsy's API terms)")
    r.add_argument("niche_ids", nargs="*", type=int)
    r.add_argument("--limit", type=int, default=10, help="with no ids: first N niches")
    r.add_argument("--reviews", type=int, default=0, help="also mine reviews of the top N listings")
    i = sub.add_parser("intel", help="what top listings have in common + what buyers complain about")
    i.add_argument("niche_id", type=int)
    i.add_argument("--days", type=int, default=30)
    g = sub.add_parser("gaps", help="find complaints in reviews you pasted into a file (one per line)")
    g.add_argument("niche_id", type=int)
    g.add_argument("--file", required=True)
    o = sub.add_parser("outcomes", help="how live listings are doing: [pull | import FILE | add LISTING --views N]")
    o.add_argument("action", nargs="?", default="show", choices=["show", "pull", "import", "add"])
    o.add_argument("target", nargs="?")
    for k in ("views", "favorites", "orders"):
        o.add_argument(f"--{k}", type=int)
    o.add_argument("--revenue", type=float)
    f = sub.add_parser("fanout", help="turn a winner into the same design in more products / bulk packs")
    f.add_argument("hypothesis_id", type=int)
    f.add_argument("--create", action="store_true")
    f.add_argument("--reason")
