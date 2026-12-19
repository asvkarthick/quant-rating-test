"""Turn raw yfinance records into one row of metrics per stock."""
import math

import numpy as np
import pandas as pd

from . import config as C
from .data import close_series, fnum, log
from .volatility import close_vol_metrics
from .earnings import next_from_info                                  # NEW v2.5                 # NEW v2.4


def safe_div(a, b):
    a, b = fnum(a), fnum(b)
    if math.isnan(a) or math.isnan(b) or b == 0:
        return float("nan")
    return a / b


def trailing_return(s, days, skip=0):
    if len(s) <= days:
        return float("nan")
    return float(s.iloc[-1 - skip] / s.iloc[-1 - days] - 1)


def price_metrics(close, bench=None):
    """Momentum metrics; returns are in excess of the benchmark when given."""
    m = {}
    windows = [("ret_1m", 21, 0), ("ret_3m", 63, 0), ("ret_6m", 126, 0),
               ("ret_9m", 189, 0), ("ret_12m", 252, 0), ("ret_12m_ex1m", 252, 21)]
    for name, d, skip in windows:
        r = trailing_return(close, d, skip)
        if bench is not None and len(bench):
            b = bench.reindex(close.index).ffill()
            r = r - trailing_return(b.dropna(), d, skip)
        m[name] = r
    for n in (50, 200):
        m[f"px_vs_sma{n}"] = (float(close.iloc[-1] / close.iloc[-n:].mean() - 1)
                              if len(close) >= n else float("nan"))
    rets = np.log(close).diff().dropna().iloc[-C.TD:]
    m["vol_1y"] = float(rets.std() * math.sqrt(C.TD)) if len(rets) > 20 else float("nan")
    return m


def _get(d, period, *cols):
    row = (d or {}).get(period) or {}
    lower = {k.lower(): v for k, v in row.items()}
    for c in cols:
        if c.lower() in lower:
            return fnum(lower[c.lower()])
    return float("nan")


def revision_metrics(rec):
    rv, tr, re_ = rec.get("eps_revisions"), rec.get("eps_trend"), rec.get("revenue_estimate")
    nets, n_tot, seen = 0.0, 0.0, False
    for p in ("0q", "+1q", "0y", "+1y"):
        up, dn = _get(rv, p, "upLast30days"), _get(rv, p, "downLast30days")
        if not (math.isnan(up) and math.isnan(dn)):
            seen = True
            up, dn = (0 if math.isnan(up) else up), (0 if math.isnan(dn) else dn)
            nets += up - dn
            n_tot += up + dn
    n_an = fnum((rec.get("info") or {}).get("numberOfAnalystOpinions"))
    denom = max(0 if math.isnan(n_an) else n_an, n_tot, 1)
    m = {"eps_up_down_30d": nets / denom if seen else float("nan")}

    def pct_chg(period, ago):
        cur, old = _get(tr, period, "current"), _get(tr, period, ago)
        if math.isnan(cur) or math.isnan(old) or old == 0:
            return float("nan")
        return (cur - old) / abs(old)

    m["eps_chg_fy1_90d"] = pct_chg("0y", "90daysAgo")
    m["eps_chg_fy2_90d"] = pct_chg("+1y", "90daysAgo")
    m["eps_chg_q1_30d"] = pct_chg("0q", "30daysAgo")
    g0, g1 = _get(re_, "0y", "growth"), _get(re_, "+1y", "growth")
    m["rev_chg_fy1"] = g1 - g0 if not (math.isnan(g0) or math.isnan(g1)) else float("nan")
    return m


def fundamental_metrics(rec):
    i = rec.get("info") or {}
    peg = fnum(i.get("pegRatio"))
    if math.isnan(peg):
        peg = fnum(i.get("trailingPegRatio"))
    m = {
        "pe_fwd": fnum(i.get("forwardPE")),
        "pe_ttm": fnum(i.get("trailingPE")),
        "peg": peg,
        "ev_ebitda": fnum(i.get("enterpriseToEbitda")),
        "ev_sales": fnum(i.get("enterpriseToRevenue")),
        "ps_ttm": fnum(i.get("priceToSalesTrailing12Months")),
        "pb": fnum(i.get("priceToBook")),
        "p_fcf": safe_div(i.get("marketCap"), i.get("freeCashflow")),
        "rev_growth_yoy": fnum(i.get("revenueGrowth")),
        "eps_growth_yoy": fnum(i.get("earningsGrowth")),
        "rev_growth_fwd": _get(rec.get("revenue_estimate"), "+1y", "growth"),
        "eps_growth_fwd": _get(rec.get("earnings_estimate"), "+1y", "growth"),
        "gross_margin": fnum(i.get("grossMargins")),
        "ebitda_margin": fnum(i.get("ebitdaMargins")),
        "op_margin": fnum(i.get("operatingMargins")),
        "net_margin": fnum(i.get("profitMargins")),
        "roe": fnum(i.get("returnOnEquity")),
        "roa": fnum(i.get("returnOnAssets")),
        "fcf_margin": safe_div(i.get("freeCashflow"), i.get("totalRevenue")),
    }
    if math.isnan(m["eps_growth_yoy"]):
        m["eps_growth_yoy"] = fnum(i.get("earningsQuarterlyGrowth"))
    if m["pb"] < 0:
        m["pb"] = float("nan")
    # Banks and insurers report no gross/EBITDA margin: zeros there are "not reported".
    for k in ("gross_margin", "ebitda_margin"):
        if m[k] == 0:
            m[k] = float("nan")
    rev = [v for v in rec.get("revenue_annual") or [] if not math.isnan(v)]
    m["rev_cagr_3y"] = ((rev[0] / rev[3]) ** (1 / 3) - 1
                        if len(rev) >= 4 and rev[3] > 0 and rev[0] > 0 else float("nan"))
    eb = [v for v in rec.get("ebitda_annual") or [] if not math.isnan(v)]
    m["ebitda_growth_yoy"] = ((eb[0] - eb[1]) / abs(eb[1])
                              if len(eb) >= 2 and eb[1] != 0 else float("nan"))
    return m


def sector_for(rec, universe=None):
    tk = rec.get("ticker")
    if universe is not None and tk in universe.index:
        return universe.at[tk, "sector"]
    info = rec.get("info") or {}
    key = info.get("sectorKey") or ""
    if key in C.YAHOO_SECTOR_MAP:
        return C.YAHOO_SECTOR_MAP[key]
    s = info.get("sector") or "Unknown"
    return {"Technology": "Information Technology", "Healthcare": "Health Care",
            "Financial Services": "Financials", "Consumer Cyclical": "Consumer Discretionary",
            "Consumer Defensive": "Consumer Staples", "Basic Materials": "Materials"}.get(s, s)


def build_metric_table(raw, benchmark, universe=None):
    bench = close_series(raw.get(benchmark)) if benchmark in raw else None
    rows = []
    for tk, rec in raw.items():
        if tk == benchmark:
            continue
        info = rec.get("info") or {}
        close = close_series(rec)
        if len(close) < 30:
            log(f"  {tk}: not enough price history - skipped")
            continue
        name = info.get("shortName") or info.get("longName") or tk
        if universe is not None and tk in universe.index:
            name = universe.at[tk, "name"]
        indices = ""                                             # NEW: index membership tags
        if universe is not None and tk in universe.index and "indices" in universe.columns:
            indices = universe.at[tk, "indices"]
        row = {"ticker": tk, "name": name, "sector": sector_for(rec, universe), "indices": indices,
               "industry": info.get("industry") or "",
               "quote_type": info.get("quoteType") or "",
               "market_cap": fnum(info.get("marketCap")), "price": float(close.iloc[-1]),
               "currency": info.get("currency") or "",
               "n_analysts": fnum(info.get("numberOfAnalystOpinions")),
               "beta": fnum(info.get("beta"))}
        row.update(fundamental_metrics(rec))
        row.update(price_metrics(close, bench))
        vm = close_vol_metrics(close, bench)               # NEW v2.4: volatility metrics
        vm.pop("vol_1y")                                   # keep price_metrics' vol_1y (used by scoring)
        row.update(vm)
        row.update(revision_metrics(rec))
        ne = next_from_info(info, tk, today=close.index[-1])          # NEW v2.5: next earnings date
        row.update({"next_earnings": ne.get("date", ""), "earn_timing": ne.get("timing", ""),
                    "earn_date_est": ne.get("estimated")})
        rows.append(row)
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).set_index("ticker")
