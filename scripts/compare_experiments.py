#!/usr/bin/env python3
"""NEW v2.9.2 - compare backtest experiments with SPY, QQQ and RSP, and check the pass rules.

    python scripts/compare_experiments.py experiments            # after scripts/run_experiments.sh
    python scripts/compare_experiments.py experiments --offline  # no download: SPY only (from the runs)
    python scripts/compare_experiments.py backtest-variants      # also works on earlier --out folders

Reads <root>/<period>/<variant>/us/{summary.json,equity.csv} (or <root>/<variant>/us/...).
Writes <root>/comparison.csv and <root>/comparison.html and prints a table.

A variant is CONFIRMED when it passes every rule below in every period it was run in.
Model output for an educational project, not investment advice.
"""
import argparse
import glob
import html
import json
import math
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

RULES = {
    "beat_spy": "CAGR above SPY",
    "beat_rsp": "CAGR above RSP (equal-weight S&P 500)",
    "ir": "information ratio vs SPY >= 0.30",
    "years": "ahead of SPY in >= 60% of calendar years",
    "dd": "max drawdown no more than 5 points worse than SPY",
}
IR_MIN, YEARS_MIN, DD_SLACK = 0.30, 0.60, 0.05
EXTRA = ["QQQ", "RSP"]


def stats(r, b=None):
    r = r.dropna()
    n = len(r)
    if n < 20:
        return {}
    eq = (1 + r).cumprod()
    yrs = n / 252                                             # trading days, as in summary.json
    out = {"cagr": eq.iloc[-1] ** (1 / yrs) - 1, "vol": r.std() * math.sqrt(252),
           "max_dd": float((eq / eq.cummax() - 1).min())}
    out["sharpe"] = r.mean() / r.std() * math.sqrt(252) if r.std() > 0 else float("nan")
    if b is not None:
        b = b.reindex(r.index).fillna(0.0)
        a = r - b
        te = a.std() * math.sqrt(252)
        beq = (1 + b).cumprod()
        out["excess_cagr"] = out["cagr"] - (beq.iloc[-1] ** (1 / yrs) - 1)
        out["ir"] = a.mean() * 252 / te if te > 0 else float("nan")
        out["t"] = out["ir"] * math.sqrt(yrs)
        yr = (1 + r).groupby(r.index.year).prod() - (1 + b).groupby(b.index.year).prod()
        out["years_ahead"] = int((yr > 0).sum())
        out["n_years"] = int(len(yr))
    return out


def fetch(tickers, start, end):
    try:
        from quantrating.data import yf_module
        yf = yf_module()
        px = yf.download(tickers, start=str(start.date()), end=str((end + pd.Timedelta(days=5)).date()),
                         auto_adjust=True, progress=False, threads=False)["Close"]
        if isinstance(px, pd.Series):
            px = px.to_frame(tickers[0])
        return px
    except Exception as e:                                   # noqa: BLE001
        print(f"  benchmark download failed ({e}); continuing with SPY only", file=sys.stderr)
        return pd.DataFrame()


def find_runs(root):
    runs = []
    for p in sorted(glob.glob(os.path.join(root, "**", "us", "summary.json"), recursive=True)):
        rel = os.path.relpath(os.path.dirname(os.path.dirname(p)), root).split(os.sep)
        period, variant = (rel[0], "/".join(rel[1:])) if len(rel) > 1 else ("run", rel[0])
        runs.append((period, variant, os.path.dirname(p)))
    return runs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default="experiments")
    ap.add_argument("--offline", action="store_true", help="do not download QQQ / RSP")
    ap.add_argument("--slots", action="store_true", help="NEW v2.10: also show each run with 1/N per slot (cash in empty slots)")
    a = ap.parse_args(argv)
    runs = find_runs(a.root)
    if not runs:
        sys.exit(f"no */us/summary.json under {a.root}")

    rows, bench_cache = [], {}
    for period, variant, d in runs:
        s = json.load(open(os.path.join(d, "summary.json")))
        eq = pd.read_csv(os.path.join(d, "equity.csv"), index_col=0, parse_dates=True)
        R = eq.drop(columns=["n_positions"], errors="ignore")
        R = R / R.shift(1).fillna(1.0) - 1                    # equity starts at 1 before the first day
        spy = R["index"]
        if period not in bench_cache:
            bx = pd.DataFrame(index=R.index)
            if not a.offline:
                px = fetch(EXTRA, eq.index[0] - pd.Timedelta(days=10), eq.index[-1])
                for t in EXTRA:
                    if t in px.columns:
                        bx[t] = px[t].dropna().pct_change().reindex(R.index)
            bench_cache[period] = (bx, spy)
        bx, spy0 = bench_cache[period]
        base = {"period": period, "start": s["start"], "end": s["end"], "freq": s.get("freq"), "version": s.get("version")}
        rl = "; ".join(s.get("rule_overrides") or []) or "today's rules"
        if s.get("freq") and s.get("freq") != "weekly":
            rl = f"{s['freq']} · {rl}"
        lines = [("signals", variant, rl)]
        if "signals_slots" in R.columns and a.slots:          # NEW v2.10: 1/N per slot, cash in empty slots
            lines.append(("signals_slots", f"{variant} · 1/N slots", rl + " · cash in empty slots"))
        if variant.startswith("E0") or len(runs) == 1 or s.get("top_n", 20) != 20:
            lines.append(("top", f"Top {s.get('top_n', 20)} weekly ({variant})", "weekly re-pick, after costs"))
        for col, name, rules in lines:
            st = stats(R[col], spy)
            row = {**base, "variant": name, "rules": rules, **st}
            for t in EXTRA:
                if t in bx.columns and bx[t].notna().sum() > 20:
                    row[f"vs_{t}"] = st["cagr"] - stats(bx[t])["cagr"]
            if col.startswith("signals"):
                tr = s.get("trades", {})
                row.update({"sells": tr.get("n_sell_events"), "repeats": tr.get("n_repeat_buys"),
                            "avg_positions": tr.get("avg_positions"), "new_buys": tr.get("n_new_buys"),
                            "trades_per_year": tr.get("trades_per_year"), "days_to_full": tr.get("days_to_full"),
                            "cash_share": tr.get("cash_share")})
            else:
                row["turnover"] = s["stats"]["top"].get("turnover")
            sp = stats(spy)
            row["spy_cagr"], row["spy_dd"] = sp["cagr"], sp["max_dd"]
            row["pass_beat_spy"] = st["excess_cagr"] > 0
            row["pass_beat_rsp"] = (row["vs_RSP"] > 0) if "vs_RSP" in row else None
            row["pass_ir"] = st["ir"] >= IR_MIN
            row["pass_years"] = st["years_ahead"] >= YEARS_MIN * st["n_years"]
            row["pass_dd"] = st["max_dd"] >= sp["max_dd"] - DD_SLACK
            checks = [row[f"pass_{k}"] for k in RULES if row[f"pass_{k}"] is not None]
            row["passes"] = f"{sum(checks)}/{len(checks)}"
            row["pass_all"] = all(checks)
            rows.append(row)
        # the benchmarks themselves, once per period
        if not any(r["variant"] == "SPY" and r["period"] == period for r in rows):
            for t, ser in [("SPY", spy0)] + [(t, bx[t]) for t in bx.columns]:
                st = stats(ser)
                if st:
                    rows.append({**base, "variant": t, "rules": "index", **st})

    df = pd.DataFrame(rows)
    df["_o"] = (df["rules"] == "index").astype(int)
    df = df.sort_values(["period", "_o"], kind="stable").drop(columns="_o")
    sig = df[df["pass_all"].notna()]
    conf = sig.groupby("variant")["pass_all"].agg(lambda x: bool(x.all()) and len(x) == df["period"].nunique())
    df["confirmed"] = df["variant"].map(conf)
    df.to_csv(os.path.join(a.root, "comparison.csv"), index=False)

    blank = lambda v: v is None or (isinstance(v, float) and math.isnan(v))
    pc = lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v * 100:+.1f}%"
    nm = lambda v, k=2: "" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{k}f}"
    for period, g in df.groupby("period", sort=False):
        g0 = g.iloc[0]
        print(f"\n=== {period}: {g0['start']} -> {g0['end']} ({g0['freq']})")
        print(f"{'variant':<28}{'CAGR':>8}{'Sharpe':>8}{'maxDD':>8}{'vsSPY':>8}{'vsQQQ':>8}{'vsRSP':>8}{'IR':>7}{'t':>6}{'yrs':>6}{'fill d':>7}{'tr/yr':>6}  pass")
        for _, r in g.iterrows():
            yrs = f"{int(r['years_ahead'])}/{int(r['n_years'])}" if r.get("n_years") == r.get("n_years") and r.get("n_years") else ""
            print(f"{r['variant'][:27]:<28}{pc(r['cagr']):>8}{nm(r['sharpe']):>8}{pc(r['max_dd']):>8}{pc(r.get('excess_cagr')):>8}"
                  f"{pc(r.get('vs_QQQ')):>8}{pc(r.get('vs_RSP')):>8}{nm(r.get('ir')):>7}{nm(r.get('t'), 1):>6}{yrs:>6}{nm(r.get('days_to_full'), 0):>7}{nm(r.get('trades_per_year'), 0):>6}  {'' if blank(r.get('passes')) else r.get('passes')}")
    ok = sorted(v for v, c in conf.items() if c)
    print("\nCONFIRMED (passes every rule in every period): " + (", ".join(ok) if ok else "none"))
    print("rules: " + "; ".join(RULES.values()))

    # html
    E = html.escape
    parts = []
    for period, g in df.groupby("period", sort=False):
        g0 = g.iloc[0]
        trs = ""
        for _, r in g.iterrows():
            cls = ' class="ok"' if r.get("pass_all") is True else (' class="idx"' if r["rules"] == "index" else "")
            trs += (f"<tr{cls}><td><b>{E(str(r['variant']))}</b><br><small>{E(str(r['rules']))}</small></td><td>{pc(r['cagr'])}</td>"
                    f"<td>{nm(r['sharpe'])}</td><td>{pc(r['max_dd'])}</td><td>{pc(r.get('excess_cagr'))}</td><td>{pc(r.get('vs_QQQ'))}</td>"
                    f"<td>{pc(r.get('vs_RSP'))}</td><td>{nm(r.get('ir'))}</td><td>{nm(r.get('t'), 1)}</td>"
                    f"<td>{nm(r.get('days_to_full'), 0)}</td><td>{nm(r.get('trades_per_year'), 0)}</td>"
                    f"<td>{'' if blank(r.get('passes')) else E(str(r.get('passes')))}</td></tr>")
        parts.append(f"<h2>{E(period)}: {g0['start']} → {g0['end']} · {E(str(g0['freq']))}</h2><table><tr><th>Variant</th><th>CAGR</th>"
                     f"<th>Sharpe</th><th>Max DD</th><th>vs SPY</th><th>vs QQQ</th><th>vs RSP</th><th>IR</th><th>t</th><th>Days to fill</th><th>Trades / yr</th><th>Pass</th></tr>{trs}</table>")
    doc = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Experiment comparison</title><style>"
           "body{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#14202b}"
           "table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #e3e8ee;padding:6px 8px;text-align:right}"
           "td:first-child,th:first-child{text-align:left}tr.ok td{background:#e6f6ec}tr.idx td{color:#5d6b78;font-style:italic}</style></head><body>"
           f"<h1>Experiment comparison</h1><p><b>Confirmed:</b> {E(', '.join(ok) if ok else 'none')}</p>"
           f"<p>Pass rules: {E('; '.join(RULES.values()))}. Green = passes all in that period.</p>{''.join(parts)}"
           "<p><small>Model output for an educational project, not investment advice.</small></p></body></html>")
    with open(os.path.join(a.root, "comparison.html"), "w") as f:
        f.write(doc)
    print(f"\nwrote {a.root}/comparison.csv and {a.root}/comparison.html")


if __name__ == "__main__":
    main()
