"""NEW (v2.3): quant-rating history.

The nightly job saves one CSV per trading date:
    history/<market>/<YYYY-MM-DD>.csv        stocks   (us, in)
    history/<market>_etf/<YYYY-MM-DD>.csv    ETFs     (us_etf, in_etf)
with columns ticker, quant_score, quant_rating and one <factor>_grade column per factor.

This module reads those files to answer:
  * how did one ticker's rating, score and grades change over time?   ticker_history()
  * which tickers were upgraded or downgraded in a period?           rating_changes()
  * how many Strong Buys / Buys / ... were there on each date?       rating_summary()
It is used by `python -m quantrating history` and by the website (per-ticker history files).
"""
import glob
import json
import math
import os

import pandas as pd

from . import config as C

RATING_RANK = {"Strong Sell": 1, "Sell": 2, "Hold": 3, "Buy": 4, "Strong Buy": 5}


def default_root():
    from .engine import HISTORY_ROOT
    return HISTORY_ROOT


def factor_names(etf=False):
    return C.ETF_FACTOR_NAMES if etf else C.FACTOR_NAMES


def history_key(market, etf=False):
    return market + ("_etf" if etf else "")


def available_dates(market, etf=False, history_root=None):
    d = os.path.join(history_root or default_root(), history_key(market, etf))
    return sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(d, "*.csv")))


def _window(dates, days=None, since=None, until=None):
    if until:
        dates = [d for d in dates if d <= until]
    if since:
        dates = [d for d in dates if d >= since]
    elif days and dates:
        start = (pd.Timestamp(dates[-1]) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
        dates = [d for d in dates if d >= start]
    return dates


def load_history(market, etf=False, days=None, since=None, until=None, history_root=None):
    """Long table: date, ticker, quant_score, quant_rating, <factor>_grade ..."""
    root = history_root or default_root()
    dates = _window(available_dates(market, etf, root), days, since, until)
    frames = []
    for d in dates:
        df = pd.read_csv(os.path.join(root, history_key(market, etf), f"{d}.csv"))
        df = df.rename(columns={df.columns[0]: "ticker"})
        df.insert(0, "date", d)
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=["date", "ticker", "quant_score", "quant_rating"])
    return pd.concat(frames, ignore_index=True)


def detect(ticker, history_root=None):
    """(market, etf) for a ticker: market from the suffix, ETF if it is in the ETF history/list."""
    market = C.market_of(ticker)
    t = C.normalize_ticker(ticker, market)
    from .data import load_etf_universe
    is_etf = t in load_etf_universe(market).index
    if not is_etf:
        dates = available_dates(market, True, history_root)
        if dates:
            last = pd.read_csv(os.path.join(history_root or default_root(), history_key(market, True),
                                            f"{dates[-1]}.csv"), index_col=0)
            is_etf = t in last.index
    return market, is_etf, t


def _event(prev, cur):
    if prev is None or (isinstance(prev, float) and math.isnan(prev)):
        return "First rating"
    a, b = RATING_RANK.get(prev), RATING_RANK.get(cur)
    if a is None or b is None or a == b:
        return "" if prev == cur else f"{prev} -> {cur}"
    return "Upgrade" if b > a else "Downgrade"


def ticker_history(ticker, days=None, since=None, until=None, history_root=None,
                   market=None, etf=None):
    """One row per date for one ticker, with changes vs. the previous available date.

    Columns: quant_score, score_change, quant_rating, event, <factor>_grade ...,
             changed_grades (e.g. "momentum B->A-; revisions C->C+").
    """
    m, e, t = detect(ticker, history_root)
    market = market or m
    etf = e if etf is None else etf
    long = load_history(market, etf, days, since, until, history_root)
    rows = long[long["ticker"] == t].copy()
    if rows.empty:
        return rows, market, etf, t
    rows = rows.set_index("date").drop(columns=["ticker"])
    gcols = [f + "_grade" for f in factor_names(etf) if f + "_grade" in rows.columns]
    rows["score_change"] = rows["quant_score"].diff().round(2)
    events, changed = [], []
    prev = None
    for d, r in rows.iterrows():
        events.append(_event(None if prev is None else prev["quant_rating"], r["quant_rating"]))
        if prev is None:
            changed.append("")
        else:
            diffs = [f"{g[:-6]} {prev[g]}->{r[g]}" for g in gcols if str(prev[g]) != str(r[g])]
            changed.append("; ".join(diffs))
        prev = r
    rows["event"] = events
    rows["changed_grades"] = changed
    cols = ["quant_score", "score_change", "quant_rating", "event"] + gcols + ["changed_grades"]
    return rows[cols], market, etf, t


def rating_changes(market, etf=False, days=7, since=None, until=None, history_root=None):
    """Every rating change between consecutive dates in the window (one row per change)."""
    long = load_history(market, etf, days, since, until, history_root)
    if long.empty:
        return long
    long = long.sort_values(["ticker", "date"])
    long["prev_rating"] = long.groupby("ticker")["quant_rating"].shift()
    long["prev_score"] = long.groupby("ticker")["quant_score"].shift()
    long["prev_date"] = long.groupby("ticker")["date"].shift()
    ch = long[long["prev_rating"].notna() & (long["prev_rating"] != long["quant_rating"])].copy()
    ch["event"] = [_event(a, b) for a, b in zip(ch["prev_rating"], ch["quant_rating"])]
    out = ch[["date", "ticker", "event", "prev_rating", "quant_rating", "prev_score", "quant_score", "prev_date"]]
    return out.sort_values(["date", "event", "ticker"], ascending=[False, True, True]).reset_index(drop=True)


def rating_summary(market, etf=False, days=None, since=None, until=None, history_root=None):
    """Count of each rating per date (rows = dates)."""
    long = load_history(market, etf, days, since, until, history_root)
    if long.empty:
        return long
    tab = long.pivot_table(index="date", columns="quant_rating", values="ticker", aggfunc="count", fill_value=0)
    order = [r for r in C.RATINGS + ["Not Rated"] if r in tab.columns]
    tab = tab[order]
    tab["avg_score"] = long.groupby("date")["quant_score"].mean().round(2)
    return tab


# ---------------------------------------------------------------------------
# Website: one small JS file per ticker with its full history
# ---------------------------------------------------------------------------
def write_site_history(market, etf, out_dir, days=365, history_root=None):
    """Write <out_dir>/<market>[_etf]/<TICKER>.js with dates, scores, ratings and grades.
    Returns the number of files written."""
    from .charts import safe_name
    long = load_history(market, etf, days=days, history_root=history_root)
    if long.empty:
        return 0
    dates = sorted(long["date"].unique())
    pos = {d: i for i, d in enumerate(dates)}
    gcols = [f + "_grade" for f in factor_names(etf) if f + "_grade" in long.columns]
    od = os.path.join(out_dir, history_key(market, etf))
    os.makedirs(od, exist_ok=True)
    n = 0
    for t, g in long.groupby("ticker"):
        sc, rt, gr = [None] * len(dates), [None] * len(dates), [None] * len(dates)
        for _, r in g.iterrows():
            i = pos[r["date"]]
            s = r["quant_score"]
            sc[i] = None if pd.isna(s) else round(float(s), 2)
            rt[i] = r["quant_rating"] if isinstance(r["quant_rating"], str) else "Not Rated"
            gr[i] = ",".join(str(r[c]) if isinstance(r[c], str) else "NA" for c in gcols)
        payload = {"t": t, "dates": dates, "sc": sc, "r": rt, "g": gr,
                   "factors": [c[:-6] for c in gcols]}
        with open(os.path.join(od, safe_name(t) + ".js"), "w") as f:
            f.write("window.QR_HIST=window.QR_HIST||{};window.QR_HIST[%s]=" % json.dumps(history_key(market, etf) + ":" + t))
            json.dump(payload, f, separators=(",", ":"))
            f.write(";\n")
        n += 1
    return n
