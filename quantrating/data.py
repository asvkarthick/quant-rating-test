"""Data layer: universes, yfinance downloads with a disk cache, snapshots, synthetic data.

A raw record per ticker is plain JSON:
  {"ticker", "fetched", "info": {...}, "close": {"dates": [...], "values": [...]},
   "eps_trend": {period: {col: v}}, "eps_revisions": {...},
   "earnings_estimate": {...}, "revenue_estimate": {...},
   "revenue_annual": [newest..oldest], "ebitda_annual": [...]}
"""
import csv
import io
import json
import math
import os
import sys
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import config as C


def log(msg):
    print(msg, file=sys.stderr, flush=True)

# ---------------------------------------------------------------------------
# NEW v2.9.1: a writable cache folder for yfinance's own SQLite caches
# ---------------------------------------------------------------------------
_YF = None


def _sqlite_ok(folder):
    import sqlite3
    try:
        os.makedirs(folder, exist_ok=True)
        con = sqlite3.connect(os.path.join(folder, "probe.db"))
        con.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")
        con.execute("INSERT INTO t VALUES (1)")
        con.commit()
        con.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def yf_cache_dir():
    """yfinance keeps time-zone and cookie caches in SQLite files, by default under
    ~/.cache/py-yfinance. On machines where that folder is read-only, over quota or on a
    network filesystem, every download fails with "unable to open database file". Use
    $QR_YF_CACHE, else <repo>/.cache/yfinance, else a folder in the system temp directory -
    the first one where SQLite actually works."""
    import getpass
    import tempfile
    cands = [os.environ.get("QR_YF_CACHE"), os.path.join(C.CACHE_DIR, "yfinance")]
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    cands.append(os.path.join(tempfile.gettempdir(), f"qr-yfinance-{user}"))
    for c in cands:
        if c and _sqlite_ok(c):
            return c
    return None


def yf_module():
    """import yfinance with its cache pointed at a writable folder (once per process)."""
    global _YF
    import yfinance as yf
    if _YF is None:
        d = yf_cache_dir()
        if d:
            try:
                yf.set_tz_cache_location(d)
            except Exception as e:  # noqa: BLE001
                log(f"  yfinance cache: could not use {d} ({e})")
        else:
            log("  yfinance cache: no writable folder found - set QR_YF_CACHE to a local folder")
        _YF = d or ""
    return yf



def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return v if math.isfinite(v) else float("nan")


# ---------------------------------------------------------------------------
# Universes
# ---------------------------------------------------------------------------
def _read_universe_file(market, path):
    df = pd.read_csv(path)
    df["ticker"] = [C.normalize_ticker(t, market) for t in df["ticker"]]
    df["sector"] = df["sector"].map(lambda s: C.NSE_INDUSTRY_MAP.get(s, s))
    return df.drop_duplicates("ticker").set_index("ticker")[["name", "sector"]]


def load_universe(market, path=None):
    """DataFrame indexed by ticker with columns name, sector (canonical), indices.

    CHANGED: without `path`, the market universe is the UNION of all index files in
    MARKETS[market]["universes"] (US: S&P 500 + Nasdaq-100).  The `indices` column
    lists every index a stock belongs to, e.g. "SP500;NDX100".
    """
    if path:
        df = _read_universe_file(market, path)
        df["indices"] = "CUSTOM"
        return df
    files = C.MARKETS[market].get("universes") or {"CUSTOM": C.MARKETS[market]["universe"]}
    frames, tags = [], {}
    for tag, fp in files.items():
        if not os.path.exists(fp):
            log(f"  universe file missing: {fp}")
            continue
        d = _read_universe_file(market, fp)
        frames.append(d)
        for t in d.index:
            tags.setdefault(t, []).append(tag)
    df = pd.concat(frames)
    df = df[~df.index.duplicated(keep="first")]
    df["indices"] = [";".join(tags[t]) for t in df.index]
    return df


def index_members(universe, tag):
    """NEW: tickers of `universe` that belong to index `tag` (e.g. "NDX100")."""
    return [t for t, ix in universe["indices"].items() if tag in str(ix).split(";")]


def load_etf_universe(market):
    """NEW: ETF list for a market: ticker, name, category, holdings (rule)."""
    path = C.MARKETS[market].get("etf_universe")
    if not path or not os.path.exists(path):
        return pd.DataFrame(columns=["name", "category", "holdings"])
    df = pd.read_csv(path)
    df["ticker"] = [C.normalize_ticker(t, market) for t in df["ticker"]]
    return df.drop_duplicates("ticker").set_index("ticker")


def _download_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def build_universe(market, source="index", out=None, per_industry=25):
    """Refresh a universe file.

    source="index": official index list (S&P 500 from the datasets repo on GitHub,
                    Nifty 500 from niftyindices.com).
    source="yahoo": every Yahoo industry's top companies (US: ~1,500-2,500 names).
    """
    out = out or C.MARKETS[market]["universe"]
    rows = []
    if source == "ndx100":
        # NEW: Nasdaq-100 members from Wikipedia (needs lxml).  Sectors are taken from
        # the S&P 500 file when the stock is in it, otherwise mapped from ICB industry.
        out = out if out != C.MARKETS["us"]["universe"] else C.MARKETS["us"]["universes"]["NDX100"]
        tables = pd.read_html(io.StringIO(_download_text(C.MARKETS["us"]["index_urls"]["NDX100"])))
        tbl = next(t for t in tables if "Ticker" in t.columns and len(t) > 80)
        sp = _read_universe_file("us", C.MARKETS["us"]["universes"]["SP500"])
        icb = {"Technology": "Information Technology", "Telecommunications": "Communication Services",
               "Health Care": "Health Care", "Consumer Discretionary": "Consumer Discretionary",
               "Consumer Staples": "Consumer Staples", "Industrials": "Industrials",
               "Utilities": "Utilities", "Energy": "Energy", "Basic Materials": "Materials",
               "Real Estate": "Real Estate", "Financials": "Financials"}
        ind_col = next((c for c in tbl.columns if str(c).startswith("ICB Industry")), None)
        for _, r in tbl.iterrows():
            t = str(r["Ticker"]).strip().replace(".", "-")
            sector = sp.at[t, "sector"] if t in sp.index else icb.get(str(r.get(ind_col, "")), "Information Technology")
            rows.append((t, str(r["Company"]).strip(), sector))
    elif source == "index":
        text = _download_text(C.MARKETS[market]["universe_url"])
        rd = csv.DictReader(io.StringIO(text))
        for r in rd:
            if market == "us":
                rows.append((r["Symbol"].replace(".", "-"), r["Security"], r["GICS Sector"]))
            else:
                rows.append((r["Symbol"].strip() + ".NS", r["Company Name"].strip(),
                             C.NSE_INDUSTRY_MAP.get(r["Industry"].strip(), r["Industry"].strip())))
    elif source == "yahoo":
        yf = yf_module()                     # CHANGED v2.9.1: writable cache
        for key, sector in C.YAHOO_SECTOR_MAP.items():
            try:
                inds = yf.Sector(key).industries
            except Exception as e:  # noqa: BLE001
                log(f"  sector {key}: {e}")
                continue
            for ind_key in list(inds.index):
                try:
                    tc = yf.Industry(ind_key).top_companies
                except Exception:  # noqa: BLE001
                    continue
                if tc is None:
                    continue
                for sym, row in tc.head(per_industry).iterrows():
                    sym = str(sym)
                    if market == "in" and not sym.endswith((".NS", ".BO")):
                        continue
                    if market == "us" and "." in sym:
                        continue
                    rows.append((sym, str(row.get("name", sym)), sector))
                time.sleep(0.2)
    else:
        raise ValueError(f"unknown source {source}")
    seen, uniq = set(), []
    for r in rows:
        if r[0] not in seen:
            seen.add(r[0])
            uniq.append(r)
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "name", "sector"])
        w.writerows(uniq)
    log(f"Universe {market}: {len(uniq)} tickers -> {out}")
    return out


# ---------------------------------------------------------------------------
# yfinance downloads
# ---------------------------------------------------------------------------
def _df_to_dict(df):
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return {}
    return {str(i): {str(c): fnum(v) for c, v in row.items()} for i, row in df.iterrows()}


def _stmt_row(df, names):
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return []
    for n in names:
        if n in df.index:
            s = df.loc[n]
            s = s[sorted(s.index, reverse=True)]
            return [fnum(v) for v in s.values]
    return []


def fetch_fundamentals(ticker, light=False):
    """Everything except prices for one ticker."""
    yf = yf_module()                     # CHANGED v2.9.1: writable cache
    t = yf.Ticker(ticker)
    rec = {"ticker": ticker, "fetched": datetime.now().isoformat(timespec="seconds"),
           "schema": C.CACHE_SCHEMA}                                    # NEW v2.2
    info = t.info or {}
    rec["info"] = {k: info.get(k) for k in C.INFO_KEYS}
    for attr in ("eps_trend", "eps_revisions", "earnings_estimate", "revenue_estimate"):
        try:
            rec[attr] = _df_to_dict(getattr(t, attr))
        except Exception:  # noqa: BLE001
            rec[attr] = {}
    rec["revenue_annual"], rec["ebitda_annual"] = [], []
    if not light:
        try:
            inc = t.income_stmt
            rec["revenue_annual"] = _stmt_row(inc, ["Total Revenue", "Operating Revenue"])
            rec["ebitda_annual"] = _stmt_row(inc, ["EBITDA", "Normalized EBITDA"])
        except Exception:  # noqa: BLE001
            pass
    return rec


def _cache_path(ticker):
    d = os.path.join(C.CACHE_DIR, "fundamentals")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, ticker.replace("^", "_").replace("/", "_") + ".json")


def load_fundamentals(tickers, max_age_days=1.0, workers=4, pause=0.25, light=False):
    """Fundamentals for many tickers, re-using cached files younger than max_age_days."""
    out = {}

    def one(tk):
        path = _cache_path(tk)
        if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < max_age_days * 86400:
            with open(path) as f:
                cached = json.load(f)
            if cached.get("schema", 1) >= C.CACHE_SCHEMA:          # CHANGED v2.2: old schema -> refetch
                return tk, cached
        for attempt in range(3):
            try:
                rec = fetch_fundamentals(tk, light=light)
                if rec["info"].get("quoteType") or rec["info"].get("marketCap"):
                    with open(path, "w") as f:
                        json.dump(rec, f)
                time.sleep(pause)
                return tk, rec
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                wait = 30 * (attempt + 1) if "Too Many" in msg or "429" in msg else 3 * (attempt + 1)
                log(f"  {tk}: attempt {attempt + 1} failed ({msg[:80]}); retry in {wait}s")
                time.sleep(wait)
        if os.path.exists(path):                       # stale cache beats nothing
            with open(path) as f:
                return tk, json.load(f)
        return tk, None

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for tk, rec in ex.map(one, tickers):
            done += 1
            if rec:
                out[tk] = rec
            if done % 50 == 0:
                log(f"  fundamentals {done}/{len(tickers)}")
    return out


def load_prices(tickers, period="2y", chunk=100):
    """Adjusted closes for many tickers via batched yf.download -> {ticker: Series}."""
    yf = yf_module()                     # CHANGED v2.9.1: writable cache
    out = {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        for attempt in range(3):
            try:
                df = yf.download(part, period=period, auto_adjust=True, progress=False,
                                 group_by="ticker", threads=True)
                break
            except Exception as e:  # noqa: BLE001
                log(f"  prices chunk {i}: {e}; retrying")
                time.sleep(20 * (attempt + 1))
        else:
            continue
        for tk in part:
            try:
                s = df[tk]["Close"] if isinstance(df.columns, pd.MultiIndex) else df["Close"]
                s = s.dropna()
                if len(s):
                    s.index = pd.to_datetime(s.index).tz_localize(None)
                    out[tk] = s
            except KeyError:
                pass
        log(f"  prices {min(i + chunk, len(tickers))}/{len(tickers)}")
    return out


def series_to_json(s):
    return {"dates": [d.strftime("%Y-%m-%d") for d in s.index],
            "values": [round(float(v), 4) for v in s.values]}


def close_series(rec):
    c = (rec or {}).get("close") or {}
    if not c.get("values"):
        return pd.Series(dtype=float)
    return pd.Series(c["values"], index=pd.to_datetime(c["dates"])).sort_index()


def fetch_market(tickers, benchmark, max_age_days=1.0, light=False, workers=4):
    """Raw records for tickers + benchmark (prices always fresh)."""
    tickers = list(dict.fromkeys(tickers))
    log(f"Downloading prices for {len(tickers) + 1} tickers ...")
    prices = load_prices(tickers + [benchmark])
    log(f"Loading fundamentals for {len(tickers)} tickers (cache max age {max_age_days} d) ...")
    fund = load_fundamentals(tickers, max_age_days=max_age_days, light=light, workers=workers)
    raw = {}
    for tk in tickers:
        if tk in prices and tk in fund:
            rec = dict(fund[tk])
            rec["close"] = series_to_json(prices[tk])
            raw[tk] = rec
    if benchmark in prices:
        raw[benchmark] = {"ticker": benchmark, "info": {"quoteType": "INDEX"},
                          "close": series_to_json(prices[benchmark])}
    missing = len(tickers) - (len(raw) - (benchmark in raw))
    if missing:
        log(f"  {missing} ticker(s) had no data and were skipped")
    return raw


def fetch_etf_fundamentals(ticker):
    """NEW: ETF info, expense ratio and top holdings via yfinance."""
    yf = yf_module()                     # CHANGED v2.9.1: writable cache
    t = yf.Ticker(ticker)
    info = t.info or {}
    rec = {"ticker": ticker, "fetched": datetime.now().isoformat(timespec="seconds"),
           "schema": C.CACHE_SCHEMA,                                    # NEW v2.2
           "info": {k: info.get(k) for k in C.ETF_INFO_KEYS}, "holdings": {}, "expense": None}
    try:
        fd = t.funds_data
        th = fd.top_holdings                      # index = symbol, column "Holding Percent"
        if th is not None and len(th):
            col = [c for c in th.columns if "percent" in str(c).lower()]
            rec["holdings"] = {str(s): fnum(v) for s, v in th[col[0] if col else th.columns[-1]].items()}
        ops = fd.fund_operations                  # rows like "Annual Report Expense Ratio"
        if ops is not None and len(ops):
            for idx in ops.index:
                if "expense" in str(idx).lower():
                    rec["expense"] = fnum(ops.loc[idx].iloc[0])
                    break
    except Exception as e:  # noqa: BLE001
        log(f"  {ticker}: funds_data unavailable ({str(e)[:60]})")
    return rec


def fetch_etfs(tickers, benchmark, max_age_days=1.0, workers=4):
    """NEW: raw records for ETFs (+ benchmark prices), cached like stock fundamentals."""
    tickers = list(dict.fromkeys(tickers))
    prices = load_prices(tickers + [benchmark])
    raw = {}

    def one(tk):
        path = _cache_path("ETF_" + tk)
        if os.path.exists(path) and (time.time() - os.path.getmtime(path)) < max_age_days * 86400:
            with open(path) as f:
                cached = json.load(f)
            if cached.get("schema", 1) >= C.CACHE_SCHEMA:          # CHANGED v2.2
                return tk, cached
        for attempt in range(3):
            try:
                rec = fetch_etf_fundamentals(tk)
                with open(path, "w") as f:
                    json.dump(rec, f)
                return tk, rec
            except Exception as e:  # noqa: BLE001
                log(f"  {tk}: attempt {attempt + 1} failed ({str(e)[:80]})")
                time.sleep(5 * (attempt + 1))
        return tk, None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for tk, rec in ex.map(one, tickers):
            if rec and tk in prices:
                rec = dict(rec)
                rec["close"] = series_to_json(prices[tk])
                raw[tk] = rec
    if benchmark in prices:
        raw[benchmark] = {"ticker": benchmark, "info": {"quoteType": "INDEX"},
                          "close": series_to_json(prices[benchmark])}
    return raw


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------
def save_snapshot(raw, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        json.dump(raw, f)


def load_snapshot(path):
    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Synthetic data (offline mode and tests)
# ---------------------------------------------------------------------------
def synthetic_record(ticker, sector="Information Technology", n_days=C.TD + 80, seed_day=None):
    seed = zlib.crc32(ticker.encode())
    r = np.random.default_rng(seed)
    end = pd.Timestamp(seed_day or date.today())
    idx = pd.bdate_range(end=end, periods=n_days)
    drift, vol = r.uniform(-0.0008, 0.0015), r.uniform(0.008, 0.025)
    # Prices continue deterministically so consecutive offline days look like history.
    day_noise = np.random.default_rng(seed + idx[-1].toordinal()).normal(0, vol * 0.3, n_days)
    px = r.uniform(30, 400) * np.exp(np.cumsum(r.normal(drift, vol, n_days) + day_noise * 0.05))
    rev, g, margin = r.uniform(5e9, 3e11), r.uniform(-0.10, 0.40), r.uniform(-0.05, 0.45)
    eps_now, up, dn = r.uniform(0.5, 12), int(r.integers(0, 15)), int(r.integers(0, 12))
    eps90 = eps_now * (1 + r.uniform(-0.10, 0.10))
    info = {
        "shortName": f"{ticker} (synthetic)", "quoteType": "EQUITY", "sector": sector,
        "sectorKey": "", "industry": "Synthetic", "marketCap": rev * r.uniform(1, 12),
        "currentPrice": float(px[-1]), "forwardPE": float(r.uniform(-10, 60)),
        "trailingPE": float(r.uniform(5, 70)), "pegRatio": None,
        "trailingPegRatio": float(r.uniform(0.5, 4)), "enterpriseToEbitda": float(r.uniform(4, 45)),
        "enterpriseToRevenue": float(r.uniform(0.5, 20)),
        "priceToSalesTrailing12Months": float(r.uniform(0.5, 20)),
        "priceToBook": float(r.uniform(0.8, 40)), "freeCashflow": rev * margin * 0.8,
        "operatingCashflow": rev * margin, "totalRevenue": rev, "ebitda": rev * (margin + 0.08),
        "revenueGrowth": g, "earningsGrowth": g * r.uniform(0.5, 2), "earningsQuarterlyGrowth": g,
        "grossMargins": margin + 0.25, "ebitdaMargins": margin + 0.08, "operatingMargins": margin,
        "profitMargins": margin * 0.8, "returnOnEquity": margin * r.uniform(0.5, 3),
        "returnOnAssets": margin * r.uniform(0.2, 0.8), "beta": float(r.uniform(0.5, 1.8)),
        "numberOfAnalystOpinions": int(r.integers(1, 50)), "recommendationMean": 2.0,
    }
    from .earnings import synthetic_info_fields                     # NEW v2.5: next earnings date
    info.update({k: v for k, v in synthetic_info_fields(ticker, end).items() if not k.startswith("_")})
    periods = ["0q", "+1q", "0y", "+1y"]
    return {
        "ticker": ticker, "fetched": "synthetic", "info": info,
        "close": {"dates": [d.strftime("%Y-%m-%d") for d in idx],
                  "values": [round(float(v), 4) for v in px]},
        "eps_trend": {p: {"current": eps_now * (1 + i * 0.1), "7daysAgo": eps_now,
                          "30daysAgo": eps_now * (1 + i * 0.1) * 0.99,
                          "60daysAgo": eps90, "90daysAgo": eps90 * (1 + i * 0.1)}
                      for i, p in enumerate(periods)},
        "eps_revisions": {p: {"upLast7days": up // 2, "upLast30days": up,
                              "downLast30days": dn, "downLast7Days": dn // 2} for p in periods},
        "earnings_estimate": {p: {"avg": eps_now, "growth": g * r.uniform(0.5, 1.5)} for p in periods},
        "revenue_estimate": {p: {"avg": rev, "growth": g * r.uniform(0.6, 1.2)} for p in periods},
        "revenue_annual": [rev, rev / (1 + g), rev / (1 + g) ** 2, rev / (1 + g) ** 3],
        "ebitda_annual": [rev * (margin + 0.08), rev / (1 + g) * (margin + 0.06)],
    }


def synthetic_etf_market(etfs, benchmark, stock_universe=None, as_of=None):
    """NEW: synthetic ETF records (offline mode / tests)."""
    raw = {}
    for tk, row in etfs.iterrows():
        base = synthetic_record(tk, "ETF", seed_day=as_of)
        r = np.random.default_rng(zlib.crc32(("etf" + tk).encode()))
        holdings = {}
        if row["holdings"] == "yahoo" and stock_universe is not None and len(stock_universe):
            picks = r.choice(list(stock_universe.index), size=min(10, len(stock_universe)), replace=False)
            w = r.dirichlet(np.ones(len(picks))) * r.uniform(0.4, 0.8)
            holdings = {str(p): float(x) for p, x in zip(picks, w)}
        raw[tk] = {"ticker": tk, "fetched": "synthetic", "close": base["close"], "holdings": holdings,
                   "expense": float(r.uniform(0.0003, 0.0075)),
                   "info": {"shortName": row["name"], "quoteType": "ETF", "category": row["category"],
                            "totalAssets": float(10 ** r.uniform(8.5, 11.8)),
                            "yield": float(r.uniform(0, 0.05)), "beta3Year": float(r.uniform(0.6, 1.5)),
                            "averageVolume": float(10 ** r.uniform(5, 7.5))}}
    raw[benchmark] = synthetic_record(benchmark, "Index", seed_day=as_of)
    raw[benchmark]["info"]["quoteType"] = "INDEX"
    return raw


def synthetic_market(universe, benchmark, as_of=None):
    raw = {tk: synthetic_record(tk, row["sector"], seed_day=as_of) for tk, row in universe.iterrows()}
    for tk, row in universe.iterrows():
        raw[tk]["info"]["shortName"] = row["name"]
    raw[benchmark] = synthetic_record(benchmark, "Index", seed_day=as_of)
    raw[benchmark]["info"]["quoteType"] = "INDEX"
    return raw
