"""NEW v2.8 (S3): explain a quant score as an exact, additive breakdown.

The composite is a weighted mean of the graded factor percentiles, so it splits exactly:

    weighted mean = 50 + sum_f (w_f / sum of graded w) * (pct_f - 50)
    composite     = weighted mean + risk_adj + size_adj
    z             = (composite - market mean) / market sd
    score         = 3 + 2 * tanh(SCORE_K * z), capped at HOLD_CAP by the weakest-link rule

`python -m quantrating explain MAR` prints it; the website draws it as a waterfall.
"""
import json
import math
import os

import numpy as np
import pandas as pd

from . import config as C


def _f(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f


def contributions(row, weights=None):
    """{factor: contribution} for one results row (NaN factor -> not included)."""
    w = pd.Series(weights or C.WEIGHTS)[C.FACTOR_NAMES]
    pct = pd.Series({f: _f(row.get(f)) for f in C.FACTOR_NAMES})
    avail = pct.notna()
    if not avail.any():
        return {}
    share = w[avail] / w[avail].sum()
    return {f: float(share[f] * (pct[f] - 50)) for f in share.index}


def explain_row(tk, row, pct_row=None, metric_row=None, comp_mean=None, comp_sd=None):
    c = contributions(row)
    wmean = 50 + sum(c.values()) if c else float("nan")
    comp = _f(row.get("composite"))
    risk, size = _f(row.get("risk_adj")), _f(row.get("size_adj"))
    combined = math.isnan(risk) or math.isnan(size)
    if combined:                                             # outputs from before v2.8
        risk, size = (comp - wmean if not math.isnan(comp) else float("nan")), 0.0
    mu, sd = _f(comp_mean), _f(comp_sd)
    z = _f(row.get("z"))
    if math.isnan(z) and not math.isnan(mu) and sd:
        z = (comp - mu) / sd
    raw = 3 + 2 * math.tanh(C.SCORE_K * z) if not math.isnan(z) else float("nan")
    metrics = {}
    for f, ms in C.FACTORS.items():
        lst = []
        for m in ms:
            p = _f(pct_row.get(m)) if pct_row is not None else float("nan")
            v = _f(metric_row.get(m)) if metric_row is not None else float("nan")
            lst.append({"m": m, "v": v, "p": p})
        have = [x for x in lst if not math.isnan(x["p"])]
        have.sort(key=lambda x: -x["p"])
        metrics[f] = {"all": lst, "best": [x["m"] for x in have[:2]], "worst": [x["m"] for x in have[-2:][::-1]] if len(have) > 2 else []}
    return {"ticker": tk, "factors": [{"f": f, "pct": _f(row.get(f)), "grade": row.get(f + "_grade"),
                                       "w": C.WEIGHTS[f], "contrib": c.get(f)} for f in C.FACTOR_NAMES],
            "wmean": wmean, "adj_combined": combined, "risk_adj": risk, "size_adj": size, "composite": comp,
            "comp_mean": mu, "comp_sd": sd, "z": z, "score_raw": raw,
            "capped": bool(row.get("capped")) if row.get("capped") == row.get("capped") else False,
            "cap_reason": row.get("cap_reason") if isinstance(row.get("cap_reason"), str) else "",
            "score": _f(row.get("quant_score")), "rating": row.get("quant_rating"),
            "rating_raw": row.get("quant_rating_raw", row.get("quant_rating")),
            "held": bool(row.get("rating_held")) if isinstance(row.get("rating_held"), (bool, np.bool_)) else str(row.get("rating_held")) == "True",
            "metrics": metrics}


def explain(market, ticker, out_root):
    od = os.path.join(out_root, market)
    res = pd.read_csv(os.path.join(od, "latest_ratings.csv"), index_col=0)
    if ticker not in res.index:
        raise KeyError(f"{ticker} is not in {market} ratings")
    pct = pd.read_csv(os.path.join(od, "latest_percentiles.csv"), index_col=0)
    mt = pd.read_csv(os.path.join(od, "latest_metrics.csv"), index_col=0)
    meta = json.load(open(os.path.join(od, "meta.json")))
    mu, sd = meta.get("comp_mean"), meta.get("comp_sd")
    if mu is None:
        mu, sd = res["composite"].mean(), res["composite"].std(ddof=0)
    return explain_row(ticker, res.loc[ticker].to_dict(), pct.loc[ticker].to_dict() if ticker in pct.index else None,
                       mt.loc[ticker].to_dict() if ticker in mt.index else None, mu, sd)


def format_explain(x):
    n = lambda v, nd=2: "–" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:+.{nd}f}"
    L = [f"=== {x['ticker']}: {x['score']:.2f} {x['rating']}"
         + (f" (held by hysteresis; today's score alone gives {x['rating_raw']})" if x["held"] else "") + " ==="]
    L.append(f"{'start: average stock':<42}{50:>9.2f}")
    for f in x["factors"]:
        if f["contrib"] is None:
            L.append(f"  {f['f']:<40}{'not graded':>9}")
        else:
            lab = "{} {} ({:.1f} pct, w {:.2f})".format(f["f"], f["grade"], f["pct"], f["w"])
            L.append(f"  {lab:<40}{n(f['contrib']):>9}")
    L.append(f"{'= weighted mean':<42}{x['wmean']:>9.2f}")
    if x["adj_combined"]:
        L.append(f"  {'risk + size (outputs before v2.8)':<40}{n(x['risk_adj']):>9}")
    else:
        L.append(f"  {'risk (1y vol in sector)':<40}{n(x['risk_adj']):>9}")
        L.append(f"  {'size (log market cap)':<40}{n(x['size_adj']):>9}")
    L.append(f"{'= composite':<42}{x['composite']:>9.2f}")
    L.append(f"z = ({x['composite']:.2f} - {x['comp_mean']:.2f}) / {x['comp_sd']:.2f} = {x['z']:.2f}"
             f"  ->  3 + 2*tanh({C.SCORE_K} * z) = {x['score_raw']:.2f}")
    if x["capped"]:
        L.append(f"capped at {C.HOLD_CAP} by the weakest-link rule: {x['cap_reason']}")
    for f, d in x["metrics"].items():
        if d["best"]:
            L.append(f"  {f:<14} best: {', '.join(d['best'])}" + (f"   weakest: {', '.join(d['worst'])}" if d["worst"] else ""))
    return "\n".join(L)
