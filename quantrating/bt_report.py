"""NEW v2.9: self-contained HTML report of a backtest (SVG charts, no external files)."""
import html
import math
import os

import numpy as np
import pandas as pd

from . import config as C

E = html.escape
RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]
COL = {"signals": "#1f5fa8", "signals_slots": "#7fa7d6", "top": "#6b4fb3", "Strong Buy": "#0b8a5a", "Buy": "#59b37c", "Hold": "#c9a227",
       "Sell": "#e07b53", "Strong Sell": "#c0392b", "all": "#7b8794", "index": "#14202b"}
LAB = {"signals": "Signal portfolio", "top": f"Top {C.BACKTEST['top_n']} by score", "all": "All rated (equal weight)", "index": "Index"}


def pc(v, nd=1, sign=True):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    return f"{v * 100:+.{nd}f}%" if sign else f"{v * 100:.{nd}f}%"


def num(v, nd=2):
    return "–" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{nd}f}"


def line_chart(df, keys, W=900, H=300, log=True, fmt=lambda v: f"{v:.2f}", title="", dash=()):
    d = df[keys].dropna(how="all")
    if not len(d):
        return ""
    L, R, T, B = 56, 215, 18, 28
    vals = d.values[np.isfinite(d.values)]
    if log:
        vals = vals[vals > 0]
    lo, hi = float(vals.min()), float(vals.max())
    tr = (lambda v: math.log(v)) if log else (lambda v: v)
    a, b = tr(lo), tr(hi)
    if b - a < 1e-9:
        b = a + 1
    X = lambda i: L + i / max(1, len(d) - 1) * (W - L - R)
    Y = lambda v: T + (1 - (tr(v) - a) / (b - a)) * (H - T - B)
    s = ""
    ticks = np.linspace(a, b, 5)
    for t in ticks:
        v = math.exp(t) if log else t
        y = Y(v)
        s += f'<line x1="{L}" x2="{W-R}" y1="{y:.1f}" y2="{y:.1f}" stroke="#e6ebf0"/><text x="{L-6}" y="{y+4:.1f}" font-size="10.5" text-anchor="end" fill="#5d6b78">{E(fmt(v))}</text>'
    yrs = d.index.year
    for k in range(1, len(d)):
        if yrs[k] != yrs[k - 1]:
            x = X(k)
            s += f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{T}" y2="{H-B}" stroke="#eef1f4"/><text x="{x:.1f}" y="{H-B+16}" font-size="10.5" text-anchor="middle" fill="#5d6b78">{yrs[k]}</text>'
    ends = []
    for key in keys:
        col = d[key]
        pts = [(X(i), Y(v)) for i, v in enumerate(col.values) if np.isfinite(v) and (v > 0 or not log)]
        if not pts:
            continue
        pth = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        w = 2.4 if key in ("signals", "index") else 1.5
        da = ' stroke-dasharray="5 4"' if key in dash else ""
        s += f'<path d="{pth}" fill="none" stroke="{COL.get(key, "#333")}" stroke-width="{w}"{da}/>'
        ends.append([pts[-1][1], key, col.dropna().iloc[-1]])
    ends.sort()
    last_y = -99
    for y, key, v in ends:
        y = max(y, last_y + 13)
        last_y = y
        s += f'<text x="{W-R+6}" y="{y+4:.1f}" font-size="11" fill="{COL.get(key, "#333")}" font-weight="700">{E(LAB.get(key, key))} {E(fmt(v))}</text>'
    return f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="{E(title)}">{s}</svg>'


def bar_chart(labels, values, W=900, H=230, fmt=pc, colors=None):
    vals = [v if v is not None and not (isinstance(v, float) and math.isnan(v)) else 0.0 for v in values]
    mx = max([abs(v) for v in vals] + [1e-9])
    L, T, B = 10, 22, 40
    bw = (W - 2 * L) / max(1, len(vals))
    zero = T + (H - T - B) / 2 if min(vals) < 0 else H - B
    sc = (zero - T) / mx
    s = f'<line x1="{L}" x2="{W-L}" y1="{zero:.1f}" y2="{zero:.1f}" stroke="#9aa5b1"/>'
    for k, (lab, v, raw) in enumerate(zip(labels, vals, values)):
        x = L + k * bw + bw * 0.18
        w = bw * 0.64
        h = abs(v) * sc
        y = zero - h if v >= 0 else zero
        c = (colors or {}).get(lab) or ("#2f8f5b" if v >= 0 else "#b3261e")
        s += f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{max(1, h):.1f}" rx="3" fill="{c}"/>'
        ty = y - 5 if v >= 0 else y + h + 13
        s += f'<text x="{x+w/2:.1f}" y="{ty:.1f}" font-size="11" font-weight="700" text-anchor="middle" fill="#14202b">{E(fmt(raw))}</text>'
        s += f'<text x="{x+w/2:.1f}" y="{H-B+18}" font-size="11" text-anchor="middle" fill="#3d4a56">{E(lab)}</text>'
    return f'<svg viewBox="0 0 {W} {H}" width="100%">{s}</svg>'


def grouped_bars(groups, series, W=900, H=260):
    """groups: [label], series: {name: [values per group]}"""
    names = list(series)
    vals = [v for vs in series.values() for v in vs if v is not None and v == v]
    mx = max([abs(v) for v in vals] + [1e-9])
    L, T, B = 10, 26, 44
    gw = (W - 2 * L) / max(1, len(groups))
    zero = T + (H - T - B) / 2
    sc = (zero - T) / mx
    s = f'<line x1="{L}" x2="{W-L}" y1="{zero:.1f}" y2="{zero:.1f}" stroke="#9aa5b1"/>'
    for gi, g in enumerate(groups):
        bw = gw * 0.8 / len(names)
        for si, n in enumerate(names):
            v = series[n][gi]
            if v is None or v != v:
                continue
            x = L + gi * gw + gw * 0.1 + si * bw
            h = abs(v) * sc
            y = zero - h if v >= 0 else zero
            s += f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw*0.9:.1f}" height="{max(1, h):.1f}" fill="{COL.get(n, "#777")}"/>'
            if len(names) * len(groups) <= 24:
                ty = y - 4 if v >= 0 else y + h + 11
                s += f'<text x="{x+bw*0.45:.1f}" y="{ty:.1f}" font-size="9.5" text-anchor="middle" fill="#3d4a56">{v*100:+.1f}</text>'
        s += f'<text x="{L+gi*gw+gw/2:.1f}" y="{H-B+18}" font-size="11.5" font-weight="700" text-anchor="middle" fill="#14202b">{E(g)}</text>'
    lx = L
    for n in names:
        s += f'<rect x="{lx}" y="4" width="11" height="11" fill="{COL.get(n, "#777")}"/><text x="{lx+15}" y="14" font-size="11" fill="#3d4a56">{E(n)}</text>'
        lx += 18 + 7 * len(n) + 14
    return f'<svg viewBox="0 0 {W} {H}" width="100%">{s}</svg>'


def write_report(out_dir, s, eq, trades, ev, fwd, cov):
    st = s["stats"]
    LAB["top"] = f"Top {s.get('top_n', C.BACKTEST['top_n'])} by score"     # NEW v2.9.2: --top-n
    keys = ["signals", "top", "Strong Buy", "Strong Sell", "all", "index"]
    keys = [k for k in keys if k in eq.columns]
    chart_eq = line_chart(eq, keys, title="growth of 1", dash=("all",))
    dd = pd.DataFrame({k: eq[k] / eq[k].cummax() - 1 for k in ("signals", "index") if k in eq})
    chart_dd = line_chart(dd + 1, list(dd.columns), H=200, log=False, fmt=lambda v: f"{(v-1)*100:.0f}%", title="drawdown")
    COL["open positions"] = "#1f5fa8"
    pos = eq[["n_positions"]].rename(columns={"n_positions": "open positions"})
    chart_pos = line_chart(pos.astype(float).replace(0, np.nan), ["open positions"], H=150, log=False, fmt=lambda v: f"{v:.0f}", title="open signals")
    names = [("signals", "Signal portfolio"), ("signals_slots", "Signal portfolio, 1/N per slot (cash in empty slots)"), ("top", LAB["top"])] + [(r, r) for r in RATINGS] + [("all", LAB["all"]), ("index", s["benchmark_name"])]
    rows = ""
    for k, lab in names:
        x = st.get(k) or {}
        if not x:
            continue
        rows += (f'<tr{" class=hl" if k == "signals" else ""}><td><span class="dot" style="background:{COL.get(k)}"></span>{E(lab)}</td>'
                 f'<td>{pc(x.get("cagr"))}</td><td>{pc(x.get("total"), 0)}</td><td>{pc(x.get("vol"), 1, False)}</td>'
                 f'<td>{num(x.get("sharpe"))}</td><td>{num(x.get("sortino"))}</td><td>{pc(x.get("max_dd"), 1)}</td>'
                 f'<td>{num(x.get("beta"))}</td><td>{pc(x.get("alpha"))}</td><td>{pc(x.get("excess_cagr"))}</td><td>{num(x.get("info_ratio"))}</td></tr>')
    yr = s["yearly"]
    ys = sorted({y for v in yr.values() for y in v})
    yrows = "".join(f"<tr><td>{E(LAB.get(k, k))}</td>" + "".join(f"<td>{pc(yr[k].get(y))}</td>" for y in ys) + "</tr>"
                    for k in ["signals", "top", "Strong Buy", "Hold", "Strong Sell", "all", "index"] if k in yr)
    cagr_chart = bar_chart([r for r in RATINGS] + ["All", "Index"],
                           [st.get(r, {}).get("cagr") for r in RATINGS] + [st.get("all", {}).get("cagr"), st.get("index", {}).get("cagr")],
                           colors={**{r: COL[r] for r in RATINGS}, "All": COL["all"], "Index": COL["index"]})
    rs = [r for r in s["research"] if r.get("n_dates")]
    hz = [f"{r['h']} days" for r in rs]
    fwd_chart = grouped_bars(hz, {r: [x["by_rating"].get(r) for x in rs] for r in RATINGS}) if rs else ""
    ic_rows = "".join(f"<tr><td>{r['h']} trading days</td><td>{r['n_dates']}</td><td>{r['n_independent']}</td><td>{num(r['mean_ic'], 3)}</td>"
                      f"<td>{num(r['t_stat'])}</td><td>{pc(r['hit_rate'], 0, False)}</td><td>{pc(r['spread'])}</td>"
                      + "".join(f"<td>{num(r['factor_ic'].get(f), 3)}</td>" for f in C.FACTOR_NAMES) + "</tr>" for r in rs)
    ic_chart = ""
    if len(fwd):
        f63 = fwd[fwd["h"] == 63].set_index(pd.to_datetime(fwd[fwd["h"] == 63]["date"]))
        if len(f63) > 8:
            roll = f63["ic"].rolling(13, min_periods=4).mean()
            COL["mean IC"] = "#1f5fa8"
            ic_chart = line_chart(pd.DataFrame({"mean IC": roll + 1}), ["mean IC"], H=170, log=False,
                                  fmt=lambda v: f"{v-1:+.2f}", title="rolling IC")
    covc = ""
    if len(cov):
        cv = cov.set_index(pd.to_datetime(cov["date"]))
        cdf = pd.DataFrame({f: cv[f] / cv["n"].clip(lower=1) for f in C.FACTOR_NAMES})
        cdf["rated"] = cv["rated"] / cv["n"].clip(lower=1)
        cols = {"value": "#1f5fa8", "growth": "#59b37c", "profitability": "#6b4fb3", "momentum": "#c9a227", "revisions": "#e07b53", "rated": "#14202b"}
        COL.update(cols)
        covc = line_chart(cdf, list(cdf.columns), H=200, log=False, fmt=lambda v: f"{v*100:.0f}%", title="coverage")
    tr = trades.copy()
    for c in ("open_return", "excess_return"):
        tr[c] = pd.to_numeric(tr[c], errors="coerce")
    closed = tr[tr["closed"].notna()].sort_values("excess_return")
    def trow(r):
        return (f"<tr><td><b>{E(str(r['ticker']))}</b> <span class='sub'>{E(str(r['name']))[:28]}</span></td><td>{E(str(r['opened']))}</td>"
                f"<td>{E(str(r['closed'])) if isinstance(r['closed'], str) else 'open'}</td><td>{num(r['open_price'])} → {num(r['last_price'])}</td>"
                f"<td>{pc(r['open_return'])}</td><td>{pc(r['excess_return'])}</td><td class='sub'>{E(str(r.get('close_reason') if isinstance(r.get('close_reason'), str) else r.get('status', '')))}</td></tr>")
    th = "<tr><th>Stock</th><th>BUY</th><th>SELL</th><th>Price</th><th>Return</th><th>vs index</th><th>Closed because</th></tr>"
    best = "".join(trow(r) for _, r in closed.tail(10)[::-1].iterrows())
    worst = "".join(trow(r) for _, r in closed.head(10).iterrows())
    openp = "".join(trow(r) for _, r in tr[tr["closed"].isna()].sort_values("opened").iterrows())
    t = s["trades"]
    sig, idx = st.get("signals", {}), st.get("index", {})
    verdict = ("beat" if (sig.get("cagr") or -9) > (idx.get("cagr") or 9) else "trailed")
    notes = "".join(f"<li>{E(n)}</li>" for n in s["notes"])
    fund = ", ".join(f"{k}: {v}" for k, v in s["fundamentals"].items()) or "none"
    rules = "".join(f"<li>{E(x)}</li>" for x in s["rules"].get("buy", []) + s["rules"].get("sell", []))
    doc = f'''<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Backtest · {E(s["market"].upper())} · {E(s["start"])} → {E(s["end"])}</title><style>
body{{font:14px/1.55 Inter,Segoe UI,Arial,sans-serif;color:#14202b;margin:0;background:#f6f8fa}} main{{max-width:1080px;margin:0 auto;padding:18px}}
h1{{font-size:22px;margin:6px 0}} h2{{font-size:17px;margin:26px 0 8px}} .card{{background:#fff;border:1px solid #e3e8ee;border-radius:10px;padding:14px 16px;margin:12px 0}}
table{{border-collapse:collapse;width:100%;font-size:13px}} td,th{{padding:5px 7px;border-bottom:1px solid #eef1f4;text-align:right}} td:first-child,th:first-child{{text-align:left}}
th{{background:#f4f6f8;font-weight:700}} tr.hl td{{background:#eef4fb;font-weight:700}} .sub{{color:#5d6b78;font-size:12px}} .dot{{display:inline-block;width:10px;height:10px;border-radius:5px;margin-right:6px}}
.kpi{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}} .kpi div{{background:#fff;border:1px solid #e3e8ee;border-radius:10px;padding:10px 12px}}
.kpi b{{display:block;font-size:20px}} .warn{{background:#fff7e0;border-color:#f0d58a}} .wide{{overflow-x:auto}}
</style></head><body><main>
<h1>Backtest · {E(s["market"].upper())} · {E(s["start"])} → {E(s["end"])}{" · SYNTHETIC DATA" if s["offline"] else ""}</h1>
<p class="sub">quant-rating-engine v{E(s["version"])} · {s["n_stocks"]} stocks · {s["n_dates"]} {E(s["freq"])} rating dates · benchmark {E(s["benchmark_name"])} ·
costs {s["cost_bps"]} bp per buy and per sell · fundamentals: {E(fund)} · generated {E(s["generated"])} in {s["runtime_s"]} s</p>
<div class="kpi"><div>Signal portfolio CAGR<b>{pc(sig.get("cagr"))}</b><span class="sub">index {pc(idx.get("cagr"))}</span></div>
<div>vs index per year<b>{pc(sig.get("excess_cagr"))}</b><span class="sub">it {verdict} the index</span></div>
<div>Max drawdown<b>{pc(sig.get("max_dd"))}</b><span class="sub">index {pc(idx.get("max_dd"))}</span></div>
<div>Sharpe<b>{num(sig.get("sharpe"))}</b><span class="sub">index {num(idx.get("sharpe"))}</span></div>
<div>Closed trades<b>{t["closed"]}</b><span class="sub">{pc(t.get("beat_index"), 0, False)} beat the index · avg {pc(t.get("avg_excess"))}</span></div>
<div>Strong Buy − Strong Sell<b>{pc((st.get("Strong Buy", {}).get("cagr") or 0) - (st.get("Strong Sell", {}).get("cagr") or 0))}</b><span class="sub">CAGR gap of the baskets</span></div></div>
<div class="card"><h2>Growth of 1 (log scale)</h2>{chart_eq}
<p class="sub">Signal portfolio: equal weight in the open BUY signals, bought and sold at the close of the signal date, cash (0%) when there are none. Rating baskets: every stock with that rating, equal weight, re-formed on each rating date. Total returns (dividends included); no taxes.</p></div>
<div class="card"><h2>Drawdown</h2>{chart_dd}<h2>Open signals</h2>{chart_pos}</div>
<div class="card wide"><h2>Performance</h2><table><tr><th></th><th>CAGR</th><th>Total</th><th>Vol</th><th>Sharpe</th><th>Sortino</th><th>Max DD</th><th>Beta</th><th>Alpha</th><th>vs index / yr</th><th>Info ratio</th></tr>{rows}</table>
<p class="sub">Sharpe and Sortino use a 0% risk-free rate. Alpha = annualised return not explained by beta × index. Information ratio = excess return / tracking error.</p></div>
<div class="card"><h2>Did better ratings do better? CAGR by rating basket</h2>{cagr_chart}</div>
<div class="card"><h2>Average excess return after a rating, by horizon</h2>{fwd_chart}
<div class="wide"><table><tr><th>Horizon</th><th>Dates</th><th>Independent</th><th>Mean rank IC</th><th>t-stat</th><th>IC &gt; 0</th><th>Top − bottom quintile</th>{"".join(f"<th>IC {f[:5]}</th>" for f in C.FACTOR_NAMES)}</tr>{ic_rows}</table></div>
<p class="sub">Rank IC = Spearman correlation of each date's scores with the next h trading days' returns minus the index. The t-stat uses non-overlapping dates only.</p>
{"<h2>Rolling 63-day rank IC (13 dates)</h2>" + ic_chart if ic_chart else ""}</div>
<div class="card wide"><h2>Calendar years</h2><table><tr><th></th>{"".join(f"<th>{y}</th>" for y in ys)}</tr>{yrows}</table></div>
<div class="card"><h2>Signals</h2><p>{t["n_buy_events"]} BUY of the day ({t["n_repeat_buys"]} repeats of a held stock) · {t["n_sell_events"]} SELL ·
{t["closed"]} closed positions: {pc(t.get("win_rate"), 0, False)} gained, {pc(t.get("beat_index"), 0, False)} beat the index, average return {pc(t.get("avg_return"))}, average {num(t.get("avg_days"), 0)} days held · {t["open"]} still open · {num(t.get("avg_positions"), 1)} positions on average.</p>
<h2>Best closed trades vs the index</h2><div class="wide"><table>{th}{best}</table></div>
<h2>Worst closed trades vs the index</h2><div class="wide"><table>{th}{worst}</table></div>
<h2>Open at the end</h2><div class="wide"><table>{th}{openp}</table></div></div>
<div class="card"><h2>Data coverage over time</h2>{covc}<p class="sub">Share of stocks with each factor graded on each date, and with a quant score (≥ 3 factors).</p></div>
<div class="card"><h2>Rules used (unchanged live rules)</h2><ul>{rules}</ul></div>
<div class="card warn"><h2>Read this before trusting the numbers</h2><ul>{notes}
<li>Same factors, weights, percentiles, caps, hysteresis and BUY/SELL rules as the live model, but some metrics are point-in-time stand-ins: trailing P/E for forward P/E, reported growth for consensus growth, and the last 90 days' change in reported earnings and revenue (plus EPS surprises when available) for analyst revisions. Analyst-count eligibility is not applied.</li>
<li>Fundamentals are used from the day after their SEC filing date (or a fixed reporting lag for yfinance statements). Prices are Yahoo's adjusted closes; trades fill at the signal day's close; costs are a flat {s["cost_bps"]} bp.</li>
<li>Five years is one market cycle: regime-dependent factor returns can look very different in another five years. Past results do not predict future results. Educational project, not investment advice.</li></ul></div>
</main></body></html>'''
    with open(os.path.join(out_dir, "report.html"), "w") as f:
        f.write(doc)
    return os.path.join(out_dir, "report.html")
