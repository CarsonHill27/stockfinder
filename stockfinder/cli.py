"""StockFinder command-line entry point.

Usage:
    python -m stockfinder.cli serve            # start the web dashboard
    python -m stockfinder.cli scan             # run a scan, print top results
    python -m stockfinder.cli scan --demo       # force demo data (no network)
    python -m stockfinder.cli import-portfolio holdings.csv
    python -m stockfinder.cli add AAPL 10 185.50
    python -m stockfinder.cli tune --apply    # retune weights from results
"""
from __future__ import annotations

import argparse
import sys

from . import db
from .config import CONFIG


def _network_ok() -> bool:
    try:
        import requests
        requests.get("https://www.reddit.com/r/stocks/hot.json?limit=1",
                     headers={"User-Agent": "stockfinder/1.0"}, timeout=6)
        return True
    except Exception:
        return False


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn
    from . import server
    if args.demo or not _network_ok():
        server.DEMO_MODE = True
        print("⚠  Running in DEMO mode (live sources unreachable). "
              "Run on a machine with internet for real data.")
    print(f"\n  StockFinder → http://{args.host}:{args.port}\n")
    uvicorn.run(server.app, host=args.host, port=args.port, log_level="info")


def cmd_scan(args: argparse.Namespace) -> None:
    from .scan import run_scan
    demo = args.demo or not _network_ok()
    if demo and not args.demo:
        print("⚠  Live sources unreachable — using demo data.\n")
    result = run_scan(demo=demo, depth=args.depth,
                      progress=lambda m: print(f"  … {m}"))
    s = result["summary"]
    print(f"\n[{s['depth'].upper()} scan · {'DEMO' if s['used_demo'] else 'LIVE'}]")
    print(f"  {s['posts_scanned']} posts + {s['comments_scanned']} comments"
          f" + {s['stocktwits_messages']} stocktwits"
          f" + {s['headlines_scanned']} headlines")
    print(f"  {s['tickers_discovered']} tickers discovered, "
          f"{s['tickers_found']} scored\n")
    print("=== TOP RECOMMENDATIONS ===")
    for r in result["recommendations"][:12]:
        price = f"${r['price']:.2f}" if r.get("price") else "  n/a"
        print(f"  {r['rating']:<11} {r['ticker']:<6} score {r['score']:>5}  "
              f"{price:>9}  mentions {r['mentions']:>3}  "
              f"sent {r['social_sentiment']:+.2f}")
    print("\n=== 🎰 DEGEN PLAYS (high risk) ===")
    for r in result["degen_plays"][:10]:
        price = f"${r['price']:.2f}" if r.get("price") else "  n/a"
        print(f"  [{r['risk_tier']:<8}] {r['ticker']:<6} {price:>9}  "
              f"mentions {r['mentions']:>3}  risk {r['risk_score']:.0f}/100")
    if result["alerts_fired"]:
        print("\n=== 🔔 SELL ALERTS ===")
        for a in result["alerts_fired"]:
            print(f"  {a['ticker']}: {a['message']}")


def cmd_demo_history(args: argparse.Namespace) -> None:
    """Backfill synthetic past scans so the Performance and Tuning tabs have data.

    Useful to preview signal self-auditing and weight tuning before you've
    accumulated real history. Only touches the signals table; safe to delete
    data/*.db afterwards.

    The synthetic data has a *deliberately planted* relationship: price_momentum
    genuinely predicts forward returns, social_sentiment mildly does, and the rest
    are noise. A working tuner should rediscover that on its own.
    """
    import json
    import random
    from datetime import datetime, timedelta, timezone

    from .seed.sample_data import SAMPLE_QUOTES

    db.init_db()
    rng = random.Random(7)
    ratings = ["Strong Buy", "Buy", "Watch", "Neutral", "Avoid"]
    comps = ["mention_volume", "mention_velocity", "social_sentiment",
             "news_sentiment", "price_momentum"]
    inserted = 0

    def clamp01(x):
        return max(0.0, min(1.0, x))

    with db.get_conn() as conn:
        for days_ago in range(args.days, 0, -1):
            ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
            for ticker, q in SAMPLE_QUOTES.items():
                if rng.random() < 0.45:
                    continue
                # Pick the realised outcome first, then generate components that
                # partly explain it — so there is a real signal to be found.
                drift = 1.0 + rng.uniform(-0.03, 0.03) * days_ago
                price = max(0.01, q["price"] / max(drift, 0.2))
                ret_frac = q["price"] / price - 1.0          # realised forward return
                sig = clamp01(0.5 + ret_frac * 1.1 + rng.gauss(0, 0.11))

                c = {
                    "mention_volume":   clamp01(rng.random()),
                    "mention_velocity": clamp01(rng.random()),
                    "social_sentiment": clamp01(0.5 + (sig - 0.5) * 0.45
                                                + rng.gauss(0, 0.20)),
                    "news_sentiment":   clamp01(rng.random()),
                    "price_momentum":   sig,
                }
                w = CONFIG["weights"]
                tw = sum(w.get(k, 0) for k in comps) or 1.0
                score = sum(c[k] * w.get(k, 0) for k in comps) / tw * 100.0
                rating = ratings[min(4, max(0, int((90 - score) / 15)))]
                detail = {"ticker": ticker, "score": round(score, 1),
                          "rating": rating, "price": round(price, 4),
                          "components": {k: round(v, 3) for k, v in c.items()}}
                conn.execute(
                    """INSERT INTO signals
                       (ran_at,ticker,score,rating,price,mentions,social_sentiment,
                        news_sentiment,momentum,is_degen,risk_score,detail)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (ts, ticker, round(score, 1), rating, round(price, 4),
                     rng.randint(3, 30), round(c["social_sentiment"] * 2 - 1, 3),
                     round(c["news_sentiment"] * 2 - 1, 3),
                     round(c["price_momentum"] * 2 - 1, 3), 0, 0, json.dumps(detail)))
                inserted += 1
    print(f"Seeded {inserted} synthetic signals across {args.days} days.\n"
          f"Open the Performance tab, then run:  python -m stockfinder.cli tune")


def cmd_tune(args: argparse.Namespace) -> None:
    """Show what the measured forward returns say the weights should be."""
    from .engine import tuning
    from .sources import market

    if args.demo or not _network_ok():
        from .seed.sample_data import SAMPLE_QUOTES

        def qfn(t):
            q = SAMPLE_QUOTES.get(t.upper())
            return {"ticker": t.upper(), **q} if q else None
    else:
        qfn = market.quote

    res = tuning.analyse(qfn, min_age_hours=args.min_age_hours)
    print(f"Observations with component data: {res['observations']}\n")

    if res["correlations"]:
        print("=== COMPONENT vs FORWARD RETURN (rank correlation) ===")
        for c in sorted(res["correlations"], key=lambda x: -x["spearman"]):
            sp = c["spearman"]
            bar = "█" * int(abs(sp) * 30)
            arrow = "+" if sp >= 0 else "-"
            print(f"  {c['component']:<18} {sp:+.3f}  {arrow}{bar}")
        print()

    if not res["ok"]:
        print("No suggestion: " + res["reason"])
        return

    print("=== WEIGHTS ===")
    print(f"  {'component':<18} {'current':>8} {'suggested':>10}   change")
    for c in ["mention_volume", "mention_velocity", "social_sentiment",
              "news_sentiment", "price_momentum"]:
        cur, new = res["current"][c], res["suggested"][c]
        d = new - cur
        print(f"  {c:<18} {cur:>8.3f} {new:>10.3f}   {d:+.3f}")

    ins = res.get("in_sample", {})
    print(f"\n  in-sample score/return correlation: "
          f"{ins.get('corr_current')} -> {ins.get('corr_suggested')}")
    imp = res.get("improvement")
    if imp:
        print(f"  out-of-sample (train {imp['train_n']} / test {imp['test_n']}): "
              f"{imp['corr_before']} -> {imp['corr_after']}  "
              f"(delta {imp['delta']:+.4f})")
        if imp["delta"] <= 0:
            print("  ⚠  No out-of-sample improvement — the fit may just be noise.")
    print(f"  shrinkage step: {res['step']} (grows with sample size)")

    if args.apply:
        out = tuning.apply_weights(res["suggested"])
        print(f"\n✅ Applied. Weights written to {out['written_to']}")
    else:
        print("\nRe-run with --apply to write these to config.yaml.")


def cmd_import(args: argparse.Namespace) -> None:
    from .engine.portfolio import import_csv
    with open(args.file, "r", encoding="utf-8") as fh:
        res = import_csv(fh.read())
    print(f"Imported {res['added']} holdings ({res['skipped']} skipped).")


def cmd_add(args: argparse.Namespace) -> None:
    db.init_db()
    hid = db.add_holding(args.ticker, args.shares, args.cost)
    print(f"Added holding #{hid}: {args.ticker.upper()} x{args.shares} @ ${args.cost}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="stockfinder", description="StockFinder CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="run the web dashboard")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--demo", action="store_true")
    sp.set_defaults(func=cmd_serve)

    sc = sub.add_parser("scan", help="run a scan in the terminal")
    sc.add_argument("--demo", action="store_true")
    sc.add_argument("--depth", choices=["quick", "standard", "deep", "max"],
                    default=None, help="how hard to dig (default: config value)")
    sc.set_defaults(func=cmd_scan)

    dh = sub.add_parser("demo-history",
                        help="backfill synthetic scan history to preview the Performance tab")
    dh.add_argument("--days", type=int, default=21)
    dh.set_defaults(func=cmd_demo_history)

    tn = sub.add_parser("tune",
                        help="analyse forward returns and suggest scoring weights")
    tn.add_argument("--apply", action="store_true", help="write suggestion to config.yaml")
    tn.add_argument("--demo", action="store_true")
    tn.add_argument("--min-age-hours", type=float, default=12.0,
                    dest="min_age_hours")
    tn.set_defaults(func=cmd_tune)

    ip = sub.add_parser("import-portfolio", help="import holdings from CSV")
    ip.add_argument("file")
    ip.set_defaults(func=cmd_import)

    ad = sub.add_parser("add", help="add a single holding")
    ad.add_argument("ticker")
    ad.add_argument("shares", type=float)
    ad.add_argument("cost", type=float)
    ad.set_defaults(func=cmd_add)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
