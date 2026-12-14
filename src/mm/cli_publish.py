"""M5 commands: listings, approvals, publishing, Etsy connection, orders."""
from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

from . import config
from .compliance import gate as cg
from .compliance.ocr import get_engine
from .db.repo import Repo
from .http import Http
from .publish import etsy as et
from .publish import orders as od
from .publish import service as svc


def _db(root: Path, cfg) -> Repo:
    from .cli import _open_db
    return _open_db(root, cfg)


def make_client(cfg, http: Http | None = None) -> et.EtsyClient:
    return et.EtsyClient(cfg.secret("ETSY_API_KEY"), cfg.secret("ETSY_SHARED_SECRET"),
                         et.TokenStore(cfg.path("db").parent / "etsy_token.json"), http,
                         token_url=cfg.get("etsy.token_url", et.TOKEN_URL))


CLIENT_FACTORY = make_client  # tests swap this for a fake


def _gate(root: Path) -> cg.Gate:
    return cg.Gate(cg.load_terms(root / "config" / "blocklist"), get_engine())


def cmd_list(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        r = svc.draft(repo, cfg, root, args.hypothesis_id, _gate(root), args.personalized)
    except svc.PublishRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    d = r.draft
    print(f"Listing #{r.listing_id} ({'new draft' if r.created else 'unchanged: same draft as before'})\n")
    print(f"TITLE ({len(d.title)}/140)\n  {d.title}\n")
    print(f"TAGS ({len(d.tags)}/13)\n  " + " · ".join(d.tags) + "\n")
    print("DESCRIPTION\n" + "\n".join("  " + x for x in d.description.splitlines()))
    for w in d.warnings:
        print(f"  ! {w}")
    for f in r.flags:
        print(f"  ! compliance {f.severity} '{f.term}' (not blocking)")
    print(f"\nRead it. If it's right:  mm approve {r.listing_id} --reason \"...\"")
    log.info("listing_draft", listing=r.listing_id, created=r.created)
    return 0


def cmd_listings(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    rows = repo.list_listings()
    approved = {r["id"]: repo.listing_decision(r["id"], "approve_publish") is not None for r in rows}
    repo.conn.close()
    if not rows:
        print("No listings yet:  mm list HYPOTHESIS_ID")
        return 0
    print(f"{'id':>4}  {'status':11s} {'ok?':4s} {'price':>6}  title")
    for r in rows:
        if r["status"] == "superseded" and not args.all:
            continue
        print(f"{r['id']:>4}  {r['status']:11s} {'yes' if approved[r['id']] else '-':4s} ${r['price']:>5.2f}  "
              f"{r['title'][:70]}" + (f"\n{'':6}{r['url']}" if r["url"] else "")
              + (f"\n{'':6}error: {r['last_error']}" if r["last_error"] else ""))
    return 0


def cmd_listing(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    l = repo.get_listing(args.listing_id)
    dec = repo.listing_decision(args.listing_id, "approve_publish") if l else None
    repo.conn.close()
    if l is None:
        print(f"no listing #{args.listing_id}", file=sys.stderr)
        return 1
    print(f"Listing #{l['id']}  ·  {l['status']}  ·  ${l['price']:.2f}  ·  "
          f"{'personalized' if l['personalized'] else 'instant download'}")
    print(f"\nTITLE\n  {l['title']}\n\nTAGS\n  " + " · ".join(json.loads(l["tags_json"])))
    print("\nDESCRIPTION\n" + "\n".join("  " + x for x in l["description"].splitlines()))
    print(f"\nAPPROVED: {dec['ts'] + ' - ' + dec['reason'] if dec else 'not yet'}")
    return 0


def cmd_approve(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        svc.approve(repo, cfg, args.listing_id, args.reason)
    except svc.PublishRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    print(f"Listing #{args.listing_id} approved (recorded). Preview:  mm publish {args.listing_id}")
    return 0


def cmd_publish(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        client = CLIENT_FACTORY(cfg) if args.live else None
        rep = svc.publish(repo, cfg, root, args.listing_id, client, live=args.live, run_id=log.run_id)
    except (svc.PublishRefused, et.EtsyNotConnected) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    if rep.status == "dry_run":
        print(f"DRY RUN for listing #{rep.listing_id}: nothing was sent. These steps would run:")
        for s in rep.steps:
            print(f"  · {s}")
        print(f"\nTo do it for real:  mm publish {rep.listing_id} --live")
        return 0
    for s in rep.steps:
        print(f"  {'✗' if s.startswith('FAILED') else '✓'} {s}")
    if rep.status == "live":
        print(f"\nLIVE: {rep.url}")
        log.info("published", listing=rep.listing_id, url=rep.url)
        return 0
    print(f"\nStopped. Fix the problem, then re-run  mm publish {rep.listing_id} --live  (it resumes; no duplicates)")
    return 1


def cmd_etsy(root, args, log) -> int:
    cfg = config.load(root)
    try:
        client = CLIENT_FACTORY(cfg)
        if args.action == "connect":
            redirect = cfg.get("etsy.redirect_uri", "https://localhost/mm-callback")
            verifier, challenge = et.pkce()
            state = secrets.token_urlsafe(16)
            print("1. Open this link, sign in to Etsy and press 'Allow access':\n")
            print("   " + et.authorize_url(client.keystring, redirect, state, challenge) + "\n")
            print(f"2. Your browser then goes to {redirect}... and shows an error page. That's expected.")
            print("   Copy the WHOLE address from the address bar and paste it here.\n")
            pasted = input("Paste the address: ")
            code = et.parse_redirect(pasted, state)
            tok = et.exchange_code(client.http, client.keystring, redirect, code, verifier, client.token_url)
            client.store.save(tok)
            print(f"\nConnected. Shop id {client.shop_id()}. Login lasts 90 days; it renews itself while in use.")
        elif args.action == "status":
            tok = client.store.load()
            if not tok:
                print("Not connected:  mm etsy connect")
                return 1
            print(f"Connected as Etsy user {tok['user_id']}, shop {client.shop_id()}")
        elif args.action == "taxonomy":
            q = " ".join(args.query).lower()
            hits = []

            def walk(nodes, path):
                for n in nodes:
                    p = path + [n["name"]]
                    if q in n["name"].lower():
                        hits.append((n["id"], " > ".join(p)))
                    walk(n.get("children") or [], p)
            walk(client.taxonomy_nodes(), [])
            for i, p in hits[:40]:
                print(f"  {i:>6}  {p}")
            print(f"{len(hits)} match(es)." + ("" if hits else " Try a broader word."))
    except (et.EtsyNotConnected, et.EtsyError) as e:
        print(f"etsy: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_orders(root, args, log) -> int:
    cfg = config.load(root)
    repo = _db(root, cfg)
    try:
        if args.action == "pull":
            rep = od.pull(repo, cfg, root, CLIENT_FACTORY(cfg))
            print(f"{rep.receipts} paid order(s) checked: {len(rep.queued)} new personalized line(s) queued, "
                  f"{rep.auto_delivered} instant download(s) (Etsy delivered them), {rep.not_ours} not from this machine")
        elif args.action == "render":
            status, pdf, notes = od.render(repo, cfg, root, args.id, _gate(root))
            print(f"Order #{args.id}: {status}" + (f"\n  file: {pdf}" if pdf else ""))
            for n in notes:
                print(f"  ! {n}")
            if status == "rendered":
                print(f"Open the PDF, check every name, then:  mm orders approve {args.id} --reason \"...\"")
        elif args.action == "approve":
            od.approve(repo, cfg, args.id, args.reason)
            f = repo.get_fulfillment(args.id)
            print(f"Approved. Now in Etsy: Orders → this order ({f['external_order_id'].split(':')[0]}) → "
                  f"send the buyer the PDF, then:  mm orders sent {args.id}")
        elif args.action == "names":
            if not args.file:
                raise od.OrderError("give the list:  mm orders names ID --file list.txt")
            n = od.set_names(repo, args.id, Path(args.file).read_text(encoding="utf-8"))
            print(f"Order #{args.id}: {n} names loaded. Next:  mm orders render {args.id}")
        elif args.action == "sent":
            od.mark_sent(repo, args.id)
            print(f"Order #{args.id} marked sent.")
        else:
            rows = repo.list_fulfillments(open_only=not args.all)
            if not rows:
                print("No personalized orders waiting.")
            for r in rows:
                print(f"{r['id']:>4}  {r['status']:12s} due {r['due_by'][:10]}  {r['names_count'] or 0:>2} names  "
                      f"{r['title'][:50]}")
    except (od.OrderError, et.EtsyNotConnected, et.EtsyError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    finally:
        repo.conn.close()
    return 0


COMMANDS = {"list": cmd_list, "listings": cmd_listings, "listing": cmd_listing, "approve": cmd_approve,
            "publish": cmd_publish, "etsy": cmd_etsy, "orders": cmd_orders}


def add_parsers(sub) -> None:
    l = sub.add_parser("list", help="write an Etsy listing draft for a built product (copy + compliance)")
    l.add_argument("hypothesis_id", type=int)
    l.add_argument("--personalized", action="store_true", help="cards with buyers' names (you send the file)")
    ls = sub.add_parser("listings", help="all listings and where they stand")
    ls.add_argument("--all", action="store_true", help="include superseded drafts")
    sh = sub.add_parser("listing", help="show one listing's full copy and approval")
    sh.add_argument("listing_id", type=int)
    ap = sub.add_parser("approve", help="your sign-off to publish one exact listing (recorded)")
    ap.add_argument("listing_id", type=int)
    ap.add_argument("--reason", required=True)
    pb = sub.add_parser("publish", help="publish an approved listing (dry run unless --live)")
    pb.add_argument("listing_id", type=int)
    pb.add_argument("--live", action="store_true", help="actually send it to Etsy")
    e = sub.add_parser("etsy", help="connect to Etsy, check the connection, find category ids")
    e.add_argument("action", choices=["connect", "status", "taxonomy"])
    e.add_argument("query", nargs="*", default=[])
    o = sub.add_parser("orders", help="personalized-order queue: pull | render ID | names ID --file | approve ID | sent ID")
    o.add_argument("action", nargs="?", default="list", choices=["list", "pull", "render", "names", "approve", "sent"])
    o.add_argument("id", nargs="?", type=int)
    o.add_argument("--reason")
    o.add_argument("--file", help="with 'names': the buyer's name list, one per line")
    o.add_argument("--all", action="store_true")
