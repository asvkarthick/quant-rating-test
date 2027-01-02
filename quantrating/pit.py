"""NEW v2.9: point-in-time fundamentals for the backtest.

A backtest is only honest if every number it uses on date t was public on date t. Yahoo's
statements carry no "published on" date and only reach back ~4 years, so for US stocks the
backtest reads SEC EDGAR XBRL "company facts" (free, no key): every value a company ever filed,
with the date it was filed (`filed`). A value is used from the day after its filing date. A later
restatement replaces it only from its own filing date.

Sources, in order:
  * US: SEC companyfacts  https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
        (needs a User-Agent with contact details: set SEC_USER_AGENT="Your Name you@mail.com")
  * fallback / India: yfinance annual + quarterly statements, assumed public
        `lag_q` days after a quarter end and `lag_a` days after a fiscal year end
  * offline: synthetic facts (tests)

All sources become the same list of facts  {c, start, end, val, filed}  (start None for balance
sheet values). `timeline()` turns them into "known-from" series, one value per filing date:
TTM sums of the last 4 quarters (quarters are derived from 10-Q year-to-date figures and
10-K annual figures where needed), the TTM one and three years earlier, and balance-sheet levels.
"""
import functools
import gzip
import json
import math
import os
import time
import zlib
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from . import config as C
from .data import log

SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# concept -> (candidate XBRL tags in priority order, kind). kind: dur = flow over a period,
# inst = balance-sheet level at a date
CONCEPTS = {
    "rev": (["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
             "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet",
             "RevenuesNetOfInterestExpense", "InterestAndDividendIncomeOperating"], "dur"),
    "gp": (["GrossProfit"], "dur"),
    "op": (["OperatingIncomeLoss"], "dur"),
    "ni": (["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"], "dur"),
    "da": (["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
            "DepreciationAmortizationAndAccretionNet", "Depreciation"], "dur"),
    "ocf": (["NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"], "dur"),
    "capex": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"], "dur"),
    "eq": (["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"], "inst"),
    "assets": (["Assets"], "inst"),
    "debt": (["LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"], "inst"),
    "cash": (["CashAndCashEquivalentsAtCarryingValue",
              "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"], "inst"),
}
SHARE_TAGS = [("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "CommonStockSharesOutstanding")]
DUR = [k for k, (_, kind) in CONCEPTS.items() if kind == "dur"]
INST = [k for k, (_, kind) in CONCEPTS.items() if kind == "inst"] + ["shares"]

Q_DAYS = (75, 105)      # a quarter
Y_DAYS = (350, 380)     # a fiscal year


@functools.lru_cache(maxsize=200000)
def _d_str(s):
    return date.fromisoformat(s[:10])


def _d(s):
    return s if isinstance(s, date) else _d_str(str(s))


# ---------------------------------------------------------------------------
# SEC EDGAR
# ---------------------------------------------------------------------------
def _sec_get(url, ua, tries=4):
    import requests
    for k in range(tries):
        try:
            r = requests.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"}, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code in (403, 429, 503):
                time.sleep(2 + 4 * k)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            if k == tries - 1:
                log(f"  SEC {url[-30:]}: {e}")
            time.sleep(1 + 2 * k)
    return None


def sec_user_agent():
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if not ua:
        ua = C.BACKTEST.get("sec_user_agent") or ""
    return ua


def cik_map(cache_dir, ua, max_age_days=30):
    p = os.path.join(cache_dir, "company_tickers.json")
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
        raw = json.load(open(p))
    else:
        raw = _sec_get(SEC_TICKERS, ua)
        if raw is None:
            return {}
        json.dump(raw, open(p, "w"))
    return {v["ticker"].upper().replace(".", "-"): int(v["cik_str"]) for v in raw.values()}


def parse_companyfacts(js):
    """companyfacts JSON -> list of facts {c, start, end, val, filed} (keeps every filed version)."""
    facts = []
    g = (js or {}).get("facts", {})
    gaap = g.get("us-gaap", {})
    for c, (tags, kind) in CONCEPTS.items():
        seen = set()
        for tag in tags:
            units = (gaap.get(tag) or {}).get("units", {})
            vals = units.get("USD") or []
            added = set()
            for v in vals:
                end, filed = v.get("end"), v.get("filed")
                start = v.get("start") if kind == "dur" else None
                if not end or not filed or v.get("val") is None:
                    continue
                key = (start, end)
                if key in seen:                    # a higher-priority tag already has this period
                    continue
                facts.append({"c": c, "start": start, "end": end, "val": float(v["val"]), "filed": filed})
                added.add(key)
            seen |= added
    # shares: cover-page shares outstanding; several share classes on one date are added up
    for ns, tag in SHARE_TAGS:
        vals = ((g.get(ns, {}).get(tag) or {}).get("units", {}) or {}).get("shares") or []
        if not vals:
            continue
        agg = {}
        for v in vals:
            if v.get("end") and v.get("filed") and v.get("val") is not None:
                k = (v.get("accn"), v["end"], v["filed"])
                agg[k] = agg.get(k, 0.0) + float(v["val"])
        for (_, end, filed), val in agg.items():
            facts.append({"c": "shares", "start": None, "end": end, "val": val, "filed": filed})
        break
    return facts


def _trim_facts(facts, since):
    s = str(since)
    return [f for f in facts if f["end"] >= s]


def load_sec_facts(tickers, cache_dir, since, ua=None, max_age_days=7, pause=0.12, log_every=50):
    """{ticker: facts} for every ticker SEC knows; cached (trimmed) in cache_dir/sec/<T>.json.gz."""
    ua = ua or sec_user_agent()
    os.makedirs(os.path.join(cache_dir, "sec"), exist_ok=True)
    if not ua:
        log("  SEC: set SEC_USER_AGENT='Your Name you@example.com' (SEC asks for a contact); skipping SEC")
        return {}
    ciks = cik_map(cache_dir, ua)
    out, fetched = {}, 0
    for i, t in enumerate(tickers):
        cik = ciks.get(t.upper().replace(".", "-"))
        if not cik:
            continue
        p = os.path.join(cache_dir, "sec", f"{t}.json.gz")
        ps = p[:-len(".json.gz")] + ".since"             # NEW v2.9.2: the trim date of the cached file
        cached_since = open(ps).read().strip() if os.path.exists(ps) else "9999-99-99"   # unknown (pre-v2.9.2): re-download
        if (os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400
                and cached_since <= str(since)):        # an earlier start needs older filings: download again
            with gzip.open(p, "rt") as f:
                out[t] = json.load(f)
            continue
        js = _sec_get(SEC_FACTS.format(cik=cik), ua)
        fetched += 1
        time.sleep(pause)                          # SEC fair-access limit: 10 requests / second
        if js is None:
            continue
        facts = _trim_facts(parse_companyfacts(js), since)
        with gzip.open(p, "wt") as f:
            json.dump(facts, f, separators=(",", ":"))
        with open(ps, "w") as f:
            f.write(str(since))
        out[t] = facts
        if fetched % log_every == 0:
            log(f"  SEC company facts: {i + 1}/{len(tickers)}")
    log(f"  SEC company facts: {len(out)}/{len(tickers)} tickers ({fetched} downloaded)")
    return out


# ---------------------------------------------------------------------------
# yfinance statements (fallback; no filing dates -> fixed lag)
# ---------------------------------------------------------------------------
YF_ROWS = {
    "rev": ["Total Revenue", "Operating Revenue"], "gp": ["Gross Profit"], "op": ["Operating Income", "Total Operating Income As Reported"],
    "ni": ["Net Income", "Net Income Common Stockholders"], "da": ["Reconciled Depreciation", "Depreciation And Amortization"],
    "ocf": ["Operating Cash Flow"], "capex": ["Capital Expenditure"],
    "eq": ["Stockholders Equity", "Common Stock Equity"], "assets": ["Total Assets"],
    "debt": ["Total Debt", "Long Term Debt"], "cash": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"],
    "shares": ["Ordinary Shares Number", "Share Issued"],
}


def facts_from_frames(frames, lag_q, lag_a):
    """frames: {'q_is','a_is','q_cf','a_cf','q_bs','a_bs': DataFrame rows=items, cols=period ends}."""
    facts = []
    for key, df in frames.items():
        if df is None or not len(df):
            continue
        q = key.startswith("q_")
        lag = lag_q if q else lag_a
        for c, rows in YF_ROWS.items():
            kind = "inst" if c in INST else "dur"
            if (kind == "inst") != key.endswith("_bs"):
                continue
            row = next((r for r in rows if r in df.index), None)
            if row is None:
                continue
            for col, v in df.loc[row].items():
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    continue
                if math.isnan(v):
                    continue
                end = pd.Timestamp(col).date()
                if c == "capex":
                    v = abs(v)
                start = None
                if kind == "dur":
                    start = (end - timedelta(days=90 if q else 364)).isoformat()
                facts.append({"c": c, "start": start, "end": end.isoformat(), "val": v,
                              "filed": (end + timedelta(days=lag)).isoformat()})
    return facts


def load_yf_facts(tickers, cache_dir, lag_q, lag_a, max_age_days=7, workers=4):
    from .data import yf_module          # CHANGED v2.9.1: writable cache
    yf = yf_module()
    from concurrent.futures import ThreadPoolExecutor
    d = os.path.join(cache_dir, "yfst")
    os.makedirs(d, exist_ok=True)

    def one(t):
        p = os.path.join(d, f"{t}.json.gz")
        if os.path.exists(p) and time.time() - os.path.getmtime(p) < max_age_days * 86400:
            with gzip.open(p, "rt") as f:
                return t, json.load(f)
        try:
            tk = yf.Ticker(t)
            frames = {"q_is": tk.quarterly_income_stmt, "a_is": tk.income_stmt,
                      "q_cf": tk.quarterly_cashflow, "a_cf": tk.cashflow,
                      "q_bs": tk.quarterly_balance_sheet, "a_bs": tk.balance_sheet}
            facts = facts_from_frames(frames, lag_q, lag_a)
        except Exception as e:  # noqa: BLE001
            log(f"  {t}: statements failed ({e})")
            return t, None
        with gzip.open(p, "wt") as f:
            json.dump(facts, f)
        return t, facts

    out = {}
    with ThreadPoolExecutor(workers) as ex:
        for t, f in ex.map(one, tickers):
            if f:
                out[t] = f
    log(f"  yfinance statements: {len(out)}/{len(tickers)} tickers")
    return out


# ---------------------------------------------------------------------------
# facts -> known-from timelines
# ---------------------------------------------------------------------------
def _days(a, b):
    return (_d(b) - _d(a)).days


def _quarters(known):
    """{(start,end): val} for one flow concept -> {quarter_end: val}. Direct ~3-month values first,
    then year-to-date differences (10-Q cash flows are YTD), then Q4 = fiscal year - 9 months."""
    q = {}
    for (s, e), v in known.items():
        if s and Q_DAYS[0] <= _days(s, e) <= Q_DAYS[1]:
            q[e] = v
    by_start = {}
    for (s, e), v in known.items():
        if s:
            by_start.setdefault(s, []).append((e, v))
    for s, lst in by_start.items():
        lst.sort()
        for (e1, v1), (e2, v2) in zip(lst, lst[1:]):
            if Q_DAYS[0] <= _days(e1, e2) <= Q_DAYS[1] and e2 not in q:
                q[e2] = v2 - v1
    # Q4 (or any missing last quarter) = fiscal year - the three earlier quarters of that year
    for (s, e), v in known.items():
        if s and Y_DAYS[0] <= _days(s, e) <= Y_DAYS[1] and e not in q:
            prior = sorted(x for x in q if 0 < _days(x, e) <= 300 and _days(s, x) >= 60)
            if len(prior) == 3:
                q[e] = v - sum(q[x] for x in prior)
    return q


def _ttm(q, annual, end_near=None, tol=25):
    """TTM ending at the latest quarter (or the quarter nearest `end_near`): the sum of 4
    consecutive quarters; else a fiscal-year value ending there."""
    ends = sorted(q)
    if end_near is not None:
        cand = [e for e in ends if abs(_days(e, end_near)) <= tol]
        cand_a = [e for e in annual if abs(_days(e, end_near)) <= tol]
        if not cand and not cand_a:
            return float("nan"), None
        target = (cand or cand_a)[-1]
    else:
        if not ends and not annual:
            return float("nan"), None
        target = max(ends + list(annual))
    if target in q:
        i = ends.index(target)
        chain = ends[max(0, i - 3):i + 1]
        if len(chain) == 4 and all(Q_DAYS[0] <= _days(a, b) <= Q_DAYS[1] for a, b in zip(chain, chain[1:])):
            return float(sum(q[e] for e in chain)), target
    if target in annual:
        return float(annual[target]), target
    near = [e for e in annual if abs(_days(e, target)) <= tol]
    if near:
        return float(annual[near[-1]]), near[-1]
    return float("nan"), None


def timeline(facts, since=None):
    """facts -> DataFrame indexed by known-from date (filed + 1 day), columns:
    <dur>_ttm, <dur>_ttm1y, <dur>_ttm3y for flows; <inst>, <inst>_1y for levels; period_end."""
    if not facts:
        return pd.DataFrame()
    facts = sorted(facts, key=lambda f: f["filed"])
    events = sorted({f["filed"] for f in facts if not since or f["filed"] >= str(since)})
    rows, known = [], {c: {} for c in list(CONCEPTS) + ["shares"]}
    fi = 0
    for ev in events:
        while fi < len(facts) and facts[fi]["filed"] <= ev:
            f = facts[fi]
            known[f["c"]][(f["start"], f["end"])] = f["val"]      # a later filing overrides (restatement)
            fi += 1
        row = {"known": (_d(ev) + timedelta(days=1)).isoformat()}
        latest_end = None
        for c in DUR:
            kv = known[c]
            q = _quarters(kv)
            annual = {e: v for (s, e), v in kv.items() if s and Y_DAYS[0] <= _days(s, e) <= Y_DAYS[1]}
            v0, e0 = _ttm(q, annual)
            row[f"{c}_ttm"] = v0
            if e0 is not None:
                latest_end = max(latest_end or e0, e0)
                row[f"{c}_ttm1y"] = _ttm(q, annual, (_d(e0) - timedelta(days=365)).isoformat())[0]
                row[f"{c}_ttm3y"] = _ttm(q, annual, (_d(e0) - timedelta(days=3 * 365)).isoformat(), tol=35)[0]
        for c in INST:
            kv = known[c]
            if not kv:
                continue
            e0 = max(e for (_, e) in kv)
            row[c] = kv[(None, e0)]
            prev = [e for (_, e) in kv if 330 <= _days(e, e0) <= 400]
            row[f"{c}_1y"] = kv[(None, prev[-1])] if prev else float("nan")
        row["period_end"] = latest_end
        rows.append(row)
    df = pd.DataFrame(rows).drop_duplicates("known", keep="last").set_index("known")
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def asof_matrix(timelines, field, dates):
    """{ticker: timeline} -> DataFrame (dates x tickers) of the value known on each date."""
    dates = pd.DatetimeIndex(dates)
    cols = {}
    for t, tl in timelines.items():
        if tl is None or not len(tl) or field not in tl.columns:
            continue
        s = tl[field].astype(float)
        s = s[~s.index.duplicated(keep="last")]
        cols[t] = s.reindex(s.index.union(dates)).ffill().reindex(dates)
    return pd.DataFrame(cols, index=dates)


# ---------------------------------------------------------------------------
# synthetic (offline, tests)
# ---------------------------------------------------------------------------
def synthetic_facts(ticker, start, end, quality, growth, seed=0):
    """Quarterly facts with persistent margins (`quality`) and growth, filed 40 days after each
    quarter end; 10-Q flows are reported as 3-month values, Q4 only inside the fiscal year."""
    rng = np.random.default_rng(zlib.crc32(f"{ticker}|{seed}".encode()))     # stable across runs
    qe = pd.date_range(pd.Timestamp(start) - pd.DateOffset(years=4), end, freq="QE")
    rev = 1e9 * (0.5 + rng.random())
    margin = 0.05 + 0.25 * quality
    facts, ytd, fy_start = [], {}, None
    eq = rev * 2
    for k, e in enumerate(qe):
        rev *= (1 + growth / 4 + rng.normal(0, 0.02))
        q = {"rev": rev, "gp": rev * (0.3 + 0.4 * quality), "op": rev * margin,
             "ni": rev * margin * 0.75, "da": rev * 0.04, "ocf": rev * margin * 0.9, "capex": rev * 0.05}
        s = (e - pd.offsets.QuarterBegin(startingMonth=1)).date()
        if e.month == 3 or fy_start is None:
            fy_start, ytd = s, {c: 0.0 for c in q}
        filed = (e + pd.Timedelta(days=40)).date().isoformat()
        for c, v in q.items():
            ytd[c] += v
            if e.month == 12:                       # fiscal year in the 10-K
                facts.append({"c": c, "start": fy_start.isoformat(), "end": e.date().isoformat(), "val": ytd[c], "filed": filed})
            else:
                facts.append({"c": c, "start": s.isoformat(), "end": e.date().isoformat(), "val": v, "filed": filed})
        eq += q["ni"] * 0.5
        for c, v in {"eq": eq, "assets": eq * 2.2, "debt": eq * 0.4, "cash": eq * 0.15, "shares": 1e8}.items():
            facts.append({"c": c, "start": None, "end": e.date().isoformat(), "val": v, "filed": filed})
    return facts
