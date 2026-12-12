"""`python -m marketdata swing <action>`.

  sync-universe            F&O stock list from the Fyers NSE_FO master
  download [--full]        daily candles from 1998 for F&O stocks + indices (existing collector)
  topup                    daily incremental update with the split/bonus re-adjustment check
  membership [--full]      point-in-time F&O list per expiry cycle from NSE bhavcopies; --full also downloads
                           daily candles of former members that Fyers still lists
  quality                  data-quality report (experiments refuse to run while it is FAIL)
  register --template T    freeze a baseline experiment (or --file spec.json); commit research/swing/ before running
  run ID                   research period only
  holdout ID --confirm     score the untouched holdout, once per experiment
  list                     the registry
  signals ID               next-session candidates under an experiment's rules
"""
from __future__ import annotations

import json

ACTIONS = ("sync-universe", "download", "topup", "membership", "quality", "register", "run", "holdout", "list", "signals")


def add_arguments(p) -> None:
    p.add_argument("action", choices=ACTIONS)
    p.add_argument("id", nargs="?", help="experiment id (run / holdout / signals)")
    p.add_argument("--symbols", help="comma list (default: F&O stocks + indices)")
    p.add_argument("--full", action="store_true", help="download: ignore stored candles (first download)")
    p.add_argument("--template", help="register: a baseline from swing/templates.py")
    p.add_argument("--file", help="register: a JSON spec")
    p.add_argument("--confirm", action="store_true", help="holdout: yes, score it (cannot be undone)")
    p.add_argument("--capital", type=float, help="signals: capital for the share quantities")


def run(args) -> int:
    from ..db.postgres import init_schema
    init_schema()
    symbols = [s.strip() for s in args.symbols.split(",")] if args.symbols else None
    a = args.action
    if a == "sync-universe":
        from .universe import sync
        out = sync()
    elif a == "download":
        from .download import download
        out = download(symbols, full=args.full)
    elif a == "topup":
        from .download import topup
        out = topup(symbols)
    elif a == "membership":
        from . import membership
        from ..db import postgres as pg
        out = membership.sync()
        if args.full:
            out["ex_members"] = membership.download_ex_members()
        with pg.connect() as conn:
            ex = membership.ex_members(conn)
            out["former_members_on_fyers"] = len(ex["listed"])
            out["former_members_not_on_fyers"] = {s: [str(a), str(b), n] for s, (a, b, n) in ex["unlisted"].items()}
            out["coverage_by_year"] = membership.coverage(conn)
    elif a == "quality":
        from . import panel, quality
        rep = quality.report(panel.load())
        quality.save(rep)
        out = {k: v for k, v in rep.items() if k not in ("stocks", "indices")}
    elif a == "register":
        from . import registry, templates
        if args.template:
            if args.template not in templates.BASELINES:
                raise SystemExit(f"unknown template; choose from {', '.join(templates.BASELINES)}")
            spec = templates.BASELINES[args.template]
        elif args.file:
            spec = json.loads(open(args.file, encoding="utf-8").read())
        else:
            raise SystemExit("register needs --template or --file")
        out = registry.register(spec)
    elif a in ("run", "holdout", "signals"):
        if not args.id:
            raise SystemExit(f"{a} needs an experiment id")
        from . import registry
        if a == "run":
            out = registry.run(args.id)
        elif a == "holdout":
            if not args.confirm:
                raise SystemExit("The holdout can be scored ONCE per experiment. Re-run with --confirm.")
            out = registry.score_holdout(args.id)
        else:
            from .signals import next_session
            out = next_session(args.id, args.capital)
    else:
        from . import registry
        out = [{k: e[k] for k in ("id", "name", "status")} | {"summary": e["summary"]} for e in registry.listing()]
    print(json.dumps(out, indent=2, default=str))
    return 0 if not (isinstance(out, dict) and out.get("errors")) else 2
