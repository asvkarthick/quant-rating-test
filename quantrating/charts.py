"""NEW (v2.2): price-chart data and key statistics for the website.

For every stock and ETF of a market this writes one small JavaScript file
    site/data/charts/<market>/<TICKER>.js
holding:
  * intraday 5-minute prices of the last 5 sessions (1D and 5D charts)
  * 5 years of daily closes (1M, 6M, YTD, 1Y, 5Y charts)
  * monthly closes since listing ("All" chart)
  * recent dividends
  * a key-statistics table (52-week range, market cap, P/E, EPS, dividends,
    analyst targets, next earnings ... or AUM / expense ratio for ETFs)

Files are loaded by the page only when a stock is opened, so the main page stays small.
The files are generated into site/ (deployed to GitHub Pages) and are NOT committed.
"""
import json
import math
import os
import re
import time
import zlib
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from . import config as C
from .data import _cache_path, fnum, load_etf_universe, load_universe, log
from . import volatility as V                                       # NEW v2.4
from . import earnings as EA                                        # NEW v2.5

TZ = {"us": "America/New_York", "in": "Asia/Kolkata"}


def safe_name(ticker):
    """File name used for a ticker (must match safeName() in app.js)."""
    return re.sub(r"[^A-Za-z0-9.\-]", "_", ticker)


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------
def download_frames(tickers, period, interval, chunk=100, actions=False):
    """yf.download in batches -> {ticker: DataFrame(Open, High, Low, Close, Volume[, Dividends])}.
    Prices are NOT dividend-adjusted (auto_adjust=False) so the chart shows real quotes."""
    from .data import yf_module          # CHANGED v2.9.1: writable cache
    yf = yf_module()
    out = {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        df = None
        for attempt in range(3):
            try:
                df = yf.download(part, period=period, interval=interval, auto_adjust=False,
                                 actions=actions, progress=False, group_by="ticker", threads=True)
                break
            except Exception as e:  # noqa: BLE001
                log(f"  {interval} chunk {i}: {str(e)[:80]}; retrying")
                time.sleep(15 * (attempt + 1))
        if df is None or df.empty:
            continue
        for tk in part:
            try:
                sub = df[tk] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if len(sub):
                    out[tk] = sub
            except KeyError:
                pass
        log(f"  {interval}/{period}: {min(i + chunk, len(tickers))}/{len(tickers)}")
    return out


def _cached_info(ticker, etf=False):
    path = _cache_path(("ETF_" if etf else "") + ticker)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


# ---------------------------------------------------------------------------
# Encoding (compact JSON)
# ---------------------------------------------------------------------------
def _r(v):
    v = float(v)
    if not math.isfinite(v):
        return None
    return round(v, 2) if abs(v) >= 1 else round(v, 4)


def encode_daily(close):
    """{'s': first date, 'g': day gaps, 'c': closes}"""
    close = close.dropna()
    if close.empty:
        return None
    idx = pd.DatetimeIndex(close.index).tz_localize(None).normalize()
    gaps = [0] + [int(x) for x in np.diff(idx.values).astype("timedelta64[D]").astype(int)]
    return {"s": idx[0].strftime("%Y-%m-%d"), "g": gaps, "c": [_r(v) for v in close.values]}


def decode_daily(enc):
    d = pd.Timestamp(enc["s"])
    dates = []
    for g in enc["g"]:
        d = d + pd.Timedelta(days=g)
        dates.append(d)
    return pd.Series(enc["c"], index=pd.DatetimeIndex(dates))


def encode_monthly(close):
    close = close.dropna()
    if close.empty:
        return None
    idx = pd.DatetimeIndex(close.index).tz_localize(None)
    return {"d": [x.strftime("%Y-%m") for x in idx], "c": [_r(v) for v in close.values]}


def encode_intraday(frame, daily_close, tz):
    """Last 5 sessions of 5-minute bars, grouped by session date.
    Each day: d=date, pc=previous close, m=minutes after midnight (exchange time), c=prices."""
    if frame is None or frame.empty:
        return None
    s = frame["Close"].dropna()
    idx = pd.DatetimeIndex(s.index)
    idx = idx.tz_convert(tz) if idx.tz is not None else idx.tz_localize(tz)
    s.index = idx
    days = []
    dclose = daily_close.copy()
    dclose.index = pd.DatetimeIndex(dclose.index).tz_localize(None).normalize()
    for day, part in s.groupby(s.index.date):
        prev = dclose[dclose.index < pd.Timestamp(day)]
        pc = _r(prev.iloc[-1]) if len(prev) else _r(part.iloc[0])
        days.append({"d": str(day), "pc": pc,
                     "m": [int(t.hour * 60 + t.minute) for t in part.index],
                     "c": [_r(v) for v in part.values]})
    return {"tz": tz, "days": days[-5:]}


# ---------------------------------------------------------------------------
# Key statistics
# ---------------------------------------------------------------------------
def _money(v, cur, big=False):
    v = fnum(v)
    if math.isnan(v):
        return "–"
    sym = "₹" if cur == "INR" else "$"
    if big:
        if cur == "INR":
            if abs(v) >= 1e7:
                return f"₹{v / 1e7:,.0f} Cr"
            return f"₹{v:,.0f}"
        for d, u in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
            if abs(v) >= d:
                return f"${v / d:,.2f}{u}"
        return f"${v:,.0f}"
    return f"{sym}{v:,.2f}"


def _num(v, nd=2):
    v = fnum(v)
    return "–" if math.isnan(v) else f"{v:,.{nd}f}"


def _pct(v, nd=2):
    v = fnum(v)
    return "–" if math.isnan(v) else f"{v * 100:.{nd}f}%"


def _count(v):
    v = fnum(v)
    if math.isnan(v):
        return "–"
    for d, u in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= d:
            return f"{v / d:.2f}{u}"
    return f"{v:,.0f}"


def _epoch_date(v):
    v = fnum(v)
    if math.isnan(v) or v <= 0:
        return "–"
    return datetime.fromtimestamp(v, tz=timezone.utc).strftime("%b %d, %Y")


def dividend_list(daily_frame):
    if daily_frame is None or "Dividends" not in daily_frame.columns:
        return []
    d = daily_frame["Dividends"]
    d = d[d > 0]
    return [[pd.Timestamp(i).strftime("%Y-%m-%d"), _r(v)] for i, v in d.items()]


def _freq(n):
    return {0: "None", 1: "Annual", 2: "Semi-annual", 3: "Irregular", 4: "Quarterly",
            12: "Monthly"}.get(n, "Monthly" if n > 10 else ("Quarterly" if n >= 4 else "Irregular"))


def compute_stats(kind, info, daily, intraday_frame, divs, cur, extra=None):
    """Return sections: [{"h": title, "rows": [[label, value], ...]}, ...]."""
    info = info or {}
    extra = extra or {}
    close = daily["Close"].dropna() if daily is not None and len(daily) else pd.Series(dtype=float)
    price = float(close.iloc[-1]) if len(close) else fnum(info.get("currentPrice"))
    prev = float(close.iloc[-2]) if len(close) > 1 else fnum(info.get("regularMarketPreviousClose"))
    last_year = close[close.index >= close.index[-1] - pd.Timedelta(days=365)] if len(close) else close
    hi52 = fnum(info.get("fiftyTwoWeekHigh"))
    lo52 = fnum(info.get("fiftyTwoWeekLow"))
    if daily is not None and len(daily):
        win = daily[daily.index >= daily.index[-1] - pd.Timedelta(days=365)]
        if math.isnan(hi52):
            hi52 = float(win["High"].max())
        if math.isnan(lo52):
            lo52 = float(win["Low"].min())
    day_rng = vol = opn = "–"
    if intraday_frame is not None and len(intraday_frame):
        f = intraday_frame.copy()
        f.index = pd.DatetimeIndex(f.index)
        last_day = f.index[-1].date()
        f = f[[i.date() == last_day for i in f.index]]
        if len(f):
            day_rng = f"{_money(f['Low'].min(), cur)} – {_money(f['High'].max(), cur)}"
            opn = _money(f["Open"].iloc[0], cur)
    if daily is not None and len(daily) and "Volume" in daily.columns:
        vol = _count(daily["Volume"].iloc[-1])
    avg_vol = fnum(info.get("averageVolume"))
    if math.isnan(avg_vol) and daily is not None and "Volume" in daily.columns:
        avg_vol = float(daily["Volume"].iloc[-63:].mean())

    ret = {}
    for lbl, days in (("1Y", 365), ("5Y", 365 * 5)):
        w = close[close.index >= close.index[-1] - pd.Timedelta(days=days)] if len(close) else close
        ret[lbl] = (price / float(w.iloc[0]) - 1) if len(w) > 1 else float("nan")
    ytd_base = close[close.index.year < close.index[-1].year] if len(close) else close
    ret["YTD"] = price / float(ytd_base.iloc[-1]) - 1 if len(ytd_base) else float("nan")

    pos52 = (price - lo52) / (hi52 - lo52) if hi52 and lo52 and hi52 > lo52 else float("nan")
    trading = [["Price", _money(price, cur)], ["Previous close", _money(prev, cur)],
               ["Open (last session)", opn], ["Day range", day_rng],
               ["52-week range", f"{_money(lo52, cur)} – {_money(hi52, cur)}"],
               ["Position in 52-week range", "–" if math.isnan(pos52) else f"{pos52 * 100:.0f}%"],
               ["Volume (last session)", vol], ["Avg. volume (3M)", _count(avg_vol)],
               ["Return YTD", _pct(ret["YTD"], 1)], ["Return 1Y", _pct(ret["1Y"], 1)],
               ["Return 5Y", _pct(ret["5Y"], 1)]]

    # dividends
    one_year = [d for d in divs if pd.Timestamp(d[0]) >= pd.Timestamp(close.index[-1]) - pd.Timedelta(days=365)] if len(close) else []
    ttm = sum(d[1] for d in one_year)
    rate = fnum(info.get("dividendRate"))
    if math.isnan(rate):
        rate = fnum(info.get("trailingAnnualDividendRate"))
    if math.isnan(rate) and ttm > 0:
        rate = ttm
    yld = rate / price if rate and price and not math.isnan(rate) else float("nan")
    if kind == "etf" and not math.isnan(fnum(extra.get("div_yield"))):
        yld = fnum(extra.get("div_yield"))
    growth5 = float("nan")
    if divs and len(close):
        end = pd.Timestamp(close.index[-1])
        old = [d[1] for d in divs if end - pd.Timedelta(days=365 * 6) < pd.Timestamp(d[0]) <= end - pd.Timedelta(days=365 * 5)]
        if old and ttm > 0 and sum(old) > 0:
            growth5 = (ttm / sum(old)) ** (1 / 5) - 1
    ex_date = _epoch_date(info.get("exDividendDate"))
    if ex_date == "–" and divs:
        ex_date = pd.Timestamp(divs[-1][0]).strftime("%b %d, %Y")
    five_avg = fnum(info.get("fiveYearAvgDividendYield"))          # Yahoo: in percent
    dividends = [["Annual dividend (forward)", _money(rate, cur) if rate and not math.isnan(rate) and rate > 0 else "None"],
                 ["Dividend yield", _pct(yld) if not math.isnan(yld) and yld > 0 else "–"],
                 ["Last dividend", f"{_money(divs[-1][1], cur)} on {pd.Timestamp(divs[-1][0]).strftime('%b %d, %Y')}" if divs else "–"],
                 ["Ex-dividend date", ex_date],
                 ["Frequency", _freq(len(one_year)) if divs else "–"],
                 ["Dividends paid (TTM)", _money(ttm, cur) if ttm > 0 else "–"],
                 ["Dividend growth (5Y CAGR)", _pct(growth5, 1)]]
    if kind == "stock":
        dividends += [["Payout ratio", _pct(info.get("payoutRatio"), 1)],
                      ["5Y avg. yield", "–" if math.isnan(five_avg) else f"{five_avg:.2f}%"]]

    if kind == "etf":
        fund = [["Category", extra.get("category") or info.get("category") or "–"],
                ["Fund family", info.get("fundFamily") or "–"],
                ["Net assets (AUM)", _money(info.get("totalAssets"), cur, big=True)],
                ["Expense ratio", _pct(extra.get("expense_ratio"))],
                ["Beta (3Y)", _num(info.get("beta3Year"))],
                ["Inception", _epoch_date(info.get("fundInceptionDate"))],
                ["Holdings rated by this engine", extra.get("holdings_text", "–")]]
        return [{"h": "Trading", "rows": trading}, {"h": "Fund", "rows": fund},
                {"h": "Dividends", "rows": dividends}]

    tgt = fnum(info.get("targetMeanPrice"))
    upside = tgt / price - 1 if tgt and price and not math.isnan(tgt) else float("nan")
    earn = info.get("earningsTimestampStart") or info.get("earningsTimestamp")
    valuation = [["Market cap", _money(info.get("marketCap"), cur, big=True)],
                 ["P/E (TTM)", _num(info.get("trailingPE"))], ["P/E (forward)", _num(info.get("forwardPE"))],
                 ["EPS (TTM)", _money(info.get("trailingEps"), cur)], ["EPS (forward)", _money(info.get("forwardEps"), cur)],
                 ["Beta", _num(info.get("beta"))], ["Shares outstanding", _count(info.get("sharesOutstanding"))],
                 ["Sector", extra.get("sector") or info.get("sector") or "–"], ["Industry", info.get("industry") or "–"]]
    analysts = [["Analyst target (mean)", _money(tgt, cur)],
                ["Target range", f"{_money(info.get('targetLowPrice'), cur)} – {_money(info.get('targetHighPrice'), cur)}"],
                ["Upside to target", _pct(upside, 1)],
                ["Recommendation", str(info.get("recommendationKey") or "–").replace("_", " ").title()],
                ["Analysts", _num(info.get("numberOfAnalystOpinions"), 0)],
                ["Next earnings", _epoch_date(earn) if earn and fnum(earn) > time.time() - 86400 else "–"]]
    return [{"h": "Trading", "rows": trading}, {"h": "Valuation", "rows": valuation},
            {"h": "Dividends", "rows": dividends}, {"h": "Analysts", "rows": analysts}]


VOL_KEYS = ["vol_1y", "hv_20d", "hv_60d", "downside_dev_1y", "max_dd_1y", "beta_1y",
            "hv20_pct", "vol_regime", "vol_sector_pct"]


def _ord(x):
    n = int(round(x)); suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def volatility_section(daily, info, nightly, cur, kind, iv=float("nan")):
    """NEW v2.4: rows for the Volatility card + data for its badge and sparkline.

    `nightly` holds the engine's own values (outputs/<m>/latest_ratings.csv): they drive the
    table column and regime, so the card shows the same numbers. Missing ones are computed
    here from the 5-year daily closes."""
    nightly = {k: v for k, v in (nightly or {}).items() if v is not None and v == v and v != ""}
    close = daily["Close"].dropna()
    local = V.close_vol_metrics(close)
    vals = {**local, **nightly}
    o = V.ohlc_vol_metrics(daily)
    price = float(close.iloc[-1]) if len(close) else float("nan")
    sig = fnum(vals.get("vol_1y"))
    beta_v = fnum(info.get("beta3Year" if kind == "etf" else "beta"))
    beta_txt = _num(beta_v) if not math.isnan(beta_v) else _num(vals.get("beta_1y"))
    if not math.isnan(beta_v) and not math.isnan(fnum(vals.get("beta_1y"))):
        beta_txt += f" (1y calc. {_num(vals.get('beta_1y'))})"
    pct, pct5 = fnum(vals.get("hv20_pct")), fnum(o["hv20_pct_5y"])
    reg = vals.get("vol_regime") or V.regime(pct)
    em_w, em_m = V.expected_move(price, sig, 5), V.expected_move(price, sig, 21)
    rows = [["HV 20d · 60d · 1y",
             f"{_pct(vals.get('hv_20d'), 1)} · {_pct(vals.get('hv_60d'), 1)} · {_pct(sig, 1)}"],
            ["Parkinson · G–K 20d", f"{_pct(o['parkinson_20d'], 1)} · {_pct(o['garman_klass_20d'], 1)}"],
            ["ATR (14d)", "–" if math.isnan(o["atr_14d"]) else f"{_money(o['atr_14d'], cur)} · {_pct(o['atr_pct_14d'], 2)}"],
            ["Downside deviation (1y)", _pct(vals.get("downside_dev_1y"), 1)],
            ["Max drawdown (1y)", _pct(vals.get("max_dd_1y"), 1)],
            ["Beta", beta_txt],
            ["20-day vol percentile", ("–" if math.isnan(pct) else f"{_ord(pct)} (2y)")
             + ("" if math.isnan(pct5) else f" · {_ord(pct5)} (5y)")],
            ["Exp. move ±1σ 1W · 1M",
             "–" if math.isnan(em_w) else f"±{_money(em_w, cur)} · ±{_money(em_m, cur)}"]]
    bb = V.bollinger_metrics(close)                                   # NEW v2.8: Bollinger bands
    if not math.isnan(bb["bb_pct_b"]):
        bs = V.bollinger_series(close).iloc[-1]
        rows.append([f"Bollinger ({C.BOLLINGER['n']}, {C.BOLLINGER['k']:g}σ)",
                     f"{_money(bs['lower'], cur)} – {_money(bs['upper'], cur)}"])
        rows.append(["%B · bandwidth",
                     f"{bb['bb_pct_b']:.2f} · {_pct(bb['bb_width'], 1)}"
                     + ("" if math.isnan(bb["bb_width_pct"]) else f" ({_ord(bb['bb_width_pct'])} pct, 6m)")
                     + f" · {bb['bb_state']}"])
    if kind == "stock" and not math.isnan(fnum(vals.get("vol_sector_pct"))):
        rows.insert(6, ["Vol rank in sector", f"{_ord(fnum(vals['vol_sector_pct']))} pct (100 = most volatile)"])
    if not math.isnan(fnum(iv)):
        rows.insert(1, ["Implied vol 30d (ATM)", f"{_pct(iv, 1)} (IV − HV1y {(iv - sig) * 100:+.1f} pts)"])
    meta = {"regime": reg, "pct": None if math.isnan(pct) else round(pct, 1),
            "pct5y": None if math.isnan(pct5) else round(pct5, 1), "series": o["hv20_series"],
            "hv1y": None if math.isnan(sig) else round(sig, 4)}
    return rows, meta


# ---------------------------------------------------------------------------
# Synthetic data (offline demo / tests)
# ---------------------------------------------------------------------------
def levels_section(daily, cur):
    """NEW v2.12: 'Support & resistance' rows for the key-statistics card, plus the chart payload."""
    from . import levels as LV
    lv = LV.levels(daily)
    rows = []
    for w in ("50", "200"):
        r = lv["sr"].get(w)
        if not r:
            continue
        s_, x = r["support"], r["resistance"]

        def one(v, is_sup):
            if not v:
                return f"none: at a new {w}-day high"
            tag = (f"{v['touches']} touch" + ("es" if v["touches"] > 1 else "")) if v["kind"] == "zone" else \
                  (f"{w}-day low" if is_sup else f"{w}-day high")
            return f"{_money(v['level'], cur)} ({v['dist'] * 100:+.1f}%, {tag})"
        rows.append([f"{w}-day support", one(s_, True)])
        rows.append([f"{w}-day resistance", one(x, False)])
        rows.append([f"{w}-day range", f"{_money(r['low'], cur)} – {_money(r['high'], cur)}"
                     + ("" if r["n"] >= int(w) else f" ({r['n']} sessions)")])
    ma = lv["ma"]
    for n in (50, 200):
        v = ma.get(f"sma{n}")
        if v == v:
            rows.append([f"{n}-day average", f"{_money(v, cur)} (price {ma[f'px_vs_sma{n}'] * 100:+.1f}%)"])
    cr = ma.get("cross")
    if cr:
        when = f" since {pd.Timestamp(cr['since']).strftime('%b %d, %Y')}" if cr.get("since") else ""
        rows.append(["50 / 200-day trend", ("Golden cross" if cr["kind"] == "golden" else "Death cross") + when])
    return rows, LV.to_payload(lv)


def synthetic_frames(ticker, last_price, tz, as_of=None, years=5):
    r = np.random.default_rng(zlib.crc32(("chart" + ticker).encode()))
    end = pd.Timestamp(as_of or date.today())
    idx = pd.bdate_range(end=end, periods=252 * years)
    rets = r.normal(r.uniform(-0.0002, 0.0009), r.uniform(0.01, 0.022), len(idx))
    px = np.exp(np.cumsum(rets))
    px = px / px[-1] * float(last_price or 100)
    daily = pd.DataFrame({"Open": px * (1 + r.normal(0, 0.003, len(px))), "Close": px,
                          "High": px * (1 + abs(r.normal(0, 0.008, len(px)))),
                          "Low": px * (1 - abs(r.normal(0, 0.008, len(px)))),
                          "Volume": r.integers(1e6, 5e7, len(px)).astype(float),
                          "Dividends": 0.0}, index=idx)
    if r.random() < 0.6:                                     # quarterly dividends
        q = daily.index[::63]
        daily.loc[q, "Dividends"] = round(float(last_price or 100) * r.uniform(0.002, 0.01), 2)
    monthly = daily["Close"].resample("MS").last().to_frame("Close")
    bars = []
    open_min, n = (570, 78) if tz == TZ["us"] else (555, 75)
    for k, day in enumerate(daily.index[-5:]):
        start = float(daily["Close"].iloc[-6 + k])
        target = float(daily["Close"].iloc[-5 + k])
        walk = np.cumsum(r.normal(0, 0.0015, n))
        walk = walk - np.linspace(0, walk[-1], n)
        path = start + (target - start) * np.linspace(0, 1, n) + start * walk
        for j in range(n):
            ts = pd.Timestamp(day) + pd.Timedelta(minutes=open_min + 5 * j)
            bars.append((ts.tz_localize(tz), path[j]))
    intr = pd.DataFrame({"Close": [b[1] for b in bars]}, index=pd.DatetimeIndex([b[0] for b in bars]))
    intr["Open"] = intr["Close"].shift(1).fillna(intr["Close"])
    intr["High"] = intr[["Open", "Close"]].max(axis=1) * 1.001
    intr["Low"] = intr[["Open", "Close"]].min(axis=1) * 0.999
    return daily, monthly, intr


def _synthetic_info(t, res, out_root, market):
    """Offline demo: fill the stats table from the engine's own (synthetic) metrics."""
    mp = os.path.join(out_root, market, "latest_metrics.csv")
    if not hasattr(_synthetic_info, "_m"):
        _synthetic_info._m = {}
    if mp not in _synthetic_info._m:
        _synthetic_info._m[mp] = pd.read_csv(mp, index_col=0) if os.path.exists(mp) else pd.DataFrame()
    m = _synthetic_info._m[mp]
    if t not in m.index:
        return {}
    r = np.random.default_rng(zlib.crc32(("info" + t).encode()))
    px = fnum(m.at[t, "price"])
    pe = fnum(m.at[t, "pe_ttm"])
    return {"marketCap": m.at[t, "market_cap"], "trailingPE": pe, "forwardPE": m.at[t, "pe_fwd"],
            "trailingEps": px / pe if pe and pe > 0 else None, "beta": m.at[t, "beta"],
            "industry": m.at[t, "industry"], "averageVolume": float(r.integers(1e6, 4e7)),
            "sharesOutstanding": fnum(m.at[t, "market_cap"]) / px if px else None,
            "targetMeanPrice": px * r.uniform(0.85, 1.3), "targetLowPrice": px * 0.7,
            "targetHighPrice": px * 1.5, "recommendationKey": r.choice(["buy", "hold", "strong_buy"]),
            "numberOfAnalystOpinions": m.at[t, "n_analysts"], "payoutRatio": r.uniform(0, 0.7)}


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------
def build_charts(market, out_dir, offline=False, limit=None, out_root=None, as_of=None, iv=False,
                 earnings=True, earnings_max_age=20):
    """Write data/charts/<market>/<ticker>.js for every stock and ETF of `market`."""
    from .engine import OUT_ROOT
    out_root = out_root or OUT_ROOT
    uni = load_universe(market)
    etfs = load_etf_universe(market)
    stocks = list(uni.index)
    etf_list = list(etfs.index)
    if limit:
        stocks, etf_list = stocks[:limit], etf_list[:max(1, limit // 10)]
    tickers = stocks + etf_list
    cur, tz = C.MARKETS[market]["currency"], TZ[market]

    # latest engine results (for prices in offline mode and ETF extras)
    res = {}
    for fn in ("latest_ratings.csv", "etf_ratings.csv"):
        p = os.path.join(out_root, market, fn)
        if os.path.exists(p):
            res[fn] = pd.read_csv(p, index_col=0)
    holdings = {}
    hp = os.path.join(out_root, market, "etf_holdings.json")
    if os.path.exists(hp):
        with open(hp) as f:
            holdings = json.load(f)

    if offline:
        mp = os.path.join(out_root, market, "meta.json")
        if as_of is None and os.path.exists(mp):            # match the demo ratings' date
            with open(mp) as f:
                as_of = json.load(f).get("as_of")
        frames = {}
        for t in tickers:
            px = None
            for df in res.values():
                if t in df.index and "price" in df.columns:
                    px = df.at[t, "price"]
            frames[t] = synthetic_frames(t, px if px == px else None, tz, as_of)
        daily = {t: f[0] for t, f in frames.items()}
        monthly = {t: f[1] for t, f in frames.items()}
        intra = {t: f[2] for t, f in frames.items()}
    else:
        log(f"[charts:{market}] downloading daily (5y), monthly (max) and 5-minute (5d) prices "
            f"for {len(tickers)} tickers ...")
        daily = download_frames(tickers, "5y", "1d", actions=True)
        monthly = download_frames(tickers, "max", "1mo")
        intra = download_frames(tickers, "5d", "5m")

    # NEW v2.5: earnings dates + EPS history for stocks (cached in .cache/earnings/)
    earn_raw = {}
    if earnings and stocks:
        if offline:
            for t in stocks:
                info0 = _synthetic_info(t, res, out_root, market)
                pe = fnum(info0.get("trailingPE"))
                px0 = fnum(res["latest_ratings.csv"].at[t, "price"]) if "latest_ratings.csv" in res and t in res["latest_ratings.csv"].index else float("nan")
                earn_raw[t] = EA.synthetic_raw(t, as_of, eps_hint=px0 / pe if pe and pe > 0 else None)
        else:
            log(f"[charts:{market}] earnings dates + EPS history for {len(stocks)} stocks ...")
            earn_raw = EA.load_earnings(stocks, max_age_hours=earnings_max_age)
    n_earn = 0

    od = os.path.join(out_dir, market)
    os.makedirs(od, exist_ok=True)
    n_ok = 0
    for t in tickers:
        d = daily.get(t)
        if d is None or d.empty:
            continue
        is_etf = t in etf_list
        info_rec = _cached_info(t, etf=is_etf)
        info = info_rec.get("info") or {}
        if offline and not info:
            info = _synthetic_info(t, res, out_root, market)
        d = d.copy()
        d.index = pd.DatetimeIndex(d.index).tz_localize(None) if pd.DatetimeIndex(d.index).tz is not None else pd.DatetimeIndex(d.index)
        divs = dividend_list(d)
        extra = {}
        if is_etf:
            er = res.get("etf_ratings.csv")
            if er is not None and t in er.index:
                extra = {"category": er.at[t, "category"], "expense_ratio": er.at[t, "expense_ratio"],
                         "div_yield": er.at[t, "div_yield"]}
            h = holdings.get(t)
            if h:
                extra["holdings_text"] = f"{h.get('n', 0)} holdings, {fnum(h.get('coverage')) * 100:.0f}% of weight rated"
        else:
            extra = {"sector": uni.at[t, "sector"] if t in uni.index else ""}
        # NEW v2.4: volatility card (nightly values + OHLC-based measures)
        src = res.get("etf_ratings.csv" if is_etf else "latest_ratings.csv")
        nightly = {k: src.at[t, k] for k in VOL_KEYS if src is not None and t in src.index and k in src.columns}
        iv_val = float("nan")
        if iv and market == "us" and not offline and not is_etf:
            try:
                iv_val = V.implied_vol_30d(t)
            except Exception:  # noqa: BLE001
                pass
        vol_rows, vol_meta = volatility_section(d, info, nightly, cur, "etf" if is_etf else "stock", iv_val)
        stats = compute_stats("etf" if is_etf else "stock", info, d, intra.get(t), divs, cur, extra)
        stats.insert(1, {"h": "Volatility", "rows": vol_rows})
        lv_rows, lv_payload = [], None                                  # NEW v2.12: support & resistance
        try:
            lv_rows, lv_payload = levels_section(d, cur)
        except Exception as ex:  # noqa: BLE001
            log(f"[charts:{market}] {t}: support/resistance failed ({ex})")
        if lv_rows:
            stats.insert(2, {"h": "Support & resistance", "rows": lv_rows})
        earn = None                                                     # NEW v2.5
        if not is_etf and t in earn_raw:
            info_e = info if not offline else {**info, **EA.synthetic_info_fields(t, as_of or d.index[-1])}
            rep = EA.build_report(t, earn_raw[t], close=d["Close"], info=info_e,
                                  fund_rec=None if offline else info_rec, today=as_of or None)
            earn = EA.to_payload(rep)
            if earn:
                n_earn += 1
                nx = rep.get("next") or {}
                for sec in stats:                                       # keep "Next earnings" in step
                    for row in sec["rows"]:
                        if row[0] == "Next earnings" and nx.get("date"):
                            row[1] = pd.Timestamp(nx["date"]).strftime("%b %d, %Y") + \
                                (" (est.)" if nx.get("estimated") else "")
        payload = {
            "t": t, "cur": cur, "kind": "etf" if is_etf else "stock",
            "asof": d.index[-1].strftime("%Y-%m-%d"),
            "daily": encode_daily(d["Close"]),
            "monthly": encode_monthly(monthly[t]["Close"]) if t in monthly else None,
            "intraday": encode_intraday(intra.get(t), d["Close"], tz),
            "divs": divs[-12:],
            "stats": stats,
            "vol": vol_meta,                                            # NEW v2.4
            "earn": earn,                                               # NEW v2.5
            "lv": lv_payload,                                           # NEW v2.12
        }
        with open(os.path.join(od, safe_name(t) + ".js"), "w") as f:
            f.write("window.QR_CHART=window.QR_CHART||{};window.QR_CHART[%s]=" % json.dumps(t))
            json.dump(payload, f, separators=(",", ":"))
            f.write(";\n")
        n_ok += 1
    log(f"[charts:{market}] wrote {n_ok}/{len(tickers)} chart files to {od}"
        + (f" ({n_earn} with earnings)" if earnings else ""))
    return n_ok
