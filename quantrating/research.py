"""NEW v2.8 (S1): research harness - does the quant score predict forward returns?

Everything is computed from the committed history files (history/<m>/YYYY-MM-DD.csv), which
hold what the model knew on each night (point-in-time), plus the benchmark closes saved in
outputs/<m>/benchmark.csv. For each rating date t and horizon h (trading days):

  forward return  r(t, h)  = price(t + h) / price(t) - 1
  excess return            = r - index return over the same dates
                             (the universe average when the index close is not stored)
  rank IC(t, h)            = Spearman correlation of score(t) with excess r(t, h)
  mean IC, t-stat          = mean / std * sqrt(n) over NON-overlapping dates
  quantiles                = average excess return of each score quintile (Q1 lowest)
  by rating                = average excess return per rating
  factor IC                = rank IC of each factor grade (A+ ... F) and momentum
  turnover                 = share of the top quintile replaced from one night to the next

Writes outputs/<m>/research.json; `python -m quantrating research` prints it.
"""
import glob
import json
import math
import os
from datetime import datetime

import numpy as np
import pandas as pd

from . import config as C
from .scoring import grade_rank

RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]


def load_history_frames(market, history_root):
    frames = {}
    for fp in sorted(glob.glob(os.path.join(history_root, market, "*.csv"))):
        d = os.path.basename(fp)[:10]
        try:
            frames[d] = pd.read_csv(fp, index_col=0)
        except Exception:  # noqa: BLE001
            continue
    return frames


def load_benchmark(market, out_root):
    p = os.path.join(out_root, market, "benchmark.csv")
    if not os.path.exists(p):
        return pd.Series(dtype=float)
    s = pd.read_csv(p, index_col=0)["close"].astype(float)
    s.index = s.index.astype(str)
    return s


def rank_ic(x, y):
    """Spearman rank correlation (Pearson of ranks); NaN pairs dropped."""
    d = pd.DataFrame({"x": pd.to_numeric(x, errors="coerce"), "y": pd.to_numeric(y, errors="coerce")}).dropna()
    if len(d) < 3 or d["x"].nunique() < 2 or d["y"].nunique() < 2:
        return float("nan")
    return float(d["x"].rank().corr(d["y"].rank()))


def _target_date(dates, d, h, slack):
    """First history date at least h business days after d (and at most `slack` calendar
    days later than that)."""
    t = pd.Timestamp(d) + pd.offsets.BDay(h)
    lim = t + pd.Timedelta(days=slack)
    for e in dates:
        ts = pd.Timestamp(e)
        if ts >= t:
            return e if ts <= lim else None
    return None


def forward_returns(frames, bench, h, slack=None):
    """[(date, end_date, frame, excess_return Series, basis)] for every date that has a
    matching later date. basis = 'index' or 'universe'."""
    slack = C.RESEARCH["slack_days"] if slack is None else slack
    dates = [d for d in sorted(frames) if "price" in frames[d].columns]
    out = []
    for d in dates:
        e = _target_date(dates, d, h, slack)
        if e is None:
            continue
        a, b = frames[d]["price"].astype(float), frames[e]["price"].astype(float)
        idx = a.index.intersection(b.index)
        a, b = a[idx], b[idx]
        ok = (a > 0) & (b > 0)
        r = (b[ok] / a[ok] - 1)
        if len(r) < C.RESEARCH["min_stocks"]:
            continue
        if d in bench.index and e in bench.index and bench[d] > 0:
            ex, basis = r - (bench[e] / bench[d] - 1), "index"
        else:
            ex, basis = r - r.mean(), "universe"
        out.append((d, e, frames[d], ex, basis))
    return out


def non_overlapping(dates, h):
    """Greedy subset of dates at least h business days apart."""
    keep, last = [], None
    for d in sorted(dates):
        if last is None or pd.Timestamp(d) >= pd.Timestamp(last) + pd.offsets.BDay(h):
            keep.append(d)
            last = d
    return keep


def _num_grade(s):
    return s.map(lambda g: grade_rank(g) if isinstance(g, str) and g in C.GRADE_ORDER else np.nan)


def horizon_stats(frames, bench, h, q=None):
    return summarize_rows(forward_returns(frames, bench, h), h, q)


def summarize_rows(rows, h, q=None):
    """CHANGED v2.9: the statistics part of horizon_stats, reusable by the backtest.
    rows: [(date, end_date, frame, excess_return Series, basis)]."""
    q = q or C.RESEARCH["quantiles"]
    res = {"h": h, "n_dates": len(rows), "dates": [], "basis": None}
    if not rows:
        return res
    ics, qtab, rtab, fics = [], [], [], {}
    factors = [f for f in C.FACTOR_NAMES]
    for d, e, fr, ex, basis in rows:
        sc = fr["quant_score"].reindex(ex.index)
        ic = rank_ic(sc, ex)
        n = int(pd.concat([sc, ex], axis=1).dropna().shape[0])
        ics.append({"d": d, "e": e, "ic": None if math.isnan(ic) else round(ic, 4), "n": n})
        ok = pd.concat([sc.rename("s"), ex.rename("r")], axis=1).dropna()
        if len(ok) >= q * 2:
            bins = pd.qcut(ok["s"].rank(method="first"), q, labels=False) + 1
            qtab.append(ok["r"].groupby(bins).mean())
        rt = fr["quant_rating"].reindex(ex.index)
        rtab.append(ex.groupby(rt).mean())
        for f in factors:
            col = f + "_grade"
            if col in fr.columns:
                fics.setdefault(f, []).append(rank_ic(_num_grade(fr[col].reindex(ex.index)), ex))
        if "momentum" in fr.columns:
            fics.setdefault("momentum pct", []).append(rank_ic(fr["momentum"].reindex(ex.index), ex))
    ic_s = pd.Series({x["d"]: x["ic"] for x in ics}, dtype=float).dropna()
    indep = non_overlapping(list(ic_s.index), h)
    ind = ic_s[indep]
    t = float(ind.mean() / ind.std(ddof=1) * math.sqrt(len(ind))) if len(ind) >= 3 and ind.std(ddof=1) > 0 else float("nan")
    qm = pd.concat(qtab, axis=1).mean(axis=1) if qtab else pd.Series(dtype=float)
    rm = pd.concat(rtab, axis=1)
    res.update({
        "basis": rows[-1][4], "dates": ics,
        "mean_ic": _r(ic_s.mean()), "std_ic": _r(ic_s.std(ddof=1)) if len(ic_s) > 1 else None,
        "hit_rate": _r((ic_s > 0).mean()), "n_independent": len(ind), "t_stat": _r(t),
        "quantiles": [_r(qm.get(k)) for k in range(1, q + 1)],
        "spread": _r(qm.get(q) - qm.get(1)) if len(qm) == q else None,
        "by_rating": {k: _r(rm.loc[k].mean()) if k in rm.index else None for k in RATINGS},
        "by_rating_n": {k: int(rm.loc[k].notna().sum()) if k in rm.index else 0 for k in RATINGS},
        "factor_ic": {f: _r(np.nanmean(v)) if np.isfinite(v).any() else None
                      for f, v in ((f, np.array(v, dtype=float)) for f, v in fics.items())},
    })
    return res


def stability(frames, q=None):
    """Night-to-night rating changes (stable and raw, when stored) and top-quintile turnover."""
    q = q or C.RESEARCH["quantiles"]
    ds = sorted(frames)
    flips, flips_raw, turn = [], [], []
    for a, b in zip(ds, ds[1:]):
        A, B = frames[a], frames[b]
        idx = A.index.intersection(B.index)
        if not len(idx):
            continue
        flips.append({"d": b, "v": _r((A.loc[idx, "quant_rating"] != B.loc[idx, "quant_rating"]).mean())})
        if "quant_rating_raw" in A.columns and "quant_rating_raw" in B.columns:
            flips_raw.append({"d": b, "v": _r((A.loc[idx, "quant_rating_raw"] != B.loc[idx, "quant_rating_raw"]).mean())})
        sa, sb = A["quant_score"].dropna(), B["quant_score"].dropna()
        if len(sa) >= q and len(sb) >= q:
            ta = set(sa[sa >= sa.quantile(1 - 1 / q)].index)
            tb = set(sb[sb >= sb.quantile(1 - 1 / q)].index)
            if tb:
                turn.append(1 - len(ta & tb) / len(tb))
    return {"flips": flips, "flips_raw": flips_raw,
            "mean_flip": _r(np.mean([x["v"] for x in flips])) if flips else None,
            "mean_flip_raw": _r(np.mean([x["v"] for x in flips_raw])) if flips_raw else None,
            "top_turnover": _r(np.mean(turn)) if turn else None}


def _r(v, nd=4):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, nd)


def build_report(market, out_root, history_root, horizons=None):
    frames = load_history_frames(market, history_root)
    bench = load_benchmark(market, out_root)
    horizons = horizons or C.RESEARCH["horizons"]
    priced = [d for d in sorted(frames) if "price" in frames[d].columns]
    rep = {"market": market, "generated": datetime.now().isoformat(timespec="seconds"),
           "first": priced[0] if priced else None, "last": priced[-1] if priced else None,
           "n_history": len(frames), "n_priced": len(priced), "n_bench": int(len(bench)),
           "horizons": [horizon_stats(frames, bench, h) for h in horizons],
           "stability": stability(frames)}
    rep["status"] = ("collecting" if not any(x["n_dates"] for x in rep["horizons"]) else
                     "early" if max(x.get("n_independent", 0) or 0 for x in rep["horizons"]) < 12 else "ok")
    return rep


def write_report(market, out_root, history_root, horizons=None):
    rep = build_report(market, out_root, history_root, horizons)
    p = os.path.join(out_root, market, "research.json")
    with open(p, "w") as f:
        json.dump(rep, f, separators=(",", ":"))
    return rep


def format_report(rep):
    pc = lambda v: "–" if v is None else f"{v * 100:+.2f}%"
    nm = lambda v, nd=3: "–" if v is None else f"{v:+.{nd}f}"
    L = [f"=== Research · {rep['market'].upper()} · history {rep['first']} → {rep['last']} "
         f"({rep['n_priced']} priced nights) · status: {rep['status']} ==="]
    for h in rep["horizons"]:
        if not h["n_dates"]:
            L.append(f"h={h['h']:>3}d  no complete windows yet (needs {h['h']} trading days after a rating date)")
            continue
        hit = "–" if h["hit_rate"] is None else "{:.0f}%".format(h["hit_rate"] * 100)
        L.append(f"h={h['h']:>3}d  dates {h['n_dates']:>3} (independent {h['n_independent']})  "
                 f"mean IC {nm(h['mean_ic'])}  t {nm(h['t_stat'], 2)}  hit {hit}  "
                 f"Q5−Q1 {pc(h['spread'])}  (vs {h['basis']})")
        L.append("        quintiles Q1..Q5: " + "  ".join(pc(v) for v in h["quantiles"]))
        L.append("        by rating (avg over dates): " + "  ".join(f"{k} {pc(v)}" for k, v in h["by_rating"].items()))
        L.append("        factor IC: " + "  ".join(f"{k} {nm(v)}" for k, v in h["factor_ic"].items()))
    st = rep["stability"]
    L.append(f"stability: ratings changed {pc(st['mean_flip']).lstrip('+')} of stocks per night"
             + ("" if st["mean_flip_raw"] is None else f" (raw, before hysteresis: {pc(st['mean_flip_raw']).lstrip('+')})")
             + ("" if st["top_turnover"] is None else f" · top-quintile turnover {pc(st['top_turnover']).lstrip('+')} per night"))
    if rep["status"] != "ok":
        L.append("note: too few independent dates for conclusions - short-horizon results are mostly noise.")
    return "\n".join(L)


def ic_table(rep):
    rows = []
    for h in rep["horizons"]:
        for x in h.get("dates", []):
            rows.append({"horizon": h["h"], "date": x["d"], "end": x["e"], "ic": x["ic"], "n": x["n"]})
    return pd.DataFrame(rows)
