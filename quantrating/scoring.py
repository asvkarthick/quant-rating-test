"""Percentiles, factor grades, composite score, caps and ratings."""
import math

import numpy as np
import pandas as pd

from . import config as C


# NEW v2.4: volatility columns carried from the metric table into the results (display only)
VOL_COLS = ["hv_20d", "hv_60d", "downside_dev_1y", "max_dd_1y", "beta_1y", "hv20_pct", "vol_regime",
            "bb_pct_b", "bb_width", "bb_width_pct", "bb_state"]          # CHANGED v2.8: + Bollinger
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


def _group_rank_pct(x, keys, sign, winsor=True):
    """CHANGED v2.9: vectorised _rank_pct within groups (same result, ~20x faster).
    Winsorise finite values at the group's 5th/95th percentile (groups with >= 5 finite
    values), then (rank - 1) / (N - 1) * 100 with average ranks; a group of one gets 50."""
    keys = pd.Series(keys, index=x.index)
    fin = x.where(np.isfinite(x))
    if winsor:
        g = fin.groupby(keys)
        nf = g.transform("count")
        lo = keys.map(g.quantile(0.05))
        hi = keys.map(g.quantile(0.95))
        clip = np.isfinite(x) & (nf >= 5)
        x = x.where(~clip, x.clip(lo, hi, axis=0))
    v = sign * x
    gv = v.groupby(keys)
    n = gv.transform("count")
    r = (gv.rank(method="average") - 1) / (n - 1) * 100
    r = r.where(n != 1, 50.0)
    return r.where(v.notna() & keys.notna())


def sector_percentile(df, col, sign):
    """Percentile of a metric within each sector (column 'sector')."""
    return _group_rank_pct(_prep(df, col), df["sector"], sign)


def market_percentile(df, col, sign):
    return _rank_pct(_prep(df, col), sign)


def industry_percentile(df, col, sign):
    """NEW v2.8 (S6): percentile within each (sector, industry) group."""
    key = df["sector"].astype(str) + "|" + df["industry"].fillna("").astype(str)
    return _group_rank_pct(_prep(df, col), key, sign)


def industry_weight(df, col, k=None):
    """NEW v2.8 (S6): shrinkage weight n / (n + k) of each stock's industry group (0 if unknown)."""
    k = C.INDUSTRY_K if k is None else k
    if not k or "industry" not in df.columns:
        return pd.Series(0.0, index=df.index)
    ind = df["industry"].fillna("").astype(str)
    key = df["sector"].astype(str) + "|" + ind
    n = df[col].notna().groupby(key).transform("sum").astype(float)
    return (n / (n + k)).where(ind != "", 0.0)


def blended_percentile(df, col, sign, sector_weight=None, industry_k=None):
    """sector_weight * sector percentile + (1 - sector_weight) * market percentile.

    Small sectors (< MIN_SECTOR_SIZE stocks with data) lean on the market percentile
    in proportion to their size, so one or two peers cannot produce an A+ or an F.
    CHANGED v2.8 (S6): when the frame has an 'industry' column, the industry percentile is
    blended in with weight n/(n+INDUSTRY_K) (n = industry members with data).
    """
    w = C.SECTOR_WEIGHT if sector_weight is None else sector_weight
    sp = sector_percentile(df, col, sign)
    mp = market_percentile(df, col, sign)
    n = df[col].notna().groupby(df["sector"]).transform("sum")
    w_eff = w * np.minimum(1.0, n / C.MIN_SECTOR_SIZE)
    out = w_eff * sp + (1 - w_eff) * mp
    k = C.INDUSTRY_K if industry_k is None else industry_k
    if k and "industry" in df.columns:
        wi = industry_weight(df, col, k)
        if (wi > 0).any():                       # CHANGED v2.9: skip when no industry labels
            ip = industry_percentile(df, col, sign)
            out = (wi * ip + (1 - wi) * out).where(ip.notna(), out)
    return out.where(sp.notna() | mp.notna())


def _band(score):
    for k, (cut, _) in enumerate(C.RATING_BANDS):
        if score >= cut:
            return k
    return len(C.RATING_BANDS)


def stable_rating(score, prev_rating, capped=False, margin=None):
    """NEW v2.8 (S2): rating with hysteresis -> (rating, held).

    Keep last night's rating while the score is inside that band widened by `margin` on
    both sides; otherwise take the rating of today's score. A capped stock, a Not Rated
    stock or a missing previous rating always takes today's rating."""
    margin = C.RATING_HYSTERESIS if margin is None else margin
    raw = to_rating(score)
    labels = [lab for _, lab in C.RATING_BANDS] + ["Strong Sell"]
    if (not margin or capped or raw == "Not Rated" or not isinstance(prev_rating, str)
            or prev_rating not in labels or prev_rating == raw):
        return raw, False
    k = labels.index(prev_rating)
    lo = C.RATING_BANDS[k][0] if k < len(C.RATING_BANDS) else -np.inf
    hi = C.RATING_BANDS[k - 1][0] if k > 0 else np.inf
    if lo - margin <= score < hi + margin:
        return prev_rating, True
    return raw, False


def apply_hysteresis(res, prev, margin=None):
    """NEW v2.8 (S2): set quant_rating (stable), quant_rating_raw and rating_held on `res`.
    prev: last night's history frame (index ticker, column quant_rating) or None."""
    res = res.copy()
    res["quant_rating_raw"] = res["quant_rating"]
    held, rating = [], []
    for tk, r in res.iterrows():
        p = prev.at[tk, "quant_rating"] if prev is not None and tk in prev.index else None
        s = r["quant_score"]
        if s is None or (isinstance(s, float) and math.isnan(s)):
            rating.append(r["quant_rating"]); held.append(False); continue
        rt, h = stable_rating(float(s), p, bool(r.get("capped", False)), margin)
        rating.append(rt); held.append(h)
    res["quant_rating"] = rating
    res["rating_held"] = held
    return res


def score_universe(mt, weights=None, sector_weight=None, require_analysts=True, factors=None):
    """CHANGED v2.9: `factors` ({factor: {metric: sign}}) replaces config.FACTORS (the backtest
    uses the point-in-time metric set config.BT_FACTORS)."""
    weights = weights or C.WEIGHTS
    factors = factors or C.FACTORS
    cols = ["name", "sector", "industry", "market_cap", "price", "currency", "n_analysts", "vol_1y"]
    if "indices" in mt.columns:                       # NEW: carry index tags into the results
        cols.insert(2, "indices")
    cols += [c for c in VOL_COLS if c in mt.columns]  # NEW v2.4: volatility columns
    cols += [c for c in EARN_COLS if c in mt.columns]  # NEW v2.5: earnings dates
    out = mt[cols].copy()
    pct = pd.DataFrame(index=mt.index)
    for factor, metrics in factors.items():
        cols = list(metrics)
        for m, sign in metrics.items():
            pct[m] = blended_percentile(mt, m, sign, sector_weight)
        present = pct[cols].notna().sum(axis=1)
        raw = pct[cols].mean(axis=1, skipna=True)
        raw[present < max(1, math.ceil(C.MIN_METRIC_SHARE * len(cols)))] = np.nan
        out[f"{factor}_raw"] = raw
        tmp = pd.DataFrame({"f": raw, "sector": mt["sector"]})
        if "industry" in mt.columns:                       # NEW v2.8 (S6)
            tmp["industry"] = mt["industry"]
        out[factor] = blended_percentile(tmp, "f", +1, sector_weight)
        out[f"{factor}_grade"] = out[factor].map(to_grade)

    fac = out[C.FACTOR_NAMES]
    w = pd.Series(weights)[C.FACTOR_NAMES]
    avail = fac.notna().mul(w, axis=1)
    comp = fac.fillna(0).mul(w, axis=1).sum(axis=1) / avail.sum(axis=1).replace(0, np.nan)
    vol_pct = mt["vol_1y"].groupby(mt["sector"]).rank(pct=True).fillna(0.5)
    out["vol_sector_pct"] = (mt["vol_1y"].groupby(mt["sector"]).rank(pct=True) * 100).round(0)   # NEW v2.4
    size_pct = np.log10(mt["market_cap"].where(mt["market_cap"] > 0)).rank(pct=True).fillna(0.5)
    out["wmean"] = comp                                           # NEW v2.8 (S3): explain
    out["risk_adj"] = -C.RISK_PENALTY * vol_pct
    out["size_adj"] = C.SIZE_TILT * size_pct
    comp = comp - C.RISK_PENALTY * vol_pct + C.SIZE_TILT * size_pct
    out["n_factors"] = fac.notna().sum(axis=1)
    comp = comp.where(out["n_factors"] >= C.MIN_FACTORS)
    out["composite"] = comp

    mu, sd = comp.mean(), comp.std(ddof=0)
    z = (comp - mu) / (sd if sd and not math.isnan(sd) else 1.0)
    out.attrs["comp_mean"], out.attrs["comp_sd"] = float(mu), float(sd)   # NEW v2.8 (S3)
    out["z"] = z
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
