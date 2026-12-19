"""Percentiles, factor grades, composite score, caps and ratings."""
import math

import numpy as np
import pandas as pd

from . import config as C


# NEW v2.4: volatility columns carried from the metric table into the results (display only)
VOL_COLS = ["hv_20d", "hv_60d", "downside_dev_1y", "max_dd_1y", "beta_1y", "hv20_pct", "vol_regime"]
# NEW v2.5: earnings-date columns (display only)
EARN_COLS = ["next_earnings", "earn_timing", "earn_date_est"]


def to_grade(pct):
    if pct is None or (isinstance(pct, float) and math.isnan(pct)):
        return "NA"
    for cut, g in C.GRADE_CUTS:
        if pct >= cut:
            return g
    return "F"


def grade_rank(g):
    return C.GRADE_ORDER.index(g) if g in C.GRADE_ORDER else -1


def to_rating(score):
    if score is None or (isinstance(score, float) and math.isnan(score)):
        return "Not Rated"
    for cut, label in C.RATING_BANDS:
        if score >= cut:
            return label
    return "Strong Sell"


def _rank_pct(values, sign, winsor=True):
    """0..100 percentile of a 1-D series (higher = better); NaN stays NaN."""
    valid = values.dropna()
    if valid.empty:
        return values * np.nan
    finite = valid[np.isfinite(valid)]
    if winsor and len(finite) >= 5:
        lo, hi = finite.quantile(0.05), finite.quantile(0.95)
        valid = valid.where(~np.isfinite(valid), valid.clip(lo, hi))
    v = sign * valid
    if len(v) == 1:
        r = pd.Series(50.0, index=v.index)
    else:
        r = (v.rank(method="average") - 1) / (len(v) - 1) * 100
    return r.reindex(values.index)


def _prep(df, col):
    x = df[col].astype(float).copy()
    if col in C.NEG_IS_WORST:
        x = x.where(~(x <= 0), np.inf)        # losses -> worst valuation
    return x


def sector_percentile(df, col, sign):
    """Percentile of a metric within each sector (column 'sector')."""
    x = _prep(df, col)
    return x.groupby(df["sector"], group_keys=False).apply(lambda s: _rank_pct(s, sign))


def market_percentile(df, col, sign):
    return _rank_pct(_prep(df, col), sign)


def blended_percentile(df, col, sign, sector_weight=None):
    """sector_weight * sector percentile + (1 - sector_weight) * market percentile.

    Small sectors (< MIN_SECTOR_SIZE stocks with data) lean on the market percentile
    in proportion to their size, so one or two peers cannot produce an A+ or an F.
    """
    w = C.SECTOR_WEIGHT if sector_weight is None else sector_weight
    sp = sector_percentile(df, col, sign)
    mp = market_percentile(df, col, sign)
    n = df[col].notna().groupby(df["sector"]).transform("sum")
    w_eff = w * np.minimum(1.0, n / C.MIN_SECTOR_SIZE)
    out = w_eff * sp + (1 - w_eff) * mp
    return out.where(sp.notna() | mp.notna())


def score_universe(mt, weights=None, sector_weight=None, require_analysts=True):
    weights = weights or C.WEIGHTS
    cols = ["name", "sector", "industry", "market_cap", "price", "currency", "n_analysts", "vol_1y"]
    if "indices" in mt.columns:                       # NEW: carry index tags into the results
        cols.insert(2, "indices")
    cols += [c for c in VOL_COLS if c in mt.columns]  # NEW v2.4: volatility columns
    cols += [c for c in EARN_COLS if c in mt.columns]  # NEW v2.5: earnings dates
    out = mt[cols].copy()
    pct = pd.DataFrame(index=mt.index)
    for factor, metrics in C.FACTORS.items():
        cols = list(metrics)
        for m, sign in metrics.items():
            pct[m] = blended_percentile(mt, m, sign, sector_weight)
        present = pct[cols].notna().sum(axis=1)
        raw = pct[cols].mean(axis=1, skipna=True)
        raw[present < max(1, math.ceil(C.MIN_METRIC_SHARE * len(cols)))] = np.nan
        out[f"{factor}_raw"] = raw
        tmp = pd.DataFrame({"f": raw, "sector": mt["sector"]})
        out[factor] = blended_percentile(tmp, "f", +1, sector_weight)
        out[f"{factor}_grade"] = out[factor].map(to_grade)

    fac = out[C.FACTOR_NAMES]
    w = pd.Series(weights)[C.FACTOR_NAMES]
    avail = fac.notna().mul(w, axis=1)
    comp = fac.fillna(0).mul(w, axis=1).sum(axis=1) / avail.sum(axis=1).replace(0, np.nan)
    vol_pct = mt["vol_1y"].groupby(mt["sector"]).rank(pct=True).fillna(0.5)
    out["vol_sector_pct"] = (mt["vol_1y"].groupby(mt["sector"]).rank(pct=True) * 100).round(0)   # NEW v2.4
    size_pct = np.log10(mt["market_cap"].where(mt["market_cap"] > 0)).rank(pct=True).fillna(0.5)
    comp = comp - C.RISK_PENALTY * vol_pct + C.SIZE_TILT * size_pct
    out["n_factors"] = fac.notna().sum(axis=1)
    comp = comp.where(out["n_factors"] >= C.MIN_FACTORS)
    out["composite"] = comp

    mu, sd = comp.mean(), comp.std(ddof=0)
    z = (comp - mu) / (sd if sd and not math.isnan(sd) else 1.0)
    score = 3 + 2 * np.tanh(C.SCORE_K * z)

    reasons, capped = [], []
    for tk in out.index:
        why = [f"{f} {out.at[tk, f + '_grade']}" for f, worst in C.CAP_RULES.items()
               if out.at[tk, f + "_grade"] != "NA"
               and grade_rank(out.at[tk, f + "_grade"]) <= grade_rank(worst)]
        reasons.append(", ".join(why))
        s = score.get(tk, np.nan)
        capped.append(bool(why) and not math.isnan(s) and s > C.HOLD_CAP)
    out["cap_reason"] = reasons
    out["capped"] = capped
    score = score.where(~out["capped"], C.HOLD_CAP)

    eligible = mt["quote_type"].isin(["EQUITY", ""]) & out["n_factors"].ge(C.MIN_FACTORS)
    if require_analysts:
        eligible &= mt["n_analysts"].fillna(0) >= 1
    out["eligible"] = eligible
    out["quant_score"] = score.round(2).where(eligible)
    out["quant_rating"] = out["quant_score"].map(to_rating)
    return out, pct
