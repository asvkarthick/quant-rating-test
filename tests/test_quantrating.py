"""Tests for the quantrating package.  Run:  python -m pytest -v"""
import json
import math
import os

import numpy as np
import pandas as pd
import pytest

from quantrating import config as C
from quantrating import data as D
from quantrating import engine as E
from quantrating import metrics as M
from quantrating import scoring as S
from quantrating import site as W
from quantrating.cli import main as cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- grades/ratings
def test_grade_boundaries():
    assert S.to_grade(97) == "A+" and S.to_grade(96.9) == "A"
    assert S.to_grade(50) == "C+" and S.to_grade(2.9) == "F"
    assert S.to_grade(float("nan")) == "NA"


def test_rating_bands():
    assert S.to_rating(4.5) == "Strong Buy" and S.to_rating(4.49) == "Buy"
    assert S.to_rating(3.49) == "Hold" and S.to_rating(1.49) == "Strong Sell"
    assert S.to_rating(float("nan")) == "Not Rated"


# ---------------------------------------------------------------- percentiles
def _df(vals, sectors, col="pe_fwd"):
    return pd.DataFrame({col: vals, "sector": sectors}, index=[f"T{i}" for i in range(len(vals))])


def test_sector_percentile_direction_and_groups():
    df = _df([10, 20, 30, 5, 50], ["a", "a", "a", "b", "b"])
    p = S.sector_percentile(df, "pe_fwd", -1)
    assert p["T0"] == 100 and p["T2"] == 0 and p["T3"] == 100 and p["T4"] == 0


def test_negative_multiple_is_worst():
    p = S.sector_percentile(_df([-5, 10, 30], ["s"] * 3), "pe_fwd", -1)
    assert p["T0"] == 0 and p["T1"] == 100


def test_blend_small_sector_leans_on_market():
    # sector "x" has 2 stocks; the better of the two must not get 100 when it is
    # mediocre versus the whole market.
    vals = list(range(1, 21)) + [10, 11]
    df = _df(vals, ["big"] * 20 + ["x"] * 2, col="roe")
    p = S.blended_percentile(df, "roe", +1, sector_weight=0.75)
    assert 40 < p["T21"] < 80
    # big sector (>= MIN_SECTOR_SIZE) uses the full 75/25 blend
    sp = S.sector_percentile(df, "roe", +1)["T19"]
    mp = S.market_percentile(df, "roe", +1)["T19"]
    assert p["T19"] == pytest.approx(0.75 * sp + 0.25 * mp)


def test_pure_sector_weight():
    df = _df(list(range(30)), ["a"] * 15 + ["b"] * 15, col="roe")
    p = S.blended_percentile(df, "roe", +1, sector_weight=1.0)
    assert p["T14"] == 100 and p["T15"] == 0


# ---------------------------------------------------------------- metrics
def test_price_metrics():
    idx = pd.bdate_range("2024-01-01", periods=300)
    s = pd.Series(np.linspace(100, 200, 300), index=idx)
    m = M.price_metrics(s)
    assert m["ret_1m"] == pytest.approx(s.iloc[-1] / s.iloc[-22] - 1)
    assert m["ret_12m_ex1m"] == pytest.approx(s.iloc[-22] / s.iloc[-253] - 1)
    assert m["px_vs_sma200"] > 0
    assert M.price_metrics(s, bench=s)["ret_6m"] == pytest.approx(0.0)


def test_revision_metrics():
    rec = {"info": {"numberOfAnalystOpinions": 10},
           "eps_revisions": {"0y": {"upLast30days": 6, "downLast30days": 1}},
           "eps_trend": {"0y": {"current": 11.0, "90daysAgo": 10.0},
                         "+1y": {"current": 9.0, "90daysAgo": 10.0}},
           "revenue_estimate": {"0y": {"growth": 0.05}, "+1y": {"growth": 0.08}}}
    m = M.revision_metrics(rec)
    assert m["eps_up_down_30d"] == pytest.approx(0.5)
    assert m["eps_chg_fy1_90d"] == pytest.approx(0.10)
    assert m["eps_chg_fy2_90d"] == pytest.approx(-0.10)
    assert m["rev_chg_fy1"] == pytest.approx(0.03)
    assert math.isnan(M.revision_metrics({"info": {}})["eps_up_down_30d"])


def test_fundamental_metrics_edge_cases():
    m = M.fundamental_metrics({"info": {"forwardPE": "Infinity", "marketCap": 100,
                                        "freeCashflow": 10, "totalRevenue": 50,
                                        "grossMargins": 0, "priceToBook": -3}})
    assert math.isnan(m["pe_fwd"]) and math.isnan(m["gross_margin"]) and math.isnan(m["pb"])
    assert m["p_fcf"] == pytest.approx(10) and m["fcf_margin"] == pytest.approx(0.2)


# ---------------------------------------------------------------- markets/universes
def test_market_detection_and_normalisation():
    assert C.market_of("RELIANCE.NS") == "in" and C.market_of("TCS.BO") == "in"
    assert C.market_of("AAPL") == "us"
    assert C.normalize_ticker("brk.b") == "BRK-B"
    assert C.normalize_ticker("infy", "in") == "INFY.NS"


def test_universe_files():
    us = D.load_universe("us")
    ind = D.load_universe("in")
    assert len(us) > 450 and "AAPL" in us.index
    assert len(ind) > 100 and "RELIANCE.NS" in ind.index
    assert set(us["sector"]) <= set(C.SECTORS)
    assert set(ind["sector"]) <= set(C.SECTORS)


def test_sector_mapping_from_yahoo():
    assert M.sector_for({"ticker": "X", "info": {"sectorKey": "technology"}}) == "Information Technology"
    assert M.sector_for({"ticker": "X", "info": {"sector": "Consumer Cyclical"}}) == "Consumer Discretionary"


# ---------------------------------------------------------------- scoring end to end
def _scored(market="us", n=120, drop_revisions=False):
    uni = D.load_universe(market).iloc[:n]
    raw = D.synthetic_market(uni, C.MARKETS[market]["benchmark"])
    if drop_revisions:
        for rec in raw.values():
            rec["eps_revisions"], rec["eps_trend"], rec["revenue_estimate"] = {}, {}, {}
    mt = M.build_metric_table(raw, C.MARKETS[market]["benchmark"], uni)
    return S.score_universe(mt, require_analysts=C.MARKETS[market]["require_analysts"])


def test_scores_caps_and_distribution():
    res, _ = _scored()
    sc = res["quant_score"].dropna()
    assert sc.between(1, 5).all() and len(sc) > 100
    assert (res.loc[res["capped"], "quant_score"] <= C.HOLD_CAP).all()
    weak = res[res["momentum_grade"].isin(["D+", "D", "D-", "F"])]
    assert not weak["quant_rating"].isin(["Buy", "Strong Buy"]).any()
    share_sb = (res["quant_rating"] == "Strong Buy").mean()
    assert 0.02 < share_sb < 0.2


def test_missing_factor_reweights_instead_of_failing():
    res, _ = _scored("in", n=60, drop_revisions=True)
    assert (res["revisions_grade"] == "NA").all()
    assert res["quant_score"].notna().all()          # still rated on 4 factors


# ---------------------------------------------------------------- comparison
def test_compare_with_sa(tmp_path):
    res, _ = _scored()
    csv = tmp_path / "sa.csv"
    tk = list(res.index[:3])
    pd.DataFrame({"ticker": tk, "sa_rating": ["Hold", "Buy", "Sell"], "sa_score": [3.2, 3.8, 2.0],
                  "sa_value": ["D", "C", "B"]}).to_csv(csv, index=False)
    cmp_, stats = E.compare_with_sa(res, str(csv))
    assert stats["n"] == 3 and "value_grade_within_2_steps" in stats


def test_cap_rule_matches_real_seeking_alpha_grades():
    sa = pd.read_csv(os.path.join(ROOT, "data", "sa_quant_ratings_2026-12-11.csv"))
    for _, r in sa.iterrows():
        hit = any(S.grade_rank(r[f"sa_{f}"]) <= S.grade_rank(w) for f, w in C.CAP_RULES.items())
        if r["sa_rating"] == "Strong Buy":
            assert not hit, r["ticker"]
        if hit:
            assert r["sa_score"] <= C.HOLD_CAP, r["ticker"]


# ---------------------------------------------------------------- nightly + site
def test_nightly_history_and_site(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    for d in ("2026-12-09", "2026-12-10", "2026-12-11"):
        E.run_nightly("in", offline=True, as_of=d, limit=40, out_root=str(out), history_root=str(hist))
    assert len(os.listdir(hist / "in")) == 3
    payload = W.market_payload("in", str(out), str(hist))
    assert payload["meta"]["prev_date"] == "2026-12-10"
    assert len(payload["hist"]["dates"]) == 3
    row = payload["rows"][0]
    assert 1 <= row["d"] <= 3 and len(row["m"]) == len(C.ALL_METRICS)
    built = W.build_site(str(site), markets=["in", "us"], out_root=str(out), history_root=str(hist))
    assert built == ["in"]
    for f in ("index.html", "app.js", "style.css", "methodology.html", ".nojekyll", "data/in.js"):
        assert (site / f).exists(), f
    js = (site / "data" / "in.js").read_text()
    assert js.startswith("window.QR=window.QR||{};window.QR[\"in\"]=")
    json.loads(js.split("=", 2)[2].rstrip(";\n"))          # valid JSON payload


def test_cli_rate_offline_and_snapshot(tmp_path):
    snap = tmp_path / "snap.json"
    cli(["rate", "--offline", "AAPL", "INFY.NS", "--save-snapshot", str(snap), "--out", str(tmp_path)])
    assert (tmp_path / "ratings_us.csv").exists() and (tmp_path / "ratings_in.csv").exists()
    a = pd.read_csv(tmp_path / "ratings_us.csv", index_col=0)["quant_score"]
    cli(["rate", "AAPL", "--snapshot", str(tmp_path / "snap_us.json"), "--out", str(tmp_path / "b")])
    b = pd.read_csv(tmp_path / "b" / "ratings_us.csv", index_col=0)["quant_score"]
    pd.testing.assert_series_equal(a, b)


# ================================================================ NEW in v2.1
from quantrating import etf as X


def test_us_universe_includes_nasdaq100_with_index_tags():
    u = D.load_universe("us")
    ndx = D.index_members(u, "NDX100")
    assert len(ndx) >= 95                                   # ~101 members incl. GOOG/GOOGL
    assert {"ASML", "MELI", "SHOP"} <= set(ndx)            # non-S&P 500 members are included
    assert "SP500;NDX100" in set(u["indices"])             # overlap tagged with both
    assert len(D.index_members(u, "SP500")) > 450
    assert set(u["sector"]) <= set(C.SECTORS)


def test_custom_universe_path_still_works(tmp_path):
    p = tmp_path / "u.csv"
    pd.DataFrame({"ticker": ["AAPL", "MSFT"], "name": ["A", "M"],
                  "sector": ["Information Technology"] * 2}).to_csv(p, index=False)
    u = D.load_universe("us", str(p))
    assert list(u.index) == ["AAPL", "MSFT"] and set(u["indices"]) == {"CUSTOM"}


def test_etf_unit_handling():
    assert X.expense_ratio({"expense": 0.002}) == pytest.approx(0.002)
    assert X.expense_ratio({"info": {"netExpenseRatio": 0.2}}) == pytest.approx(0.002)   # percent
    assert X.dividend_yield({"info": {"yield": 0.013}}) == pytest.approx(0.013)
    assert X.dividend_yield({"info": {"dividendYield": 1.3}}) == pytest.approx(0.013)
    idx = pd.bdate_range("2025-01-01", periods=260)
    s = pd.Series(np.r_[np.linspace(100, 120, 130), np.linspace(120, 90, 130)], index=idx)
    assert X.max_drawdown(s) == pytest.approx(90 / 120 - 1)


def _stock_res():
    return {"us": pd.DataFrame({
        "quant_score": [4.0, 2.0, 3.0, np.nan], "quant_rating": ["Buy", "Sell", "Hold", "Not Rated"],
        "market_cap": [300.0, 100.0, 100.0, 100.0],
        "sector": ["Information Technology", "Information Technology", "Energy", "Energy"],
        "indices": ["SP500;NDX100", "NDX100", "SP500", "SP500"]}, index=["A", "B", "C", "D"])}


def test_holdings_rules():
    sr = _stock_res()
    h = X.holdings_score("index:NDX100:cap", {}, sr)           # A 75%, B 25%
    assert h["score"] == pytest.approx(0.75 * 4 + 0.25 * 2) and h["coverage"] == pytest.approx(1)
    h = X.holdings_score("index:SP500:equal", {}, sr)          # D unrated -> 2/3 covered
    assert h["score"] == pytest.approx((4 + 3) / 2) and h["coverage"] == pytest.approx(2 / 3)
    h = X.holdings_score("sector:us:Energy", {}, sr)
    assert h["score"] == pytest.approx(3.0) and h["n"] == 2
    h = X.holdings_score("top:us:2", {}, sr)
    assert h["n"] == 2 and h["top"][0][0] == "A"
    h = X.holdings_score("yahoo", {"holdings": {"A": 0.3, "B": 0.1, "ZZZ": 0.2}}, sr)
    assert h["coverage"] == pytest.approx(0.4)                 # share of the whole fund rated
    assert h["score"] == pytest.approx((0.3 * 4 + 0.1 * 2) / 0.4)
    assert math.isnan(X.holdings_score("none", {}, sr)["score"])


def test_etf_scoring_offline():
    uni = D.load_universe("us")
    raw_s = D.synthetic_market(uni.iloc[:150], "SPY")
    res_s, _ = S.score_universe(M.build_metric_table(raw_s, "SPY", uni))
    etfs = D.load_etf_universe("us")
    assert {"QQQ", "VOO", "SMH", "SPY"} <= set(etfs.index)
    raw = D.synthetic_etf_market(etfs, "SPY", uni.iloc[:150])
    mt, holdings = X.build_etf_table(raw, "SPY", etfs, {"us": res_s})
    res, pct = X.score_etfs(mt)
    assert len(res) == len(etfs) and res["quant_score"].between(1, 5).all()
    assert res.at["GLD", "holdings_grade"] == "NA"             # gold ETF has no stock holdings
    assert res.at["QQQ", "holdings_grade"] != "NA"
    assert res["quant_rating"].isin(C.RATINGS).all()


def test_nightly_writes_etf_outputs_and_site(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    for d in ("2026-12-10", "2026-12-11"):
        E.run_nightly("in", offline=True, as_of=d, out_root=str(out), history_root=str(hist))
    assert (out / "in" / "etf_ratings.csv").exists() and len(os.listdir(hist / "in_etf")) == 2
    p = W.etf_payload("in", str(out), str(hist))
    row = {r["t"]: r for r in p["rows"]}["NIFTYBEES.NS"]
    assert len(row["g"]) == len(C.ETF_FACTOR_NAMES) and row["hn"] == 50 and row["ps"] is not None
    W.build_site(str(site), markets=["in"], out_root=str(out), history_root=str(hist))
    assert (site / "data" / "in_etf.js").exists()
    assert "QR_ETF=[\"in\"]" in (site / "data" / "markets.js").read_text()


def test_cli_rate_index_and_etf_offline(tmp_path):
    cli(["rate", "--offline", "--index", "NDX100", "--out", str(tmp_path)])
    r = pd.read_csv(tmp_path / "ratings_us.csv", index_col=0)
    assert len(r) >= 95 and "ASML" in r.index
    cli(["rate", "--offline", "QQQ", "SMH", "VOO", "--out", str(tmp_path / "e")])
    e = pd.read_csv(tmp_path / "e" / "etf_ratings_us.csv", index_col=0)
    assert list(e.index) == ["QQQ", "SMH", "VOO"]


# ================================================================ NEW in v2.2: charts + key stats
from quantrating import charts as CHT


def test_safe_name_matches_js_rule():
    assert CHT.safe_name("M&M.NS") == "M_M.NS"
    assert CHT.safe_name("BRK-B") == "BRK-B" and CHT.safe_name("AAPL") == "AAPL"


def test_daily_encoding_round_trip():
    idx = pd.bdate_range("2025-12-20", periods=30)
    s = pd.Series(np.linspace(100, 130, 30), index=idx)
    enc = CHT.encode_daily(s)
    assert enc["s"] == "2025-12-22" and enc["g"][0] == 0 and 3 in enc["g"]      # weekend gap
    back = CHT.decode_daily(enc)
    assert list(back.index) == list(idx) and back.iloc[-1] == pytest.approx(130)


def test_intraday_encoding_and_prev_close():
    daily, monthly, intr = CHT.synthetic_frames("AAPL", 200.0, CHT.TZ["us"], as_of="2026-12-11")
    enc = CHT.encode_intraday(intr, daily["Close"], CHT.TZ["us"])
    assert len(enc["days"]) == 5 and enc["days"][-1]["d"] == "2026-12-11"
    last = enc["days"][-1]
    assert last["m"][0] == 570                                    # 09:30 New York
    assert last["pc"] == pytest.approx(round(float(daily["Close"].iloc[-2]), 2))
    assert daily["Close"].iloc[-1] == pytest.approx(200.0)


def test_key_stats_stock_and_etf():
    daily, _, intr = CHT.synthetic_frames("KO", 70.0, CHT.TZ["us"], as_of="2026-12-11")
    daily["Dividends"] = 0.0
    q = daily.index[-1:-300:-63]
    daily.loc[q, "Dividends"] = 0.5
    divs = CHT.dividend_list(daily)
    info = {"marketCap": 3.0e11, "trailingPE": 25.0, "dividendRate": 2.0, "exDividendDate": 1765000000,
            "fiftyTwoWeekHigh": 80.0, "fiftyTwoWeekLow": 60.0, "targetMeanPrice": 77.0}
    st = {s["h"]: dict(s["rows"]) for s in CHT.compute_stats("stock", info, daily, intr, divs, "USD")}
    assert st["Trading"]["52-week range"] == "$60.00 – $80.00"
    assert st["Trading"]["Position in 52-week range"] == "50%"
    assert st["Valuation"]["Market cap"] == "$300.00B"
    assert st["Dividends"]["Dividend yield"] == "2.86%"              # 2.00 / 70
    assert st["Dividends"]["Frequency"] == "Quarterly"
    assert st["Analysts"]["Upside to target"] == "10.0%"
    et = {s["h"]: dict(s["rows"]) for s in CHT.compute_stats(
        "etf", {"totalAssets": 4e11}, daily, intr, divs, "USD", {"category": "US Large Growth",
                                                                  "expense_ratio": 0.002, "div_yield": 0.005})}
    assert et["Fund"]["Expense ratio"] == "0.20%" and et["Fund"]["Net assets (AUM)"] == "$400.00B"
    assert et["Dividends"]["Dividend yield"] == "0.50%"
    inr = CHT._money(2.5e12, "INR", big=True)
    assert inr == "₹250,000 Cr"


def test_build_charts_offline(tmp_path):
    out, hist = tmp_path / "out", tmp_path / "hist"
    E.run_nightly("in", offline=True, as_of="2026-12-11", limit=20, out_root=str(out), history_root=str(hist))
    n = CHT.build_charts("in", str(tmp_path / "charts"), offline=True, limit=20, out_root=str(out))
    assert n >= 20
    js = (tmp_path / "charts" / "in" / "M_M.NS.js").read_text() if (tmp_path / "charts" / "in" / "M_M.NS.js").exists() \
        else (tmp_path / "charts" / "in" / "HDFCBANK.NS.js").read_text()
    assert js.startswith("window.QR_CHART=window.QR_CHART||{};window.QR_CHART[")
    p = json.loads(js.split("=", 2)[2].rstrip(";\n"))
    assert {"daily", "monthly", "intraday", "stats", "divs"} <= set(p)
    assert p["asof"] == "2026-12-11" and p["cur"] == "INR"
    assert [s["h"] for s in p["stats"]] == ["Trading", "Volatility", "Support & resistance", "Valuation", "Dividends", "Analysts"]  # v2.12
    assert p["lv"]["sr"]["50"]["s"]["v"] and p["lv"]["ma"]["sma50"]                                                 # v2.12
    assert p["intraday"]["days"][-1]["m"][0] == 555                # 09:15 IST
    etf_files = list((tmp_path / "charts" / "in").glob("*BEES*.js"))
    assert etf_files, "ETF chart files are written too"


# ================================================================ NEW in v2.3: rating history
from quantrating import history as HI


def _write_hist(root, key, rows_by_date, factors):
    d = root / key
    d.mkdir(parents=True, exist_ok=True)
    for date_, rows in rows_by_date.items():
        pd.DataFrame([dict(ticker=t, quant_score=s, quant_rating=r,
                           **{f"{f}_grade": g for f, g in zip(factors, gr)}) for t, s, r, gr in rows]
                     ).to_csv(d / f"{date_}.csv", index=False)


@pytest.fixture()
def hist_root(tmp_path):
    F = C.FACTOR_NAMES
    _write_hist(tmp_path, "us", {
        "2026-12-01": [("AAPL", 3.40, "Hold", "C,C,A,B,B".split(",")), ("MSFT", 4.60, "Strong Buy", "C,B,A,A,A".split(","))],
        "2026-12-02": [("AAPL", 3.60, "Buy", "C,C,A,A-,B".split(",")), ("MSFT", 4.40, "Buy", "C,B,A,A,A".split(","))],
        "2026-12-03": [("AAPL", 3.55, "Buy", "C,C,A,A-,B".split(",")), ("MSFT", 4.40, "Buy", "C,B,A,A,A".split(",")),
                       ("NVDA", 3.0, "Hold", "B,A,A,D,C".split(","))],
        "2026-12-10": [("AAPL", 3.10, "Hold", "C,C,A,C,B".split(","))],
    }, F)
    _write_hist(tmp_path, "us_etf", {
        "2026-12-02": [("QQQ", 2.0, "Sell", ["C"] * 6)], "2026-12-03": [("QQQ", 2.6, "Hold", ["B"] + ["C"] * 5)]},
        C.ETF_FACTOR_NAMES)
    return tmp_path


def test_ticker_history_events_and_grade_changes(hist_root):
    df, market, etf, t = HI.ticker_history("AAPL", history_root=str(hist_root))
    assert (market, etf, t) == ("us", False, "AAPL")
    assert list(df.index) == ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-10"]
    assert list(df["event"]) == ["First rating", "Upgrade", "", "Downgrade"]
    assert df.at["2026-12-02", "changed_grades"] == "momentum B->A-"
    assert df.at["2026-12-02", "score_change"] == pytest.approx(0.2)
    df7, *_ = HI.ticker_history("AAPL", days=7, history_root=str(hist_root))     # window from latest date
    assert list(df7.index) == ["2026-12-03", "2026-12-10"]
    dfs, *_ = HI.ticker_history("AAPL", since="2026-12-02", until="2026-12-03", history_root=str(hist_root))
    assert list(dfs.index) == ["2026-12-02", "2026-12-03"]


def test_etf_history_detected(hist_root):
    df, market, etf, t = HI.ticker_history("QQQ", history_root=str(hist_root))
    assert etf and list(df["event"]) == ["First rating", "Upgrade"]
    assert "holdings_grade" in df.columns and df.iloc[1]["changed_grades"] == "momentum C->B"


def test_rating_changes_and_summary(hist_root):
    ch = HI.rating_changes("us", days=None, history_root=str(hist_root))
    got = {(r.date, r.ticker, r.event) for r in ch.itertuples()}
    assert got == {("2026-12-02", "AAPL", "Upgrade"), ("2026-12-02", "MSFT", "Downgrade"),
                   ("2026-12-10", "AAPL", "Downgrade")}
    assert list(ch["date"])[0] == "2026-12-10"                               # newest first
    summ = HI.rating_summary("us", history_root=str(hist_root))
    assert summ.loc["2026-12-03", "Buy"] == 2 and summ.loc["2026-12-03", "Hold"] == 1


def test_site_history_files(hist_root, tmp_path):
    out = tmp_path / "site_hist"
    assert HI.write_site_history("us", False, str(out), history_root=str(hist_root)) == 3
    js = (out / "us" / "AAPL.js").read_text()
    assert js.startswith('window.QR_HIST=window.QR_HIST||{};window.QR_HIST["us:AAPL"]=')
    p = json.loads(js.split("=", 2)[2].rstrip(";\n"))
    assert p["dates"] == ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-10"]
    assert p["r"] == ["Hold", "Buy", "Buy", "Hold"] and p["g"][1] == "C,C,A,A-,B"
    n = json.loads((out / "us" / "NVDA.js").read_text().split("=", 2)[2].rstrip(";\n"))
    assert n["sc"] == [None, None, 3.0, None]                               # gaps stay aligned to dates
    assert HI.write_site_history("us", True, str(out), history_root=str(hist_root)) == 1


def test_cli_history(hist_root, capsys, monkeypatch):
    monkeypatch.setattr(HI, "default_root", lambda: str(hist_root))
    cli(["history", "AAPL", "--all", "--changes-only"])
    out = capsys.readouterr().out
    assert "AAPL (United States stock)" in out and "Upgrade" in out and "Downgrade" in out
    assert "1 upgrade(s), 1 downgrade(s)" in out
    cli(["history", "--market", "us", "--all"])
    out = capsys.readouterr().out
    assert "1 upgrade(s), 2 downgrade(s)" in out and "MSFT" in out
    cli(["history", "--market", "us", "--summary", "--all"])
    assert "avg_score" in capsys.readouterr().out


def test_build_site_writes_history_files(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    for d in ("2026-12-10", "2026-12-11"):
        E.run_nightly("in", offline=True, as_of=d, limit=15, out_root=str(out), history_root=str(hist))
    W.build_site(str(site), markets=["in"], out_root=str(out), history_root=str(hist))
    files = list((site / "data" / "hist" / "in").glob("*.js"))
    assert len(files) >= 15 and (site / "data" / "hist" / "in_etf").exists()


# ---------------------------------------------------------------------------
# NEW v2.4: volatility
# ---------------------------------------------------------------------------
from quantrating import volatility as V          # noqa: E402
from quantrating import charts as CH             # noqa: E402


def _gbm(sigma, n=800, seed=1, start=100.0):
    rng = np.random.default_rng(seed)
    r = rng.normal(0, sigma / math.sqrt(252), n)
    idx = pd.bdate_range("2023-01-02", periods=n)
    return pd.Series(start * np.exp(np.cumsum(r)), index=idx)


def test_hv_recovers_known_sigma():
    for sig in (0.15, 0.40):
        c = _gbm(sig, n=3000, seed=7)
        lr = V._log_returns(c)
        assert abs(V.hv(lr, 2000) - sig) / sig < 0.05
    assert math.isnan(V.hv(V._log_returns(_gbm(0.2, n=8)), 20))         # too few points


def test_regime_cutoffs_and_expected_move():
    assert [V.regime(x) for x in (5, 20, 50, 70, 89, 95)] == ["Calm", "Normal", "Normal", "Elevated", "Elevated", "Extreme"]
    assert V.regime(float("nan")) == ""
    assert V.expected_move(100, 0.252, 252) == pytest.approx(25.2)
    assert V.expected_move(100, 0.20, 21) == pytest.approx(100 * 0.20 * math.sqrt(21 / 252))


def test_beta_drawdown_downside():
    b = _gbm(0.2, seed=3)
    br = V._log_returns(b)
    stock = pd.Series(100 * np.exp(np.cumsum(1.5 * br.values)), index=br.index)   # 1.5x the benchmark
    assert V.beta(V._log_returns(stock), br) == pytest.approx(1.5, abs=0.02)
    s = pd.Series([100, 120, 60, 90, 130.0] * 5, index=pd.bdate_range("2026-01-01", periods=25))
    assert V.max_drawdown(s) == pytest.approx(60 / 130 - 1)          # peak 130, trough 60
    assert V.downside_deviation(pd.Series([0.01] * 50)) == 0


def test_close_and_ohlc_metrics_shapes():
    c = _gbm(0.3, n=600)
    m = V.close_vol_metrics(c, _gbm(0.18, n=600, seed=9))
    for k in ("hv_20d", "hv_60d", "vol_1y", "downside_dev_1y", "max_dd_1y", "beta_1y", "hv20_pct", "vol_regime"):
        assert k in m
    assert 0.2 < m["vol_1y"] < 0.4 and 0 <= m["hv20_pct"] <= 100 and m["vol_regime"] in {"Calm", "Normal", "Elevated", "Extreme"}
    d = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6})
    o = V.ohlc_vol_metrics(d)
    assert o["atr_14d"] > 0 and o["parkinson_20d"] > 0 and len(o["hv20_series"]["v"]) > 40


def test_outputs_and_site_rows_have_volatility(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    E.run_nightly("in", offline=True, as_of="2026-12-11", limit=20, out_root=str(out), history_root=str(hist))
    r = pd.read_csv(out / "in" / "latest_ratings.csv")
    for k in ("vol_1y", "hv_20d", "hv20_pct", "vol_regime", "vol_sector_pct"):
        assert k in r.columns
    assert "vol_1y" in pd.read_csv(out / "in" / "etf_ratings.csv").columns
    assert "vol_1y" in pd.read_csv(hist / "in" / "2026-12-11.csv").columns
    W.build_site(str(site), markets=["in"], out_root=str(out), history_root=str(hist))
    js = (site / "data" / "in.js").read_text()
    assert '"v":' in js and '"vr":' in js


def test_chart_payload_volatility_card(tmp_path):
    out = tmp_path / "out"
    E.run_nightly("in", offline=True, as_of="2026-12-11", limit=5, out_root=str(out), history_root=str(tmp_path / "h"))
    CH.build_charts("in", str(tmp_path / "charts"), offline=True, limit=5, out_root=str(out), as_of="2026-12-11")
    f = sorted((tmp_path / "charts" / "in").glob("*.js"))[0]
    p = json.loads(f.read_text().split("=", 2)[2].rstrip(";\n"))
    assert p["stats"][1]["h"] == "Volatility"
    labels = [row[0] for row in p["stats"][1]["rows"]]
    assert "ATR (14d)" in labels and any(l.startswith("Exp. move") for l in labels)
    assert p["vol"]["regime"] in {"Calm", "Normal", "Elevated", "Extreme"} and len(p["vol"]["series"]["d"]) > 10


def test_implied_vol_30d_with_fake_chain(monkeypatch):
    import sys
    import types
    today = pd.Timestamp.today().normalize()
    exps = [(today + pd.Timedelta(days=d)).strftime("%Y-%m-%d") for d in (7, 28, 90)]
    chain = types.SimpleNamespace(
        calls=pd.DataFrame({"strike": [90, 100, 110], "impliedVolatility": [0.40, 0.30, 0.32]}),
        puts=pd.DataFrame({"strike": [90, 100, 110], "impliedVolatility": [0.36, 0.34, 0.001]}))
    seen = {}

    class FakeTicker:
        options = exps
        fast_info = {"last_price": 101.0}
        def __init__(self, t): pass
        def option_chain(self, e):
            seen["exp"] = e
            return chain
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=FakeTicker))
    iv = V.implied_vol_30d("AAPL")
    assert seen["exp"] == exps[1]                                       # nearest to 30 days
    assert iv == pytest.approx(((0.30 + 0.32) / 2 + (0.34 + 0.36) / 2) / 2)


# ---------------------------------------------------------------------------
# NEW v2.5: earnings dates and EPS history
# ---------------------------------------------------------------------------
from quantrating import earnings as EA           # noqa: E402
import quantrating.cli as CLI                    # noqa: E402


def _ny(s):
    return pd.Timestamp(s).tz_localize("America/New_York")


def _fake_earnings_dates():
    """Shaped like yfinance get_earnings_dates(): tz-aware index, EPS Estimate / Reported EPS / Surprise(%)."""
    idx = pd.DatetimeIndex([_ny("2027-01-29 16:00"), _ny("2026-10-30 16:00"), _ny("2026-07-31 16:00"),
                            _ny("2026-05-01 08:00"), _ny("2026-01-30 16:00")], name="Earnings Date")
    return pd.DataFrame({"EPS Estimate": [2.67, 1.77, 1.43, 1.62, 2.35],
                         "Reported EPS": [np.nan, 1.85, 1.57, 1.62, 2.40],
                         "Surprise(%)": [np.nan, 4.52, 9.79, 0.0, 2.13]}, index=idx)


def test_parse_earnings_dates_both_formats():
    rows = EA.rows_from_earnings_dates(_fake_earnings_dates(), "us")
    assert [r["date"] for r in rows] == ["2026-01-30", "2026-05-01", "2026-07-31", "2026-10-30", "2027-01-29"]
    assert rows[-1]["timing"] == "AMC" and rows[1]["timing"] == "BMO"
    assert math.isnan(rows[-1]["act"]) and rows[-2]["act"] == 1.85
    # other yfinance versions: plain column with the date, "Reported" / "Surprise (%)" names, Event Type
    alt = _fake_earnings_dates().reset_index()
    alt = alt.rename(columns={"Reported EPS": "Reported", "Surprise(%)": "Surprise (%)"})
    alt["Event Type"] = "Earnings"
    alt.loc[len(alt)] = [_ny("2026-03-10 10:00"), np.nan, np.nan, np.nan, "Meeting"]
    rows2 = EA.rows_from_earnings_dates(alt, "us")
    assert [r["date"] for r in rows2] == [r["date"] for r in rows]          # meeting dropped
    # India: IST session 9:15-15:30
    ist = pd.Timestamp("2026-10-17 13:30").tz_localize("Asia/Kolkata")
    assert EA.timing_of(ist, "in") == "DMH"
    assert EA.timing_of(pd.Timestamp("2026-10-17 17:00").tz_localize("Asia/Kolkata"), "in") == "AMC"
    assert EA.timing_of(_ny("2026-10-17 00:00"), "us") == ""


def test_combine_labels_periods_and_fills_gaps():
    dr = EA.rows_from_earnings_dates(_fake_earnings_dates(), "us")
    hr = EA.rows_from_earnings_history(pd.DataFrame(
        {"epsEstimate": [1.10, 1.62, 1.43, 1.77], "epsActual": [1.20, 1.62, 1.57, 1.85]},
        index=pd.to_datetime(["2025-09-27", "2026-03-28", "2026-06-27", "2026-09-27"])))
    hist, nxt = EA.combine(dr, hr, "2026-12-16", quarters=8)
    assert nxt["date"] == "2027-01-29"
    assert [h["period"] for h in hist] == ["Sep '25", "Dec '25", "Mar '26", "Jun '26", "Sep '26"]
    assert hist[0]["date"] is None and hist[0]["act"] == 1.20                # only in earnings_history
    assert hist[1]["period"] == "Dec '25"                                    # guessed from the date
    assert [h["result"] for h in hist[1:]] == ["beat", "inline", "beat", "beat"]
    assert hist[-1]["surprise_pct"] == pytest.approx(4.52)
    hist4, _ = EA.combine(dr, hr, "2026-12-16", quarters=3)
    assert len(hist4) == 3 and hist4[-1]["period"] == "Sep '26"


def test_summary_streak_and_surprise():
    h = [{"result": r, "surprise_pct": s, "move": m, "move_sigma": x}
         for r, s, m, x in [("miss", -5, -0.04, 2), ("beat", 10, 0.06, 3), ("inline", 0, 0.01, 0.5),
                            ("beat", 4, 0.02, 1), ("beat", 6, -0.03, 1.5)]]
    s = EA.summarize(h)
    assert (s["beats"], s["misses"], s["inline"], s["streak"]) == (3, 1, 1, 2)
    assert s["avg_surprise_pct"] == pytest.approx(3.0) and s["up_moves"] == 3
    assert s["avg_abs_move"] == pytest.approx(0.032)
    assert EA.classify(1.0, 1.004) == "inline" and EA.classify(1.0, 1.01) == "beat"
    assert EA.surprise_pct(-0.5, -0.4) == pytest.approx(20.0)                # negative estimate


def test_reaction_follows_report_timing():
    idx = pd.bdate_range("2026-06-01", periods=80)
    close = pd.Series(100.0, index=idx) * np.exp(np.cumsum(np.r_[0, np.tile([0.01, -0.01], 39), 0.0][:80]))
    rd = idx[70]
    close.iloc[70:] *= 1.05                    # jump on the report day (BMO reaction)
    close.iloc[71:] *= 1.10                    # and the next day (AMC reaction)
    mv, sig, n = EA.reaction(close, rd.strftime("%Y-%m-%d"), "BMO")
    assert mv == pytest.approx(close.iloc[70] / close.iloc[69] - 1) and n == 1
    assert sig == pytest.approx(0.01, rel=0.05)
    mv, _, _ = EA.reaction(close, rd.strftime("%Y-%m-%d"), "AMC")
    assert mv == pytest.approx(close.iloc[71] / close.iloc[70] - 1)
    mv, _, n = EA.reaction(close, rd.strftime("%Y-%m-%d"), "")
    assert mv == pytest.approx(close.iloc[71] / close.iloc[69] - 1) and n == 2
    h = EA.add_reactions([{"date": rd.strftime("%Y-%m-%d"), "timing": "AMC"}], close)
    assert h[0]["move_sigma"] > 5                                            # a 10% day vs 1% normal


def test_next_from_info():
    ts = int(_ny("2027-01-29 16:00").timestamp())
    past = int(_ny("2026-10-30 16:00").timestamp())
    end = int(_ny("2027-02-02 16:00").timestamp())
    n = EA.next_from_info({"earningsTimestamp": past, "earningsTimestampStart": ts,
                           "earningsTimestampEnd": end, "isEarningsDateEstimate": True}, "AAPL", "2026-12-16")
    assert n == {"date": "2027-01-29", "timing": "AMC", "estimated": True, "end": "2027-02-02"}
    assert EA.next_from_info({"earningsTimestamp": past}, "AAPL", "2026-12-16") == {}


def test_build_report_uses_consensus_and_info_timing():
    raw = {"source": ["earnings_dates"], "next": {},
           "date_rows": [{**{k: v for k, v in r.items() if k != "ts"}, "ts": r["ts"].isoformat()}
                         for r in EA.rows_from_earnings_dates(_fake_earnings_dates(), "us")],
           "hist_rows": []}
    fund = {"earnings_estimate": {"0q": {"avg": 2.70, "low": 2.5, "high": 2.9, "numberOfAnalysts": 30, "yearAgoEps": 2.40}},
            "revenue_estimate": {"0q": {"avg": 1.4e11, "yearAgoRevenue": 1.24e11}}}
    rep = EA.build_report("AAPL", raw, info={"isEarningsDateEstimate": False}, fund_rec=fund, today="2026-12-16")
    n = rep["next"]
    assert n["date"] == "2027-01-29" and n["days"] == 44 and n["timing"] == "AMC" and n["estimated"] is False
    assert n["eps_avg"] == 2.70 and n["n_analysts"] == 30 and n["rev_avg"] == 1.4e11
    p = EA.to_payload(rep)
    assert p["next"]["eps"] == 2.7 and len(p["q"]) == 4 and p["sum"]["beats"] == 3
    assert "2027-01-29" in EA.format_report(rep) or "29 Jan 2027" in EA.format_report(rep)


def test_load_earnings_cache_and_refetch(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path))
    calls = []

    def fake(tk, quarters=8, today=None):
        calls.append(tk)
        nd = "2026-12-20" if tk == "AAA" else "2026-12-16"
        return {"ticker": tk, "source": ["earnings_dates"], "next": {}, "hist_rows": [],
                "date_rows": [{"ts": nd + "T16:00:00-05:00", "date": nd, "timing": "AMC",
                               "est": 1.0, "act": float("nan"), "surprise_pct": float("nan")}]}
    monkeypatch.setattr(EA, "fetch_earnings", fake)
    EA.load_earnings(["AAA", "BBB"], today="2026-12-16", workers=1, pause=0)
    EA.load_earnings(["AAA", "BBB"], today="2026-12-16", workers=1, pause=0)
    # AAA reports on the 20th -> cached; BBB reports today -> fetched again for the actual EPS
    assert calls.count("AAA") == 1 and calls.count("BBB") == 2
    EA.load_earnings(["AAA"], today="2026-12-16", workers=1, pause=0, refresh=True)
    assert calls.count("AAA") == 2


def test_nightly_site_and_charts_have_earnings(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "h", tmp_path / "site"
    E.run_nightly("in", offline=True, as_of="2026-12-16", limit=20, out_root=str(out), history_root=str(hist))
    r = pd.read_csv(out / "in" / "latest_ratings.csv", index_col=0)
    assert {"next_earnings", "earn_timing", "earn_date_est", "days_to_earnings"} <= set(r.columns)
    assert r["next_earnings"].notna().all() and (r["days_to_earnings"] >= 0).all()
    W.build_site(str(site), markets=["in"], out_root=str(out), history_root=str(hist))
    assert '"ne":"2027-' in (site / "data" / "in.js").read_text() or '"ne":"2026-' in (site / "data" / "in.js").read_text()
    CHT.build_charts("in", str(tmp_path / "charts"), offline=True, limit=20, out_root=str(out), as_of="2026-12-16")
    t = r.index[0]
    p = json.loads((tmp_path / "charts" / "in" / (CHT.safe_name(t) + ".js")).read_text().split("=", 2)[2].rstrip(";\n"))
    e = p["earn"]
    assert len(e["q"]) == 8 and e["next"]["d"] == r.at[t, "next_earnings"]
    assert all(q["mv"] is not None for q in e["q"]) and e["sum"]["n"] == 8
    etf_files = [f for f in (tmp_path / "charts" / "in").glob("*.js") if "BEES" in f.name]
    for f in etf_files:
        assert json.loads(f.read_text().split("=", 2)[2].rstrip(";\n"))["earn"] is None
    CHT.build_charts("in", str(tmp_path / "c2"), offline=True, limit=5, out_root=str(out), as_of="2026-12-16",
                     earnings=False)
    f = sorted((tmp_path / "c2" / "in").glob("*.js"))[0]
    assert json.loads(f.read_text().split("=", 2)[2].rstrip(";\n"))["earn"] is None


def test_cli_earnings(tmp_path, capsys, monkeypatch):
    cli(["earnings", "AAPL", "TCS.NS", "--offline", "--as-of", "2026-12-16", "--csv", str(tmp_path / "e.csv")])
    out = capsys.readouterr().out
    assert "AAPL  next earnings:" in out and "TCS.NS  next earnings:" in out and "beat " in out
    df = pd.read_csv(tmp_path / "e.csv")
    assert (df["ticker"] == "AAPL").sum() == 9 and "next" in set(df["period"])
    o = tmp_path / "out"
    E.run_nightly("us", offline=True, as_of="2026-12-16", limit=40, out_root=str(o), history_root=str(tmp_path / "h"))
    monkeypatch.setattr(CLI, "OUT_ROOT", str(o))
    cli(["earnings", "--market", "us", "--days", "30", "--as-of", "2026-12-16"])
    out = capsys.readouterr().out
    r = pd.read_csv(o / "us" / "latest_ratings.csv", index_col=0)
    n30 = int(((r["days_to_earnings"] >= 0) & (r["days_to_earnings"] <= 30)).sum())
    assert f"{n30} stock(s)" in out


# ---------------------------------------------------------------------------
# NEW v2.6: buy / sell recommendation signals
# ---------------------------------------------------------------------------
import importlib.util as _ilu                    # noqa: E402
from quantrating import recommend as RC          # noqa: E402


def _demo():
    p = os.path.join(os.path.dirname(__file__), "..", "examples", "signals_demo.py")
    spec = _ilu.spec_from_file_location("signals_demo", p)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_signal_scenario_buy_review_sell_cooldown():
    led, ev = _demo().run(verbose=False)
    got = [(e.date, e.action, e.ticker) for _, e in ev.iterrows()]
    assert got == [("2026-12-01", "BUY", "AAA"), ("2026-12-02", "BUY", "BBB"), ("2026-12-03", "BUY", "CCC"),
                   ("2026-12-04", "BUY", "AAA"),
                   ("2026-12-07", "SELL", "AAA"), ("2026-12-07", "REVIEW", "BBB"), ("2026-12-07", "BUY", "CCC"),
                   ("2026-12-08", "SELL", "BBB"), ("2026-12-08", "BUY", "EEE"),
                   ("2026-12-09", "REVIEW", "CCC"), ("2026-12-09", "BUY", "FFF")]
    buys = ev[ev.action == "BUY"]
    assert buys.groupby("date").size().eq(1).all() and buys.date.nunique() == 7    # v2.7: one BUY every night
    assert ev[ev.action == "SELL"].groupby("date").size().max() == 1
    picks = [(e.ticker, e.pick, e.tier) for _, e in buys.iterrows()]
    assert picks[0] == ("AAA", "new", "relaxed")                              # night 1: no history yet
    assert picks[3] == ("AAA", "repeat", "full") and picks[4] == ("CCC", "repeat", "full")
    assert len(led) == 5                                                      # repeats open nothing
    aaa = led[led.ticker == "AAA"].iloc[0]
    assert aaa.close_reason.startswith("rating Strong Sell") and aaa.open_price == 100 and aaa.close_price == 95
    assert "wash-sale window" in aaa.close_reason                             # NEW v2.11: loss sale noted
    assert aaa.bench_return == pytest.approx(5040 / 5000 - 1)
    q = ev[(ev.ticker == "BBB") & (ev.action == "REVIEW")].iloc[0]
    assert "waiting for confirmation" in q.reason                             # plain Sell needs 2 nights
    assert led.set_index("ticker").at["BBB", "close_reason"].startswith("rating Sell 2 nights")
    assert "DDD" not in set(led.ticker)                                       # momentum D


def _frame(rows):
    base = {"name": "X", "sector": "Industrials", "quant_rating": "Strong Buy", "quant_score": 4.7, "momentum_grade": "A",
            "momentum": 80, "vol_regime": "Normal", "vol_sector_pct": 40, "vol_1y": 0.3, "days_to_earnings": 50, "price": 10.0}
    return pd.DataFrame.from_dict({t: {**base, **r} for t, r in rows.items()}, orient="index")


def test_buy_filters_and_missing_data():
    c = RC.cfg()
    ok = lambda r, prev="Strong Buy": RC.buy_check({**_frame({"A": r}).loc["A"].to_dict()}, prev, c)[0]
    assert ok({}) and not ok({}, prev="Buy")                               # confirmation
    assert not ok({"momentum_grade": "C+"}) and ok({"momentum_grade": "B-"})
    assert not ok({"vol_regime": "Extreme"}) and not ok({"vol_sector_pct": 81}) and ok({"vol_sector_pct": 80})
    assert not ok({"days_to_earnings": 5}) and ok({"days_to_earnings": 6}) and ok({"days_to_earnings": -1})
    assert ok({"vol_regime": np.nan, "vol_sector_pct": np.nan, "days_to_earnings": np.nan})  # old history
    assert not ok({"price": np.nan}) and not ok({"quant_rating": "Buy"})
    c2 = RC.cfg({"buy": {"ratings": ["Strong Buy", "Buy"], "min_score": 4.0}})
    assert RC.buy_check(_frame({"A": {"quant_rating": "Buy", "quant_score": 4.2}}).loc["A"].to_dict(), "Buy", c2)[0]


def test_caps_sector_limit_and_ranking():
    rows = {f"T{i:02d}": {"sector": "Energy" if i < 6 else "Utilities", "quant_score": 4.5 + i / 100} for i in range(12)}
    today = _frame(rows)
    waiting = []
    led1, _ = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), today, today,
                      "2026-12-01", "us", 100.0, candidates_out=waiting)
    assert list(led1.ticker) == ["T11"]                                     # v2.7 default: one BUY per night
    assert [w["ticker"] for w in waiting][:3] == ["T10", "T09", "T08"] and waiting[0]["waiting_for"] == "daily limit"
    c5 = RC.cfg({"buy": {"max_new_per_day": 5}})
    led, ev = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), today, today,
                      "2026-12-01", "us", 100.0, c5)
    assert len(led) == 5                                                    # max_new_per_day
    assert (led.sector == "Energy").sum() <= 4
    assert list(led.ticker)[:4] == ["T11", "T10", "T09", "T08"]             # highest conviction first
    c = RC.cfg({"buy": {"max_new_per_day": 50, "max_open": 7}})
    led2, _ = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), today, today,
                      "2026-12-01", "us", 100.0, c)
    assert len(led2) == 7 and (led2.sector == "Utilities").sum() == 4      # T06-T11: capped at 4
    assert set(led2.ticker) == {"T11", "T10", "T09", "T08", "T05", "T04", "T03"}


def test_sell_variants_not_rated_confirm_and_vol_stop():
    E0 = pd.DataFrame(columns=RC.EVENT_COLS)
    day1 = _frame({"A": {}, "B": {}})
    led, ev = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), E0, day1, day1, "2026-12-01", "us", 100.0,
                      RC.cfg({"buy": {"max_new_per_day": 5}}))
    # A disappears, B rated Sell: both need 2 nights (v2.7 defaults)
    c = RC.cfg({"sell": {"max_per_day": None}})
    day2 = _frame({"B": {"quant_rating": "Sell", "quant_score": 2.0}})
    l2, e2 = RC.step(led, ev, day2, day1, "2026-12-02", "us", 101.0, c, {"B": 1})
    q2 = l2.set_index("ticker")
    assert q2.at["A", "status"] == "review" and q2.at["A", "review_reason"].startswith("not rated tonight")
    assert q2.at["B", "status"] == "review" and not len(e2[e2.action == "SELL"])
    l3, e3 = RC.step(l2, e2, day2, day2, "2026-12-03", "us", 102.0, c, {"B": 2})
    q3 = l3.set_index("ticker")
    assert q3.at["B", "close_reason"] == "rating Sell 2 nights"
    assert q3.at["A", "close_reason"] == "not rated any more (2 nights)"
    one = RC.cfg({"sell": {"confirm_days": {"Sell": 1, "Strong Sell": 1}, "not_rated_nights": 1}})
    l6, _ = RC.step(led, ev, day2, day1, "2026-12-02", "us", 101.0, one, {"B": 1})
    assert l6.set_index("ticker").at["A", "close_reason"] == "not rated any more"   # old behaviour
    # volatility stop
    cv = RC.cfg({"sell": {"vol_stop_k": 2.5}})
    l4, e4 = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), E0, _frame({"C": {"price": 100.0}}), _frame({"C": {}}),
                     "2026-12-01", "us", 100.0, cv)
    l5, _ = RC.step(l4, e4, _frame({"C": {"price": 92.0}}), None, "2026-12-03", "us", 100.0, cv)
    assert l5.iloc[0].close_reason.startswith("volatility stop")          # -8% vs 2.5*0.3*sqrt(2/252) = -6.7%


def test_update_is_idempotent_and_rewinds(tmp_path):
    out, hist = tmp_path / "out", tmp_path / "hist"
    for d in ("2026-12-14", "2026-12-15"):
        E.run_nightly("in", offline=True, as_of=d, limit=40, out_root=str(out), history_root=str(hist), etfs=False)
    a = pd.read_csv(out / "in" / "recommendations.csv")
    e = pd.read_csv(out / "in" / "signals.csv")
    assert sorted(a.opened) == ["2026-12-14", "2026-12-15"]              # v2.7: one BUY of the day each night
    b1 = e[(e.action == "BUY") & (e.date == "2026-12-14")].iloc[0]
    assert b1.tier != "full"                                             # 12-14 had no history: looser tier
    E.run_nightly("in", offline=True, as_of="2026-12-15", limit=40, out_root=str(out), history_root=str(hist), etfs=False)
    pd.testing.assert_frame_equal(a, pd.read_csv(out / "in" / "recommendations.csv"))
    pd.testing.assert_frame_equal(e, pd.read_csv(out / "in" / "signals.csv"))
    h = pd.read_csv(hist / "in" / "2026-12-15.csv", index_col=0)
    assert {"price", "sector", "vol_regime", "days_to_earnings"} <= set(h.columns)   # Q1: prices in history
    assert json.load(open(out / "in" / "meta.json"))["bench_close"] > 0
    # rewind: a close on a later date is undone when that date is re-run
    led, ev = RC.load_ledger("in", str(out))
    t = led.iloc[0].ticker
    led.loc[0, ["closed", "close_reason", "status"]] = ["2026-12-16", "test", "closed"]
    l2, _ = RC.rewind(led, ev, "2026-12-16")
    assert l2.loc[l2.ticker == t, "closed"].isna().all()


def test_site_and_cli_recommend(tmp_path, capsys, monkeypatch):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    for d in ("2026-12-14", "2026-12-15"):
        E.run_nightly("us", offline=True, as_of=d, limit=60, out_root=str(out), history_root=str(hist), etfs=False)
    W.build_site(str(site), markets=["us"], out_root=str(out), history_root=str(hist))
    js = (site / "data" / "signals_us.js").read_text()
    p = json.loads(js.split("=", 2)[2].rstrip(";\n"))
    assert p["open"] and p["events"][0]["a"] == "BUY" and "not investment advice" in p["disclaimer"]
    assert any("momentum grade" in x for x in p["rules"]["buy"])
    monkeypatch.setattr(W, "OUT_ROOT", str(out))                          # default out_root (CLI `site`)
    monkeypatch.setattr(W, "HISTORY_ROOT", str(hist))
    W.build_site(str(tmp_path / "site2"), markets=["us"])
    assert (tmp_path / "site2" / "data" / "signals_us.js").exists()
    monkeypatch.setattr(CLI, "OUT_ROOT", str(out))
    monkeypatch.setattr(E, "HISTORY_ROOT", str(hist))
    cli(["recommend", "--market", "us"])
    o = capsys.readouterr().out
    assert "NEW BUY" in o and "Open recommendations" in o and "not investment advice" in o
    cli(["recommend", "--market", "us", "--closed", "--csv", str(tmp_path / "c.csv")])
    assert "Closed recommendations (0)" in capsys.readouterr().out
    before = (out / "us" / "recommendations.csv").read_text()
    cli(["recommend", "--market", "us", "--update", "--dry-run"])
    assert (out / "us" / "recommendations.csv").read_text() == before
    cli(["recommend", "--market", "us", "--replay", "--dry-run"])
    assert "Signals" in capsys.readouterr().out


def test_sell_after_reload_from_csv(tmp_path):
    out, hist = tmp_path / "out", tmp_path / "hist"
    for d in ("2026-12-14", "2026-12-15"):
        E.run_nightly("in", offline=True, as_of=d, limit=40, out_root=str(out), history_root=str(hist), etfs=False)
    led, _ = RC.load_ledger("in", str(out))
    t = led[led.opened == "2026-12-15"].iloc[0].ticker
    r = pd.read_csv(out / "in" / "latest_ratings.csv", index_col=0)
    r.loc[t, ["quant_rating", "quant_score"]] = ["Strong Sell", 1.2]       # downgrade the next night
    r["price"] = r["price"] * 1.02
    led2, ev2 = RC.update("in", str(out), str(hist), day="2026-12-16", bench_close=23000.0, today=r)
    row = led2.set_index("ticker").loc[t]
    assert row.status == "closed" and row.close_reason == "rating Strong Sell" and row.closed == "2026-12-16"
    assert row.open_return == pytest.approx(0.02, abs=1e-9)
    acts = list(ev2[ev2.date == "2026-12-16"].action)
    assert acts.count("SELL") == 1 and acts.count("BUY") <= 1                 # v2.7: max one of each
    led3, _ = RC.load_ledger("in", str(out))                               # round trip
    assert led3.set_index("ticker").at[t, "close_reason"] == "rating Strong Sell"


# ---------------------------------------------------------------------------
# NEW v2.6.1: partial sessions and dates going backwards
# ---------------------------------------------------------------------------
def test_drop_partial_session_only_while_market_open():
    def raw():
        return {"A": {"close": {"dates": ["2026-12-18", "2026-12-21"], "values": [1.0, 2.0]}},
                "B": {"close": {"dates": ["2026-12-18"], "values": [1.0]}}}
    r = raw()                                             # Mon 14:24 IST: NSE open -> drop today's bar
    assert E.drop_partial_session(r, "in", now=pd.Timestamp("2026-12-21 08:54", tz="UTC")) == 1
    assert r["A"]["close"]["dates"] == ["2026-12-18"] and r["B"]["close"]["dates"] == ["2026-12-18"]
    r = raw()                                             # 17:17 IST: closed (+30 min grace) -> keep
    assert E.drop_partial_session(r, "in", now=pd.Timestamp("2026-12-21 11:47", tz="UTC")) == 0
    r = raw()                                             # 15:45 IST: within the grace period -> drop
    assert E.drop_partial_session(r, "in", now=pd.Timestamp("2026-12-21 10:15", tz="UTC")) == 1
    r = {"A": {"close": {"dates": ["2026-12-21"], "values": [1.0]}}}   # US: 11:00 ET open
    assert E.drop_partial_session(r, "us", now=pd.Timestamp("2026-12-21 16:00", tz="UTC")) == 1
    r = {"A": {"close": {"dates": ["2026-12-21"], "values": [1.0]}}}   # US: 18:17 ET -> keep
    assert E.drop_partial_session(r, "us", now=pd.Timestamp("2026-12-21 23:17", tz="UTC")) == 0


def test_older_data_keeps_previous_results_and_ledger(tmp_path, monkeypatch):
    out, hist = tmp_path / "out", tmp_path / "hist"
    for d in ("2026-12-17", "2026-12-18"):
        E.run_nightly("in", offline=True, as_of=d, limit=30, out_root=str(out), history_root=str(hist), etfs=False)
    before = (out / "in" / "recommendations.csv").read_text()
    # a live run whose newest bar is older than the saved results must not overwrite them
    real = E.synthetic_market
    monkeypatch.setattr(E, "fetch_market", lambda tk, b, **k: real(E.load_universe("in").loc[tk], b, as_of="2026-12-17"))
    with pytest.raises(RuntimeError, match="older than the saved results"):
        E.run_nightly("in", offline=False, limit=30, out_root=str(out), history_root=str(hist), etfs=False)
    assert json.load(open(out / "in" / "meta.json"))["as_of"] == "2026-12-18"
    assert (out / "in" / "recommendations.csv").read_text() == before
    # the signal step on its own also refuses to rewind
    led, ev = RC.update("in", str(out), str(hist), day="2026-12-17")
    assert (out / "in" / "recommendations.csv").read_text() == before



# ---------------------------------------------------------------------------
# NEW v2.7: at most one BUY and one SELL per night
# ---------------------------------------------------------------------------
def _open_all(tickers, rules=None):
    day = _frame({t: {} for t in tickers})
    return RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), day, day,
                   "2026-12-01", "us", 100.0, rules or RC.cfg({"buy": {"max_new_per_day": 10, "max_per_sector": 10}}))


def test_one_sell_per_night_worst_first_and_queue():
    led, ev = _open_all(["A", "B", "C", "D"])
    assert len(led) == 4
    n2 = _frame({"A": {"quant_rating": "Sell", "quant_score": 2.3}, "B": {"quant_rating": "Strong Sell", "quant_score": 1.4},
                 "C": {"quant_rating": "Sell", "quant_score": 2.0}, "D": {}})
    st = {"A": 2, "B": 1, "C": 2}                                               # Sell held 2 nights
    l2, e2 = RC.step(led, ev, n2, n2, "2026-12-02", "us", 101.0, RC.cfg(), st)
    t2 = e2[e2.date == "2026-12-02"]
    assert list(t2[t2.action == "SELL"].ticker) == ["B"]                       # Strong Sell first
    q = l2.set_index("ticker")
    assert q.at["A", "status"] == "review" and q.at["A", "review_reason"].startswith("SELL queued")
    assert q.at["C", "status"] == "review"
    assert set(t2[t2.action == "REVIEW"].ticker) == {"A", "C"}
    l3, e3 = RC.step(l2, e2, n2, n2, "2026-12-03", "us", 102.0, RC.cfg(), st)
    t3 = e3[e3.date == "2026-12-03"]
    assert list(t3[t3.action == "SELL"].ticker) == ["C"]                       # then the lower score (2.0)
    assert list(t3[t3.action == "BUY"].ticker) == ["D"]                        # the daily BUY: D again
    l4, e4 = RC.step(l3, e3, n2, n2, "2026-12-04", "us", 103.0, RC.cfg(), st)
    assert list(e4[(e4.date == "2026-12-04") & (e4.action == "SELL")].ticker) == ["A"]
    # a queued stock that recovers is simply kept
    n5 = _frame({"A": {"quant_rating": "Sell", "quant_score": 2.3}, "C": {"quant_rating": "Sell", "quant_score": 2.0}, "D": {}})
    l5, e5 = RC.step(l2, e2, n5.assign(quant_rating=["Buy", "Sell", "Strong Buy"], quant_score=[4.1, 2.0, 4.7]), n2,
                     "2026-12-03", "us", 102.0, RC.cfg(), {"C": 2})
    assert l5.set_index("ticker").at["A", "status"] == "open"


def test_daily_buy_new_repeat_and_tiers():
    E0, L0 = pd.DataFrame(columns=RC.EVENT_COLS), pd.DataFrame(columns=RC.LEDGER_COLS)
    day = _frame({"A": {"quant_score": 4.9}, "B": {"quant_score": 4.6}})
    l1, e1 = RC.step(L0, E0, day, day, "2026-12-01", "us", 100.0)
    assert list(e1.ticker) == ["A"] and e1.iloc[0].pick == "new" and e1.iloc[0].tier == "full"
    l2, e2 = RC.step(l1, e1, day, day, "2026-12-02", "us", 100.0)
    t2 = e2[e2.date == "2026-12-02"]
    assert list(t2.ticker) == ["B"] and t2.iloc[0].pick == "new"              # a new stock beats a repeat
    l3, e3 = RC.step(l2, e2, day, day, "2026-12-03", "us", 101.0)
    t3 = e3[e3.date == "2026-12-03"]
    assert list(t3.ticker) == ["A"] and t3.iloc[0].pick == "repeat" and len(l3) == 2   # nothing new: same stock again
    assert t3.iloc[0].reason.startswith("repeat: still the top pick") and t3.iloc[0]["return"] == pytest.approx(0)
    # list full: the best new stock waits, the best held stock is bought again
    full = RC.cfg({"buy": {"max_open": 2}})
    d4 = _frame({"A": {"quant_score": 4.9}, "B": {"quant_score": 4.6}, "C": {"quant_score": 4.95}})
    w = []
    _, e4 = RC.step(l2, e2, d4, d4, "2026-12-03", "us", 101.0, full, candidates_out=w)
    t4 = e4[e4.date == "2026-12-03"]
    assert list(t4.ticker) == ["A"] and t4.iloc[0].pick == "repeat"
    assert w[0]["ticker"] == "C" and w[0]["waiting_for"] == "portfolio full"
    # nothing passes the full rules -> relaxed (Buy, momentum C) -> fallback (Buy, any momentum / volatility)
    d5 = _frame({"X": {"quant_rating": "Buy", "quant_score": 3.9, "momentum_grade": "C"},
                 "Y": {"quant_rating": "Hold", "quant_score": 3.2}})
    _, e5 = RC.step(L0, E0, d5, d5, "2026-12-01", "us", 100.0)
    assert list(e5.ticker) == ["X"] and e5.iloc[0].tier == "relaxed" and e5.iloc[0].reason.startswith("relaxed rules")
    d6 = _frame({"X": {"quant_rating": "Buy", "quant_score": 3.9, "momentum_grade": "D", "vol_regime": "Extreme"}})
    _, e6 = RC.step(L0, E0, d6, None, "2026-12-01", "us", 100.0)
    assert list(e6.ticker) == ["X"] and e6.iloc[0].tier == "fallback"
    d7 = _frame({"Y": {"quant_rating": "Hold", "quant_score": 3.2}})
    _, e7 = RC.step(L0, E0, d7, d7, "2026-12-01", "us", 100.0)
    assert not len(e7)                                                         # never a BUY below "Buy"
    off = RC.cfg({"buy": {"daily_pick": False}})
    _, e8 = RC.step(l2, e2, day, day, "2026-12-03", "us", 101.0, off)
    assert not len(e8[e8.date == "2026-12-03"])                               # v2.6-style: no repeats or tiers


def test_sell_only_when_clearly_bad():
    led, ev = _open_all(["A", "B", "C"])
    n2 = _frame({"A": {"quant_rating": "Hold", "quant_score": 3.0}, "B": {"vol_regime": "Extreme"},
                 "C": {"quant_rating": "Sell", "quant_score": 2.2}})
    l2, e2 = RC.step(led, ev, n2, n2, "2026-12-02", "us", 101.0, RC.cfg(), {"C": 1})
    assert not len(e2[e2.action == "SELL"]) and set(l2[l2.status == "review"].ticker) == {"A", "B", "C"}
    l3, e3 = RC.step(l2, e2, n2, n2, "2026-12-03", "us", 101.0, RC.cfg(), {"C": 2})
    assert list(e3[(e3.date == "2026-12-03") & (e3.action == "SELL")].ticker) == ["C"]


def test_candidates_file_site_payload_and_rules(tmp_path):
    out, hist, site = tmp_path / "out", tmp_path / "hist", tmp_path / "site"
    for d in ("2026-12-14", "2026-12-15"):
        E.run_nightly("us", offline=True, as_of=d, limit=80, out_root=str(out), history_root=str(hist), etfs=False)
    ev = pd.read_csv(out / "us" / "signals.csv")
    assert (ev[ev.action == "BUY"].groupby("date").size() == 1).all() and ev[ev.action == "BUY"].date.nunique() == 2
    c = pd.read_csv(out / "us" / "candidates.csv")
    assert {"ticker", "conviction", "waiting_for", "date"} <= set(c.columns)
    W.build_site(str(site), markets=["us"], out_root=str(out), history_root=str(hist))
    p = json.loads((site / "data" / "signals_us.js").read_text().split("=", 2)[2].rstrip(";\n"))
    assert "next" in p and len(p["next"]) == min(10, len(c))
    assert any("1 sell per night" in x for x in p["rules"]["sell"])
    assert any("one BUY of the day" in x for x in p["rules"]["buy"])
    assert {"pk", "tr"} <= set(p["events"][0])


# ================================================================ NEW v2.8
from quantrating import research as RS
from quantrating import explain as XP
from quantrating import volatility as V


def test_industry_percentile_and_shrinkage_weight():
    # sector "a": industry x (6 stocks, cheap) and industry y (2 stocks, expensive)
    df = pd.DataFrame({"pe_fwd": [10, 11, 12, 13, 14, 15, 40, 50],
                       "sector": ["a"] * 8, "industry": ["x"] * 6 + ["y"] * 2},
                      index=[f"T{i}" for i in range(8)])
    w = S.industry_weight(df, "pe_fwd", k=20)
    assert w["T0"] == pytest.approx(6 / 26) and w["T7"] == pytest.approx(2 / 22)
    ip = S.industry_percentile(df, "pe_fwd", -1)
    assert ip["T7"] == 0 and ip["T6"] == 100                  # cheapest of its 2-stock industry
    off = S.blended_percentile(df, "pe_fwd", -1, industry_k=0)
    on = S.blended_percentile(df, "pe_fwd", -1, industry_k=20)
    assert on["T6"] > off["T6"] and abs(on["T6"] - off["T6"]) < 100 * 2 / 22 + 1e-9   # shrunk toward v2.7
    assert S.industry_weight(df.drop(columns="industry"), "pe_fwd", 20).eq(0).all()
    nul = df.copy(); nul["industry"] = ""
    assert S.blended_percentile(nul, "pe_fwd", -1, industry_k=20).equals(off)


def test_stable_rating_hysteresis_rules():
    assert S.stable_rating(3.45, "Buy", margin=0.10) == ("Buy", True)        # 0.05 below the edge: kept
    assert S.stable_rating(3.39, "Buy", margin=0.10) == ("Hold", False)      # more than 0.10 below: changes
    assert S.stable_rating(3.55, "Hold", margin=0.10) == ("Hold", True)      # not 0.10 above yet
    assert S.stable_rating(3.61, "Hold", margin=0.10) == ("Buy", False)
    assert S.stable_rating(4.0, "Sell", margin=0.10) == ("Buy", False)       # big moves change at once
    assert S.stable_rating(3.49, "Buy", capped=True, margin=0.10) == ("Hold", False)   # cap always applies
    assert S.stable_rating(4.55, None, margin=0.10) == ("Strong Buy", False)
    assert S.stable_rating(1.45, "Sell", margin=0.10) == ("Sell", True)      # bottom band edge 1.5
    assert S.stable_rating(4.45, "Buy", margin=0) == ("Buy", False)


def test_nightly_v28_hysteresis_benchmark_research_explain(tmp_path):
    out, hist = tmp_path / "o", tmp_path / "h"
    days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]
    for d in days:
        res = E.run_nightly("in", offline=True, as_of=d, limit=40, out_root=str(out), history_root=str(hist), etfs=False)
    assert {"quant_rating_raw", "rating_held", "bb_state", "risk_adj", "size_adj", "wmean", "z"} <= set(res.columns)
    h = pd.read_csv(hist / "in" / "2026-12-09.csv", index_col=0)
    assert {"quant_rating_raw", "rating_held"} <= set(h.columns)
    meta = json.load(open(out / "in" / "meta.json"))
    import quantrating
    assert meta["version"] == quantrating.__version__ and meta["comp_sd"] > 0
    b = pd.read_csv(out / "in" / "benchmark.csv", index_col=0)
    assert list(b.index) == days
    rep = json.load(open(out / "in" / "research.json"))
    h1 = [x for x in rep["horizons"] if x["h"] == 1][0]
    assert h1["n_dates"] == 6 and h1["basis"] == "index" and len(h1["quantiles"]) == 5
    assert [x for x in rep["horizons"] if x["h"] == 21][0]["n_dates"] == 0
    assert rep["stability"]["mean_flip"] <= rep["stability"]["mean_flip_raw"]
    # explain: contributions add up exactly, score reproduces
    for t in res.index[:15]:
        x = XP.explain("in", t, str(out))
        assert x["wmean"] + x["risk_adj"] + x["size_adj"] == pytest.approx(x["composite"], abs=1e-6)
        if not x["capped"] and x["score"] == x["score"]:
            assert round(x["score_raw"], 2) == pytest.approx(x["score"], abs=0.006)
    assert "weighted mean" in XP.format_explain(XP.explain("in", res.index[0], str(out)))
    # site payload
    W.build_site(str(tmp_path / "site"), markets=["in"], out_root=str(out), history_root=str(hist))
    txt = open(tmp_path / "site" / "data" / "in.js").read()
    p = json.loads(txt.split('window.QR["in"]=', 1)[1].rstrip(";\n"))
    r0 = p["rows"][0]
    assert "xp" in r0 and len(r0["xp"]["c"]) == 5 and p["meta"]["score_k"] == C.SCORE_K and "weights" in p
    assert (tmp_path / "site" / "data" / "research_in.js").exists()


def test_research_ic_detects_signal_and_noise():
    rng = np.random.default_rng(3)
    tick = [f"S{i}" for i in range(200)]
    score = pd.Series(rng.uniform(1, 5, 200), index=tick)
    dates = pd.bdate_range("2026-01-01", periods=30).strftime("%Y-%m-%d")
    price = pd.Series(100.0, index=tick)
    frames, frames_rand = {}, {}
    for d in dates:
        frames[d] = pd.DataFrame({"quant_score": score, "quant_rating": score.map(S.to_rating), "price": price})
        frames_rand[d] = frames[d].assign(quant_score=rng.permutation(score.values))
        price = price * (1 + 0.002 * (score - 3) + rng.normal(0, 0.004, 200))
    bench = pd.Series(dtype=float)
    good = RS.horizon_stats(frames, bench, 5)
    rand = RS.horizon_stats(frames_rand, bench, 5)
    assert good["mean_ic"] > 0.5 and good["spread"] > 0 and good["t_stat"] > 3
    assert abs(rand["mean_ic"]) < 0.15
    assert good["by_rating"]["Strong Buy"] > good["by_rating"]["Strong Sell"]
    assert good["n_independent"] == len(RS.non_overlapping([x["d"] for x in good["dates"]], 5)) <= good["n_dates"] // 5 + 1
    assert RS._target_date(list(dates), dates[0], 5, 4) == dates[5]
    assert RS._target_date(list(dates[:3]), dates[0], 5, 4) is None
    assert RS.rank_ic(pd.Series([1, 2, 3, 4]), pd.Series([10, 20, 30, 40])) == pytest.approx(1)


def test_bollinger_bands():
    c = pd.Series([10.0] * 19 + [10.0, 12.0])
    b = V.bollinger_series(c, n=20, k=2)
    last = c.iloc[-20:]
    m, sd = last.mean(), last.std(ddof=0)
    assert b["mid"].iloc[-1] == pytest.approx(m) and b["upper"].iloc[-1] == pytest.approx(m + 2 * sd)
    assert b["pct_b"].iloc[-1] == pytest.approx((12 - (m - 2 * sd)) / (4 * sd))
    flat = V.bollinger_metrics(pd.Series([5.0] * 60))
    assert math.isnan(flat["bb_pct_b"])                           # zero-width band: undefined, no crash
    rng = np.random.default_rng(1)
    wave = pd.Series(100 + np.cumsum(rng.normal(0, 1, 300)))
    wave.iloc[-1] = wave.iloc[-21:-1].max() + 15                  # breakout
    mm = V.bollinger_metrics(wave)
    assert mm["bb_state"] == "Above upper" and mm["bb_pct_b"] > 1 and 0 <= mm["bb_width_pct"] <= 100


def test_cli_research_and_explain(tmp_path, monkeypatch, capsys):
    out, hist = tmp_path / "o", tmp_path / "h"
    for d in ["2026-12-01", "2026-12-02", "2026-12-03"]:
        E.run_nightly("in", offline=True, as_of=d, limit=25, out_root=str(out), history_root=str(hist), etfs=False)
    import quantrating.cli as CL
    import quantrating.engine as EN
    monkeypatch.setattr(CL, "OUT_ROOT", str(out))
    monkeypatch.setattr(EN, "HISTORY_ROOT", str(hist))
    t = pd.read_csv(out / "in" / "latest_ratings.csv", index_col=0).index[0]
    cli(["research", "--market", "in", "--horizon", "1", "--csv", str(tmp_path / "ic.csv")])
    cli(["explain", t])
    o = capsys.readouterr().out
    assert "Research · IN" in o and "mean IC" in o and "weighted mean" in o and t in o
    assert len(pd.read_csv(tmp_path / "ic.csv")) == 2


# ================================================================ NEW v2.9: backtest
from quantrating import pit as PT
from quantrating import backtest as BT
FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def test_pit_sec_parser_on_real_apple_filings():
    js = json.load(open(os.path.join(FIX, "aapl_companyfacts_subset.json")))
    tl = PT.timeline(PT.parse_companyfacts(js))
    at = lambda d, c: float(tl.loc[pd.Timestamp(d), c])
    assert at("2026-01-31", "rev_ttm") == 435_617e6          # Q2-Q4 FY25 (Q4 = FY - 9M YTD) + Q1 FY26
    assert at("2026-08-01", "rev_ttm") == 466_823e6
    assert at("2026-11-04", "rev_ttm") == 478_834e6           # the 10-K: fiscal year 2026
    assert at("2026-11-04", "rev_ttm1y") == 416_161e6
    assert at("2026-08-01", "ocf_ttm") == 146_724e6           # cash flow is filed year-to-date only
    assert at("2026-11-04", "ocf_ttm") == 145_097e6
    assert at("2026-11-04", "eq") == 112_093e6 and at("2026-11-04", "eq_1y") == 73_733e6
    assert at("2026-11-04", "shares") == 14_532_182_000
    assert str(tl.index[0].date()) == "2025-02-01"            # known the day AFTER the filing


def test_pit_no_lookahead_and_restatement():
    facts = [{"c": "rev", "start": "2025-01-01", "end": "2025-12-31", "val": 100.0, "filed": "2026-02-10"},
             {"c": "rev", "start": "2025-01-01", "end": "2025-12-31", "val": 90.0, "filed": "2026-06-01"},   # restated
             {"c": "eq", "start": None, "end": "2025-12-31", "val": 50.0, "filed": "2026-02-10"}]
    tl = {"X": PT.timeline(facts)}
    d = pd.DatetimeIndex(["2026-02-10", "2026-02-11", "2026-05-31", "2026-06-02"])
    m = PT.asof_matrix(tl, "rev_ttm", d)["X"]
    assert math.isnan(m.iloc[0]) and m.iloc[1] == 100 and m.iloc[2] == 100 and m.iloc[3] == 90
    yf_facts = PT.facts_from_frames({"a_is": pd.DataFrame({pd.Timestamp("2025-12-31"): [500.0]}, index=["Total Revenue"])}, 45, 75)
    assert yf_facts[0]["filed"] == "2026-03-16"               # fixed lag when no filing date exists


def test_raw_close_undoes_splits_and_metric_definitions():
    idx = pd.bdate_range("2025-01-01", periods=6)
    close = pd.DataFrame({"A": [25.0, 25, 25, 26, 26, 26]}, index=idx)      # split-adjusted
    spl = pd.DataFrame({"A": [0, 0, 0, 4.0, 0, 0]}, index=idx)
    raw = BT.raw_close(close, spl)["A"]
    assert list(raw) == [100, 100, 100, 26, 26, 26]
    # momentum: same as the nightly metrics.price_metrics on the same series
    rng = np.random.default_rng(0)
    days = pd.bdate_range("2023-01-02", periods=420)
    a = pd.DataFrame({"S": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 420))),
                      "BEN": 100 * np.exp(np.cumsum(rng.normal(0, 0.008, 420)))}, index=days)
    pm, _, _ = BT.price_matrices(a, "BEN", days[-1:])
    from quantrating.metrics import price_metrics
    ref = price_metrics(a["S"], a["BEN"])
    for k in ("ret_1m", "ret_12m", "ret_12m_ex1m", "px_vs_sma50", "px_vs_sma200", "vol_1y"):
        assert pm[k]["S"].iloc[-1] == pytest.approx(ref[k], rel=1e-9)
    from quantrating.volatility import close_vol_metrics
    assert pm["hv20_pct"]["S"].iloc[-1] == pytest.approx(close_vol_metrics(a["S"].iloc[-504:])["hv20_pct"], abs=1e-9)


def test_signal_portfolio_costs_and_stats():
    idx = pd.bdate_range("2025-01-01", periods=5)
    A = pd.DataFrame({"X": [10, 11, 12.1, 12.1, 12.1], "Y": [10, 10, 10, 11, 11]}, index=idx)
    led = pd.DataFrame([{"ticker": "X", "opened": "2025-01-01", "closed": "2025-01-03"},
                        {"ticker": "Y", "opened": "2025-01-02", "closed": None}])
    port, n = BT.signal_portfolio(led, A, idx[0], idx[-1], cost_bps=10)
    assert port.iloc[0] == pytest.approx(0.10 - 0.001)                         # day 2: X only, entry cost
    assert port.iloc[1] == pytest.approx(((0.10 - 0.001) + (0.0 - 0.001)) / 2)  # X exits (cost), Y enters (cost)
    assert port.iloc[2] == pytest.approx(0.10) and list(n) == [1, 2, 1, 1]
    s = BT.series_stats(pd.Series([0.01] * 252), pd.Series([0.005] * 252))
    assert s["cagr"] == pytest.approx(1.01 ** 252 - 1) and s["max_dd"] == 0


def test_backtest_offline_end_to_end(tmp_path, capsys):
    s = BT.run_backtest("us", offline=True, limit=36, years=2.5, freq="monthly", out_dir=str(tmp_path / "us"),
                        progress=False, synthetic_premium=0.5)               # strong planted premium
    for f in ("summary.json", "equity.csv", "trades.csv", "signals.csv", "forward.csv", "coverage.csv", "report.html"):
        assert (tmp_path / "us" / f).exists()
    assert s["n_dates"] in (30, 31) and s["offline"] and s["rated_mean"] > 0.95
    st = s["stats"]
    assert st["Strong Buy"]["cagr"] > st["Strong Sell"]["cagr"]                  # the planted premium shows
    r126 = [r for r in s["research"] if r["h"] == 126][0]
    assert r126["mean_ic"] > 0 and r126["spread"] > 0
    ev = pd.read_csv(tmp_path / "us" / "signals.csv")
    assert (ev[ev.action == "BUY"].groupby("date").size() == 1).all()            # one BUY of the day per date
    assert len(list((tmp_path / "us" / "history" / "us").glob("*.csv"))) == s["n_dates"]
    eq = pd.read_csv(tmp_path / "us" / "equity.csv", index_col=0)
    assert {"signals", "top", "Strong Buy", "index", "n_positions"} <= set(eq.columns)
    assert "Backtest" in open(tmp_path / "us" / "report.html").read()
    assert "Signal portfolio" in BT.format_summary(s)


def test_backtest_rule_overrides():
    r = BT.apply_rule_overrides(RC.cfg(), ["buy.max_open=40", "sell.confirm_days.Sell=1", "buy.daily_pick=false"])
    assert r["buy"]["max_open"] == 40 and r["sell"]["confirm_days"] == {"Sell": 1, "Strong Sell": 1}
    assert r["buy"]["daily_pick"] is False and C.RECOMMEND["buy"]["max_open"] == 20      # config untouched
    with pytest.raises(KeyError):
        BT.apply_rule_overrides(RC.cfg(), ["buy.nope=1"])


# ================================================================ NEW v2.9.1
def test_yf_cache_dir_falls_back_to_a_writable_folder(tmp_path, monkeypatch):
    from quantrating import data as D
    monkeypatch.setenv("QR_YF_CACHE", "/dev/null/not-a-folder")          # unusable
    monkeypatch.setattr(C, "CACHE_DIR", str(tmp_path / "repo-cache"))
    assert D.yf_cache_dir() == str(tmp_path / "repo-cache" / "yfinance")
    monkeypatch.setattr(C, "CACHE_DIR", "/dev/null/also-bad")
    assert D.yf_cache_dir().startswith(__import__("tempfile").gettempdir())
    monkeypatch.setenv("QR_YF_CACHE", str(tmp_path / "mine"))
    assert D.yf_cache_dir() == str(tmp_path / "mine")


def test_backtest_stops_with_clear_message_when_yahoo_fails(tmp_path, monkeypatch):
    empty = {"adj": pd.DataFrame(), "close": pd.DataFrame(), "splits": pd.DataFrame()}
    monkeypatch.setattr(BT, "load_prices_bt", lambda *a, **k: empty)
    called = []
    monkeypatch.setattr(PT, "load_sec_facts", lambda *a, **k: called.append(1) or {})
    with pytest.raises(RuntimeError) as err:
        BT.run_backtest("us", limit=10, out_dir=str(tmp_path / "us"), progress=False)
    assert "unable to open database file" in str(err.value) and "QR_YF_CACHE" in str(err.value)
    assert not called                                     # stopped before the slow SEC step


# ---------------------------------------------------------------------------
# NEW v2.9.2: swap rule, costs on the top-N basket, SEC cache start date
# ---------------------------------------------------------------------------
def test_swap_weakest_for_clearly_better_stock():
    rules = RC.cfg({"buy": {"max_open": 2, "max_new_per_day": 10, "max_per_sector": 10},
                    "sell": {"swap_margin": 0.75, "swap_min_days": 0}})
    led, ev = _open_all(["A", "B"], rules)
    assert len(led) == 2
    # A faded to Hold 3.2, C is a Strong Buy 4.9 waiting: swap A -> C (one SELL + one BUY)
    d = _frame({"A": {"quant_rating": "Hold", "quant_score": 3.2}, "B": {"quant_score": 4.6}, "C": {"quant_score": 4.9}})
    l2, e2 = RC.step(led, ev, d, d, "2026-12-02", "us", 101.0, rules, {})
    t2 = e2[e2.date == "2026-12-02"]
    assert list(t2[t2.action == "SELL"].ticker) == ["A"] and t2[t2.action == "SELL"].iloc[0].reason.startswith("swap: replaced by C")
    assert list(t2[t2.action == "BUY"].ticker) == ["C"] and t2[t2.action == "BUY"].iloc[0].pick == "new"
    assert set(l2[l2.closed.isna()].ticker) == {"B", "C"}
    # margin not reached (4.9 - 4.6 < 0.75): no swap, repeat BUY instead
    d3 = _frame({"B": {"quant_score": 4.6}, "C": {"quant_score": 4.7}, "D": {"quant_score": 4.9}})
    l3, e3 = RC.step(l2, e2, d3, d3, "2026-12-03", "us", 101.0, rules, {})
    t3 = e3[e3.date == "2026-12-03"]
    assert (t3.action == "SELL").sum() == 0 and t3[t3.action == "BUY"].iloc[0].pick == "repeat"
    # off by default, and swap_min_days protects new holdings
    _, e4 = RC.step(led, ev, d, d, "2026-12-02", "us", 101.0,
                    RC.cfg({"buy": {"max_open": 2, "max_new_per_day": 10, "max_per_sector": 10}}), {})
    assert (e4[e4.date == "2026-12-02"].action == "SELL").sum() == 0
    _, e5 = RC.step(led, ev, d, d, "2026-12-02", "us", 101.0,
                    RC.cfg({"buy": {"max_open": 2, "max_new_per_day": 10, "max_per_sector": 10},
                            "sell": {"swap_margin": 0.75, "swap_min_days": 28}}), {})
    assert (e5[e5.date == "2026-12-02"].action == "SELL").sum() == 0


def test_swap_respects_sell_limit_and_sector_cap():
    rules = RC.cfg({"buy": {"max_open": 3, "max_new_per_day": 10, "max_per_sector": 10},
                    "sell": {"swap_margin": 0.5, "swap_min_days": 0}})
    led, ev = _open_all(["A", "B", "C"], rules)
    # B is a Strong Sell tonight -> the one SELL of the night is B, so no swap; D takes B's slot
    d = _frame({"A": {"quant_rating": "Hold", "quant_score": 3.0}, "B": {"quant_rating": "Strong Sell", "quant_score": 1.2},
                "C": {"quant_score": 4.6}, "D": {"quant_score": 4.9}})
    _, e2 = RC.step(led, ev, d, d, "2026-12-02", "us", 101.0, rules, {})
    t2 = e2[e2.date == "2026-12-02"]
    assert list(t2[t2.action == "SELL"].ticker) == ["B"] and list(t2[t2.action == "BUY"].ticker) == ["D"]
    # sector cap: D (Energy) can only replace an Energy holding
    r2 = RC.cfg({"buy": {"max_open": 3, "max_new_per_day": 10, "max_per_sector": 1},
                 "sell": {"swap_margin": 0.5, "swap_min_days": 0}})
    day = _frame({"A": {"sector": "Energy"}, "B": {"sector": "Utilities"}, "C": {"sector": "Materials"}})
    l0, e0 = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), day, day,
                     "2026-12-01", "us", 100.0, r2)
    d2 = _frame({"A": {"sector": "Energy", "quant_score": 4.0, "quant_rating": "Buy"},
                 "B": {"sector": "Utilities", "quant_score": 3.0, "quant_rating": "Hold"},
                 "C": {"sector": "Materials", "quant_score": 4.6}, "D": {"sector": "Energy", "quant_score": 4.9}})
    _, e3 = RC.step(l0, e0, d2, d2, "2026-12-02", "us", 101.0, r2, {})
    t3 = e3[e3.date == "2026-12-02"]
    assert list(t3[t3.action == "SELL"].ticker) == ["A"] and list(t3[t3.action == "BUY"].ticker) == ["D"]


def test_basket_costs_and_turnover():
    from quantrating import backtest as BT
    idx = pd.bdate_range("2024-01-01", periods=15)
    A = pd.DataFrame(100.0, index=idx, columns=["X", "Y", "Z"])          # flat prices: only costs move it
    dates = [idx[0], idx[5], idx[10]]
    fr = {dates[0]: ["X", "Y"], dates[1]: ["X", "Z"], dates[2]: ["X", "Z"]}
    frames = {d: pd.DataFrame(index=fr[d]) for d in dates}
    turn = []
    r = BT.basket_returns(frames, A, dates, idx[-1], lambda f: list(f.index), cost_bps=10, turnover_out=turn)
    assert turn == [0.5, 0.0]
    assert r.sum() == pytest.approx(-(0.001 + 2 * 0.001 * 0.5))
    assert BT.basket_returns(frames, A, dates, idx[-1], lambda f: list(f.index)).sum() == pytest.approx(0.0)


def test_sec_cache_redownloads_for_an_earlier_start(tmp_path, monkeypatch):
    from quantrating import pit as P
    monkeypatch.setattr(P, "cik_map", lambda *a, **k: {"AAA": 1})
    calls = []
    monkeypatch.setattr(P, "_sec_get", lambda url, ua: calls.append(url) or {"facts": {}})
    monkeypatch.setattr(P, "parse_companyfacts", lambda js: [{"c": "rev", "end": "2012-12-31", "val": 1, "filed": "2013-02-01"}])
    P.load_sec_facts(["AAA"], str(tmp_path), "2015-01-01", ua="t t@x", pause=0)
    P.load_sec_facts(["AAA"], str(tmp_path), "2016-01-01", ua="t t@x", pause=0)   # later start: cache is fine
    assert len(calls) == 1
    P.load_sec_facts(["AAA"], str(tmp_path), "2010-01-01", ua="t t@x", pause=0)   # earlier start: download again
    assert len(calls) == 2


def test_compare_experiments_pass_rules(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("cmpx", os.path.join(os.path.dirname(__file__), "..", "scripts", "compare_experiments.py"))
    cm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cm)
    idx = pd.bdate_range("2022-01-03", periods=756)
    rng = np.random.default_rng(3)
    b = rng.normal(0.0004, 0.01, len(idx))
    for name, extra in (("E0", -0.0002), ("E4", 0.0003)):
        r = b + extra + rng.normal(0, 0.003, len(idx))
        eq = pd.DataFrame({"signals": np.cumprod(1 + r), "top": np.cumprod(1 + b + 0.0001), "all": np.cumprod(1 + b),
                           "index": np.cumprod(1 + b), "n_positions": 20}, index=idx)
        d = tmp_path / "is" / name / "us"
        d.mkdir(parents=True)
        eq.index.name = "date"
        eq.to_csv(d / "equity.csv")
        json.dump({"start": "2022-01-03", "end": str(idx[-1].date()), "freq": "weekly", "version": "2.9.2", "top_n": 20,
                   "rule_overrides": [], "trades": {}, "stats": {"top": {"turnover": 0.1}}}, open(d / "summary.json", "w"))
    cm.main([str(tmp_path), "--offline"])
    df = pd.read_csv(tmp_path / "comparison.csv")
    e4 = df[df.variant == "E4"].iloc[0]
    e0 = df[df.variant == "E0"].iloc[0]
    assert e4.excess_cagr > 0.05 and bool(e4.pass_beat_spy) and bool(e4.pass_ir) and bool(e4.confirmed)
    assert e0.excess_cagr < 0 and not bool(e0.confirmed)
    assert "Top 20 weekly (E0)" in set(df.variant) and "SPY" in set(df.variant)
    assert (tmp_path / "comparison.html").exists()


def test_parse_weights():
    from quantrating import backtest as BT
    w = BT.parse_weights("momentum=0.5,value=0")
    assert w["value"] == 0 and abs(sum(w.values()) - 1) < 1e-9 and w["momentum"] > w["revisions"]
    assert BT.parse_weights("") is None
    with pytest.raises(KeyError):
        BT.parse_weights("quality=1")


# ---------------------------------------------------------------------------
# NEW v2.10: BUY days (weekly buying) and the slot-weighted account
# ---------------------------------------------------------------------------
def test_is_buy_day_weekdays_and_holiday_catch_up():
    ev = pd.DataFrame({"date": ["2026-12-04"], "action": ["BUY"]})           # a Friday
    assert RC.is_buy_day("2026-12-07", ev, None)                            # no rule: every night
    assert not RC.is_buy_day("2026-12-07", ev, [4])                          # Monday
    assert RC.is_buy_day("2026-12-11", ev, [4])                              # Friday
    assert RC.is_buy_day("2026-12-08", pd.DataFrame(columns=["date", "action"]), [4])   # first night
    hol = pd.DataFrame({"date": ["2026-03-27"], "action": ["BUY"]})         # Fri; 2026-04-03 is Good Friday
    assert not RC.is_buy_day("2026-04-02", hol, [4])                         # Thursday, 6 days later
    assert RC.is_buy_day("2026-04-06", hol, [4])                             # Monday after the holiday: caught up


def test_weekly_buy_day_in_step():
    rules = RC.cfg({"buy": {"weekdays": [4], "max_per_sector": 10}})
    e0 = pd.DataFrame(columns=RC.EVENT_COLS)
    d = _frame({"A": {}, "B": {"quant_score": 4.8}})
    led, ev = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), e0, d, d, "2026-12-04", "us", 100.0, rules)   # Fri
    assert list(ev.action) == ["BUY"]
    cand = []
    l2, e2 = RC.step(led, ev, d, d, "2026-12-07", "us", 100.0, rules, {}, candidates_out=cand)           # Mon
    assert (e2.date == "2026-12-07").sum() == 0 and cand and cand[0]["waiting_for"] == "next BUY day"
    # SELLs still happen on a non-BUY day
    s = _frame({"B": {"quant_rating": "Strong Sell", "quant_score": 1.2}, "A": {}})
    l3, e3 = RC.step(l2, e2, s, s, "2026-12-08", "us", 100.0, rules, {})
    t3 = e3[e3.date == "2026-12-08"]
    assert list(t3.action) == ["SELL"]
    l4, e4 = RC.step(l3, e3, d, d, "2026-12-11", "us", 100.0, rules, {})                               # Fri
    assert list(e4[e4.date == "2026-12-11"].action) == ["BUY"]
    txt = " ".join(RC._rules_text(rules)["buy"])
    assert "BUYs only on Friday" in txt


def test_slot_weighted_portfolio_keeps_cash():
    from quantrating import backtest as BT
    idx = pd.bdate_range("2024-01-01", periods=6)
    A = pd.DataFrame({"X": [100, 110, 121, 121, 121, 121.0]}, index=idx)
    led = pd.DataFrame([{"ticker": "X", "opened": str(idx[0].date()), "closed": np.nan}])
    eq, _ = BT.signal_portfolio(led, A, idx[0], idx[-1], 0)
    sl, _ = BT.signal_portfolio(led, A, idx[0], idx[-1], 0, slots=4)
    assert eq.iloc[0] == pytest.approx(0.10) and sl.iloc[0] == pytest.approx(0.025)


def test_not_rated_row_two_nights_sells():                                   # FIX v2.10
    led, ev = _open_all(["A", "B"])
    nr = _frame({"A": {"quant_rating": "Not Rated", "quant_score": np.nan}, "B": {}})
    l2, e2 = RC.step(led, ev, nr, _frame({"A": {}, "B": {}}), "2026-12-02", "us", 100.0, RC.cfg(), {})
    assert (e2[e2.date == "2026-12-02"].action == "SELL").sum() == 0           # one night: REVIEW only
    l3, e3 = RC.step(l2, e2, nr, nr, "2026-12-03", "us", 100.0, RC.cfg(), {})
    t3 = e3[e3.date == "2026-12-03"]
    assert list(t3[t3.action == "SELL"].ticker) == ["A"]


# ---------------------------------------------------------------------------
# NEW v2.11: rank buffer and wash sale
# ---------------------------------------------------------------------------
def _universe(scores, **extra):
    """Frame with the given scores (all Strong Buy) plus filler names to rank against."""
    rows = {t: {"quant_score": s_, **extra.get(t, {})} for t, s_ in scores.items()}
    return _frame(rows)


def test_score_ranks():
    f = _universe({"A": 4.9, "B": 4.5, "C": 4.9, "D": 3.0})
    r = RC.score_ranks(f)
    assert r["A"] == 1 and r["C"] == 1 and r["B"] == 3 and r["D"] == 4
    assert RC.score_ranks(None) == {}


def test_rank_buffer_exit_needs_two_nights_and_rank_entry():
    rules = RC.cfg({"buy": {"max_new_per_day": 10, "max_per_sector": 10},
                    "sell": {"rank_exit": 3, "rank_exit_nights": 2, "max_per_day": 3}})
    led, ev = _open_all(["A"], rules)
    # A drops to rank 5 (still Strong Buy): night 1 keeps it, night 2 sells it
    d1 = _universe({"A": 4.55, "B": 4.9, "C": 4.8, "D": 4.7, "E": 4.6})
    prev = _universe({"A": 4.95, "B": 4.9})
    l2, e2 = RC.step(led, ev, d1, prev, "2026-12-02", "us", 100.0, rules, {})
    assert (e2[e2.date == "2026-12-02"].action == "SELL").sum() == 0
    l3, e3 = RC.step(l2, e2, d1, d1, "2026-12-03", "us", 100.0, rules, {})
    s3 = e3[(e3.date == "2026-12-03") & (e3.action == "SELL")]
    assert list(s3.ticker) == ["A"] and s3.iloc[0].reason.startswith("rank buffer: rank 5 > 3")
    # entry: with rank_entry=2 only B or C (ranks 1-2) can be a new BUY, never D or E
    r2 = RC.cfg({"buy": {"max_new_per_day": 10, "max_per_sector": 10, "rank_entry": 2}})
    l4, e4 = RC.step(pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS), d1, d1,
                     "2026-12-01", "us", 100.0, r2)
    assert set(e4[e4.action == "BUY"].ticker) == {"B", "C"}
    txt = " ".join(RC._rules_text(RC.cfg({"sell": {"rank_exit": 40}, "buy": {"rank_entry": 20}}))["sell"]
                   + RC._rules_text(RC.cfg({"sell": {"rank_exit": 40}, "buy": {"rank_entry": 20}}))["buy"])
    assert "rank buffer" in txt and "top 20" in txt


def test_wash_sale_blocks_rebuy_after_loss_only_in_us():
    rules = RC.cfg({"buy": {"cooldown_days": 0, "max_per_sector": 10}})
    led, ev = _open_all(["A"], rules)                                       # bought at 10
    loss = _frame({"A": {"quant_rating": "Strong Sell", "quant_score": 1.2, "price": 8.0}})
    l2, e2 = RC.step(led, ev, loss, loss, "2026-12-02", "us", 100.0, rules, {})
    sell = e2[e2.action == "SELL"].iloc[0]
    assert "no re-buy until 2027-01-02" in sell.reason                      # 30 days + 1
    back = _frame({"A": {"price": 8.5}})
    cand = []
    l3, e3 = RC.step(l2, e2, back, back, "2026-12-20", "us", 100.0, rules, {}, candidates_out=cand)
    assert "A" not in set(l3[l3.closed.isna()].ticker)                       # blocked inside 30 days
    assert any(c["ticker"] == "A" and c["waiting_for"].startswith("wash-sale window until 2027-01-02") for c in cand)
    l4, e4 = RC.step(l2, e2, back, back, "2027-01-02", "us", 100.0, rules, {})
    assert "A" in set(l4[l4.closed.isna()].ticker)                           # clear on day 31
    # India: no wash-sale rule
    li, ei = _open_all(["A"], rules)
    li["market"] = "in"
    l5, e5 = RC.step(li, ei, loss, loss, "2026-12-02", "in", 100.0, rules, {})
    assert "wash-sale" not in e5[e5.action == "SELL"].iloc[0].reason
    l6, _ = RC.step(l5, e5, back, back, "2026-12-20", "in", 100.0, rules, {})
    assert "A" in set(l6[l6.closed.isna()].ticker)
    # a gain sale does not block
    gain = _frame({"A": {"quant_rating": "Strong Sell", "quant_score": 1.2, "price": 12.0}})
    l7, e7 = RC.step(led, ev, gain, gain, "2026-12-02", "us", 100.0, rules, {})
    assert "wash-sale" not in e7[e7.action == "SELL"].iloc[0].reason
    assert RC.wash_sale_window(l7, "2026-12-10", "us", rules["buy"]) == {}


def test_wash_sale_share_classes_and_no_add_at_loss():
    b = RC.cfg()["buy"]
    led = pd.DataFrame([{**{k: np.nan for k in RC.LEDGER_COLS}, "ticker": "GOOGL", "open_price": 100.0,
                         "close_price": 90.0, "closed": "2026-12-01", "opened": "2026-11-01"}])
    w = RC.wash_sale_window(led, "2026-12-15", "us", b)
    assert set(w) == {"GOOG", "GOOGL"} and w["GOOG"]["via"] == "GOOGL" and w["GOOG"]["clear_on"] == "2027-01-01"
    rules = RC.cfg({"buy": {"max_open": 1, "wash_sale_no_add_at_loss": True}})
    l0, e0 = _open_all(["A"], rules)
    down = _frame({"A": {"price": 9.0}})
    _, e1 = RC.step(l0, e0, down, down, "2026-12-02", "us", 100.0, rules, {})
    assert (e1[e1.date == "2026-12-02"].action == "BUY").sum() == 0           # no "buy more" of a loser
    _, e2 = RC.step(l0, e0, down, down, "2026-12-02", "us", 100.0, RC.cfg({"buy": {"max_open": 1}}), {})
    assert e2[e2.date == "2026-12-02"].iloc[0].pick == "repeat"               # default: repeat allowed


# ---------------------------------------------------------------------------
# NEW v2.12: 50 / 200-day support, resistance and moving averages
# ---------------------------------------------------------------------------
def _ohlc(close):
    idx = pd.bdate_range("2025-01-01", periods=len(close))
    c = pd.Series(close, index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.002, "Low": c * 0.998, "Close": c})


def test_pivots_and_zones():
    from quantrating import levels as LV
    c = [10, 11, 12, 13, 14, 15, 14, 13, 12, 11, 10, 11, 12, 13, 14, 15.1, 14, 13, 12, 11, 10]
    d = _ohlc(c)
    ph, pl = LV.pivots(d["High"], d["Low"], k=5)
    assert [round(p, 2) for _, p in ph] == [15.03, 15.13] and len(pl) == 1 and round(pl[0][1], 2) == 9.98
    z = LV.zones(ph + pl, tol=0.015)
    top = max(z, key=lambda x: x["level"])
    assert top["touches"] == 2 and abs(top["level"] - 15.08) < 0.01      # two highs merged into one zone


def test_support_resistance_windows():
    from quantrating import levels as LV
    wave = [100 + 8 * np.sin(i / 6) for i in range(260)]                  # swings between ~92 and ~108
    d = _ohlc(wave[:-1] + [101.0])
    r = LV.support_resistance(d, 200)
    assert r["support"]["level"] < 101 < r["resistance"]["level"]
    assert r["support"]["kind"] == "zone" and r["support"]["touches"] >= 2 and 91 < r["support"]["level"] < 93
    assert 107 < r["resistance"]["level"] < 109 and r["resistance"]["dist"] > 0
    up = _ohlc(list(np.linspace(50, 100, 120)))                           # straight up: new highs
    u = LV.support_resistance(up, 50)
    assert u["resistance"] is None and u["support"]["kind"] in ("low", "zone")
    assert LV.support_resistance(_ohlc([1, 2, 3]), 50) is None


def test_moving_averages_and_cross():
    from quantrating import levels as LV
    c = pd.Series(list(np.linspace(100, 60, 200)) + list(np.linspace(60, 120, 120)),
                  index=pd.bdate_range("2025-01-01", periods=320))
    m = LV.moving_averages(c)
    assert abs(m["sma50"] - c.tail(50).mean()) < 1e-9 and m["px_vs_sma200"] > 0
    assert m["cross"]["kind"] == "golden" and m["cross"]["since"] > "2025-10-01"
    p = LV.to_payload(LV.levels(_ohlc(list(c))))
    assert set(p["sr"]) == {"50", "200"} and p["ma"]["sma200"] and p["cross"]["kind"] == "golden"


def test_levels_rows_in_key_stats():
    from quantrating import charts as CHR
    d = _ohlc([100 + 8 * np.sin(i / 6) for i in range(260)])
    rows, payload = CHR.levels_section(d, "$")
    labels = [r[0] for r in rows]
    for lab in ("50-day support", "50-day resistance", "200-day support", "200-day resistance",
                "50-day average", "200-day average", "50 / 200-day trend"):
        assert lab in labels
    assert payload["sr"]["200"]["s"]["v"] < payload["sr"]["200"]["r"]["v"]
