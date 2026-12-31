"""Static website generator: reads outputs/<market>/ and history/<market>/ and writes site/."""
import glob
import json
import math
import os
import shutil
from datetime import datetime

import pandas as pd

from . import config as C
from .data import log
from .engine import HISTORY_ROOT, OUT_ROOT

ASSETS = os.path.join(C.PKG_DIR, "site_assets")


def _num(v, nd=4):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f):
        return None
    if math.isinf(f):
        return "neg" if f > 0 else None
    return round(f, nd)


def _vol_fields(r):
    """NEW v2.4: volatility fields for a table row: v = 1y vol, v20 = 20d vol,
    vp = 20d-vol percentile in own history, vr = regime (Calm/Normal/Elevated/Extreme)."""
    get = r.get if hasattr(r, "get") else (lambda k, d=None: d)
    reg = get("vol_regime")
    return {"v": _num(get("vol_1y"), 4), "v20": _num(get("hv_20d"), 4),
            "vp": _num(get("hv20_pct"), 0), "vr": reg if isinstance(reg, str) else ""}


def _earn_fields(r):
    """NEW v2.5: ne = next earnings date (YYYY-MM-DD), et = BMO/AMC/DMH, ee = 1 if the date is estimated."""
    get = r.get if hasattr(r, "get") else (lambda k, d=None: d)
    ne = get("next_earnings")
    if not isinstance(ne, str) or len(ne) != 10:
        return {}
    et = get("earn_timing")
    ee = get("earn_date_est")
    return {"ne": ne, "et": et if isinstance(et, str) else "",
            "ee": 1 if ee is True or str(ee) == "True" else (0 if ee is False or str(ee) == "False" else None)}


def _explain_fields(r):
    """NEW v2.8 (S3): xp = {c: factor contributions, ra: risk adj, sa: size adj, cm: composite, z}.
    NEW v2.8 (S2): rr = rating from today's score alone, hd = 1 when hysteresis held the rating.
    NEW v2.8: bb = [%B, bandwidth, bandwidth percentile, state]."""
    from .explain import contributions
    get = r.get if hasattr(r, "get") else (lambda k, d=None: d)
    c = contributions(r)
    out = {}
    if c:
        out["xp"] = {"c": [_num(c.get(f), 2) for f in C.FACTOR_NAMES], "ra": _num(get("risk_adj"), 2),
                     "sa": _num(get("size_adj"), 2), "cm": _num(get("composite"), 2), "z": _num(get("z"), 3)}
    rr = get("quant_rating_raw")
    if isinstance(rr, str):
        out["rr"] = rr
    hd = get("rating_held")
    if hd is True or str(hd) == "True":
        out["hd"] = 1
    st = get("bb_state")
    if isinstance(st, str) and st:
        out["bb"] = [_num(get("bb_pct_b"), 3), _num(get("bb_width"), 4), _num(get("bb_width_pct"), 0), st]
    return out


def load_history(market, days=365, history_root=None):
    files = sorted(glob.glob(os.path.join(history_root or HISTORY_ROOT, market, "*.csv")))[-days:]
    frames = {}
    for fp in files:
        d = os.path.splitext(os.path.basename(fp))[0]
        frames[d] = pd.read_csv(fp, index_col=0)
    return frames


def days_at_rating(ticker, rating, hist, dates):
    """Consecutive history days (newest first) with the same rating."""
    n = 0
    for d in reversed(dates):
        df = hist[d]
        if ticker in df.index and df.at[ticker, "quant_rating"] == rating:
            n += 1
        else:
            break
    return n


def market_payload(market, out_root=None, history_root=None, days=365):
    od = os.path.join(out_root or OUT_ROOT, market)
    if not os.path.exists(os.path.join(od, "latest_ratings.csv")):
        return None
    res = pd.read_csv(os.path.join(od, "latest_ratings.csv"), index_col=0)
    mt = pd.read_csv(os.path.join(od, "latest_metrics.csv"), index_col=0)
    pct = pd.read_csv(os.path.join(od, "latest_percentiles.csv"), index_col=0)
    with open(os.path.join(od, "meta.json")) as f:
        meta = json.load(f)
    hist = load_history(market, days, history_root)
    dates = sorted(hist)
    prev_date = next((d for d in reversed(dates) if d < meta["as_of"]), None)
    prev = hist.get(prev_date) if prev_date else None

    rows = []
    for tk, r in res.iterrows():
        rating = r["quant_rating"] if isinstance(r["quant_rating"], str) else "Not Rated"
        p_score = p_rating = None
        if prev is not None and tk in prev.index:
            p_score = _num(prev.at[tk, "quant_score"], 2)
            p_rating = prev.at[tk, "quant_rating"] if isinstance(prev.at[tk, "quant_rating"], str) else None
        rows.append({
            "t": tk, "n": str(r["name"]), "s": str(r["sector"]),
            "x": str(r["indices"]) if "indices" in r and isinstance(r["indices"], str) else "",  # NEW
            **_vol_fields(r), **_earn_fields(r), **_explain_fields(r),                        # v2.4 / v2.5 / v2.8
            "i": "" if pd.isna(r.get("industry")) else str(r.get("industry")),
            "px": _num(r["price"], 2), "mc": _num(r["market_cap"], 0),
            "sc": _num(r["quant_score"], 2), "r": rating,
            "g": [str(r[f + "_grade"]) if isinstance(r[f + "_grade"], str) else "NA"
                  for f in C.FACTOR_NAMES],
            "fp": [_num(r[f], 1) for f in C.FACTOR_NAMES],
            "cap": str(r["cap_reason"]) if bool(r["capped"]) and isinstance(r["cap_reason"], str) else "",
            "ps": p_score, "pr": p_rating,
            "d": days_at_rating(tk, rating, hist, dates) if dates else 0,
            "m": [_num(mt.at[tk, m]) if tk in mt.index else None for m in C.ALL_METRICS],
            "mp": [_num(pct.at[tk, m], 0) if tk in pct.index else None for m in C.ALL_METRICS],
        })
    scores = {tk: [] for tk in res.index}
    for d in dates:
        df = hist[d]
        for tk in scores:
            scores[tk].append(_num(df.at[tk, "quant_score"], 2) if tk in df.index else None)
    mk = C.MARKETS[market]
    meta.update({"name": mk["name"], "benchmark": mk["benchmark_name"],
                 "currency": mk["currency"], "prev_date": prev_date})
    meta.setdefault("comp_mean", _num(res["composite"].mean(), 3))           # NEW v2.8 (S3)
    meta.setdefault("comp_sd", _num(res["composite"].std(ddof=0), 3))
    meta.update({"score_k": C.SCORE_K, "hold_cap": C.HOLD_CAP, "hysteresis": C.RATING_HYSTERESIS,
                 "industry_k": C.INDUSTRY_K})
    return {"meta": meta, "factors": C.FACTOR_NAMES, "metrics": C.ALL_METRICS,
            "metric_factor": [f for f, ms in C.FACTORS.items() for _ in ms],
            "weights": [C.WEIGHTS[f] for f in C.FACTOR_NAMES],                          # NEW v2.8
            "rows": rows, "hist": {"dates": dates, "scores": scores}}


def etf_payload(market, out_root=None, history_root=None, days=365):
    """NEW: ETF ratings payload for data/<market>_etf.js."""
    od = os.path.join(out_root or OUT_ROOT, market)
    if not os.path.exists(os.path.join(od, "etf_ratings.csv")):
        return None
    res = pd.read_csv(os.path.join(od, "etf_ratings.csv"), index_col=0)
    mt = pd.read_csv(os.path.join(od, "etf_metrics.csv"), index_col=0)
    pct = pd.read_csv(os.path.join(od, "etf_percentiles.csv"), index_col=0)
    with open(os.path.join(od, "etf_holdings.json")) as f:
        holdings = json.load(f)
    with open(os.path.join(od, "meta.json")) as f:
        meta = json.load(f)
    hist = load_history(market + "_etf", days, history_root)
    dates = sorted(hist)
    prev_date = next((d for d in reversed(dates) if d < meta["as_of"]), None)
    prev = hist.get(prev_date) if prev_date else None
    rows = []
    for tk, r in res.iterrows():
        rating = r["quant_rating"] if isinstance(r["quant_rating"], str) else "Not Rated"
        h = holdings.get(tk, {})
        p_score = p_rating = None
        if prev is not None and tk in prev.index:
            p_score = _num(prev.at[tk, "quant_score"], 2)
            p_rating = prev.at[tk, "quant_rating"] if isinstance(prev.at[tk, "quant_rating"], str) else None
        rows.append({
            "t": tk, "n": str(r["name"]), "c": str(r["category"]),
            "px": _num(r["price"], 2), "aum": _num(r["aum"], 0),
            "er": _num(r["expense_ratio"], 5), "dy": _num(r["div_yield"], 4),
            "sc": _num(r["quant_score"], 2), "r": rating,
            "g": [str(r[f + "_grade"]) if isinstance(r[f + "_grade"], str) else "NA"
                  for f in C.ETF_FACTOR_NAMES],
            "fp": [_num(r[f], 1) for f in C.ETF_FACTOR_NAMES],
            **_vol_fields(r),                                                                   # NEW v2.4
            "hs": _num(h.get("score"), 2), "hc": _num(h.get("coverage"), 3),
            "hn": h.get("n", 0), "hr": h.get("rule", ""), "h": h.get("top", []),
            "ps": p_score, "pr": p_rating,
            "d": days_at_rating(tk, rating, hist, dates) if dates else 0,
            "m": [_num(mt.at[tk, m]) if tk in mt.index else None for m in C.ETF_METRICS],
            "mp": [_num(pct.at[tk, m], 0) if tk in pct.index else None for m in C.ETF_METRICS],
        })
    scores = {tk: [(_num(hist[d].at[tk, "quant_score"], 2) if tk in hist[d].index else None)
                   for d in dates] for tk in res.index}
    mk = C.MARKETS[market]
    meta.update({"name": mk["name"], "benchmark": mk["benchmark_name"], "currency": mk["currency"],
                 "prev_date": prev_date, "kind": "etf"})
    return {"meta": meta, "factors": C.ETF_FACTOR_NAMES, "metrics": C.ETF_METRICS,
            "metric_factor": [f for f, ms in C.ETF_FACTORS.items() for _ in ms],
            "rows": rows, "hist": {"dates": dates, "scores": scores}}


def build_site(out_dir="site", markets=("us", "in"), days=365, out_root=None,
               history_root=None, base_url=""):
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    built, built_etf = [], []
    for m in markets:
        payload = market_payload(m, out_root, history_root, days)
        if payload is None:
            log(f"[site] no outputs for market '{m}' - run `nightly --market {m}` first")
            continue
        with open(os.path.join(out_dir, "data", f"{m}.js"), "w") as f:
            f.write("window.QR=window.QR||{};window.QR[%s]=" % json.dumps(m))
            json.dump(payload, f, separators=(",", ":"))
            f.write(";\n")
        built.append(m)
        log(f"[site] {m}: {len(payload['rows'])} stocks, {len(payload['hist']['dates'])} history day(s)")
        from .recommend import site_payload as _sig                         # NEW v2.6
        sp = _sig(m, out_root or OUT_ROOT)
        with open(os.path.join(out_dir, "data", f"signals_{m}.js"), "w") as f:
            f.write("window.QR_SIG=window.QR_SIG||{};window.QR_SIG[%s]=" % json.dumps(m))
            json.dump(sp, f, separators=(",", ":"), default=str)
            f.write(";\n")
        if sp:
            log(f"[site] {m}: signals - {len(sp['open'])} open, {len(sp['closed'])} closed, {len(sp['events'])} events")
        rp = os.path.join(out_root or OUT_ROOT, m, "research.json")          # NEW v2.8 (S1)
        rep_txt = None
        if os.path.exists(rp):
            with open(rp) as f:
                rep_txt = f.read()
        else:                                    # not written yet: compute it, don't save it
            try:
                from .research import build_report
                rep_txt = json.dumps(build_report(m, out_root or OUT_ROOT, history_root or HISTORY_ROOT),
                                     separators=(",", ":"))
            except Exception as e:  # noqa: BLE001
                log(f"[site] {m}: research report skipped ({e})")
        if rep_txt:
            with open(os.path.join(out_dir, "data", f"research_{m}.js"), "w") as g:
                g.write("window.QR_RES=window.QR_RES||{};window.QR_RES[%s]=" % json.dumps(m) + rep_txt + ";\n")
        bt = os.path.join(C.ROOT, "backtest", m)                             # NEW v2.9: backtest report
        if os.path.exists(os.path.join(bt, "report.html")):
            os.makedirs(os.path.join(out_dir, "backtest"), exist_ok=True)
            shutil.copy(os.path.join(bt, "report.html"), os.path.join(out_dir, "backtest", f"{m}.html"))
            try:
                with open(os.path.join(bt, "summary.json")) as f:
                    bs = json.load(f)
                keep = {k: bs.get(k) for k in ("start", "end", "freq", "n_stocks", "benchmark_name", "offline", "version")}
                keep["signals"] = (bs.get("stats") or {}).get("signals", {})
                keep["index"] = (bs.get("stats") or {}).get("index", {})
                with open(os.path.join(out_dir, "data", f"backtest_{m}.js"), "w") as g:
                    g.write("window.QR_BT=window.QR_BT||{};window.QR_BT[%s]=" % json.dumps(m) + json.dumps(keep) + ";\n")
            except Exception as e:  # noqa: BLE001
                log(f"[site] {m}: backtest summary skipped ({e})")
        from .history import write_site_history                            # NEW v2.3
        for etf in (False, True):
            n = write_site_history(m, etf, os.path.join(out_dir, "data", "hist"), days, history_root)
            if n:
                log(f"[site] {m}{'_etf' if etf else ''}: {n} rating-history files")
        ep = etf_payload(m, out_root, history_root, days)                  # NEW
        if ep is not None:
            with open(os.path.join(out_dir, "data", f"{m}_etf.js"), "w") as f:
                f.write("window.QR=window.QR||{};window.QR[%s]=" % json.dumps(m + "_etf"))
                json.dump(ep, f, separators=(",", ":"))
                f.write(";\n")
            built_etf.append(m)
            log(f"[site] {m}: {len(ep['rows'])} ETFs")
    for name in os.listdir(ASSETS):
        shutil.copy(os.path.join(ASSETS, name), os.path.join(out_dir, name))
    with open(os.path.join(out_dir, "data", "markets.js"), "w") as f:
        f.write("window.QR_MARKETS=%s;window.QR_ETF=%s;window.QR_INDEX_NAMES=%s;window.QR_BUILT=%s;\n"
                % (json.dumps(built), json.dumps(built_etf), json.dumps(C.INDEX_NAMES),
                   json.dumps(datetime.now().strftime("%Y-%m-%d %H:%M"))))
    open(os.path.join(out_dir, ".nojekyll"), "w").close()
    log(f"[site] written to {out_dir}/ (open index.html)")
    return built
