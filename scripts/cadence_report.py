#!/usr/bin/env python3
"""NEW v2.10 - read the runs of scripts/run_cadence.sh and answer: BUY every day, or every week?

    python scripts/cadence_report.py cadence

For each <period>-<set> folder it compares
    D1 BUY daily,   fast checks      D2 BUY Fridays, fast checks
    D3 BUY daily,   slow checks      D4 BUY Fridays, slow checks
    D5 BUY Fridays, up to 5 new each Friday (fast checks)      W0 the weekly backtest
and splits the differences into
    BUY-cadence effect   = mean(D1 - D2, D3 - D4)     (> 0: buying every day is better)
    check-speed effect   = mean(D1 - D3, D2 - D4)     (> 0: 2-night confirmations are better than 2-week)
with a t-statistic from the daily return differences. Both capital models are shown:
equal weight over the open positions, and 1/N per slot with cash in the empty slots.
Writes <root>/cadence_report.html. Model output for an educational project, not investment advice.
"""
import glob
import html
import json
import math
import os
import sys

import pandas as pd

NAMES = {"W0": "weekly backtest (reference)", "D1": "BUY every day · fast checks (live site today)",
         "D2": "BUY Fridays · fast checks", "D3": "BUY every day · slow checks",
         "D4": "BUY Fridays · slow checks", "D5": "BUY Fridays, up to 5 new · fast checks"}
MIN_EFFECT = 0.005           # 0.5 % a year: smaller differences are "no material difference"


def load(d):
    s = json.load(open(os.path.join(d, "us", "summary.json")))
    eq = pd.read_csv(os.path.join(d, "us", "equity.csv"), index_col=0, parse_dates=True)
    R = eq.drop(columns=["n_positions"], errors="ignore")
    return s, R / R.shift(1).fillna(1.0) - 1


def cagr(r):
    r = r.dropna()
    return (1 + r).prod() ** (252 / max(len(r), 1)) - 1 if len(r) else float("nan")


def diff(ra, rb):
    """CAGR difference and t-stat of the daily return difference."""
    j = pd.concat([ra, rb], axis=1, join="inner").dropna()
    if len(j) < 60:
        return float("nan"), float("nan")
    d = j.iloc[:, 0] - j.iloc[:, 1]
    t = d.mean() / d.std() * math.sqrt(len(d)) if d.std() > 0 else float("nan")
    return cagr(j.iloc[:, 0]) - cagr(j.iloc[:, 1]), t


def main(argv=None):
    root = (argv or sys.argv[1:] or ["cadence"])[0]
    groups = sorted({os.path.relpath(p, root).split(os.sep)[0]
                     for p in glob.glob(os.path.join(root, "*", "*", "us", "summary.json"))})
    if not groups:
        sys.exit(f"no runs under {root}")
    pc = lambda v: "–" if v is None or v != v else f"{v * 100:+.1f}%"
    nm = lambda v, k=2: "–" if v is None or v != v else f"{v:.{k}f}"
    E = html.escape
    parts, verdicts, synthetic = [], [], False            # CHANGED v2.10.1: label synthetic runs
    for g in groups:
        runs = {}
        for v in NAMES:
            d = os.path.join(root, g, v)
            if os.path.exists(os.path.join(d, "us", "summary.json")):
                runs[v] = load(d)
        if not runs:
            continue
        synthetic |= any(bool(s_.get("offline")) for s_, _ in runs.values())
        print(f"\n=== {g}")
        print(f"{'':4}{'run':<44}{'CAGR':>8}{'1/N':>8}{'Sharpe':>8}{'maxDD':>8}{'vsSPY':>8}{'fill d':>8}{'new':>6}{'sells':>6}{'tr/yr':>6}")
        rows = ""
        for v, (s, R) in runs.items():
            st, t = s["stats"]["signals"], s["trades"]
            sl = s["stats"].get("signals_slots", {})
            print(f"{v:<4}{NAMES[v]:<44}{pc(st['cagr']):>8}{pc(sl.get('cagr')):>8}{nm(st['sharpe']):>8}{pc(st['max_dd']):>8}"
                  f"{pc(st['excess_cagr']):>8}{nm(t.get('days_to_full'), 0):>8}{t.get('n_new_buys', '–'):>6}{t.get('n_sell_events', '–'):>6}"
                  f"{nm(t.get('trades_per_year'), 0):>6}")
            rows += (f"<tr><td><b>{v}</b></td><td>{E(NAMES[v])}</td><td>{pc(st['cagr'])}</td><td>{pc(sl.get('cagr'))}</td>"
                     f"<td>{nm(st['sharpe'])}</td><td>{pc(st['max_dd'])}</td><td>{pc(st['excess_cagr'])}</td>"
                     f"<td>{nm(t.get('days_to_full'), 0)}</td><td>{t.get('n_new_buys', '–')}</td><td>{t.get('n_sell_events', '–')}</td>"
                     f"<td>{nm(t.get('trades_per_year'), 0)}</td></tr>")
        eff = ""
        for col, lab in (("signals", "equal weight"), ("signals_slots", "1/N per slot")):
            def dd(a, b):
                if a in runs and b in runs and col in runs[a][1] and col in runs[b][1]:
                    return diff(runs[a][1][col], runs[b][1][col])
                return float("nan"), float("nan")
            pairs = {"BUY cadence (daily − Fridays)": [("D1", "D2"), ("D3", "D4")],
                     "check speed (2 nights − 2 weeks)": [("D1", "D3"), ("D2", "D4")],
                     "weekly batch (D5 − D1)": [("D5", "D1")],
                     "sanity (D4 − W0, should be ~0)": [("D4", "W0")]}
            for name, pp in pairs.items():
                vals = [dd(a, b) for a, b in pp]
                vals = [x for x in vals if x[0] == x[0]]
                if not vals:
                    continue
                m = sum(x[0] for x in vals) / len(vals)
                tt = sum(x[1] for x in vals) / len(vals)
                print(f"  {lab:<14}{name:<36}{pc(m):>8}  t {nm(tt, 1)}")
                eff += f"<tr><td>{E(lab)}</td><td>{E(name)}</td><td>{pc(m)}</td><td>{nm(tt, 1)}</td></tr>"
                if name.startswith("BUY cadence"):
                    if abs(m) < MIN_EFFECT or abs(tt) < 1:
                        vd = "no material difference: prefer the simpler / cheaper cadence"
                    else:
                        vd = "BUY every day is better" if m > 0 else "BUY on Fridays is better"
                    verdicts.append(f"{g} · {lab}: {vd} ({pc(m)} a year, t {nm(tt, 1)})")
        parts.append(f"<h2>{E(g)}</h2><table><tr><th></th><th>Run</th><th>CAGR</th><th>CAGR 1/N slots</th><th>Sharpe</th><th>Max DD</th>"
                     f"<th>vs SPY</th><th>Days to fill</th><th>New BUYs</th><th>SELLs</th><th>Trades / yr</th></tr>{rows}</table>"
                     f"<h3>Effects</h3><table><tr><th>Capital model</th><th>Comparison</th><th>CAGR difference</th><th>t</th></tr>{eff}</table>")
    if synthetic:
        verdicts = ["SYNTHETIC DATA (--offline): not a real result · " + v for v in verdicts]
    print("\nVERDICT")
    for v in verdicts:
        print("  " + v)
    doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>BUY cadence</title><style>"
           "body{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#14202b}"
           "table{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0}td,th{border-bottom:1px solid #e3e8ee;padding:6px 8px;text-align:right}"
           "td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}</style></head><body>"
           "<h1>BUY every day or every week?</h1><ul>" + "".join(f"<li>{E(v)}</li>" for v in verdicts) + "</ul>"
           + "".join(parts) + f"<p><small>Differences under {MIN_EFFECT:.1%} a year or with |t| &lt; 1 count as no material difference. "
           "Model output for an educational project, not investment advice.</small></p></body></html>")
    with open(os.path.join(root, "cadence_report.html"), "w") as f:
        f.write(doc)
    print(f"\nwrote {root}/cadence_report.html")


if __name__ == "__main__":
    main()
