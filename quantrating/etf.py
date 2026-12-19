"""NEW (v2.1): ETF quant ratings.

ETFs are graded A+..F against the other ETFs of the same market on six factors:
  momentum   - 1/3/6/12-month returns vs the benchmark, price vs 50/200-day average
  expenses   - expense ratio (lower is better)
  dividends  - distribution yield
  risk       - 1-year volatility, 1-year max drawdown, 3-year beta (lower risk is better)
  liquidity  - assets under management and average daily dollar volume
  holdings   - weighted average Quant Score of the ETF's stock holdings, taken from
               this engine's own stock ratings (e.g. QQQ = Nasdaq-100 members)

Holdings rules (column `holdings` of universes/<market>_etfs.csv):
  index:SP500:cap        members of an index tag, market-cap weighted (or :equal)
  sector:us:Energy[:N]   one GICS sector of a market (S&P 500 members for US), cap weighted,
                         optional top N
  top:in:50              N largest stocks of a market by market cap
  rank:in:51-100         stocks ranked 51..100 by market cap
  yahoo                  the fund's top holdings reported by Yahoo Finance (funds_data)
  none                   no stock holdings (gold, bonds) -> holdings factor not graded
"""
import json
import math
import os

import numpy as np
import pandas as pd

from . import config as C
from .data import close_series, fnum, log
from .metrics import price_metrics
from .scoring import _rank_pct, to_grade, to_rating
from .volatility import close_vol_metrics                 # NEW v2.4


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def max_drawdown(close, days=C.TD):
    s = close.iloc[-days:]
    if len(s) < 20:
        return float("nan")
    return float((s / s.cummax() - 1).min())


def expense_ratio(rec):
    e = fnum(rec.get("expense"))
    if not math.isnan(e) and e > 0:
        return e if e < 0.2 else e / 100           # fraction; guard against percent units
    info = rec.get("info") or {}
    v = fnum(info.get("netExpenseRatio"))          # yfinance reports this one in percent (QQQ: 0.2)
    if not math.isnan(v) and v > 0:
        return v / 100
    v = fnum(info.get("annualReportExpenseRatio"))  # fraction
    if not math.isnan(v) and v > 0:
        return v if v < 0.2 else v / 100
    return float("nan")


def dividend_yield(rec):
    info = rec.get("info") or {}
    for k in ("yield", "trailingAnnualDividendYield", "dividendYield"):
        v = fnum(info.get(k))
        if not math.isnan(v):
            return v / 100 if v > 0.25 else v       # some fields are in percent
    return float("nan")


def etf_metric_row(rec, bench):
    info = rec.get("info") or {}
    close = close_series(rec)
    m = price_metrics(close, bench)
    out = {k: m[k] for k in ("ret_1m", "ret_3m", "ret_6m", "ret_12m", "px_vs_sma50",
                             "px_vs_sma200", "vol_1y")}
    out["max_dd_1y"] = max_drawdown(close)
    vm = close_vol_metrics(close, bench)                  # NEW v2.4: same volatility set as stocks
    out.update({k: vm[k] for k in ("hv_20d", "hv_60d", "downside_dev_1y", "beta_1y",
                                   "hv20_pct", "vol_regime")})
    out["beta_3y"] = fnum(info.get("beta3Year"))
    out["expense_ratio"] = expense_ratio(rec)
    out["div_yield"] = dividend_yield(rec)
    aum = fnum(info.get("totalAssets"))
    out["aum"] = aum
    out["log_aum"] = math.log10(aum) if aum and aum > 0 else float("nan")
    vol = fnum(info.get("averageVolume"))
    px = float(close.iloc[-1]) if len(close) else float("nan")
    out["price"] = px
    out["log_dollar_volume"] = math.log10(vol * px) if vol and vol > 0 and px > 0 else float("nan")
    return out


# ---------------------------------------------------------------------------
# Holdings -> weighted stock quant score
# ---------------------------------------------------------------------------
def _cap_weights(df):
    mc = df["market_cap"].astype(float).where(lambda s: s > 0)
    if mc.notna().sum() == 0:
        return pd.Series(1.0 / len(df), index=df.index)
    return (mc.fillna(mc.median()) / mc.fillna(mc.median()).sum())


def resolve_holdings(rule, rec, stock_results):
    """Return (weights Series ticker->weight, coverage base) for an ETF holdings rule.

    stock_results: {market: DataFrame of stock ratings (index ticker)}.
    """
    rule = str(rule or "none").strip()
    parts = rule.split(":")
    kind = parts[0]
    if kind == "none":
        return pd.Series(dtype=float), "none"
    if kind == "yahoo":
        h = {str(k).upper(): fnum(v) for k, v in (rec.get("holdings") or {}).items()}
        h = {k: v for k, v in h.items() if not math.isnan(v) and v > 0}
        return pd.Series(h, dtype=float), "fund"            # weights are fractions of the fund
    if kind == "index":                                      # index:TAG:cap|equal
        tag, how = parts[1], (parts[2] if len(parts) > 2 else "cap")
        frames = [r for r in stock_results.values() if "indices" in r.columns]
        df = pd.concat(frames) if frames else pd.DataFrame()
        if df.empty:
            return pd.Series(dtype=float), "index"
        df = df[df["indices"].astype(str).str.split(";").map(lambda x: tag in x)]
        if df.empty:
            return pd.Series(dtype=float), "index"
        w = _cap_weights(df) if how == "cap" else pd.Series(1.0 / len(df), index=df.index)
        return w, "index"
    mkt = parts[1] if len(parts) > 1 else "us"
    df = stock_results.get(mkt)
    if df is None or df.empty:
        return pd.Series(dtype=float), kind
    if kind == "sector":                                     # sector:us:Energy[:N]
        sector = parts[2]
        sub = df[df["sector"] == sector]
        if mkt == "us" and "indices" in sub.columns:         # sector SPDRs hold S&P 500 names
            sp = sub[sub["indices"].astype(str).str.contains("SP500")]
            sub = sp if len(sp) else sub
        if len(parts) > 3:
            sub = sub.sort_values("market_cap", ascending=False).head(int(parts[3]))
        return (_cap_weights(sub) if len(sub) else pd.Series(dtype=float)), "index"
    if kind in ("top", "rank"):
        ranked = df.sort_values("market_cap", ascending=False)
        if kind == "top":
            sub = ranked.head(int(parts[2]))
        else:
            a, b = [int(x) for x in parts[2].split("-")]
            sub = ranked.iloc[a - 1:b]
        return (_cap_weights(sub) if len(sub) else pd.Series(dtype=float)), "index"
    log(f"  unknown holdings rule: {rule}")
    return pd.Series(dtype=float), "none"


def holdings_score(rule, rec, stock_results):
    """Weighted average quant score of rated holdings.

    Returns dict(score, coverage, n, top) where `top` lists the 15 largest holdings
    as [ticker, weight, score, rating].
    """
    w, base = resolve_holdings(rule, rec, stock_results)
    if w.empty:
        return {"score": float("nan"), "coverage": 0.0, "n": 0, "top": [], "rule": rule}
    all_res = pd.concat([r[["quant_score", "quant_rating"]] for r in stock_results.values()
                         if r is not None and not r.empty])
    all_res = all_res[~all_res.index.duplicated()]
    sc = all_res["quant_score"].reindex(w.index)
    rated = sc.notna()
    covered = float(w[rated].sum())
    coverage = covered if base == "fund" else covered / float(w.sum())
    score = float((w[rated] * sc[rated]).sum() / covered) if covered > 0 else float("nan")
    top = []
    for t, wt in w.sort_values(ascending=False).head(15).items():
        s = sc.get(t)
        top.append([t, round(float(wt), 4), None if pd.isna(s) else round(float(s), 2),
                    all_res["quant_rating"].get(t) if t in all_res.index else None])
    return {"score": score, "coverage": coverage, "n": int(len(w)), "top": top, "rule": rule}


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def build_etf_table(raw, benchmark, etfs, stock_results):
    bench = close_series(raw.get(benchmark)) if benchmark in raw else None
    rows, holdings = [], {}
    for tk, meta in etfs.iterrows():
        rec = raw.get(tk)
        if not rec or len(close_series(rec)) < 30:
            log(f"  ETF {tk}: no price history - skipped")
            continue
        m = etf_metric_row(rec, bench)
        h = holdings_score(meta["holdings"], rec, stock_results)
        holdings[tk] = h
        m["holdings_score"] = h["score"] if h["coverage"] >= C.ETF_MIN_HOLDINGS_COVERAGE else float("nan")
        m["holdings_coverage"] = h["coverage"]
        info = rec.get("info") or {}
        m.update({"ticker": tk, "name": meta["name"], "category": meta["category"],
                  "yahoo_category": info.get("category") or "", "currency": info.get("currency") or ""})
        rows.append(m)
    if not rows:
        return pd.DataFrame(), holdings
    return pd.DataFrame(rows).set_index("ticker"), holdings


def score_etfs(mt, weights=None):
    weights = weights or C.ETF_WEIGHTS
    out = mt[["name", "category", "price", "aum", "expense_ratio", "div_yield",
              "holdings_coverage"]].copy()
    for c in ("vol_1y", "hv_20d", "hv_60d", "downside_dev_1y", "max_dd_1y", "beta_1y",
              "hv20_pct", "vol_regime"):                   # NEW v2.4: volatility (display)
        if c in mt.columns:
            out[c] = mt[c]
    pct = pd.DataFrame(index=mt.index)
    for f, metrics in C.ETF_FACTORS.items():
        for m, sign in metrics.items():
            pct[m] = _rank_pct(mt[m].astype(float), sign)
        raw = pct[list(metrics)].mean(axis=1, skipna=True)
        out[f] = _rank_pct(raw, +1)
        out[f + "_grade"] = out[f].map(to_grade)
    fac = out[C.ETF_FACTOR_NAMES]
    w = pd.Series(weights)[C.ETF_FACTOR_NAMES]
    avail = fac.notna().mul(w, axis=1).sum(axis=1)
    comp = fac.fillna(0).mul(w, axis=1).sum(axis=1) / avail.replace(0, np.nan)
    out["n_factors"] = fac.notna().sum(axis=1)
    comp = comp.where(out["n_factors"] >= C.ETF_MIN_FACTORS)
    out["composite"] = comp
    sd = comp.std(ddof=0)
    z = (comp - comp.mean()) / (sd if sd and not math.isnan(sd) else 1.0)
    out["quant_score"] = (3 + 2 * np.tanh(C.SCORE_K * z)).round(2)
    out["quant_rating"] = out["quant_score"].map(to_rating)
    out["holdings_score"] = mt["holdings_score"]
    return out, pct


def rate_etfs(market, raw, stock_results):
    """Full ETF pipeline for one market -> (results, metrics, percentiles, holdings)."""
    from .data import load_etf_universe
    etfs = load_etf_universe(market)
    if etfs.empty:
        return None
    mt, holdings = build_etf_table(raw, C.MARKETS[market]["benchmark"], etfs, stock_results)
    if mt.empty:
        return None
    res, pct = score_etfs(mt)
    return res, mt, pct, holdings


def load_stock_results(out_root, markets=("us", "in")):
    """Latest stock ratings of each market from outputs/<m>/latest_ratings.csv."""
    res = {}
    for m in markets:
        p = os.path.join(out_root, m, "latest_ratings.csv")
        if os.path.exists(p):
            df = pd.read_csv(p, index_col=0)
            if "indices" not in df.columns:          # outputs written before v2.1
                from .data import load_universe
                df["indices"] = load_universe(m)["indices"].reindex(df.index).fillna("")
            res[m] = df
    return res


def save_etf_outputs(market, as_of, res, mt, pct, holdings, out_root, history_root):
    od = os.path.join(out_root, market)
    os.makedirs(od, exist_ok=True)
    res.to_csv(os.path.join(od, "etf_ratings.csv"))
    mt.to_csv(os.path.join(od, "etf_metrics.csv"))
    pct.to_csv(os.path.join(od, "etf_percentiles.csv"))
    with open(os.path.join(od, "etf_holdings.json"), "w") as f:
        json.dump({k: {**v, "score": None if math.isnan(v["score"]) else v["score"]}
                   for k, v in holdings.items()}, f)
    hd = os.path.join(history_root, market + "_etf")
    os.makedirs(hd, exist_ok=True)
    cols = ["quant_score", "quant_rating"] + [f + "_grade" for f in C.ETF_FACTOR_NAMES] + ["vol_1y"]   # CHANGED v2.4
    res[cols].to_csv(os.path.join(hd, f"{as_of}.csv"))
