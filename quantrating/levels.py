"""NEW v2.12: 50-day and 200-day support / resistance and moving averages (display only).

Support and resistance for a window of W sessions (W = 50 or 200):

1. Pivots: a session is a pivot high if its High is the highest of the K sessions on each side,
   and a pivot low if its Low is the lowest of them (K = LEVELS["pivot_k"], default 5). The last K
   sessions cannot be confirmed yet, so they are not pivots.
2. Zones: pivot highs and lows are merged into price zones when they are within
   LEVELS["cluster_pct"] (1.5 %) of the zone's average. A zone's "touches" are its pivots. Old
   resistance can become support and the other way round, so both kinds of pivot count.
3. Support = the highest zone below today's close; resistance = the lowest zone above it.
   If there is no zone below, support is the W-day low. If there is no zone above, resistance is
   the W-day high, or none when the close is at a new W-day high.

Moving averages: the 50-day and 200-day simple averages of the close, the price's distance from
each, and the last golden cross (50-day above 200-day) or death cross (below).
None of this feeds the quant rating; it is shown on the stock page and its chart.
"""
import math

import numpy as np
import pandas as pd

from . import config as C

LEVELS = getattr(C, "LEVELS", {"windows": [50, 200], "pivot_k": 5, "cluster_pct": 0.015})


def _f(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return x


def pivots(high, low, k=None):
    """-> (list of (date, price) pivot highs, list of (date, price) pivot lows)."""
    k = int(k or LEVELS["pivot_k"])
    h, lo = np.asarray(high, float), np.asarray(low, float)
    idx = list(high.index)
    ph, pl = [], []
    for i in range(k, len(h) - k):
        wh, wl = h[i - k:i + k + 1], lo[i - k:i + k + 1]
        if np.isfinite(h[i]) and h[i] >= np.nanmax(wh):
            ph.append((idx[i], float(h[i])))
        if np.isfinite(lo[i]) and lo[i] <= np.nanmin(wl):
            pl.append((idx[i], float(lo[i])))
    return ph, pl


def zones(points, tol=None):
    """Merge (date, price) points into zones within tol (fraction) of the running zone average."""
    tol = float(LEVELS["cluster_pct"] if tol is None else tol)
    out = []
    for d, p in sorted(points, key=lambda x: x[1]):
        if out and abs(p / out[-1]["level"] - 1) <= tol:
            z = out[-1]
            z["prices"].append(p)
            z["level"] = float(np.mean(z["prices"]))
            z["touches"] += 1
            z["last"] = max(z["last"], d)
        else:
            out.append({"level": p, "prices": [p], "touches": 1, "last": d})
    for z in out:
        z.pop("prices")
    return out


def support_resistance(daily, window):
    """daily: DataFrame with High, Low, Close (index = dates). -> dict for the last `window` sessions."""
    d = daily.dropna(subset=["Close"]).tail(int(window))
    if len(d) < 20:
        return None
    hi = d["High"] if "High" in d else d["Close"]
    lo = d["Low"] if "Low" in d else d["Close"]
    px = float(d["Close"].iloc[-1])
    ph, pl = pivots(hi, lo)
    zs = zones(ph + pl)
    below = [z for z in zs if z["level"] < px]
    above = [z for z in zs if z["level"] > px]
    w_lo, w_hi = float(lo.min()), float(hi.max())
    if below:
        s = max(below, key=lambda z: z["level"])
        sup = {"level": s["level"], "touches": s["touches"], "last": s["last"], "kind": "zone"}
    else:
        sup = {"level": w_lo, "touches": 1, "last": lo.idxmin(), "kind": "low"}
    if above:
        r = min(above, key=lambda z: z["level"])
        res = {"level": r["level"], "touches": r["touches"], "last": r["last"], "kind": "zone"}
    elif w_hi > px * 1.0005 and hi.idxmax() != d.index[-1]:          # today's own high is not resistance
        res = {"level": w_hi, "touches": 1, "last": hi.idxmax(), "kind": "high"}
    else:
        res = None                                    # at a new high: no resistance overhead
    for x in (sup, res):
        if x:
            x["dist"] = x["level"] / px - 1
            x["last"] = pd.Timestamp(x["last"]).strftime("%Y-%m-%d")
    return {"window": int(window), "n": len(d), "price": px, "support": sup, "resistance": res,
            "low": w_lo, "high": w_hi}


def moving_averages(close):
    """-> dict: sma50, sma200, distance of the price from each, and the last 50/200 cross."""
    c = pd.Series(close).dropna()
    px = float(c.iloc[-1]) if len(c) else float("nan")
    out = {"price": px}
    for n in (50, 200):
        v = float(c.tail(n).mean()) if len(c) >= n else float("nan")
        out[f"sma{n}"] = v
        out[f"px_vs_sma{n}"] = px / v - 1 if v == v and v else float("nan")
    out["cross"] = None
    if len(c) >= 201:
        s50, s200 = c.rolling(50).mean(), c.rolling(200).mean()
        above = (s50 > s200).dropna()
        above = above[s200.notna()]
        if len(above):
            state = bool(above.iloc[-1])
            flips = above.ne(above.shift()) & above.shift().notna()
            since = above.index[flips][-1] if flips.any() else None
            out["cross"] = {"kind": "golden" if state else "death",
                            "since": pd.Timestamp(since).strftime("%Y-%m-%d") if since is not None else None}
        slope = s200.iloc[-1] / s200.iloc[-21] - 1 if len(s200.dropna()) > 21 else float("nan")
        out["sma200_slope_1m"] = float(slope)
    return out


def levels(daily):
    """-> {"sr": {"50": ..., "200": ...}, "ma": moving_averages(...)} for a daily OHLC frame."""
    sr = {}
    for w in LEVELS["windows"]:
        r = support_resistance(daily, w)
        if r:
            sr[str(w)] = r
    return {"sr": sr, "ma": moving_averages(daily["Close"])}


def _r(v, nd=4):
    v = _f(v)
    return None if math.isnan(v) else round(v, nd)


def to_payload(lv):
    """Compact JSON for the chart: levels and distances."""
    if not lv:
        return None
    out = {"sr": {}, "ma": {k: _r(lv["ma"].get(k)) for k in ("sma50", "sma200", "px_vs_sma50", "px_vs_sma200")},
           "cross": lv["ma"].get("cross")}
    for w, r in lv["sr"].items():
        e = {"low": _r(r["low"]), "high": _r(r["high"]), "n": r["n"]}
        for side in ("support", "resistance"):
            x = r[side]
            e[side[0]] = None if not x else {"v": _r(x["level"]), "d": _r(x["dist"]), "t": x["touches"],
                                             "k": x["kind"], "last": x["last"]}
        out["sr"][w] = e
    return out
