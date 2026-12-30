"""High-level workflows: rate tickers, nightly market run, Seeking Alpha comparison, report."""
import html
import json
import math
import os
import zlib
from datetime import datetime

import pandas as pd

from . import config as C
from .data import (fetch_etfs, fetch_market, load_etf_universe, load_fundamentals,
                   load_snapshot, load_universe, log, save_snapshot, synthetic_etf_market,
                   synthetic_market, synthetic_record, close_series, fnum)
from . import etf as ETF
from .metrics import build_metric_table, sector_for
from .scoring import apply_hysteresis, grade_rank, score_universe   # CHANGED v2.8
from . import __version__

OUT_ROOT = os.path.join(C.ROOT, "outputs")
HISTORY_ROOT = os.path.join(C.ROOT, "history")


# ---------------------------------------------------------------------------
# Rate a list of tickers
# ---------------------------------------------------------------------------
def gather(market, targets, scope="sector", offline=False, snapshot=None,
           universe_path=None, max_age_days=1.0, light=False):
    """Raw data for targets plus their comparison universe."""
    mk = C.MARKETS[market]
    uni = load_universe(market, universe_path)
    if snapshot:
        return load_snapshot(snapshot), uni, f"snapshot {os.path.basename(snapshot)}"

    # Sector of each target: universe file first, otherwise Yahoo's sector.
    sectors, extra = {}, {}
    unknown = [t for t in targets if t not in uni.index]
    if unknown:
        if offline:
            for t in unknown:
                extra[t] = synthetic_record(t, C.SECTORS[zlib.crc32(t.encode()) % len(C.SECTORS)])
        else:
            extra = load_fundamentals(unknown, max_age_days=max_age_days, light=light)
    for t in targets:
        if t in uni.index:
            sectors[t] = uni.at[t, "sector"]
        elif t in extra:
            sectors[t] = sector_for(extra[t])
    if scope == "market":
        members = list(uni.index)
    else:
        wanted = set(sectors.values())
        members = list(uni.index[uni["sector"].isin(wanted)])
        log(f"[{market}] comparing against {len(members)} stocks in "
            f"{len(wanted)} sector(s): {', '.join(sorted(wanted))}")
    members = list(dict.fromkeys(members + targets))

    if offline:
        sub = uni.reindex(members)
        for t in members:
            if t not in uni.index:
                sub.loc[t, ["name", "sector"]] = [t, sectors.get(t, "Information Technology")]
        return synthetic_market(sub, mk["benchmark"]), uni, "synthetic (offline)"
    return (fetch_market(members, mk["benchmark"], max_age_days=max_age_days, light=light),
            uni, "Yahoo Finance via yfinance")


def rate_market(market, targets, scope="sector", offline=False, snapshot=None,
                save_snap=None, universe_path=None, max_age_days=1.0, light=False,
                sector_weight=None):
    raw, uni, source = gather(market, targets, scope, offline, snapshot, universe_path,
                              max_age_days, light)
    if save_snap:
        save_snapshot(raw, save_snap)
        log(f"Snapshot written: {save_snap}")
    mt = build_metric_table(raw, C.MARKETS[market]["benchmark"], uni)
    res, pct = score_universe(mt, sector_weight=sector_weight,
                              require_analysts=C.MARKETS[market]["require_analysts"])
    add_days_to_earnings(res, datetime.now().strftime("%Y-%m-%d"))      # NEW v2.5
    return res, mt, pct, source


# ---------------------------------------------------------------------------
# Nightly: rate the whole universe of a market and append to history
# ---------------------------------------------------------------------------
HISTORY_COLS = ["quant_score", "quant_rating"] + [f + "_grade" for f in C.FACTOR_NAMES] + ["vol_1y"]   # CHANGED v2.4: + vol_1y
# NEW v2.6: kept when present, so returns can be measured and the signals replayed from history
HISTORY_EXTRA = ["price", "market_cap", "sector", "momentum", "vol_regime", "vol_sector_pct", "days_to_earnings",
                 "quant_rating_raw", "rating_held", "bb_state"]          # CHANGED v2.8: + raw rating, Bollinger


def previous_history(market, as_of, history_root):
    """NEW v2.8 (S2): the latest history frame dated before `as_of` (or None)."""
    import glob
    files = sorted(f for f in glob.glob(os.path.join(history_root, market, "*.csv"))
                   if os.path.basename(f)[:10] < as_of)
    if not files:
        return None
    try:
        return pd.read_csv(files[-1], index_col=0)
    except Exception:  # noqa: BLE001
        return None


def save_benchmark(market, as_of, close, out_root):
    """NEW v2.8 (S1): keep one benchmark close per rating date (outputs/<m>/benchmark.csv),
    so the research harness can measure returns against the index."""
    if close is None or close != close:
        return
    p = os.path.join(out_root, market, "benchmark.csv")
    df = pd.read_csv(p, index_col=0) if os.path.exists(p) else pd.DataFrame(columns=["close"])
    df.loc[as_of, "close"] = float(close)
    df.index.name = "date"
    df.sort_index().to_csv(p)


def add_days_to_earnings(res, as_of):
    """NEW v2.5: days from the rating date to the next earnings report (blank if unknown)."""
    if "next_earnings" not in res.columns:
        return res
    d = pd.to_datetime(res["next_earnings"].replace("", None), errors="coerce")
    res["days_to_earnings"] = (d - pd.Timestamp(as_of)).dt.days.astype("Int64")
    return res


def drop_partial_session(raw, market, now=None, grace_min=30):
    """NEW v2.6.1: remove today's daily bar while the exchange session is still open.

    A scheduled run that GitHub starts late can land inside market hours (e.g. the 02:17 UTC
    run reaching India at 14:24 IST). Yahoo then returns today's *partial* bar, and the ratings,
    history and signals would be dated today with intraday prices. Until `grace_min` minutes
    after the close, the last bar is dropped when it is dated today, so the run is dated the
    previous full session. Returns the number of series trimmed."""
    from .earnings import SESSION, TZ
    tz = TZ[market]
    now = pd.Timestamp(now).tz_convert(tz) if now is not None and pd.Timestamp(now).tzinfo else \
        (pd.Timestamp(now).tz_localize(tz) if now is not None else pd.Timestamp.now(tz=tz))
    o, c = SESSION[market]
    mins = now.hour * 60 + now.minute
    if now.weekday() >= 5 or mins >= c + grace_min:
        return 0
    today = now.strftime("%Y-%m-%d")
    n = 0
    for rec in raw.values():
        cl = (rec or {}).get("close") or {}
        d = cl.get("dates") or []
        if d and d[-1] == today:
            cl["dates"], cl["values"] = d[:-1], cl["values"][:-1]
            n += 1
    if n:
        log(f"[{market}] market still open ({now:%H:%M %Z}): ignored today's partial bar for {n} series")
    return n


def previous_as_of(market, out_root):
    p = os.path.join(out_root, market, "meta.json")
    try:
        return json.load(open(p)).get("as_of")
    except Exception:  # noqa: BLE001
        return None


def run_nightly(market, offline=False, as_of=None, universe_path=None, limit=None,
                max_age_days=1.0, light=False, out_root=None, history_root=None,
                min_coverage=0.6, etfs=True, signals=True):
    mk = C.MARKETS[market]
    out_root = out_root or OUT_ROOT
    history_root = history_root or HISTORY_ROOT
    uni = load_universe(market, universe_path)
    if limit:
        uni = uni.iloc[:limit]
    if offline:
        raw = synthetic_market(uni, mk["benchmark"], as_of=as_of)
        source = "synthetic (offline demo)"
    else:
        raw = fetch_market(list(uni.index), mk["benchmark"], max_age_days=max_age_days,
                           light=light)
        source = "Yahoo Finance via yfinance"
    if not offline and not as_of:
        drop_partial_session(raw, market)                        # NEW v2.6.1
    bench = close_series(raw.get(mk["benchmark"]))
    explicit = as_of is not None
    as_of = as_of or (bench.index[-1].strftime("%Y-%m-%d") if len(bench) else
                      datetime.now().strftime("%Y-%m-%d"))
    prev = previous_as_of(market, out_root)                     # NEW v2.6.1: never go backwards
    if not explicit and prev and as_of < prev:
        raise RuntimeError(
            f"[{market}] Yahoo returned data up to {as_of}, older than the saved results ({prev}). "
            "Keeping the previous results; the next run will retry.")
    mt = build_metric_table(raw, mk["benchmark"], uni)
    if not offline and len(mt) < min_coverage * len(uni):
        raise RuntimeError(
            f"[{market}] only {len(mt)}/{len(uni)} stocks downloaded (< {min_coverage:.0%}); "
            "Yahoo is probably rate-limiting. Keeping the previous results.")
    res, pct = score_universe(mt, require_analysts=mk["require_analysts"])
    comp_stats = dict(res.attrs)
    add_days_to_earnings(res, as_of)                           # NEW v2.5
    res = apply_hysteresis(res, previous_history(market, as_of, history_root))   # NEW v2.8 (S2)

    od = os.path.join(out_root, market)
    os.makedirs(od, exist_ok=True)
    res.to_csv(os.path.join(od, "latest_ratings.csv"))
    mt.to_csv(os.path.join(od, "latest_metrics.csv"))
    pct.to_csv(os.path.join(od, "latest_percentiles.csv"))
    with open(os.path.join(od, "meta.json"), "w") as f:
        json.dump({"market": market, "as_of": as_of, "source": source,
                   "generated": datetime.now().isoformat(timespec="seconds"),
                   "n_universe": int(len(uni)), "n_rated": int(res["eligible"].sum()),
                   "bench_close": float(bench.iloc[-1]) if len(bench) else None,   # NEW v2.6
                   "comp_mean": comp_stats.get("comp_mean"), "comp_sd": comp_stats.get("comp_sd"),  # NEW v2.8
                   "n_held": int(res["rating_held"].sum()), "version": __version__}, f)
    save_benchmark(market, as_of, float(bench.iloc[-1]) if len(bench) else None, out_root)   # NEW v2.8
    hd = os.path.join(history_root, market)
    os.makedirs(hd, exist_ok=True)
    res[HISTORY_COLS + [c for c in HISTORY_EXTRA if c in res.columns]].to_csv(
        os.path.join(hd, f"{as_of}.csv"))                     # CHANGED v2.6: + price etc.
    counts = res["quant_rating"].value_counts().to_dict()
    log(f"[{market}] {as_of}: rated {int(res['eligible'].sum())}/{len(res)} -> {counts}")
    if signals:                                                # NEW v2.6: buy / sell signals
        from . import recommend as RC
        try:
            RC.update(market, out_root, history_root, day=as_of,
                      bench_close=float(bench.iloc[-1]) if len(bench) else float("nan"), today=res)
        except Exception as e:  # noqa: BLE001  - never lose the ratings because of signals
            log(f"[{market}] signals failed: {e}")
    if etfs:                                                   # NEW: ETF ratings
        run_etfs(market, res, as_of, offline=offline, max_age_days=max_age_days,
                 out_root=out_root, history_root=history_root, stock_universe=uni)
    try:                                                       # NEW v2.8 (S1): research report
        from . import research as RS
        RS.write_report(market, out_root, history_root)
    except Exception as e:  # noqa: BLE001
        log(f"[{market}] research report failed: {e}")
    return res


def run_etfs(market, stock_res, as_of, offline=False, max_age_days=1.0, out_root=None,
             history_root=None, stock_universe=None):
    """NEW: rate the market's ETF list. Holdings are scored with today's stock ratings
    (and the latest ratings of the other market, e.g. MON100.NS holds Nasdaq-100 stocks)."""
    mk = C.MARKETS[market]
    out_root = out_root or OUT_ROOT
    history_root = history_root or HISTORY_ROOT
    etf_list = load_etf_universe(market)
    if etf_list.empty:
        return None
    if offline:
        raw = synthetic_etf_market(etf_list, mk["benchmark"], stock_universe, as_of=as_of)
    else:
        raw = fetch_etfs(list(etf_list.index), mk["benchmark"], max_age_days=max_age_days)
    stock_results = ETF.load_stock_results(out_root)
    stock_results[market] = stock_res
    out = ETF.rate_etfs(market, raw, stock_results)
    if out is None:
        log(f"[{market}] no ETF data")
        return None
    res, mt, pct, holdings = out
    ETF.save_etf_outputs(market, as_of, res, mt, pct, holdings, out_root, history_root)
    log(f"[{market}] ETFs: rated {int(res['quant_score'].notna().sum())}/{len(res)} -> "
        f"{res['quant_rating'].value_counts().to_dict()}")
    return res


def rate_etf_list(market, targets, offline=False, max_age_days=1.0):
    """NEW: on-demand ETF rating (rates the whole ETF list, returns all rows)."""
    mk = C.MARKETS[market]
    etf_list = load_etf_universe(market)
    for t in targets:                                   # allow ETFs that are not in the list
        if t not in etf_list.index:
            etf_list.loc[t] = [t, "Custom", "yahoo"]
    stock_results = ETF.load_stock_results(OUT_ROOT)
    if offline:
        if market not in stock_results:
            res, *_ = rate_market(market, ["AAPL"] if market == "us" else ["RELIANCE.NS"],
                                  scope="market", offline=True)
            stock_results[market] = res
        uni = load_universe(market)
        raw = synthetic_etf_market(etf_list, mk["benchmark"], uni)
        source = "synthetic (offline)"
    else:
        raw = fetch_etfs(list(etf_list.index), mk["benchmark"], max_age_days=max_age_days)
        source = "Yahoo Finance via yfinance"
        if market not in stock_results:
            log(f"[{market}] no stock ratings in outputs/ - run `nightly --market {market}` "
                "first to grade ETF holdings")
    mt, holdings = ETF.build_etf_table(raw, mk["benchmark"], etf_list, stock_results)
    res, pct = ETF.score_etfs(mt)
    return res, mt, pct, holdings, source


# ---------------------------------------------------------------------------
# Seeking Alpha comparison
# ---------------------------------------------------------------------------
LABEL_NUM = {"Strong Sell": 1, "Sell": 2, "Hold": 3, "Buy": 4, "Strong Buy": 5}


def compare_with_sa(res, sa_csv):
    sa = pd.read_csv(sa_csv)
    sa["ticker"] = sa["ticker"].astype(str).str.upper().str.strip()
    sa = sa.set_index("ticker")
    rows = []
    for tk in sa.index:
        if tk not in res.index:
            continue
        r = {"ticker": tk, "sa_rating": sa.at[tk, "sa_rating"],
             "sa_score": fnum(sa.at[tk, "sa_score"]) if "sa_score" in sa.columns else float("nan"),
             "our_rating": res.at[tk, "quant_rating"], "our_score": res.at[tk, "quant_score"]}
        for f in C.FACTOR_NAMES:
            r[f"sa_{f}"] = sa.at[tk, f"sa_{f}"] if f"sa_{f}" in sa.columns else ""
            r[f"our_{f}"] = res.at[tk, f + "_grade"]
        rows.append(r)
    if not rows:
        return pd.DataFrame(), {}
    cmp_ = pd.DataFrame(rows).set_index("ticker")
    a, b = cmp_["sa_rating"].map(LABEL_NUM), cmp_["our_rating"].map(LABEL_NUM)
    stats = {"n": int(len(cmp_)), "exact_match": float((a == b).mean()),
             "within_one_notch": float(((a - b).abs() <= 1).mean())}
    if len(cmp_) > 2:
        stats["rating_spearman"] = float(a.corr(b, method="spearman"))
    if cmp_["sa_score"].notna().sum() > 2:
        stats["score_mae"] = float((cmp_["sa_score"] - cmp_["our_score"]).abs().mean())
        stats["score_spearman"] = float(cmp_["sa_score"].corr(cmp_["our_score"], method="spearman"))
    for f in C.FACTOR_NAMES:
        s, o = cmp_[f"sa_{f}"].astype(str), cmp_[f"our_{f}"].astype(str)
        mask = s.isin(C.GRADE_ORDER) & o.isin(C.GRADE_ORDER)
        if mask.any():
            diff = (s[mask].map(grade_rank) - o[mask].map(grade_rank)).abs()
            stats[f"{f}_grade_within_2_steps"] = float((diff <= 2).mean())
            stats[f"{f}_grade_mean_abs_steps"] = float(diff.mean())
    return cmp_, stats


# ---------------------------------------------------------------------------
# One-off HTML report for the `rate` command
# ---------------------------------------------------------------------------
RATING_COLOR = {"Strong Buy": "#0b6e4f", "Buy": "#4f9d74", "Hold": "#c9971a",
                "Sell": "#d9682b", "Strong Sell": "#b3261e", "Not Rated": "#888"}


def grade_color(g):
    if g == "NA":
        return "#bbb"
    r = grade_rank(g) / (len(C.GRADE_ORDER) - 1)
    return f"hsl({int(r * 130)},55%,40%)"


def _fmt(v, kind="pct"):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    if isinstance(v, float) and math.isinf(v):
        return "neg"
    if kind == "pct":
        return f"{v * 100:.1f}%"
    if kind == "x":
        return f"{v:.1f}x"
    return f"{v:,.2f}"


METRIC_KIND = {m: ("x" if f == "value" else "pct") for f, ms in C.FACTORS.items() for m in ms}
METRIC_KIND["eps_up_down_30d"] = "num"


def write_report(results, path, cmp_=None, stats=None, etf_results=None):
    """results: list of (market, res, mt, pct, targets, source).
    etf_results (NEW): list of (market, res, mt, pct, targets, source, holdings)."""
    e = html.escape

    def chip(g):
        return f'<span class="g" style="background:{grade_color(g)}">{e(g)}</span>'

    body = []
    for market, res, mt, pct, targets, source in results:
        rows, details = [], []
        for tk in targets:
            if tk not in res.index:
                continue
            r = res.loc[tk]
            rows.append(
                f"<tr><td><b>{e(tk)}</b><br><small>{e(str(r['name']))}</small></td>"
                f"<td>{e(str(r['sector']))}</td><td><span class='r' style='background:"
                f"{RATING_COLOR.get(r['quant_rating'], '#888')}'>{e(r['quant_rating'])}</span></td>"
                f"<td>{_fmt(r['quant_score'], 'num')}</td>"
                + "".join(f"<td>{chip(r[f + '_grade'])}</td>" for f in C.FACTOR_NAMES)
                + f"<td><small>{e(r['cap_reason']) if r['capped'] else ''}</small></td></tr>")
            blocks = []
            for f, ms in C.FACTORS.items():
                lines = "".join(
                    f"<tr><td>{e(m)}</td><td>{_fmt(mt.at[tk, m], METRIC_KIND[m])}</td>"
                    f"<td>{'–' if math.isnan(pct.at[tk, m]) else f'{pct.at[tk, m]:.0f}'}</td></tr>"
                    for m in ms)
                blocks.append(f"<div class='card'><h4>{f.title()} {chip(r[f + '_grade'])}</h4>"
                              f"<table class='m'><tr><th>metric</th><th>value</th><th>pct</th></tr>"
                              f"{lines}</table></div>")
            n_sec = int((res["sector"] == r["sector"]).sum())
            details.append(f"<h3>{e(tk)} – {e(str(r['name']))} <small>({e(str(r['sector']))}, "
                           f"{n_sec} sector peers, {len(res)} stocks in comparison)</small></h3>"
                           f"<div class='grid'>{''.join(blocks)}</div>")
        body.append(
            f"<h2>{e(C.MARKETS[market]['name'])}</h2><p><small>data: {e(source)} · "
            f"{len(res)} stocks compared</small></p><table><tr><th>Ticker</th><th>Sector</th>"
            f"<th>Rating</th><th>Score</th>"
            + "".join(f"<th>{f.title()}</th>" for f in C.FACTOR_NAMES)
            + f"<th>Capped by</th></tr>{''.join(rows)}</table>{''.join(details)}")
    for market, res, mt, pct, targets, source, holdings in (etf_results or []):   # NEW
        rows = []
        for tk in targets:
            r, h = res.loc[tk], holdings.get(tk, {})
            top = ", ".join(f"{x[0]} {x[1]:.1%} ({x[3] or 'NR'})" for x in h.get("top", [])[:10])
            rows.append(
                f"<tr><td><b>{e(tk)}</b><br><small>{e(str(r['name']))}</small></td>"
                f"<td>{e(str(r['category']))}</td><td><span class='r' style='background:"
                f"{RATING_COLOR.get(r['quant_rating'], '#888')}'>{e(r['quant_rating'])}</span></td>"
                f"<td>{_fmt(r['quant_score'], 'num')}</td><td>{_fmt(r['expense_ratio'], 'pct')}</td>"
                + "".join(f"<td>{chip(r[f + '_grade'])}</td>" for f in C.ETF_FACTOR_NAMES)
                + f"<td><small>{_fmt(r['holdings_score'], 'num')} · {h.get('coverage', 0):.0%} rated"
                  f"<br>{e(top)}</small></td></tr>")
        body.append(f"<h2>ETFs – {e(C.MARKETS[market]['name'])}</h2><p><small>data: {e(source)} · "
                    f"{len(res)} ETFs compared</small></p><table><tr><th>ETF</th><th>Category</th>"
                    f"<th>Rating</th><th>Score</th><th>Expense</th>"
                    + "".join(f"<th>{f.title()}</th>" for f in C.ETF_FACTOR_NAMES)
                    + f"<th>Holdings quant</th></tr>{''.join(rows)}</table>")
    if cmp_ is not None and not cmp_.empty:
        crow = "".join(
            f"<tr><td><b>{e(tk)}</b></td><td>{e(str(c['sa_rating']))}</td>"
            f"<td>{_fmt(c['sa_score'], 'num')}</td><td>{e(str(c['our_rating']))}</td>"
            f"<td>{_fmt(c['our_score'], 'num')}</td>"
            + "".join(f"<td>{e(str(c['sa_' + f]))} / {e(str(c['our_' + f]))}</td>"
                      for f in C.FACTOR_NAMES) + "</tr>" for tk, c in cmp_.iterrows())
        st = "".join(f"<li>{e(k)}: <b>{v:.2f}</b></li>" if isinstance(v, float)
                     else f"<li>{e(k)}: <b>{v}</b></li>" for k, v in (stats or {}).items())
        body.append(f"<h2>Comparison with Seeking Alpha</h2><ul>{st}</ul><table><tr><th>Ticker</th>"
                    f"<th>SA</th><th>SA score</th><th>Ours</th><th>Our score</th>"
                    + "".join(f"<th>{f.title()}<br><small>SA / ours</small></th>"
                              for f in C.FACTOR_NAMES) + f"</tr>{crow}</table>")
    doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Quant Ratings</title>
<style>body{{font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;max-width:1150px;margin:auto;padding:20px;color:#1c2430}}
table{{border-collapse:collapse;width:100%;margin:10px 0}}th,td{{border:1px solid #dde3ea;padding:6px 8px;text-align:left}}
th{{background:#f4f6f8}}.g,.r{{color:#fff;border-radius:6px;padding:2px 8px;font-weight:600;font-size:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px}}
.card{{border:1px solid #dde3ea;border-radius:8px;padding:8px;background:#fafbfc}}.card h4{{margin:2px 0 6px}}
table.m td,table.m th{{font-size:12px;padding:3px 5px}}h2{{border-bottom:2px solid #0b6e4f;padding-bottom:4px}}</style></head>
<body><h1>Quant Ratings</h1><p>Generated {datetime.now():%Y-%m-%d %H:%M}. Educational model, not investment advice.</p>
{''.join(body)}</body></html>"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        f.write(doc)
