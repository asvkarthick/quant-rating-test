"""NEW v2.5: earnings dates and EPS history (estimate vs actual) from Yahoo Finance via yfinance.

What it provides for one stock:

* next earnings date, its time of day (before open / after close / during market hours) and
  whether Yahoo marks the date as estimated (not yet confirmed by the company)
* consensus for that quarter: EPS (average, low, high, number of analysts), revenue, year-ago EPS
* the last N (default 8) reported quarters: report date, period, EPS estimate, actual EPS,
  surprise ($ and %), beat / miss / in line
* the price reaction to each report (close before the news -> close after the news) and how
  big it was compared with a normal day (multiples of the 60-day daily standard deviation)
* a summary: beats out of N, average surprise, current beat streak, average absolute move

Sources, in order:
  1. Ticker.get_earnings_dates(limit)  - report dates with times, estimates and actuals
                                         (Yahoo's earnings calendar; usually 8+ quarters)
  2. Ticker.get_earnings_history()     - last 4 quarters (estimate, actual, period end);
                                         fills gaps and labels fiscal periods
  3. Ticker.calendar / info timestamps - next date and its range when (1) has no future row
The fundamentals cache (earnings_estimate / revenue_estimate "0q") gives the consensus.
"""
import json
import math
import os
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from . import config as C
from .data import fnum, log

TZ = {"us": "America/New_York", "in": "Asia/Kolkata"}
SESSION = {"us": (9 * 60 + 30, 16 * 60), "in": (9 * 60 + 15, 15 * 60 + 30)}   # minutes after midnight
TIMING_LABEL = {"BMO": "before market open", "AMC": "after market close",
                "DMH": "during market hours", "": "time not announced"}
INLINE_TOL = 0.005          # |actual - estimate| <= half a cent (US) / half a paisa -> "in line"


def market_of(ticker):
    return "in" if str(ticker).upper().endswith((".NS", ".BO")) else "us"


def _isnan(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def _clean(v, nd=4):
    v = fnum(v)
    return None if math.isnan(v) else round(v, nd)


# ---------------------------------------------------------------------------
# Dates and timing
# ---------------------------------------------------------------------------
def _local(ts, market):
    ts = pd.Timestamp(ts)
    if ts.tzinfo is None:
        return ts
    return ts.tz_convert(TZ[market])


def timing_of(ts, market):
    """BMO / AMC / DMH from the time of day in the exchange's time zone ('' = no time given)."""
    if ts is None:
        return ""
    loc = _local(ts, market)
    m = loc.hour * 60 + loc.minute
    if m == 0:
        return ""
    o, c = SESSION[market]
    return "BMO" if m < o else ("AMC" if m >= c else "DMH")


def _epoch_ts(v):
    v = fnum(v)
    if math.isnan(v) or v <= 0:
        return None
    return pd.Timestamp(datetime.fromtimestamp(v, tz=timezone.utc))


def period_label(period_end):
    """Quarter label from the fiscal period end, e.g. 2026-09-27 -> "Sep '26"."""
    p = pd.Timestamp(period_end)
    if p.day <= 7:                       # 52/53-week years end in the first days of a month
        p = p - pd.Timedelta(days=p.day)
    return p.strftime("%b '%y")


def guess_period_end(report_date):
    """Last calendar-quarter end at least 10 days before the report (used when Yahoo has no period)."""
    d = pd.Timestamp(report_date) - pd.Timedelta(days=10)
    return (d.to_period("Q") - 1).end_time.normalize()


def next_from_info(info, ticker, today=None):
    """Next earnings date from Ticker.info timestamps (no extra request). {} if unknown or past."""
    market = market_of(ticker)
    today = pd.Timestamp(today or date.today()).normalize()
    cands = [_epoch_ts(info.get(k)) for k in ("earningsTimestampStart", "earningsTimestamp",
                                               "earningsCallTimestampStart")]
    cands = [c for c in cands if c is not None and _local(c, market).tz_localize(None).normalize() >= today]
    if not cands:
        return {}
    ts = min(cands)
    end = _epoch_ts(info.get("earningsTimestampEnd"))
    loc = _local(ts, market)
    out = {"date": loc.strftime("%Y-%m-%d"), "timing": timing_of(ts, market),
           "estimated": bool(info.get("isEarningsDateEstimate")) if info.get("isEarningsDateEstimate") is not None else None}
    if end is not None and _local(end, market).strftime("%Y-%m-%d") > out["date"]:
        out["end"] = _local(end, market).strftime("%Y-%m-%d")
    return out


# ---------------------------------------------------------------------------
# Parsing yfinance frames (column names differ between yfinance versions)
# ---------------------------------------------------------------------------
def _find_col(df, *needles):
    for c in df.columns:
        lc = str(c).lower()
        if any(n in lc for n in needles):
            return c
    return None


def rows_from_earnings_dates(df, market):
    """get_earnings_dates() frame -> list of {ts, date, timing, est, act, surprise_pct}."""
    if df is None or len(df) == 0:
        return []
    df = df.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        dc = _find_col(df, "earnings date", "date")
        if dc is None:
            return []
        df = df.set_index(dc)
        df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    ev = _find_col(df, "event")
    if ev is not None:                                   # keep earnings, drop meetings / calls
        df = df[df[ev].astype(str).str.lower().str.contains("earning|report", regex=True)]
    est_c = _find_col(df, "estimate")
    act_c = _find_col(df, "reported", "actual")
    sur_c = _find_col(df, "surprise")
    rows = []
    for ts, r in df.iterrows():
        if pd.isna(ts):
            continue
        est = fnum(r.get(est_c)) if est_c else float("nan")
        act = fnum(r.get(act_c)) if act_c else float("nan")
        sur = fnum(r.get(sur_c)) if sur_c else float("nan")
        rows.append({"ts": pd.Timestamp(ts), "date": _local(ts, market).strftime("%Y-%m-%d"),
                     "timing": timing_of(ts, market), "est": est, "act": act, "surprise_pct": sur})
    rows.sort(key=lambda x: x["date"])
    # the same report can appear twice (e.g. estimate row + reported row): keep the reported one
    out = {}
    for r in rows:
        k = r["date"]
        if k not in out or (_isnan(out[k]["act"]) and not _isnan(r["act"])):
            out[k] = r
    return list(out.values())


def rows_from_earnings_history(df):
    """get_earnings_history() frame (index = fiscal quarter end) -> list of {period_end, est, act}."""
    if df is None or len(df) == 0:
        return []
    est_c, act_c = _find_col(df, "epsestimate", "estimate"), _find_col(df, "epsactual", "actual")
    out = []
    for q, r in df.iterrows():
        q = pd.Timestamp(q)
        if pd.isna(q):
            continue
        out.append({"period_end": q.tz_localize(None) if q.tzinfo else q,
                    "est": fnum(r.get(est_c)) if est_c else float("nan"),
                    "act": fnum(r.get(act_c)) if act_c else float("nan")})
    return sorted(out, key=lambda x: x["period_end"])


def classify(est, act):
    if _isnan(est) or _isnan(act):
        return ""
    if abs(act - est) <= INLINE_TOL:
        return "inline"
    return "beat" if act > est else "miss"


def surprise_pct(est, act):
    if _isnan(est) or _isnan(act) or abs(est) < 1e-9:
        return float("nan")
    return (act - est) / abs(est) * 100


def combine(date_rows, hist_rows, today, quarters=8):
    """Merge both sources into (history oldest->newest, next_row_or_None)."""
    today = pd.Timestamp(today).strftime("%Y-%m-%d")
    past = [r for r in date_rows if r["date"] < today or not _isnan(r["act"])]
    future = [r for r in date_rows if r["date"] >= today and _isnan(r["act"])]
    hist = []
    for r in past:
        if _isnan(r["act"]) and _isnan(r["est"]):
            continue
        hist.append({"date": r["date"], "timing": r["timing"], "period_end": None,
                     "est": r["est"], "act": r["act"], "surprise_pct": r["surprise_pct"]})
    used = set()
    for h in hist_rows:                                  # attach fiscal periods / fill gaps
        pe = h["period_end"]
        match = None
        for i, r in enumerate(hist):
            if i in used:
                continue
            gap = (pd.Timestamp(r["date"]) - pe).days
            if 0 < gap <= 100:
                match = i
                break
        if match is not None:
            used.add(match)
            r = hist[match]
            r["period_end"] = pe
            if _isnan(r["est"]):
                r["est"] = h["est"]
            if _isnan(r["act"]):
                r["act"] = h["act"]
        elif not _isnan(h["act"]):
            hist.append({"date": None, "timing": "", "period_end": pe, "est": h["est"],
                         "act": h["act"], "surprise_pct": float("nan")})
            used.add(len(hist) - 1)
    for r in hist:
        if r["period_end"] is None and r["date"]:
            r["period_end"] = guess_period_end(r["date"])
        if _isnan(r["surprise_pct"]):
            r["surprise_pct"] = surprise_pct(r["est"], r["act"])
        r["period"] = period_label(r["period_end"])
        r["surprise"] = float("nan") if _isnan(r["est"]) or _isnan(r["act"]) else r["act"] - r["est"]
        r["result"] = classify(r["est"], r["act"])
    hist.sort(key=lambda r: r["date"] or pd.Timestamp(r["period_end"]).strftime("%Y-%m-%d"))
    # one row per fiscal quarter (the date source can repeat a quarter, e.g. a restated row)
    seen, uniq = set(), []
    for r in reversed(hist):
        k = r["period"]
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    hist = list(reversed(uniq))[-quarters:]
    nxt = future[0] if future else None
    return hist, nxt


# ---------------------------------------------------------------------------
# Price reaction
# ---------------------------------------------------------------------------
def reaction(close, report_date, timing):
    """(move, sigma_day, n_days) for one report. close: daily closes (DatetimeIndex, tz-naive).

    BMO / DMH: close the day before -> close on the report day.
    AMC:       close on the report day -> close the next trading day.
    unknown:   close the day before -> close the next trading day (2-day move)."""
    c = close.dropna()
    if len(c) < 30 or not report_date:
        return float("nan"), float("nan"), 0
    d = pd.Timestamp(report_date)
    before = c[c.index < d]
    on_or_after = c[c.index >= d]
    after = c[c.index > d]
    if timing in ("BMO", "DMH"):
        base, react, n = (before, on_or_after, 1)
    elif timing == "AMC":
        base, react, n = (c[c.index <= d], after, 1)
    else:
        base, react, n = (before, after, 2)
    if len(base) < 21 or len(react) == 0:
        return float("nan"), float("nan"), 0
    b, r = float(base.iloc[-1]), float(react.iloc[0])
    lr = np.log(base / base.shift(1)).dropna().iloc[-60:]
    sig = float(lr.std()) if len(lr) >= 20 else float("nan")
    return r / b - 1, sig, n


def add_reactions(history, close):
    for r in history:
        mv, sig, n = reaction(close, r.get("date"), r.get("timing", ""))
        r["move"] = mv
        r["move_sigma"] = abs(mv) / (sig * math.sqrt(n)) if n and sig and not math.isnan(sig) and sig > 0 else float("nan")
    return history


def summarize(history):
    graded = [r for r in history if r.get("result")]
    beats = sum(r["result"] == "beat" for r in graded)
    misses = sum(r["result"] == "miss" for r in graded)
    streak = 0
    for r in reversed(graded):
        if r["result"] != "beat":
            break
        streak += 1
    sp = [r["surprise_pct"] for r in graded if not _isnan(r.get("surprise_pct"))]
    mv = [r["move"] for r in history if not _isnan(r.get("move"))]
    ms = [r["move_sigma"] for r in history if not _isnan(r.get("move_sigma"))]
    return {"n": len(graded), "beats": beats, "misses": misses, "inline": len(graded) - beats - misses,
            "streak": streak,
            "avg_surprise_pct": float(np.mean(sp)) if sp else float("nan"),
            "median_surprise_pct": float(np.median(sp)) if sp else float("nan"),
            "avg_abs_move": float(np.mean(np.abs(mv))) if mv else float("nan"),
            "up_moves": int(sum(m > 0 for m in mv)), "n_moves": len(mv),
            "avg_move_sigma": float(np.mean(ms)) if ms else float("nan")}


def consensus(rec):
    """Next-quarter consensus from the fundamentals cache (earnings_estimate / revenue_estimate '0q')."""
    ee = (rec or {}).get("earnings_estimate") or {}
    re_ = (rec or {}).get("revenue_estimate") or {}
    q = ee.get("0q") or {}
    rq = re_.get("0q") or {}
    return {"eps_avg": fnum(q.get("avg")), "eps_low": fnum(q.get("low")), "eps_high": fnum(q.get("high")),
            "n_analysts": fnum(q.get("numberOfAnalysts")), "eps_year_ago": fnum(q.get("yearAgoEps")),
            "rev_avg": fnum(rq.get("avg")), "rev_year_ago": fnum(rq.get("yearAgoRevenue"))}


# ---------------------------------------------------------------------------
# Fetching (live) with a cache
# ---------------------------------------------------------------------------
def fetch_earnings(ticker, quarters=8, today=None):
    """Raw earnings data for one ticker from Yahoo (two to three requests)."""
    from .data import yf_module          # CHANGED v2.9.1: writable cache
    yf = yf_module()
    market = market_of(ticker)
    today = pd.Timestamp(today or date.today()).normalize()
    t = yf.Ticker(ticker)
    src, date_rows, hist_rows = [], [], []
    try:
        df = t.get_earnings_dates(limit=max(12, quarters + 4))
        date_rows = rows_from_earnings_dates(df, market)
        if date_rows:
            src.append("earnings_dates")
    except Exception as e:  # noqa: BLE001
        log(f"  {ticker}: earnings_dates failed ({str(e)[:60]})")
    try:
        hist_rows = rows_from_earnings_history(t.get_earnings_history())
        if hist_rows:
            src.append("earnings_history")
    except Exception:  # noqa: BLE001
        pass
    nxt = {}
    future = [r for r in date_rows if r["date"] >= today.strftime("%Y-%m-%d") and _isnan(r["act"])]
    if not future:
        try:
            cal = t.calendar or {}
            ed = cal.get("Earnings Date") or []
            ed = [pd.Timestamp(x) for x in ed if pd.Timestamp(x) >= today]
            if ed:
                nxt = {"date": min(ed).strftime("%Y-%m-%d"), "timing": "",
                       "end": max(ed).strftime("%Y-%m-%d") if len(ed) > 1 else None}
                src.append("calendar")
        except Exception:  # noqa: BLE001
            pass
    return {"ticker": ticker, "fetched": datetime.now().isoformat(timespec="seconds"),
            "schema": 1, "source": src,
            "date_rows": [{**{k: v for k, v in r.items() if k != "ts"}, "ts": r["ts"].isoformat()} for r in date_rows],
            "hist_rows": [{**r, "period_end": r["period_end"].strftime("%Y-%m-%d")} for r in hist_rows],
            "next": nxt}


def _cache_file(ticker):
    d = os.path.join(C.CACHE_DIR, "earnings")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, ticker.replace("^", "_").replace("/", "_") + ".json")


def _raw_next_date(raw, today):
    t = pd.Timestamp(today).strftime("%Y-%m-%d")
    fut = [r["date"] for r in raw.get("date_rows", []) if r["date"] >= t and _isnan(fnum(r.get("act")))]
    if fut:
        return min(fut)
    return (raw.get("next") or {}).get("date")


def load_earnings(tickers, max_age_hours=20, workers=4, pause=0.2, quarters=8, today=None, refresh=False):
    """Raw earnings records for many tickers; cached in .cache/earnings/.

    A cached file is reused if it is younger than max_age_hours AND its next report date has
    not arrived yet (on or after a report day it is refetched so the actual EPS shows up)."""
    today = pd.Timestamp(today or date.today()).normalize()

    def one(tk):
        path = _cache_file(tk)
        if not refresh and os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_hours * 3600:
            with open(path) as f:
                cached = json.load(f)
            nd = _raw_next_date(cached, today)
            if nd is None or nd > today.strftime("%Y-%m-%d"):
                return tk, cached
        for attempt in range(3):
            try:
                rec = fetch_earnings(tk, quarters=quarters, today=today)
                if rec["source"]:
                    with open(path, "w") as f:
                        json.dump(rec, f, default=str)
                time.sleep(pause)
                return tk, rec
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                wait = 30 * (attempt + 1) if "Too Many" in msg or "429" in msg else 3 * (attempt + 1)
                log(f"  {tk}: earnings attempt {attempt + 1} failed ({msg[:60]}); retry in {wait}s")
                time.sleep(wait)
        if os.path.exists(path):
            with open(path) as f:
                return tk, json.load(f)
        return tk, None

    out, done = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for tk, rec in ex.map(one, tickers):
            done += 1
            if rec:
                out[tk] = rec
            if done % 100 == 0:
                log(f"  earnings {done}/{len(tickers)}")
    return out


def _decode_raw(raw):
    dr = []
    for r in raw.get("date_rows", []):
        dr.append({**r, "ts": pd.Timestamp(r["ts"]), "est": fnum(r.get("est")), "act": fnum(r.get("act")),
                   "surprise_pct": fnum(r.get("surprise_pct"))})
    hr = [{"period_end": pd.Timestamp(r["period_end"]), "est": fnum(r.get("est")), "act": fnum(r.get("act"))}
          for r in raw.get("hist_rows", [])]
    return dr, hr


def build_report(ticker, raw, close=None, info=None, fund_rec=None, quarters=8, today=None):
    """Everything the CLI and the website need, from a raw record (+ prices and cached info)."""
    today = pd.Timestamp(today or date.today()).normalize()
    market = market_of(ticker)
    dr, hr = _decode_raw(raw or {})
    hist, nrow = combine(dr, hr, today, quarters)
    if close is not None:
        add_reactions(hist, close)
    nxt = {}
    if nrow:
        nxt = {"date": nrow["date"], "timing": nrow["timing"],
               "eps_est_calendar": nrow["est"]}
    elif (raw or {}).get("next"):
        nxt = dict(raw["next"])
    info = info or {}
    from_info = next_from_info(info, ticker, today)
    if not nxt and from_info:
        nxt = dict(from_info)
    if nxt:
        if from_info and from_info.get("date") == nxt.get("date"):
            if not nxt.get("timing"):
                nxt["timing"] = from_info.get("timing", "")
            if from_info.get("end"):
                nxt["end"] = from_info["end"]
        if info.get("isEarningsDateEstimate") is not None:
            nxt["estimated"] = bool(info.get("isEarningsDateEstimate"))
        nxt.setdefault("estimated", None)
        nxt["days"] = int((pd.Timestamp(nxt["date"]) - today).days)
        nxt.update(consensus(fund_rec))
        if _isnan(nxt.get("eps_avg")) and not _isnan(fnum(nxt.get("eps_est_calendar"))):
            nxt["eps_avg"] = fnum(nxt["eps_est_calendar"])
        nxt.pop("eps_est_calendar", None)
    return {"ticker": ticker, "market": market, "next": nxt, "history": hist,
            "summary": summarize(hist), "source": (raw or {}).get("source", [])}


# ---------------------------------------------------------------------------
# Website payload / table fields
# ---------------------------------------------------------------------------
def to_payload(rep):
    """Compact JSON for data/charts/<m>/<T>.js -> "earn"."""
    n = rep.get("next") or {}
    nx = None
    if n.get("date"):
        nx = {"d": n["date"], "e": n.get("end"), "tm": n.get("timing", ""), "est": n.get("estimated"),
              "eps": _clean(n.get("eps_avg")), "lo": _clean(n.get("eps_low")), "hi": _clean(n.get("eps_high")),
              "na": _clean(n.get("n_analysts"), 0), "ya": _clean(n.get("eps_year_ago")),
              "rev": _clean(n.get("rev_avg"), 0), "rya": _clean(n.get("rev_year_ago"), 0)}
    q = [{"d": r.get("date"), "p": r.get("period"), "tm": r.get("timing", ""),
          "e": _clean(r.get("est")), "a": _clean(r.get("act")), "s": _clean(r.get("surprise_pct"), 2),
          "r": r.get("result", ""), "mv": _clean(r.get("move")), "x": _clean(r.get("move_sigma"), 2)}
         for r in rep.get("history", [])]
    s = rep.get("summary") or {}
    sm = {k: (_clean(v, 3) if isinstance(v, float) else v) for k, v in s.items()}
    if nx is None and not q:
        return None
    return {"next": nx, "q": q, "sum": sm, "src": rep.get("source", [])}


# ---------------------------------------------------------------------------
# Synthetic earnings (offline demo / tests) - deterministic per ticker
# ---------------------------------------------------------------------------
def _weekday(d):
    d = pd.Timestamp(d)
    while d.weekday() >= 5:
        d += pd.Timedelta(days=1)
    return d


def synthetic_next_date(ticker, as_of):
    r = np.random.default_rng(zlib.crc32(("earn" + ticker).encode()))
    return _weekday(pd.Timestamp(as_of) + pd.Timedelta(days=int(r.integers(2, 88))))


def synthetic_raw(ticker, as_of=None, eps_hint=None, quarters=8):
    """A raw record shaped like fetch_earnings() output, for offline mode."""
    market = market_of(ticker)
    as_of = pd.Timestamp(as_of or date.today()).normalize()
    r = np.random.default_rng(zlib.crc32(("earn" + ticker).encode()))
    nxt = synthetic_next_date(ticker, as_of)
    r.integers(2, 88)                                    # keep the stream aligned with synthetic_next_date
    timing = str(r.choice(["BMO", "AMC"] if market == "us" else ["DMH", "AMC"]))
    hour = {"BMO": (7, 0), "AMC": (16, 5), "DMH": (13, 0)}[timing]
    base = abs(fnum(eps_hint)) / 4 if not _isnan(fnum(eps_hint)) and fnum(eps_hint) else float(r.uniform(0.3, 3))
    growth = float(r.uniform(-0.03, 0.06))
    skill = float(r.uniform(-0.02, 0.06))
    rows = []
    for k in range(quarters + 1, -1, -1):              # k = 0 is the next (future) report
        d = _weekday(nxt - pd.Timedelta(days=91 * k + int(r.integers(-3, 4))) if k else nxt)
        ts = pd.Timestamp(d.year, d.month, d.day, *hour).tz_localize(TZ[market])
        est = round(base * (1 + growth) ** (quarters + 1 - k), 2)
        act = float("nan") if k == 0 else round(est * (1 + float(r.normal(skill, 0.07))), 2)
        rows.append({"ts": ts.isoformat(), "date": ts.strftime("%Y-%m-%d"), "timing": timing,
                     "est": est, "act": act, "surprise_pct": float("nan")})
    return {"ticker": ticker, "fetched": "synthetic", "schema": 1, "source": ["synthetic"],
            "date_rows": rows, "hist_rows": [], "next": {}}


def synthetic_info_fields(ticker, as_of):
    """Info timestamps for synthetic fundamentals, consistent with synthetic_raw()."""
    market = market_of(ticker)
    raw = synthetic_raw(ticker, as_of, quarters=1)
    fut = [x for x in raw["date_rows"] if _isnan(fnum(x["act"]))]
    ts = pd.Timestamp(fut[0]["ts"])
    est = zlib.crc32(("earnflag" + ticker).encode()) % 3 == 0
    return {"earningsTimestampStart": int(ts.timestamp()), "earningsTimestamp": int(ts.timestamp()),
            "isEarningsDateEstimate": est, "_market": market}


# ---------------------------------------------------------------------------
# Text output (CLI)
# ---------------------------------------------------------------------------
def _m(v, cur, nd=2):
    v = fnum(v)
    if math.isnan(v):
        return "–"
    sym = "₹" if cur == "INR" else "$"
    return f"-{sym}{abs(v):,.{nd}f}" if v < 0 else f"{sym}{v:,.{nd}f}"


def _big(v, cur):
    v = fnum(v)
    if math.isnan(v):
        return "–"
    sym = "₹" if cur == "INR" else "$"
    for div, s in ((1e12, "T"), (1e9, "B"), (1e7 if cur == "INR" else 1e6, "Cr" if cur == "INR" else "M")):
        if abs(v) >= div:
            return f"{sym}{v / div:,.2f}{s}"
    return f"{sym}{v:,.0f}"


def format_report(rep, cur="USD"):
    t, n, h, s = rep["ticker"], rep.get("next") or {}, rep.get("history") or [], rep.get("summary") or {}
    lines = []
    if n.get("date"):
        d = pd.Timestamp(n["date"])
        rng = f" – {pd.Timestamp(n['end']).strftime('%a %d %b')}" if n.get("end") else ""
        flag = {True: " · estimated date", False: " · confirmed"}.get(n.get("estimated"), "")
        lines.append(f"{t}  next earnings: {d.strftime('%a %d %b %Y')}{rng}, {TIMING_LABEL.get(n.get('timing', ''), '')}"
                     f" · in {n['days']} day(s){flag}")
        cons = []
        if not _isnan(fnum(n.get("eps_avg"))):
            r = "" if _isnan(fnum(n.get("eps_low"))) else f" (range {_m(n['eps_low'], cur)} – {_m(n['eps_high'], cur)})"
            na = "" if _isnan(fnum(n.get("n_analysts"))) else f", {int(n['n_analysts'])} analysts"
            ya = "" if _isnan(fnum(n.get("eps_year_ago"))) else f", year-ago {_m(n['eps_year_ago'], cur)}"
            cons.append(f"consensus EPS {_m(n['eps_avg'], cur)}{r}{na}{ya}")
        if not _isnan(fnum(n.get("rev_avg"))):
            cons.append(f"revenue {_big(n['rev_avg'], cur)}")
        if cons:
            lines.append("      " + " · ".join(cons))
    else:
        lines.append(f"{t}  next earnings: not announced")
    if h:
        lines.append(f"      {'quarter':8} {'reported':10} {'when':4} {'estimate':>9} {'actual':>9} "
                     f"{'surprise':>9} {'result':6} {'move':>7} {'vs normal day':>13}")
        for r in reversed(h):
            sp = r.get("surprise_pct")
            mv, x = r.get("move"), r.get("move_sigma")
            lines.append(f"      {r['period']:8} {r.get('date') or '–':10} {r.get('timing') or '–':4} "
                         f"{_m(r['est'], cur):>9} {_m(r['act'], cur):>9} "
                         f"{'–' if _isnan(sp) else f'{sp:+.1f}%':>9} {r.get('result') or '–':6} "
                         f"{'–' if _isnan(mv) else f'{mv * 100:+.1f}%':>7} {'–' if _isnan(x) else f'{x:.1f}x':>13}")
        if s.get("n"):
            av = s["avg_surprise_pct"]
            mv = s["avg_abs_move"]
            lines.append(f"      beat {s['beats']} of {s['n']}, missed {s['misses']}"
                         f"{', in line ' + str(s['inline']) if s['inline'] else ''} · avg surprise {av:+.1f}%"
                         f" · beat streak {s['streak']}"
                         + ("" if _isnan(mv) else f" · avg move ±{mv * 100:.1f}% ({s['avg_move_sigma']:.1f}x a normal day),"
                                                   f" up {s['up_moves']} of {s['n_moves']}"))
    else:
        lines.append("      no reported quarters found")
    lines.append(f"      source: {', '.join(rep.get('source') or ['none'])}")
    return "\n".join(lines)


def report_frame(reps):
    rows = []
    for rep in reps:
        for r in rep.get("history", []):
            rows.append({"ticker": rep["ticker"], "period": r["period"], "report_date": r.get("date"),
                         "timing": r.get("timing"), "eps_estimate": r["est"], "eps_actual": r["act"],
                         "surprise": r.get("surprise"), "surprise_pct": r.get("surprise_pct"),
                         "result": r.get("result"), "move": r.get("move"), "move_vs_normal_day": r.get("move_sigma")})
        n = rep.get("next") or {}
        if n.get("date"):
            rows.append({"ticker": rep["ticker"], "period": "next", "report_date": n["date"],
                         "timing": n.get("timing"), "eps_estimate": n.get("eps_avg")})
    return pd.DataFrame(rows)
