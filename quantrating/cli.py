"""Command line interface:  python -m quantrating <command> ...

  rate      rate one or more tickers (US and/or India) against their sector universe
  nightly   rate a whole market universe and append to history/ (used by GitHub Actions)
  site      build the static website from outputs/ and history/
  earnings  NEW v2.5: next earnings date + last 8 quarters of EPS estimate vs actual,
            or the upcoming earnings calendar of a market
  recommend NEW v2.6: buy / sell recommendation signals (model output, not advice)
  research  NEW v2.8: does the score predict returns? rank IC, quintiles, by rating, stability
  explain   NEW v2.8: exact breakdown of a stock's quant score (factor contributions)
  backtest  NEW v2.9: replay the model and the buy / sell signals over the last 5 years
  universe  refresh a universe file (S&P 500, Nifty 500 or Yahoo industries)
"""
import argparse
import json
import os
import sys

import pandas as pd

from . import config as C
from .data import build_universe, index_members, load_etf_universe, load_universe, log
from .engine import (OUT_ROOT, compare_with_sa, rate_etf_list, rate_market, run_nightly,
                     write_report)
from .site import build_site
from .charts import build_charts                                     # NEW v2.2
from . import history as H                                           # NEW v2.3
from . import earnings as EA                                         # NEW v2.5


def cmd_rate(a):
    tickers = list(a.tickers)
    if a.index:                                   # NEW: rate every member of an index
        m = a.market or ("in" if a.index.upper() == "NIFTY" else "us")
        members = index_members(load_universe(m), a.index.upper())
        if not members:
            sys.exit(f"no members for index {a.index} (known: {', '.join(C.INDEX_NAMES)})")
        log(f"Rating all {len(members)} members of {C.INDEX_NAMES.get(a.index.upper(), a.index)}")
        tickers += members
    if not tickers:
        sys.exit("give at least one ticker, e.g.  python -m quantrating rate AAPL RELIANCE.NS")
    by_market, etf_targets = {}, {}
    for t in tickers:
        m = a.market or C.market_of(t)
        t = C.normalize_ticker(t, m)
        if a.etf or t in load_etf_universe(m).index:      # NEW: ETFs go to the ETF model
            etf_targets.setdefault(m, []).append(t)
        else:
            by_market.setdefault(m, []).append(t)
    out = a.out or os.path.join(OUT_ROOT, "rate")
    os.makedirs(out, exist_ok=True)
    results, all_res = [], []
    cols = (["sector", "quant_rating", "quant_score"] + [f + "_grade" for f in C.FACTOR_NAMES]
            + ["vol_1y", "vol_regime", "next_earnings", "cap_reason"])     # CHANGED v2.4/v2.5
    for m, targets in by_market.items():
        snap = a.save_snapshot.replace(".json", f"_{m}.json") if a.save_snapshot else None
        snap_in = a.snapshot.replace(".json", f"_{m}.json") if a.snapshot and len(by_market) > 1 else a.snapshot
        res, mt, pct, source = rate_market(m, targets, scope=a.scope, offline=a.offline,
                                           snapshot=snap_in, save_snap=snap,
                                           universe_path=a.universe, max_age_days=a.max_age,
                                           light=a.light, sector_weight=a.sector_weight)
        found = [t for t in targets if t in res.index]
        for t in set(targets) - set(found):
            log(f"  {t}: no data (check the ticker; Indian stocks need .NS or .BO)")
        print(f"\n=== {C.MARKETS[m]['name']} ({len(res)} stocks compared, data: {source}) ===")
        with pd.option_context("display.width", 220, "display.max_columns", 30):
            print(res.loc[found, cols].to_string())
        res.loc[found].to_csv(os.path.join(out, f"ratings_{m}.csv"))
        results.append((m, res, mt, pct, found, source))
        all_res.append(res)
    etf_results = []                                   # NEW: ETF ratings
    ecols = ["category", "quant_rating", "quant_score", "expense_ratio", "div_yield",
             "holdings_score", "holdings_coverage"] + [f + "_grade" for f in C.ETF_FACTOR_NAMES]
    for m, targets in etf_targets.items():
        res, mt, pct, holdings, source = rate_etf_list(m, targets, offline=a.offline,
                                                       max_age_days=a.max_age)
        found = [t for t in dict.fromkeys(targets) if t in res.index]
        print(f"\n=== ETFs - {C.MARKETS[m]['name']} ({len(res)} ETFs compared, data: {source}) ===")
        with pd.option_context("display.width", 240, "display.max_columns", 30,
                               "display.float_format", "{:.4g}".format):
            print(res.loc[found, ecols].to_string())
        for t in found:
            h = holdings[t]
            if h["top"]:
                print(f"  {t} holdings ({h['rule']}, {h['n']} names, {h['coverage']:.0%} of weight rated): "
                      + ", ".join(f"{x[0]} {x[1]:.1%} {x[3] or 'NR'}" for x in h["top"][:8]))
        res.loc[found].to_csv(os.path.join(out, f"etf_ratings_{m}.csv"))
        etf_results.append((m, res, mt, pct, found, source, holdings))
    cmp_ = stats = None
    if a.compare and all_res:
        cmp_, stats = compare_with_sa(pd.concat(all_res), a.compare)  # noqa
        if not cmp_.empty:
            print("\nComparison with Seeking Alpha:")
            print(cmp_[["sa_rating", "sa_score", "our_rating", "our_score"]].to_string())
            print(json.dumps(stats, indent=2))
            cmp_.to_csv(os.path.join(out, "sa_comparison.csv"))
    report = os.path.join(out, "report.html")
    write_report(results, report, cmp_, stats, etf_results=etf_results)
    print(f"\nReport: {report}")


def cmd_nightly(a):
    for m in a.market:
        run_nightly(m, offline=a.offline, as_of=a.as_of, universe_path=a.universe,
                    limit=a.limit, max_age_days=a.max_age, light=a.light, etfs=not a.no_etfs,
                    signals=not a.no_signals)                                  # CHANGED v2.6


def cmd_site(a):
    build_site(a.out, markets=a.market, days=a.days)


def cmd_charts(a):                                                  # NEW v2.2
    for m in a.market:
        build_charts(m, a.out, offline=a.offline, limit=a.limit, iv=a.iv,
                     earnings=not a.no_earnings, earnings_max_age=a.earnings_max_age)


def cmd_history(a):                                                  # NEW v2.3
    def window(default):                       # --all = everything; else --days, else the default
        return None if a.all else (a.days or default)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_rows", 500)
    if a.tickers:
        frames = []
        for tk in a.tickers:
            df, market, etf, t = H.ticker_history(tk, days=window(30), since=a.since, until=a.until,
                                                  market=a.market, etf=True if a.etf else None)
            kind = "ETF" if etf else "stock"
            if df.empty:
                print(f"\n{t}: no history found in history/{H.history_key(market, etf)}/ "
                      f"(dates available: {', '.join(H.available_dates(market, etf)[-5:]) or 'none'})")
                continue
            n_up = int((df["event"] == "Upgrade").sum())
            n_dn = int((df["event"] == "Downgrade").sum())
            first, last = df.iloc[0], df.iloc[-1]
            print(f"\n=== {t} ({C.MARKETS[market]['name']} {kind}) · {len(df)} dates "
                  f"{df.index[0]} -> {df.index[-1]} ===")
            print(f"Rating {first['quant_rating']} ({first['quant_score']:.2f}) -> {last['quant_rating']} "
                  f"({last['quant_score']:.2f}) · {n_up} upgrade(s), {n_dn} downgrade(s)")
            show = df[(df["event"] != "") | (df["changed_grades"] != "")] if a.changes_only else df
            print(show.fillna("").to_string())
            frames.append(df.assign(ticker=t))
        if a.csv and frames:
            pd.concat(frames).to_csv(a.csv)
            print(f"\nSaved: {a.csv}")
        return
    market = a.market or "us"
    if a.summary:
        tab = H.rating_summary(market, a.etf, days=window(30), since=a.since, until=a.until)
        print(f"\n=== Rating distribution · {C.MARKETS[market]['name']} {'ETFs' if a.etf else 'stocks'} ===")
        print(tab.to_string() if not tab.empty else "no history yet")
        if a.csv and not tab.empty:
            tab.to_csv(a.csv)
        return
    days = window(7)
    ch = H.rating_changes(market, a.etf, days=days, since=a.since, until=a.until)
    print(f"\n=== Rating changes · {C.MARKETS[market]['name']} {'ETFs' if a.etf else 'stocks'} · "
          f"{'since ' + a.since if a.since else ('all dates' if days is None else 'last ' + str(days) + ' days')} ===")
    if ch.empty:
        print("no rating changes in this window "
              f"(dates available: {', '.join(H.available_dates(market, a.etf)[-6:]) or 'none'})")
        return
    print(f"{int((ch['event'] == 'Upgrade').sum())} upgrade(s), {int((ch['event'] == 'Downgrade').sum())} downgrade(s)")
    print(ch.to_string(index=False))
    if a.csv:
        ch.to_csv(a.csv, index=False)
        print(f"\nSaved: {a.csv}")


def cmd_earnings(a):                                                 # NEW v2.5
    from datetime import date
    from .charts import TZ, download_frames, synthetic_frames
    from .data import load_fundamentals, synthetic_record
    today = pd.Timestamp(a.as_of or date.today()).normalize()
    if not a.tickers:                                   # upcoming earnings calendar of a market
        market = a.market or "us"
        p = os.path.join(OUT_ROOT, market, "latest_ratings.csv")
        if not os.path.exists(p):
            sys.exit(f"{p} not found - run `python -m quantrating nightly --market {market}` first")
        res = pd.read_csv(p, index_col=0)
        if "next_earnings" not in res.columns:
            sys.exit(f"{p} has no earnings dates yet - it was made before v2.5; run nightly again")
        d = pd.to_datetime(res["next_earnings"], errors="coerce")
        res = res.assign(date=d.dt.strftime("%Y-%m-%d"), day=d.dt.strftime("%a"),
                         days=(d - today).dt.days)
        up = res[(res["days"] >= 0) & (res["days"] <= a.days)].sort_values(["days", "quant_score"],
                                                                         ascending=[True, False])
        up = up.assign(when=up["earn_timing"].fillna("").map(lambda x: EA.TIMING_LABEL.get(x, "")),
                       estimated=up["earn_date_est"].map({True: "yes", False: "no", "True": "yes", "False": "no"}).fillna(""))
        cols = ["date", "day", "days", "when", "estimated", "name", "sector", "quant_rating", "quant_score"]
        print(f"\n=== Upcoming earnings · {C.MARKETS[market]['name']} · next {a.days} days from {today.date()} "
              f"· {len(up)} stock(s) ===")
        with pd.option_context("display.width", 220, "display.max_rows", 500, "display.max_colwidth", 30):
            print(up[cols].to_string() if len(up) else "none in this window")
        if a.csv and len(up):
            up[cols].to_csv(a.csv)
            print(f"\nSaved: {a.csv}")
        return
    by_m = {}
    for t in a.tickers:
        m = a.market or C.market_of(t)
        by_m.setdefault(m, []).append(C.normalize_ticker(t, m))
    reps = []
    for m, tks in by_m.items():
        cur = C.MARKETS[m]["currency"]
        if a.offline:
            fund = {t: synthetic_record(t, seed_day=today) for t in tks}
            raws = {t: EA.synthetic_raw(t, today, eps_hint=fund[t]["info"]["currentPrice"] /
                                        max(fund[t]["info"]["trailingPE"], 5), quarters=a.quarters) for t in tks}
            closes = {t: synthetic_frames(t, fund[t]["info"]["currentPrice"], TZ[m], today)[0]["Close"] for t in tks}
        else:
            fund = load_fundamentals(tks, max_age_days=1.0)
            raws = EA.load_earnings(tks, quarters=a.quarters, today=today, refresh=a.refresh)
            frames = download_frames(tks, "3y", "1d")
            closes = {t: f["Close"].tz_localize(None) if f.index.tz is not None else f["Close"] for t, f in frames.items()}
        for t in tks:
            info = (fund.get(t) or {}).get("info") or {}
            rep = EA.build_report(t, raws.get(t), close=closes.get(t), info=info,
                                  fund_rec=None if a.offline else fund.get(t),
                                  quarters=a.quarters, today=today)
            reps.append(rep)
            print("\n" + EA.format_report(rep, cur))
    if a.csv:
        EA.report_frame(reps).to_csv(a.csv, index=False)
        print(f"\nSaved: {a.csv}")


def cmd_recommend(a):                                                # NEW v2.6
    from . import recommend as RC
    from .engine import HISTORY_ROOT
    frames = []
    for m in a.market:
        cur = C.MARKETS[m]["currency"]
        if not os.path.exists(os.path.join(OUT_ROOT, m, "latest_ratings.csv")):
            print(f"\n[{m}] no results yet - run `python -m quantrating nightly --market {m}` first")
            continue
        if a.replay:
            led, ev = RC.replay(m, HISTORY_ROOT, since=a.since, until=a.until)
            if not a.dry_run:
                lp, ep = RC.paths(m, OUT_ROOT)
                led.to_csv(lp.replace("recommendations.csv", "replay_recommendations.csv"), index=False)
                ev.to_csv(ep.replace("signals.csv", "replay_signals.csv"), index=False)
                print(f"[{m}] replay written to outputs/{m}/replay_*.csv (the live ledger is unchanged)")
            show = ("today", "open", "closed", "summary")
        elif a.update:
            led, ev = RC.update(m, OUT_ROOT, HISTORY_ROOT, write=not a.dry_run)
            show = ("today", "open", "summary")
        else:
            led, ev = RC.load_ledger(m, OUT_ROOT)
            show = ("today",) + (("open",) if a.open or not a.closed else ()) + (("closed",) if a.closed else ()) + ("summary",)
        meta_p = os.path.join(OUT_ROOT, m, "meta.json")
        day = None if a.replay else (json.load(open(meta_p)).get("as_of") if os.path.exists(meta_p) else None)
        cp = RC.candidates_path(m, OUT_ROOT)
        cand = pd.read_csv(cp) if (os.path.exists(cp) and not a.replay) else None
        print(RC.report(m, led, ev, day=day, show=show, cur=cur, candidates=cand))
        sel = led if (a.open == a.closed) else led[led["closed"].isna()] if a.open else led[led["closed"].notna()]
        frames.append(sel)
    if a.csv and frames:
        pd.concat(frames).to_csv(a.csv, index=False)
        print(f"\nSaved: {a.csv}")


def cmd_research(a):                                                   # NEW v2.8 (S1)
    from . import research as RS
    from .engine import HISTORY_ROOT
    frames = []
    for m in a.market:
        rep = RS.build_report(m, OUT_ROOT, HISTORY_ROOT, a.horizon or None)
        if a.write:
            RS.write_report(m, OUT_ROOT, HISTORY_ROOT, a.horizon or None)
        print(RS.format_report(rep) + "\n")
        t = RS.ic_table(rep)
        if len(t):
            t.insert(0, "market", m)
            frames.append(t)
    if a.csv and frames:
        pd.concat(frames).to_csv(a.csv, index=False)
        print(f"Saved per-date IC: {a.csv}")


def cmd_explain(a):                                                    # NEW v2.8 (S3)
    from . import explain as X
    for t in a.tickers:
        m = a.market or ("in" if t.upper().endswith((".NS", ".BO")) else "us")
        try:
            print(X.format_explain(X.explain(m, t.upper() if m == "us" else t, OUT_ROOT)) + "\n")
        except (KeyError, FileNotFoundError) as e:
            print(f"{t}: {e}")


def cmd_backtest(a):                                                   # NEW v2.9
    from . import backtest as BT
    for m in a.market:
        s = BT.run_backtest(m, years=a.years, start=a.start, end=a.end, freq=a.freq, offline=a.offline,
                            limit=a.limit, cost_bps=a.cost_bps, surprises=not a.no_surprises,
                            use_sec=not a.no_sec, out_dir=(os.path.join(a.out, m) if a.out else None),
                            max_age_days=a.max_age, save_history=not a.no_history,
                            rule_overrides=a.rule, top_n=a.top_n, cache_dir=a.cache_dir,
                            weights=BT.parse_weights(a.weights), price_max_age_days=a.price_max_age)
        print(BT.format_summary(s) + "\n")


def cmd_universe(a):
    build_universe(a.market, source=a.source, out=a.out, per_industry=a.per_industry)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m quantrating",
                                description="Seeking Alpha-style quant ratings for US and Indian stocks")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("rate", help="rate one or more tickers")
    r.add_argument("tickers", nargs="*", help="e.g. AAPL MSFT RELIANCE.NS TCS.NS")
    r.add_argument("--market", choices=list(C.MARKETS), help="force market (default: from suffix)")
    r.add_argument("--index", help="NEW: rate all members of an index: NDX100 (QQQ), SP500, NIFTY")
    r.add_argument("--etf", action="store_true", help="NEW: treat the tickers as ETFs")
    r.add_argument("--scope", choices=["sector", "market"], default="sector",
                   help="compare with the target sectors only (fast, default) or the whole universe")
    r.add_argument("--universe", help="custom universe CSV (ticker,name,sector)")
    r.add_argument("--sector-weight", type=float, help=f"sector vs market blend (default {C.SECTOR_WEIGHT})")
    r.add_argument("--compare", help="Seeking Alpha ratings CSV to compare with")
    r.add_argument("--offline", action="store_true", help="synthetic data, no network")
    r.add_argument("--snapshot", help="read raw data from a snapshot JSON")
    r.add_argument("--save-snapshot", help="save raw data to a snapshot JSON")
    r.add_argument("--max-age", type=float, default=1.0, help="re-use cached fundamentals up to N days")
    r.add_argument("--light", action="store_true", help="skip income statements (faster)")
    r.add_argument("--out", help="output directory (default outputs/rate)")
    r.set_defaults(func=cmd_rate)

    n = sub.add_parser("nightly", help="rate whole markets and append to history/")
    n.add_argument("--market", nargs="+", default=["us", "in"], choices=list(C.MARKETS))
    n.add_argument("--offline", action="store_true", help="synthetic demo data")
    n.add_argument("--as-of", help="override the as-of date (YYYY-MM-DD)")
    n.add_argument("--universe", help="custom universe CSV")
    n.add_argument("--limit", type=int, help="only the first N stocks (testing)")
    n.add_argument("--max-age", type=float, default=1.0, help="re-use cached fundamentals up to N days")
    n.add_argument("--light", action="store_true", help="skip income statements (faster)")
    n.add_argument("--no-etfs", action="store_true", help="NEW: skip the ETF ratings")
    n.add_argument("--no-signals", action="store_true", help="NEW v2.6: skip the buy / sell signal step")
    n.set_defaults(func=cmd_nightly)

    rc = sub.add_parser("recommend", help="NEW v2.6: buy / sell recommendation signals",
                        description="Model signals for an educational project - not investment advice. "
                                    "Examples: recommend --market us | recommend --open | recommend --closed --csv c.csv | "
                                    "recommend --update | recommend --replay --since 2026-12-11")
    rc.add_argument("--market", nargs="+", default=["us", "in"], choices=list(C.MARKETS))
    rc.add_argument("--open", action="store_true", help="list open recommendations")
    rc.add_argument("--closed", action="store_true", help="list closed recommendations")
    rc.add_argument("--update", action="store_true",
                    help="recompute tonight's signals from outputs/<m>/latest_ratings.csv (nightly does this)")
    rc.add_argument("--dry-run", action="store_true", help="with --update or --replay: print, don't write")
    rc.add_argument("--replay", action="store_true",
                    help="rebuild signals from history/<m>/*.csv into outputs/<m>/replay_*.csv (compare rules)")
    rc.add_argument("--since", help="--replay: first date")
    rc.add_argument("--until", help="--replay: last date")
    rc.add_argument("--csv", help="also save the shown recommendations to a CSV file")
    rc.set_defaults(func=cmd_recommend)

    s = sub.add_parser("site", help="build the static website")
    s.add_argument("--out", default="site")
    s.add_argument("--market", nargs="+", default=["us", "in"], choices=list(C.MARKETS))
    s.add_argument("--days", type=int, default=365, help="days of score history to publish")
    s.set_defaults(func=cmd_site)

    ch = sub.add_parser("charts", help="NEW: price-chart data + key statistics for the website")
    ch.add_argument("--market", nargs="+", default=["us", "in"], choices=list(C.MARKETS))
    ch.add_argument("--out", default=os.path.join("site", "data", "charts"),
                    help="output folder (default site/data/charts; run after `site`)")
    ch.add_argument("--offline", action="store_true", help="synthetic prices (demo)")
    ch.add_argument("--limit", type=int, help="only the first N stocks (testing)")
    ch.add_argument("--iv", action="store_true",
                    help="NEW v2.4: add 30-day implied volatility from option chains (US stocks; +2 requests each)")
    ch.add_argument("--no-earnings", action="store_true",
                    help="NEW v2.5: skip earnings dates / EPS history (saves ~2 requests per stock)")
    ch.add_argument("--earnings-max-age", type=float, default=20,
                    help="NEW v2.5: reuse cached earnings data younger than N hours (default 20)")
    ch.set_defaults(func=cmd_charts)

    e = sub.add_parser("earnings", help="NEW v2.5: earnings dates and EPS estimate vs actual",
                       description="Examples:  earnings AAPL NVDA | earnings RELIANCE.NS --quarters 8 | "
                                   "earnings --market us --days 14 (upcoming calendar from the nightly results)")
    e.add_argument("tickers", nargs="*", help="stocks; omit to list a market's upcoming reports")
    e.add_argument("--market", choices=list(C.MARKETS), help="market for the calendar (default us)")
    e.add_argument("--quarters", type=int, default=8, help="reported quarters to show (default 8)")
    e.add_argument("--days", type=int, default=14, help="calendar window in days (default 14)")
    e.add_argument("--as-of", help="treat this date as today (YYYY-MM-DD)")
    e.add_argument("--refresh", action="store_true", help="ignore the earnings cache")
    e.add_argument("--offline", action="store_true", help="synthetic data (demo)")
    e.add_argument("--csv", help="also save the result to a CSV file")
    e.set_defaults(func=cmd_earnings)

    h = sub.add_parser("history", help="NEW: rating history of tickers, or rating changes of a market",
                       description="Examples:  history AAPL MSFT --days 30 | history QQQ --changes-only | "
                                   "history --market us --days 7 (all upgrades/downgrades) | "
                                   "history --market in --summary")
    h.add_argument("tickers", nargs="*", help="tickers (stocks or ETFs); omit to list a market's rating changes")
    h.add_argument("--market", choices=list(C.MARKETS), help="market for --changes/--summary (default us)")
    h.add_argument("--etf", action="store_true", help="ETF history (auto-detected for ETF tickers)")
    h.add_argument("--days", type=int, help="look back N calendar days from the latest date "
                                            "(default 30 for tickers/--summary, 7 for market changes)")
    h.add_argument("--all", action="store_true", help="the whole history")
    h.add_argument("--since", help="start date YYYY-MM-DD (overrides --days)")
    h.add_argument("--until", help="end date YYYY-MM-DD")
    h.add_argument("--changes-only", action="store_true", help="only dates where the rating or a grade changed")
    h.add_argument("--summary", action="store_true", help="count of each rating per date")
    h.add_argument("--csv", help="also save the result to a CSV file")
    h.set_defaults(func=cmd_history)

    rs = sub.add_parser("research", help="NEW v2.8: does the score predict forward returns?")
    rs.add_argument("--market", nargs="+", default=["us", "in"], choices=list(C.MARKETS))
    rs.add_argument("--horizon", nargs="+", type=int, help=f"trading days (default {C.RESEARCH['horizons']})")
    rs.add_argument("--write", action="store_true", help="also update outputs/<m>/research.json")
    rs.add_argument("--csv", help="save the per-date ICs to a CSV file")
    rs.set_defaults(func=cmd_research)

    xp = sub.add_parser("explain", help="NEW v2.8: factor-by-factor breakdown of a quant score")
    xp.add_argument("tickers", nargs="+", help="e.g. MAR NVDA TCS.NS")
    xp.add_argument("--market", choices=list(C.MARKETS), help="default: from the suffix (.NS = India)")
    xp.set_defaults(func=cmd_explain)

    bt = sub.add_parser("backtest", help="NEW v2.9: replay the model and signals over past years")
    bt.add_argument("--market", nargs="+", default=["us"], choices=list(C.MARKETS))
    bt.add_argument("--years", type=float, default=C.BACKTEST["years"])
    bt.add_argument("--start", help="YYYY-MM-DD (default: --years before --end)")
    bt.add_argument("--end", help="YYYY-MM-DD (default: yesterday)")
    bt.add_argument("--freq", choices=["weekly", "daily", "monthly"], default=C.BACKTEST["freq"],
                    help="rating dates (weekly = last session of each week)")
    bt.add_argument("--cost-bps", type=float, default=C.BACKTEST["cost_bps"])
    bt.add_argument("--limit", type=int, help="first N stocks only (quick test)")
    bt.add_argument("--offline", action="store_true", help="synthetic data, no network")
    bt.add_argument("--no-sec", action="store_true", help="skip SEC filings (yfinance statements only)")
    bt.add_argument("--no-surprises", action="store_true", help="skip the EPS surprise history")
    bt.add_argument("--no-history", action="store_true", help="do not save the rating of every date")
    bt.add_argument("--max-age", type=float, default=C.BACKTEST["max_age_days"], help="reuse cached downloads (days)")
    bt.add_argument("--price-max-age", type=float, default=1.0,
                    help="NEW v2.11: reuse cached prices up to N days (default 1; use e.g. 365 to freeze the data "
                         "so that runs compared with each other see identical prices)")
    bt.add_argument("--rule", action="append", metavar="KEY=VALUE",
                    help="change a signal rule for this run, e.g. buy.max_open=40 or "
                         "sell.confirm_days.Sell=1 (repeatable; see config.RECOMMEND)")
    bt.add_argument("--out", help="output folder (default backtest/)")
    bt.add_argument("--top-n", type=int, help=f"NEW v2.9.2: size of the top-N-by-score basket (default {C.BACKTEST['top_n']})")
    bt.add_argument("--cache-dir", help="NEW v2.9.2: download cache (default .cache/backtest)")
    bt.add_argument("--weights", help="NEW v2.9.2: factor weights for this run, e.g. momentum=0.35,value=0.05 "
                                      "(others keep their default; scaled to sum to 1)")
    bt.set_defaults(func=cmd_backtest)

    u = sub.add_parser("universe", help="refresh a universe file")
    u.add_argument("--market", required=True, choices=list(C.MARKETS))
    u.add_argument("--source", choices=["index", "ndx100", "yahoo"], default="index",
                   help="index = S&P 500 / Nifty 500 list; ndx100 = Nasdaq-100 (NEW); "
                        "yahoo = top companies of every Yahoo industry")
    u.add_argument("--out", help="output CSV (default: the market's universe file)")
    u.add_argument("--per-industry", type=int, default=25)
    u.set_defaults(func=cmd_universe)

    a = p.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()
