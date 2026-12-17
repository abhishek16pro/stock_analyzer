"""`python -m marketdata options <action>` (Options Lab).

  audit [--no-probe]              P0 data audit (database + a live Fyers probe), stored and printed
  download [--start YYYY-MM-DD]   NSE F&O bhavcopies -> opt_eod / opt_underlying (incremental; default from 2020)
  fyers-check [--n N]             expired-contract daily bars from Fyers (Prime Expired F&O API) vs opt_eod, sampled
  fyers-exec [--ids A,B]          re-price stored trades from Fyers 15-minute bars (default: the final experiments)
  chain                           one Fyers option-chain snapshot of every F&O stock (bid/ask/OI); run near the close
  sectors                         industry map from the NIFTY 500 list
  baseline [--strategy S|all]     phase 1: default rules for each strategy
  search --strategy S|all [--budget N]   phases 2-5: one-change-at-a-time search with validation gating
  walkforward --strategy S|all    rolling 24-month / 3-month walk-forward over 2020-2024
  test ID                         score the 2025 test period of one experiment (once)
  holdout ID --confirm            score the 2026 holdout of one experiment (once, after its test)
  leaderboard | list [--strategy S]
"""
from __future__ import annotations

import json
from datetime import date

ACTIONS = ("audit", "download", "fyers-check", "fyers-exec", "chain", "sectors", "baseline", "search", "walkforward", "test", "holdout",
           "leaderboard", "list")


def add_arguments(p) -> None:
    p.add_argument("action", choices=ACTIONS)
    p.add_argument("id", nargs="?", help="experiment id (test / holdout)")
    p.add_argument("--strategy", default="all", help="breakout | retest | ema_pullback | rel_strength | squeeze | all")
    p.add_argument("--budget", type=int, default=60, help="search: experiments per strategy")
    p.add_argument("--start", help="download: first day (default 2020-01-01)")
    p.add_argument("--no-probe", action="store_true", help="audit: skip the live Fyers probe")
    p.add_argument("--n", type=int, default=140, help="fyers-check: contracts to sample")
    p.add_argument("--ids", help="fyers-exec: experiment ids, comma separated (default: every 'final')")
    p.add_argument("--confirm", action="store_true", help="holdout: yes, score it (cannot be undone)")


def _strategies(arg: str) -> list[str]:
    from .signals import STRATEGIES
    return list(STRATEGIES) if arg == "all" else [arg]


def run(args) -> int:
    import sys
    from ..db import postgres as pg
    if hasattr(sys.stdout, "reconfigure"):          # progress lines contain arrows; Windows consoles default to cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    pg.init_schema()
    a = args.action
    if a == "audit":
        from . import audit
        out = audit.run(probe=not args.no_probe)
    elif a == "download":
        from . import bhav
        out = bhav.download(date.fromisoformat(args.start) if args.start else bhav.DEFAULT_START)
    elif a in ("fyers-check", "fyers-exec"):
        from . import fyers_fno
        prog = lambda n, t, m: print(f"  [{n}/{t}] {m}", flush=True)
        if a == "fyers-check":
            out = fyers_fno.crosscheck(args.n, progress=prog)
        else:
            if args.ids:
                ids = [x.strip() for x in args.ids.split(",") if x.strip()]
            else:
                with pg.connect() as conn:
                    ids = [r[0] for r in conn.execute(
                        "SELECT id FROM opt_experiments WHERE decision = 'final' ORDER BY id").fetchall()]
            out = fyers_fno.execution_check(ids, progress=prog)
    elif a == "chain":
        from . import chain
        out = chain.snapshot()
    elif a == "sectors":
        from . import chain
        out = chain.sync_sectors()
    elif a in ("baseline", "search"):
        from . import research
        ctx = research.Context()
        out = {}
        for s in _strategies(args.strategy):
            out[s] = (research.baseline(ctx, s)["score"] if a == "baseline"
                      else research.search(ctx, s, args.budget, lambda n, t, m: print(f"  [{n}/{t}] {m}", flush=True)))
    elif a == "walkforward":
        from . import research
        out = {s: {k: v for k, v in research.walk_forward(s).items() if k != "windows"} for s in _strategies(args.strategy)}
    elif a in ("test", "holdout"):
        from . import research
        if not args.id:
            print("give the experiment id")
            return 2
        if a == "holdout" and not args.confirm:
            print("the holdout is scored once per experiment: add --confirm")
            return 2
        out = research.score_period(research.Context(), args.id, a)
    elif a == "leaderboard":
        from . import research
        with pg.connect() as conn:
            out = research.leaderboard(conn)
    else:
        from . import research
        with pg.connect() as conn:
            out = research.listing(conn, None if args.strategy == "all" else args.strategy)
    print(json.dumps(out, indent=2, default=str))
    return 0
