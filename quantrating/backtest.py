"""NEW v2.9: 5-year backtest of the quant rating and the buy / sell signals.

Replays the live model on past data, date by date, with nothing from the future:

  1. prices        yfinance daily prices from ~7 years ago (5-year test + 2.2 years of lookback):
                   adjusted closes for returns and momentum, split-adjusted closes undone with the
                   split history for market caps and valuation
  2. fundamentals  point-in-time (pit.py): SEC filings with their filing dates (US), else yfinance
                   statements with a fixed reporting lag
  3. each date     a metric table (config.BT_FACTORS) -> the unchanged scoring.score_universe ->
                   hysteresis -> recommend.step (the unchanged BUY of the day / SELL rules)
  4. evaluation    daily equity curves: the signal portfolio (equal weight, costs), the top 20 by
                   score, each rating basket and the index; forward returns, rank IC and returns by
                   rating at 1, 3, 6 and 12 months; trade statistics

`python -m quantrating backtest --market us --years 5` writes backtest/<m>/ (summary.json,
equity.csv, trades.csv, signals.csv, forward.csv, report.html). Educational project, not advice.
"""
import json
import math
import os
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import __version__
from . import config as C
from . import pit as P
from . import recommend as RC
from . import research as RS
from .data import load_universe, log
from .scoring import apply_hysteresis, score_universe
from .volatility import REGIMES

RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]
BT_ROOT = os.path.join(C.ROOT, "backtest")


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def load_prices_bt(tickers, start, end, cache_dir, max_age_days=1, chunk=80):
    """{'adj', 'close', 'splits'}: DataFrames (dates x tickers) from yf.download (cached)."""
    from .data import yf_module          # CHANGED v2.9.1: writable cache
    yf = yf_module()
    os.makedirs(cache_dir, exist_ok=True)
    import zlib
    key = f"prices_{len(tickers)}_{zlib.crc32(','.join(sorted(tickers)).encode()) % 10**8}_{start}_{end}.pkl"
    p = os.path.join(cache_dir, key)
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
        cached = pd.read_pickle(p)
        if cached["adj"].shape[1] >= 0.9 * len(tickers):     # CHANGED v2.9.1: ignore a broken cache file
            return cached
        log("  prices: cached download is incomplete - downloading again")
    adj, close, spl = {}, {}, {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        df = None
        for attempt in range(3):
            try:
                df = yf.download(part, start=start, end=end, auto_adjust=False, actions=True,
                                 progress=False, group_by="ticker", threads=True)
                break
            except Exception as e:  # noqa: BLE001
                log(f"  prices {i}: {e}; retrying")
                time.sleep(15 * (attempt + 1))
        if df is None:
            continue
        for t in part:
            try:
                d = df[t] if isinstance(df.columns, pd.MultiIndex) else df
            except KeyError:
                continue
            if "Adj Close" not in d or d["Adj Close"].dropna().empty:
                continue
            adj[t], close[t] = d["Adj Close"], d["Close"]
            spl[t] = d["Stock Splits"] if "Stock Splits" in d else pd.Series(0.0, index=d.index)
        log(f"  prices {min(i + chunk, len(tickers))}/{len(tickers)}")
    out = {k: pd.DataFrame(v).sort_index() for k, v in (("adj", adj), ("close", close), ("splits", spl))}
    for k in out:
        if len(out[k]):
            out[k].index = pd.to_datetime(out[k].index).tz_localize(None)
    got = len(adj) / max(1, len(tickers))
    if got >= 0.9:                                  # CHANGED v2.9.1: never cache a broken download
        pd.to_pickle(out, p)
    else:
        log(f"  prices: only {len(adj)}/{len(tickers)} tickers downloaded - not cached")
    return out


YAHOO_HELP = ("Yahoo downloads failed for almost every ticker. If the errors say 'unable to open database "
              "file', yfinance cannot write its SQLite cache (default ~/.cache/py-yfinance: read-only, full or "
              "on a network drive). v2.9.1 uses .cache/yfinance or the temp folder automatically; you can also "
              "set QR_YF_CACHE=/a/local/writable/folder (or XDG_CACHE_HOME) and run again. Otherwise Yahoo may "
              "be rate-limiting you: wait 15-30 minutes.")


def raw_close(close, splits):
    """Undo split adjustment: price as quoted that day = split-adjusted close x the product of all
    later split ratios (so it matches the share count filed at the time)."""
    r = splits.reindex_like(close).fillna(0.0).replace(0.0, 1.0)
    later = r.iloc[::-1].cumprod().iloc[::-1].shift(-1).fillna(1.0)
    return close * later


def load_surprises(tickers, market, cache_dir, max_age_days=7, limit=28, workers=3):
    """{ticker: [{date, est, act, surprise_pct}]} from Yahoo's earnings calendar (cached).
    CHANGED v2.9.1: failures are not cached, are summarised instead of logged one by one, and
    the step stops early (the backtest then runs without surprise metrics) when the first 25
    requests all fail."""
    import gzip
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from .data import yf_module
    from .earnings import rows_from_earnings_dates
    yf = yf_module()
    d = os.path.join(cache_dir, "surprises")
    os.makedirs(d, exist_ok=True)
    lock = threading.Lock()
    st = {"ok": 0, "fail": 0, "errors": {}, "stop": False}

    def one(t):
        p = os.path.join(d, f"{t}.json.gz")
        if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
            with gzip.open(p, "rt") as f:
                return t, json.load(f)
        if st["stop"]:
            return t, None
        try:
            df = yf.Ticker(t).get_earnings_dates(limit=limit)
            rows = []
            if df is not None and len(df):
                rows = [{"date": r["date"], "est": r.get("est"), "act": r.get("act"), "s": r.get("surprise_pct")}
                        for r in rows_from_earnings_dates(df, market)]
        except Exception as e:  # noqa: BLE001
            with lock:
                st["fail"] += 1
                msg = str(e)[:80]
                st["errors"][msg] = st["errors"].get(msg, 0) + 1
                if st["ok"] == 0 and st["fail"] >= 25:
                    st["stop"] = True
            return t, None
        with lock:
            st["ok"] += 1
        with gzip.open(p, "wt") as f:
            json.dump(rows, f)
        time.sleep(0.3)
        return t, rows

    out = {}
    with ThreadPoolExecutor(workers) as ex:
        for t, rows in ex.map(one, tickers):
            if rows is not None:
                out[t] = rows
    if st["fail"]:
        top = sorted(st["errors"].items(), key=lambda x: -x[1])[:2]
        log(f"  EPS surprise history: {st['fail']} requests failed ("
            + "; ".join(f"{n}x {m}" for m, n in top) + ")"
            + (" - stopped early; the backtest runs without surprise metrics" if st["stop"] else ""))
    log(f"  EPS surprise history: {sum(1 for v in out.values() if v)}/{len(tickers)} tickers")
    return out


def load_membership(market):
    """Optional universes/<m>_membership.csv (date, tickers separated by ';') -> sorted list of
    (date, set). Without it the current constituents are used (survivorship bias)."""
    p = os.path.join(C.ROOT, "universes", f"{market}_membership.csv")
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p)
    return sorted((pd.Timestamp(r["date"]), set(str(r["tickers"]).split(";"))) for _, r in df.iterrows())


def members_on(mem, d):
    if not mem:
        return None
    cur = None
    for dt, s in mem:
        if dt <= d:
            cur = s
        else:
            break
    return cur


# ---------------------------------------------------------------------------
# synthetic market (offline / tests): fundamentals that carry a small, known premium
# ---------------------------------------------------------------------------
def synthetic_market(tickers, bench, start, end, seed=11, premium=0.10):
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start, end)
    n = len(tickers)
    quality = rng.random(n)
    growth = rng.normal(0.08, 0.06, n)
    beta = rng.uniform(0.7, 1.3, n)
    mkt = rng.normal(0.00035, 0.010, len(days))
    alpha = premium * (quality - 0.5) / 252 + 0.4 * (growth - 0.08) / 252
    idio = rng.normal(0, 1, (len(days), n)) * rng.uniform(0.010, 0.022, n)
    lr = mkt[:, None] * beta + alpha + idio
    adj = pd.DataFrame(50 * np.exp(np.cumsum(lr, axis=0)), index=days, columns=tickers)
    splits = pd.DataFrame(0.0, index=days, columns=tickers)
    if n > 2:
        splits.iloc[len(days) // 2, 1] = 4.0                   # one 4-for-1 split, to test raw prices
    close = adj / raw_close(pd.DataFrame(1.0, index=days, columns=tickers), splits)
    b = pd.Series(100 * np.exp(np.cumsum(mkt)), index=days, name=bench)
    adj[bench] = b
    close[bench] = b
    splits[bench] = 0.0
    facts = {t: P.synthetic_facts(t, start, end, float(quality[i]), float(growth[i]), seed) for i, t in enumerate(tickers)}
    return {"adj": adj, "close": close, "splits": splits}, facts, dict(zip(tickers, quality))


# ---------------------------------------------------------------------------
# metric matrices
# ---------------------------------------------------------------------------
def rebalance_dates(index, start, end, freq):
    idx = index[(index >= pd.Timestamp(start)) & (index <= pd.Timestamp(end))]
    if freq == "daily":
        return idx
    s = pd.Series(idx, index=idx)
    key = idx.to_period("W-FRI") if freq == "weekly" else idx.to_period("M")
    return pd.DatetimeIndex(s.groupby(key).max().values)


def price_matrices(adj, bench, dates):
    """Momentum, volatility and Bollinger metrics on the rebalance dates (same definitions as the
    nightly metrics.price_metrics / volatility.close_vol_metrics)."""
    A = adj.drop(columns=[bench], errors="ignore")
    A = A.where(A > 0).ffill(limit=5)
    B = adj[bench].ffill()
    out = {}
    for name, d, skip in [("ret_1m", 21, 0), ("ret_3m", 63, 0), ("ret_6m", 126, 0), ("ret_9m", 189, 0),
                          ("ret_12m", 252, 0), ("ret_12m_ex1m", 252, 21)]:
        r = A.shift(skip) / A.shift(d) - 1
        rb = B.shift(skip) / B.shift(d) - 1
        out[name] = r.sub(rb, axis=0).reindex(dates)
    for n in (50, 200):
        out[f"px_vs_sma{n}"] = (A / A.rolling(n).mean() - 1).reindex(dates)
    lr = np.log(A).diff()
    out["vol_1y"] = (lr.rolling(C.TD, min_periods=200).std() * math.sqrt(C.TD)).reindex(dates)
    hv20 = lr.rolling(20).std() * math.sqrt(C.TD)
    out["hv_20d"] = hv20.reindex(dates)
    pos = A.index.get_indexer(dates)
    H = hv20.values
    pct = np.full((len(dates), A.shape[1]), np.nan)
    for k, i in enumerate(pos):
        w = H[max(0, i - 503):i + 1]
        last = w[-1]
        prior = w[:-1]
        nobs = np.sum(~np.isnan(w), axis=0)
        with np.errstate(invalid="ignore"):
            below = np.nansum(prior < last, axis=0) / np.maximum(1, np.sum(~np.isnan(prior), axis=0)) * 100
        pct[k] = np.where((nobs >= 120) & ~np.isnan(last), below, np.nan)
    out["hv20_pct"] = pd.DataFrame(pct, index=dates, columns=A.columns)
    # Bollinger (display / research only)
    mid, sd = A.rolling(C.BOLLINGER["n"]).mean(), A.rolling(C.BOLLINGER["n"]).std(ddof=0)
    up, lo = mid + C.BOLLINGER["k"] * sd, mid - C.BOLLINGER["k"] * sd
    rng_ = (up - lo).where(lambda x: x > 0)
    pb = ((A - lo) / rng_)
    width = rng_ / mid
    wp = width.rolling(C.BOLLINGER["lookback"], min_periods=20).rank(pct=True) * 100
    out["bb_pct_b"], out["bb_width"], out["bb_width_pct"] = pb.reindex(dates), width.reindex(dates), wp.reindex(dates)
    return out, A, B


def _regime(p):
    if p != p:
        return ""
    for cut, name in REGIMES:
        if p < cut:
            return name
    return "Extreme"


def _bb_state(pb, wp):
    if pb != pb:
        return ""
    if pb > 1:
        return "Above upper"
    if pb < 0:
        return "Below lower"
    if wp == wp and wp <= C.BOLLINGER["squeeze_pct"]:
        return "Squeeze"
    return "Inside"


def fundamental_matrices(timelines, dates, raw_px, fallback_shares):
    """Value / growth / profitability / revisions-proxy metric matrices on the rebalance dates."""
    f = lambda name: P.asof_matrix(timelines, name, dates).reindex(columns=raw_px.columns)
    prev = dates - pd.Timedelta(days=91)
    fp = lambda name: P.asof_matrix(timelines, name, prev).reindex(columns=raw_px.columns).set_axis(dates)
    rev, gp, op, ni, da = f("rev_ttm"), f("gp_ttm"), f("op_ttm"), f("ni_ttm"), f("da_ttm")
    ocf, capex = f("ocf_ttm"), f("capex_ttm")
    eq, eq1, assets = f("eq"), f("eq_1y"), f("assets")
    debt, cash, shares = f("debt").fillna(0.0), f("cash").fillna(0.0), f("shares")
    used_fallback = shares.isna() & raw_px.notna()
    if fallback_shares is not None:
        shares = shares.fillna(pd.DataFrame({t: fallback_shares.get(t, np.nan) for t in raw_px.columns}, index=dates))
    mcap = raw_px * shares
    ebitda = op + da.fillna(0.0)
    fcf = ocf - capex.fillna(0.0)
    div = lambda a, b: a / b.where(b != 0)
    pos = lambda x: x.where(x > 0)
    m = {"market_cap": mcap}
    m["pe_ttm"] = div(mcap, ni)
    m["ev_ebitda"] = div(mcap + debt - cash, ebitda)
    m["ev_sales"] = div(mcap + debt - cash, pos(rev))
    m["ps_ttm"] = div(mcap, pos(rev))
    m["pb"] = div(mcap, pos(eq))
    m["p_fcf"] = div(mcap, fcf)
    g = lambda a, b: (a - b) / b.abs().where(b != 0)
    m["rev_growth_yoy"] = div(rev, pos(f("rev_ttm1y"))) - 1
    m["eps_growth_yoy"] = g(ni, f("ni_ttm1y"))
    m["rev_cagr_3y"] = (div(pos(rev), pos(f("rev_ttm3y")))) ** (1 / 3) - 1
    m["ebitda_growth_yoy"] = g(ebitda, f("op_ttm1y") + f("da_ttm1y").fillna(0.0))
    eg = m["eps_growth_yoy"] * 100
    m["peg"] = div(m["pe_ttm"].where(m["pe_ttm"] > 0), eg.where(eg > 0))
    m["gross_margin"] = div(gp, pos(rev)).where(lambda x: x != 0)
    m["ebitda_margin"] = div(ebitda, pos(rev)).where(lambda x: x != 0)
    m["op_margin"] = div(op, pos(rev))
    m["net_margin"] = div(ni, pos(rev))
    avg_eq = ((eq + eq1) / 2).fillna(eq)
    m["roe"] = div(ni, pos(avg_eq))
    m["roa"] = div(ni, pos(assets))
    m["fcf_margin"] = div(fcf, pos(rev))
    m["ni_chg_90d"] = g(ni, fp("ni_ttm"))
    m["rev_chg_90d"] = div(rev, pos(fp("rev_ttm"))) - 1
    return m, used_fallback


def surprise_matrices(surprises, dates, cols):
    last = pd.DataFrame(np.nan, index=dates, columns=cols)
    avg4, beats, dte = last.copy(), last.copy(), last.copy()
    for t, rows in (surprises or {}).items():
        if t not in cols or not rows:
            continue
        rs = sorted((pd.Timestamp(r["date"]), r) for r in rows if r.get("date"))
        ds = [d for d, _ in rs]
        for k, d in enumerate(dates):
            i = np.searchsorted(ds, d, side="left")          # reports strictly before d
            past = [r for _, r in rs[:i] if r.get("s") is not None and r["s"] == r["s"]]
            if past:
                last.iat[k, cols.get_loc(t)] = past[-1]["s"]
                last4 = past[-4:]
                avg4.iat[k, cols.get_loc(t)] = float(np.mean([r["s"] for r in last4]))
                beats.iat[k, cols.get_loc(t)] = float(sum(1 for r in last4 if (r.get("act") or 0) > (r.get("est") or 0)))
            if i < len(ds):
                dte.iat[k, cols.get_loc(t)] = (ds[i] - d).days
    return {"eps_surprise_last": last, "eps_surprise_avg4": avg4, "beat_count_4q": beats}, dte


def metric_table(k, d, pm, fm, sm, dte, info, raw_px, members=None):
    """The metric table of one date (rows = stocks with a price)."""
    cols = raw_px.columns
    px = raw_px.loc[d]
    keep = px.notna() & pm["ret_1m"].loc[d].reindex(cols).notna()
    if members is not None:
        keep &= cols.isin(list(members))
    tick = cols[keep.values]
    mt = pd.DataFrame(index=tick)
    for name, M in list(pm.items()) + list(fm.items()) + list(sm.items()):
        mt[name] = M.loc[d].reindex(tick).values
    mt["name"] = [info.get(t, {}).get("name", t) for t in tick]
    mt["sector"] = [info.get(t, {}).get("sector", "Unknown") for t in tick]
    mt["industry"] = [info.get(t, {}).get("industry", "") for t in tick]
    mt["indices"] = [info.get(t, {}).get("indices", "") for t in tick]
    mt["quote_type"] = "EQUITY"
    mt["currency"] = info.get("_currency", "")
    mt["n_analysts"] = np.nan
    mt["vol_regime"] = [_regime(v) for v in mt["hv20_pct"]]
    mt["bb_state"] = [_bb_state(a, b) for a, b in zip(mt["bb_pct_b"], mt["bb_width_pct"])]
    mt["days_to_earnings"] = dte.loc[d].reindex(tick).values
    mt.index.name = "ticker"
    return mt


# ---------------------------------------------------------------------------
# evaluation
# ---------------------------------------------------------------------------
def series_stats(r, bench_r=None):
    """Daily returns -> total, CAGR, vol, Sharpe (rf 0), Sortino, max drawdown, beta / alpha."""
    r = r.dropna()
    if len(r) < 5:
        return {}
    eq = (1 + r).cumprod()
    yrs = len(r) / C.TD
    cagr = eq.iloc[-1] ** (1 / yrs) - 1 if eq.iloc[-1] > 0 else float("nan")
    vol = r.std() * math.sqrt(C.TD)
    dn = r[r < 0].std() * math.sqrt(C.TD)
    dd = (eq / eq.cummax() - 1).min()
    out = {"total": float(eq.iloc[-1] - 1), "cagr": float(cagr), "vol": float(vol),
           "sharpe": float(r.mean() / r.std() * math.sqrt(C.TD)) if r.std() > 0 else float("nan"),
           "sortino": float(r.mean() * C.TD / dn) if dn and dn > 0 else float("nan"),
           "max_dd": float(dd), "days": int(len(r))}
    if bench_r is not None:
        b = bench_r.reindex(r.index).fillna(0.0)
        if b.var() > 0:
            beta = float(np.cov(r, b)[0, 1] / b.var())
            out["beta"] = beta
            out["alpha"] = float((r.mean() - beta * b.mean()) * C.TD)
            out["excess_cagr"] = float(cagr - series_stats(b)["cagr"])
            act = r - b
            out["info_ratio"] = float(act.mean() / act.std() * math.sqrt(C.TD)) if act.std() > 0 else float("nan")
    return out


def yearly(r):
    r = r.dropna()
    return {str(y): float((1 + g).prod() - 1) for y, g in r.groupby(r.index.year)}


def signal_portfolio(led, A, start, end, cost_bps, slots=None):
    """Equal-weight daily portfolio of the open BUY signals: entry at the close of the BUY day,
    exit at the close of the SELL day, cost_bps per buy and per sell. Cash (0%) when empty.

    NEW v2.10: slots=N gives each position 1/N of the capital, with the unused slots in cash (0%),
    as a real account would be while the list fills or after a SELL."""
    days = A.index[(A.index > pd.Timestamp(start)) & (A.index <= pd.Timestamp(end))]
    R = A.pct_change().reindex(days)
    cost = cost_bps / 1e4
    num = pd.Series(0.0, index=days)
    cnt = pd.Series(0.0, index=days)
    for _, p in led.iterrows():
        t = p["ticker"]
        if t not in R.columns:
            continue
        o = pd.Timestamp(p["opened"])
        c = pd.Timestamp(p["closed"]) if isinstance(p["closed"], str) and p["closed"] else None
        mask = (days > o) & ((days <= c) if c is not None else True)
        if not mask.any():
            continue
        rr = R[t][mask].fillna(0.0).copy()
        rr.iloc[0] -= cost                                    # the buy
        if c is not None and c <= days[-1]:
            rr.iloc[-1] -= cost                               # the sell
        num[rr.index] += rr.values
        cnt[rr.index] += 1
    if slots:
        port = num / np.maximum(cnt, float(slots))
    else:
        port = (num / cnt.replace(0, np.nan)).fillna(0.0)
    return port, cnt


def basket_returns(frames, A, dates, end, select, cost_bps=0.0, turnover_out=None):
    """Equal-weight basket chosen on each rebalance date by select(frame) and held to the next.

    NEW v2.9.2: cost_bps > 0 charges the cost on the names that change at each rebalance
    (a replaced name = one sell + one buy; the first basket = buys only). turnover_out, if a list,
    receives the share of the basket replaced at every rebalance after the first."""
    days = A.index[(A.index > dates[0]) & (A.index <= pd.Timestamp(end))]
    R = A.pct_change()
    out = pd.Series(np.nan, index=days)
    cost = float(cost_bps or 0) / 1e4
    prev = None
    for d0, d1 in zip(dates, list(dates[1:]) + [pd.Timestamp(end) + pd.Timedelta(days=1)]):
        names = select(frames[d0])
        win = days[(days > d0) & (days <= d1)]
        if not len(win):
            continue
        names = [t for t in names if t in R.columns]
        out[win] = R.loc[win, names].mean(axis=1).fillna(0.0).values if names else 0.0
        if names:
            if prev is None:
                turn, c = 1.0, cost
            else:
                turn = len(set(names) - prev) / len(names)
                c = 2 * cost * turn
                if turnover_out is not None:
                    turnover_out.append(turn)
            out[win[0]] -= c
            prev = set(names)
    return out


def forward_rows(frames, A, B, dates, h):
    """Exact h-trading-day forward excess returns for the research statistics."""
    rows = []
    idx = A.index
    for d in dates:
        i = idx.get_loc(d)
        if i + h >= len(idx):
            break
        e = idx[i + h]
        fr = frames[d]
        r = (A.iloc[i + h] / A.iloc[i] - 1).reindex(fr.index)
        rb = B.iloc[i + h] / B.iloc[i] - 1
        ex = (r - rb).dropna()
        if len(ex) >= C.RESEARCH["min_stocks"]:
            rows.append((d.strftime("%Y-%m-%d"), e.strftime("%Y-%m-%d"), fr, ex, "index"))
    return rows


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------
def run_backtest(market="us", years=None, start=None, end=None, freq=None, offline=False, limit=None,
                 cost_bps=None, surprises=None, use_sec=True, out_dir=None, cache_dir=None,
                 max_age_days=None, rules=None, save_history=True, progress=True, synthetic_premium=0.10,
                 rule_overrides=None, top_n=None, weights=None, price_max_age_days=1):
    B_ = C.BACKTEST
    top_n = int(top_n or B_["top_n"])                         # NEW v2.9.2
    years = years or B_["years"]
    freq = freq or B_["freq"]
    cost_bps = B_["cost_bps"] if cost_bps is None else cost_bps
    surprises = B_["surprises"] if surprises is None else surprises
    max_age_days = B_["max_age_days"] if max_age_days is None else max_age_days
    mk = C.MARKETS[market]
    bench = mk["benchmark"]
    end = pd.Timestamp(end or (datetime.now().date() - timedelta(days=1)))
    start = pd.Timestamp(start or (end - pd.Timedelta(days=round(365.25 * float(years)))))
    fetch_start = (start - pd.DateOffset(days=int(365.25 * B_["lookback_years"]))).date()
    out_dir = out_dir or os.path.join(BT_ROOT, market)
    cache_dir = cache_dir or os.path.join(C.CACHE_DIR, "backtest")
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()
    notes = []

    uni = load_universe(market)
    tickers = list(uni.index)[:limit] if limit else list(uni.index)
    info = {t: {"name": uni.at[t, "name"] if "name" in uni.columns else t,
                "sector": uni.at[t, "sector"] if "sector" in uni.columns else "Unknown",
                "indices": uni.at[t, "indices"] if "indices" in uni.columns else ""} for t in tickers}
    info["_currency"] = mk.get("currency", "")
    lr = os.path.join(os.path.join(C.ROOT, "outputs"), market, "latest_ratings.csv")
    fallback_shares = {}
    if os.path.exists(lr):                                    # industry labels + today's share count
        cur = pd.read_csv(lr, index_col=0)
        for t in tickers:
            if t in cur.index:
                if isinstance(cur.at[t, "industry"], str):
                    info[t]["industry"] = cur.at[t, "industry"]
                if cur.at[t, "price"] and cur.at[t, "market_cap"] == cur.at[t, "market_cap"]:
                    fallback_shares[t] = float(cur.at[t, "market_cap"]) / float(cur.at[t, "price"])

    log(f"[backtest:{market}] {len(tickers)} stocks · {start.date()} → {end.date()} · {freq} · "
        f"prices from {fetch_start}{' · OFFLINE synthetic data' if offline else ''}")
    if offline:
        px, facts, _q = synthetic_market(tickers, bench, fetch_start, end, premium=synthetic_premium)
        surprises_d = {}
        src = {t: "synthetic" for t in tickers}
        fallback_shares = None
    else:
        px = load_prices_bt(tickers + [bench], str(fetch_start), str((end + pd.Timedelta(days=1)).date()),
                            cache_dir, max_age_days=price_max_age_days)
        n_px = px["adj"].shape[1]
        if n_px < 0.5 * len(tickers):                       # NEW v2.9.1: stop before the slow steps
            raise RuntimeError(f"prices for only {n_px}/{len(tickers) + 1} tickers. " + YAHOO_HELP)
        if bench not in px["adj"].columns:                  # NEW v2.9.1: one retry for the index alone
            log(f"  {bench}: retrying the benchmark download")
            b = load_prices_bt([bench], str(fetch_start), str((end + pd.Timedelta(days=1)).date()), cache_dir, max_age_days=price_max_age_days)
            for k in px:
                if bench in b[k].columns:
                    px[k][bench] = b[k][bench].reindex(px[k].index)
        since = (pd.Timestamp(fetch_start) - pd.DateOffset(years=4)).date()
        facts, src = {}, {}
        if use_sec and market == "us":
            facts = P.load_sec_facts(tickers, cache_dir, since, max_age_days=max_age_days)
            src.update({t: "SEC" for t in facts})
        rest = [t for t in tickers if t not in facts]
        if rest:
            yf_f = P.load_yf_facts(rest, cache_dir, B_["lag_q"][market], B_["lag_a"][market], max_age_days)
            facts.update(yf_f)
            src.update({t: "yfinance" for t in yf_f})
            notes.append(f"{len(yf_f)} stocks use yfinance statements (about 4 years, {B_['lag_q'][market]}-day reporting lag assumed)")
        surprises_d = load_surprises(tickers, market, cache_dir, max_age_days) if surprises else {}
    if bench not in px["adj"].columns:
        raise RuntimeError(f"benchmark {bench} has no prices. " + YAHOO_HELP)
    log(f"[backtest:{market}] point-in-time timelines for {len(facts)} stocks")
    tl = {t: P.timeline(f, since=(pd.Timestamp(fetch_start) - pd.DateOffset(years=1)).date()) for t, f in facts.items()}

    adj = px["adj"]
    dates = rebalance_dates(adj[bench].dropna().index, start, end, freq)
    pm, A, Bn = price_matrices(adj, bench, dates)
    rawp = raw_close(px["close"], px["splits"]).drop(columns=[bench], errors="ignore").reindex(columns=A.columns).ffill(limit=5)
    rawd = rawp.reindex(dates)
    fm, used_fb = fundamental_matrices(tl, dates, rawd, fallback_shares)
    sm, dte = surprise_matrices(surprises_d, dates, A.columns)
    mem = load_membership(market)
    if mem is None:
        notes.append("universe = today's index members for the whole period (survivorship bias: "
                     "companies that left the index or were acquired are missing)")

    if weights:                                               # NEW v2.9.2: --weights
        notes.append("factor weights changed for this run: " + ", ".join(f"{k} {v:.2f}" for k, v in weights.items()))
    rules = apply_rule_overrides(rules or RC.cfg(), rule_overrides)
    if rule_overrides:
        notes.append("signal rules changed for this run: " + ", ".join(rule_overrides))
    led, ev = pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS)
    prev, streak, frames, cov = None, {}, {}, []
    hist_dir = os.path.join(out_dir, "history", market)
    if save_history:
        os.makedirs(hist_dir, exist_ok=True)
    keep_cols = ["quant_score", "quant_rating", "quant_rating_raw", "rating_held"] + \
                [f + "_grade" for f in C.FACTOR_NAMES] + C.FACTOR_NAMES + \
                ["price", "market_cap", "sector", "industry", "vol_regime", "vol_sector_pct",
                 "days_to_earnings", "bb_state", "n_factors", "capped"]
    for k, d in enumerate(dates):
        ds = d.strftime("%Y-%m-%d")
        mt = metric_table(k, d, pm, fm, sm, dte, info, A.reindex(dates), members_on(mem, d))
        mt["price"] = A.loc[d].reindex(mt.index).values               # adjusted close: total-return basis
        res, _ = score_universe(mt, weights=weights, require_analysts=False, factors=C.BT_FACTORS)
        res = apply_hysteresis(res, prev)
        res["days_to_earnings"] = mt["days_to_earnings"]
        streak = {t: streak.get(t, 0) + 1 for t, r in res["quant_rating"].items() if r in rules["sell"]["ratings"]}
        led, ev = RC.step(led, ev, res, prev, ds, market, float(Bn.loc[d]), rules, streak)
        frames[d] = res[[c for c in keep_cols if c in res.columns]]
        if save_history:
            frames[d].to_csv(os.path.join(hist_dir, ds + ".csv"))
        cov.append({"date": ds, "n": int(len(res)), "rated": int(res["quant_score"].notna().sum()),
                    **{f: int(res[f].notna().sum()) for f in C.FACTOR_NAMES}})
        prev = res
        if progress and (k % 26 == 0 or k == len(dates) - 1):
            n_open = int(led["closed"].isna().sum())
            log(f"  {ds}: {cov[-1]['rated']}/{cov[-1]['n']} rated · {n_open} open signals · "
                f"{int((ev['action'] == 'BUY').sum())} BUY / {int((ev['action'] == 'SELL').sum())} SELL so far")

    # ------------------------------------------------------------- evaluation
    br = Bn.pct_change()
    days = A.index[(A.index > dates[0]) & (A.index <= end)]
    port, npos = signal_portfolio(led, A, dates[0], end, cost_bps)
    curves = {"signals": port}
    slots = int(rules["buy"]["max_open"])                    # NEW v2.10: slot-weighted account, cash in empty slots
    curves["signals_slots"], _ = signal_portfolio(led, A, dates[0], end, cost_bps, slots=slots)
    top_turn = []                                             # CHANGED v2.9.2: costs on turnover, --top-n
    curves["top"] = basket_returns(frames, A, dates, end,
                                   lambda f: list(f["quant_score"].dropna().sort_values(ascending=False).index[:top_n]),
                                   cost_bps=cost_bps if B_.get("top_costs", True) else 0.0, turnover_out=top_turn)
    for r in RATINGS:
        curves[r] = basket_returns(frames, A, dates, end, lambda f, r=r: list(f.index[f["quant_rating"] == r]))
    curves["all"] = basket_returns(frames, A, dates, end, lambda f: list(f.index[f["quant_score"].notna()]))
    curves["index"] = br.reindex(days)
    eqdf = pd.DataFrame({k: (1 + v.reindex(days).fillna(0.0)).cumprod() for k, v in curves.items()})
    eqdf["n_positions"] = npos.reindex(days).fillna(0).astype(int)
    stats = {k: series_stats(v.reindex(days), curves["index"]) for k, v in curves.items() if k != "index"}
    stats["index"] = series_stats(curves["index"])
    stats["top"]["turnover"] = float(np.mean(top_turn)) if top_turn else float("nan")   # NEW v2.9.2
    stats["top"]["n"] = top_n
    years_tab = {k: yearly(v.reindex(days)) for k, v in curves.items()}

    fwd = []
    research = []
    for h in B_["horizons"]:
        rows = forward_rows(frames, A, Bn, dates, h)
        st = RS.summarize_rows(rows, h)
        st.pop("dates", None)
        research.append(st)
        for d, e, fr, ex, _ in rows:
            g = ex.groupby(fr["quant_rating"].reindex(ex.index)).mean()
            fwd.append({"h": h, "date": d, **{r: g.get(r, np.nan) for r in RATINGS},
                        "ic": RS.rank_ic(fr["quant_score"].reindex(ex.index), ex)})
    trades = led.copy()
    summ = RC.summary(led)
    cl = trades[trades["closed"].notna()]
    exr = pd.to_numeric(cl["excess_return"], errors="coerce").dropna()
    summ.update({"beat_index": float((exr > 0).mean()) if len(exr) else float("nan"),
                 "avg_excess": float(exr.mean()) if len(exr) else float("nan"),
                 "n_buy_events": int((ev["action"] == "BUY").sum()),
                 "n_repeat_buys": int(((ev["action"] == "BUY") & (ev["pick"] == "repeat")).sum()),
                 "n_sell_events": int((ev["action"] == "SELL").sum()),
                 "avg_positions": float(eqdf["n_positions"].mean())})
    full = eqdf.index[eqdf["n_positions"] >= slots]               # NEW v2.10: cadence statistics
    yrs = max(len(days) / C.TD, 1e-9)
    summ.update({"slots": slots,
                 "days_to_full": int((full[0] - pd.Timestamp(dates[0])).days) if len(full) else None,
                 "cash_share": float((1 - eqdf["n_positions"].clip(upper=slots) / slots).mean()),
                 "n_new_buys": int(((ev["action"] == "BUY") & (ev["pick"] != "repeat")).sum()),
                 "trades_per_year": float((((ev["action"] == "BUY") & (ev["pick"] != "repeat")).sum()
                                           + (ev["action"] == "SELL").sum()) / yrs),
                 "buy_weekdays": rules["buy"].get("weekdays")})
    covdf = pd.DataFrame(cov)
    src_counts = pd.Series(src).value_counts().to_dict()
    summary = {"version": __version__, "market": market, "start": str(dates[0].date()), "end": str(end.date()),
               "freq": freq, "n_dates": len(dates), "n_stocks": len(tickers), "benchmark": bench,
               "benchmark_name": mk.get("benchmark_name", bench), "cost_bps": cost_bps, "top_n": top_n, "weights": weights or C.WEIGHTS, "offline": bool(offline),
               "fundamentals": src_counts, "fallback_shares_share": float(used_fb.values.mean()) if used_fb.size else 0.0,
               "coverage_mean": {f: float((covdf[f] / covdf["n"].clip(lower=1)).mean()) for f in C.FACTOR_NAMES},
               "rated_mean": float((covdf["rated"] / covdf["n"].clip(lower=1)).mean()),
               "stats": stats, "yearly": years_tab, "trades": summ, "research": research,
               "rules": RC._rules_text(rules), "rule_overrides": rule_overrides or [], "notes": notes, "runtime_s": round(time.time() - t0, 1),
               "generated": datetime.now().isoformat(timespec="seconds"), "survivorship_free": mem is not None}
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1, default=_json)
    eqdf.index.name = "date"
    eqdf.round(6).to_csv(os.path.join(out_dir, "equity.csv"))
    trades.to_csv(os.path.join(out_dir, "trades.csv"), index=False)
    ev.to_csv(os.path.join(out_dir, "signals.csv"), index=False)
    pd.DataFrame(fwd).round(6).to_csv(os.path.join(out_dir, "forward.csv"), index=False)
    covdf.to_csv(os.path.join(out_dir, "coverage.csv"), index=False)
    from .bt_report import write_report
    write_report(out_dir, summary, eqdf, trades, ev, pd.DataFrame(fwd), covdf)
    log(f"[backtest:{market}] done in {summary['runtime_s']}s → {out_dir}/report.html")
    return summary


def _json(o):
    if isinstance(o, (np.floating,)):
        return None if math.isnan(o) else float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, float) and math.isnan(o):
        return None
    return str(o)


def parse_weights(text):
    """NEW v2.9.2: 'momentum=0.35,revisions=0.25' -> full weight dict (others keep their default),
    scaled to sum to 1."""
    if not text:
        return None
    w = dict(C.WEIGHTS)
    for part in str(text).split(","):
        k, _, v = part.partition("=")
        k = k.strip()
        if k not in w:
            raise KeyError(f"unknown factor {k!r} (one of {', '.join(w)})")
        w[k] = float(v)
    tot = sum(w.values())
    if tot <= 0:
        raise ValueError("weights must add up to more than 0")
    return {k: v / tot for k, v in w.items()}


def apply_rule_overrides(rules, items):
    """['buy.max_open=40', 'sell.confirm_days.Sell=1'] -> rules with those values set (deep)."""
    for it in items or []:
        key, _, raw = it.partition("=")
        try:
            val = json.loads(raw)
        except ValueError:
            val = raw
        node = rules
        parts = key.strip().split(".")
        for p in parts[:-1]:
            if p not in node or not isinstance(node[p], dict):
                raise KeyError(f"unknown rule {key!r}")
            node = node[p]
        if parts[-1] not in node:
            raise KeyError(f"unknown rule {key!r}")
        node[parts[-1]] = val
    return rules


def format_summary(s):
    pc = lambda v: "–" if v is None or v != v else f"{v * 100:+.1f}%"
    st = s["stats"]
    L = [f"=== Backtest · {s['market'].upper()} · {s['start']} → {s['end']} · {s['freq']} · {s['n_stocks']} stocks"
         f"{' · SYNTHETIC' if s['offline'] else ''} ==="]
    L.append(f"{'':<22}{'CAGR':>8}{'total':>9}{'vol':>8}{'Sharpe':>8}{'max DD':>9}{'vs index':>10}")
    names = [("signals", "Signal portfolio"), ("signals_slots", "Signals, 1/N slots"), ("top", f"Top {s.get('top_n', C.BACKTEST['top_n'])} (after costs)")] + \
            [(r, r) for r in RATINGS] + [("all", "All rated (EW)"), ("index", s["benchmark_name"])]
    for k, lab in names:
        x = st.get(k) or {}
        if not x:
            continue
        L.append(f"{lab:<22}{pc(x.get('cagr')):>8}{pc(x.get('total')):>9}{pc(x.get('vol')).lstrip('+'):>8}"
                 f"{(x.get('sharpe') or float('nan')):>8.2f}{pc(x.get('max_dd')):>9}{pc(x.get('excess_cagr')):>10}")
    t = s["trades"]
    L.append(f"signals: {t['n_buy_events']} BUY ({t['n_repeat_buys']} repeats), {t['n_sell_events']} SELL · "
             f"closed {t['closed']} · win rate {pc(t['win_rate']).lstrip('+')} · beat the index {pc(t.get('beat_index')).lstrip('+')} · "
             f"avg excess {pc(t.get('avg_excess'))} · open {t['open']}")
    for r in s["research"]:
        if r.get("n_dates"):
            L.append(f"h={r['h']:>3}d: mean rank IC {r['mean_ic']:+.3f} (t {r['t_stat'] if r['t_stat'] is not None else float('nan'):+.2f}, "
                     f"{r['n_independent']} independent) · Q5−Q1 {pc(r['spread'])} · SB {pc(r['by_rating']['Strong Buy'])} vs SS {pc(r['by_rating']['Strong Sell'])}")
    for n in s["notes"]:
        L.append("note: " + n)
    return "\n".join(L)
