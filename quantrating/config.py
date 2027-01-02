"""Model configuration: factors, weights, grade cut-offs, markets and sector maps."""
import os

PKG_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG_DIR)
CACHE_DIR = os.environ.get("QR_CACHE_DIR", os.path.join(ROOT, ".cache"))
TD = 252

# ---------------------------------------------------------------------------
# Factors: metric -> +1 (higher is better) / -1 (lower is better)
# ---------------------------------------------------------------------------
FACTORS = {
    "value": {
        "pe_fwd": -1, "pe_ttm": -1, "peg": -1, "ev_ebitda": -1,
        "ev_sales": -1, "ps_ttm": -1, "pb": -1, "p_fcf": -1,
    },
    "growth": {
        "rev_growth_yoy": +1, "eps_growth_yoy": +1, "rev_growth_fwd": +1,
        "eps_growth_fwd": +1, "rev_cagr_3y": +1, "ebitda_growth_yoy": +1,
    },
    "profitability": {
        "gross_margin": +1, "ebitda_margin": +1, "op_margin": +1,
        "net_margin": +1, "roe": +1, "roa": +1, "fcf_margin": +1,
    },
    "momentum": {
        "ret_1m": +1, "ret_3m": +1, "ret_6m": +1, "ret_9m": +1,
        "ret_12m": +1, "ret_12m_ex1m": +1, "px_vs_sma50": +1, "px_vs_sma200": +1,
    },
    "revisions": {
        "eps_up_down_30d": +1, "eps_chg_fy1_90d": +1, "eps_chg_fy2_90d": +1,
        "eps_chg_q1_30d": +1, "rev_chg_fy1": +1,
    },
}
FACTOR_NAMES = list(FACTORS)
ALL_METRICS = [m for ms in FACTORS.values() for m in ms]
# Multiples where a value <= 0 means losses (worst), not "cheap".
NEG_IS_WORST = {"pe_fwd", "pe_ttm", "peg", "ev_ebitda", "p_fcf"}

WEIGHTS = {"value": 0.15, "growth": 0.15, "profitability": 0.20,
           "momentum": 0.25, "revisions": 0.25}

# Percentile of a metric = SECTOR_WEIGHT * sector percentile
#                        + (1 - SECTOR_WEIGHT) * whole-market percentile
SECTOR_WEIGHT = 0.75
MIN_SECTOR_SIZE = 8          # smaller sector groups lean on the market percentile
# NEW v2.8 (S6): industry peers. pct = w_ind*industry + (1-w_ind)*(sector/market blend),
# w_ind = n / (n + INDUSTRY_K), n = industry members with data. None = off (v2.7 behaviour).
INDUSTRY_K = 20                # k: an industry with 20 stocks gets half the weight
MIN_METRIC_SHARE = 0.4       # a factor needs >= 40% of its metrics
MIN_FACTORS = 3              # a stock needs >= 3 graded factors to be rated
RISK_PENALTY = 4.0           # composite points for the most volatile stock in its sector
SIZE_TILT = 2.0              # composite points for the largest stock in the market
SCORE_K = 0.78               # quant score = 3 + 2 * tanh(SCORE_K * z(composite))
                             # -> z >= 1.25 (top ~10%) is Strong Buy, |z| < 0.33 is Hold

GRADE_CUTS = [(97, "A+"), (90, "A"), (83, "A-"), (75, "B+"), (65, "B"),
              (55, "B-"), (45, "C+"), (35, "C"), (25, "C-"), (15, "D+"),
              (8, "D"), (3, "D-"), (0, "F")]
GRADE_ORDER = [g for _, g in GRADE_CUTS][::-1]          # F .. A+
# Seeking Alpha's published "weakest link" rule -> capped at Hold.
CAP_RULES = {"growth": "D+", "momentum": "D+", "revisions": "D+",
             "value": "D-", "profitability": "D-"}
HOLD_CAP = 3.49
# NEW v2.8 (S2): hysteresis. A stock keeps last night's rating while its score stays within
# this margin outside that band; caps and Not Rated always apply at once. 0 = off.
RATING_HYSTERESIS = 0.10
RATING_BANDS = [(4.5, "Strong Buy"), (3.5, "Buy"), (2.5, "Hold"),
                (1.5, "Sell"), (0.0, "Strong Sell")]
RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"]

# ---------------------------------------------------------------------------
# Markets
# ---------------------------------------------------------------------------
MARKETS = {
    "us": {
        "name": "United States", "benchmark": "SPY", "benchmark_name": "S&P 500 (SPY)",
        "universe": os.path.join(ROOT, "universes", "us_sp500.csv"),
        # NEW: the US universe is the union of several index lists; each stock is
        # tagged with the indices it belongs to (e.g. "SP500;NDX100").
        "universes": {
            "SP500": os.path.join(ROOT, "universes", "us_sp500.csv"),
            "NDX100": os.path.join(ROOT, "universes", "us_ndx100.csv"),
        },
        "etf_universe": os.path.join(ROOT, "universes", "us_etfs.csv"),     # NEW
        "currency": "USD", "require_analysts": True,
        "universe_url": "https://raw.githubusercontent.com/datasets/"
                        "s-and-p-500-companies/main/data/constituents.csv",
        "index_urls": {                                                     # NEW
            "NDX100": "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies",
        },
    },
    "in": {
        "name": "India (NSE)", "benchmark": "^NSEI", "benchmark_name": "Nifty 50",
        "universe": os.path.join(ROOT, "universes", "in_nifty.csv"),
        "universes": {"NIFTY": os.path.join(ROOT, "universes", "in_nifty.csv")},   # NEW
        "etf_universe": os.path.join(ROOT, "universes", "in_etfs.csv"),           # NEW
        "currency": "INR", "require_analysts": False,
        "universe_url": "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    },
}

# Canonical 11 sectors (GICS names). Yahoo sector keys and NSE industries map here.
SECTORS = ["Communication Services", "Consumer Discretionary", "Consumer Staples",
           "Energy", "Financials", "Health Care", "Industrials",
           "Information Technology", "Materials", "Real Estate", "Utilities"]
YAHOO_SECTOR_MAP = {
    "technology": "Information Technology",
    "communication-services": "Communication Services",
    "consumer-cyclical": "Consumer Discretionary",
    "consumer-defensive": "Consumer Staples",
    "financial-services": "Financials",
    "healthcare": "Health Care",
    "industrials": "Industrials",
    "basic-materials": "Materials",
    "real-estate": "Real Estate",
    "utilities": "Utilities",
    "energy": "Energy",
}
NSE_INDUSTRY_MAP = {
    "Financial Services": "Financials",
    "Information Technology": "Information Technology",
    "Fast Moving Consumer Goods": "Consumer Staples",
    "Healthcare": "Health Care",
    "Automobile and Auto Components": "Consumer Discretionary",
    "Capital Goods": "Industrials",
    "Oil Gas & Consumable Fuels": "Energy",
    "Power": "Utilities",
    "Metals & Mining": "Materials",
    "Chemicals": "Materials",
    "Construction": "Industrials",
    "Construction Materials": "Materials",
    "Consumer Durables": "Consumer Discretionary",
    "Consumer Services": "Consumer Discretionary",
    "Realty": "Real Estate",
    "Telecommunication": "Communication Services",
    "Media Entertainment & Publication": "Communication Services",
    "Textiles": "Consumer Discretionary",
    "Services": "Industrials",
    "Diversified": "Industrials",
    "Forest Materials": "Materials",
}

INFO_KEYS = [
    "shortName", "longName", "quoteType", "sector", "sectorKey", "industry",
    "marketCap", "currentPrice", "currency", "forwardPE", "trailingPE", "pegRatio",
    "trailingPegRatio", "enterpriseToEbitda", "enterpriseToRevenue",
    "priceToSalesTrailing12Months", "priceToBook", "freeCashflow",
    "operatingCashflow", "totalRevenue", "ebitda", "revenueGrowth", "earningsGrowth",
    "earningsQuarterlyGrowth", "grossMargins", "ebitdaMargins", "operatingMargins",
    "profitMargins", "returnOnEquity", "returnOnAssets", "beta",
    "numberOfAnalystOpinions", "recommendationMean", "dividendYield",
    # NEW v2.2: fields for the key-statistics table on the website
    "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "dividendRate", "trailingAnnualDividendRate",
    "exDividendDate", "payoutRatio", "fiveYearAvgDividendYield", "lastDividendValue",
    "lastDividendDate", "trailingEps", "forwardEps", "averageVolume", "sharesOutstanding",
    "targetMeanPrice", "targetHighPrice", "targetLowPrice", "recommendationKey",
    "earningsTimestamp", "earningsTimestampStart", "regularMarketPreviousClose", "exchange",
    "earningsTimestampEnd", "isEarningsDateEstimate", "earningsCallTimestampStart",   # NEW v2.5
]
# NEW v2.2: bump when INFO_KEYS / ETF_INFO_KEYS change, so cached files are re-downloaded.
CACHE_SCHEMA = 2


# NEW: friendly names for index tags shown on the website and in the CLI.
INDEX_NAMES = {"SP500": "S&P 500", "NDX100": "Nasdaq-100 (QQQ)", "NIFTY": "Nifty",
               "CUSTOM": "Custom list"}

# ---------------------------------------------------------------------------
# NEW: ETF model.  ETFs are graded against the other ETFs of the same market.
# metric -> +1 (higher is better) / -1 (lower is better)
# ---------------------------------------------------------------------------
ETF_FACTORS = {
    "momentum": {"ret_1m": +1, "ret_3m": +1, "ret_6m": +1, "ret_12m": +1,
                 "px_vs_sma50": +1, "px_vs_sma200": +1},
    "expenses": {"expense_ratio": -1},
    "dividends": {"div_yield": +1},
    "risk": {"vol_1y": -1, "max_dd_1y": +1, "beta_3y": -1},   # max_dd is negative: higher = smaller loss
    "liquidity": {"log_aum": +1, "log_dollar_volume": +1},
    "holdings": {"holdings_score": +1},
}
ETF_FACTOR_NAMES = list(ETF_FACTORS)
ETF_METRICS = [m for ms in ETF_FACTORS.values() for m in ms]
ETF_WEIGHTS = {"momentum": 0.25, "holdings": 0.25, "risk": 0.15, "expenses": 0.15,
               "liquidity": 0.10, "dividends": 0.10}
ETF_MIN_FACTORS = 3
ETF_MIN_HOLDINGS_COVERAGE = 0.30   # need >= 30% of the fund's weight rated to grade "holdings"
ETF_INFO_KEYS = ["shortName", "longName", "quoteType", "category", "fundFamily", "totalAssets",
                 "netExpenseRatio", "annualReportExpenseRatio", "yield", "dividendYield",
                 "trailingAnnualDividendYield", "beta3Year", "averageVolume", "currency",
                 # NEW v2.2: key statistics
                 "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "fundInceptionDate", "navPrice",
                 "trailingAnnualDividendRate", "exchange", "legalType"]


def market_of(ticker):
    t = ticker.upper()
    return "in" if t.endswith(".NS") or t.endswith(".BO") else "us"


def normalize_ticker(ticker, market=None):
    t = ticker.strip().upper()
    if t.endswith(".NS") or t.endswith(".BO"):
        return t
    if market == "in":
        return t + ".NS"
    return t.replace(".", "-")           # BRK.B -> BRK-B (Yahoo style)

# ---------------------------------------------------------------------------
# NEW v2.6: buy / sell recommendation rules (see quantrating/recommend.py).
# Model signals for an educational project - not investment advice.
# ---------------------------------------------------------------------------
RECOMMEND = {
    "buy": {
        "ratings": ["Strong Buy"],        # add "Buy" to widen the net
        "min_score": 4.5,
        "min_momentum": "B-",             # momentum grade at least
        "min_revisions": None,            # e.g. "C+"
        "exclude_regimes": ["Extreme"],   # 20-day volatility regime (v2.4)
        "max_vol_sector_pct": 80,         # 1-year volatility percentile within the sector
        "max_vol_1y": None,               # e.g. 0.60 for an absolute cap
        "earnings_blackout_days": 5,      # skip if a report is due within N days (v2.5)
        "confirm_days": 2,                # rating held N nights in a row
        "max_new_per_day": 1,             # CHANGED v2.7: one BUY per night (was 5)
        "daily_pick": True,               # NEW v2.7: always issue one BUY of the day (see "pick_tiers")
        "max_open": 20,
        "max_per_sector": 4,
        "cooldown_days": 10,              # no re-buy within N days of a sell
        # NEW v2.10: BUY days. None = a BUY every night (today). [4] = Fridays only (Mon=0 ... Fri=4).
        # A missed BUY day (holiday) is caught up on the next session. SELLs are still checked nightly.
        "weekdays": None,
        # NEW v2.11: rank buffer, entry side. None = no rank limit. 20 = a new BUY must rank in the
        # top 20 by quant score among all rated names tonight (on top of the rating filters).
        "rank_entry": None,
        # NEW v2.11: wash sale (US tax rule: a loss is disallowed if substantially identical stock is
        # bought within 30 days before or after the loss sale). After a SELL at a loss, no new BUY of
        # that stock (or its other share class) for wash_sale_days calendar days. 0 = off.
        "wash_sale_days": 30,
        "wash_sale_markets": ["us"],      # India has no wash-sale rule
        "wash_sale_groups": [["GOOG", "GOOGL"], ["BRK-A", "BRK-B"], ["FOX", "FOXA"], ["NWS", "NWSA"]],
        "wash_sale_no_add_at_loss": False,   # True: no repeat BUY (= "add more") of a holding below its entry price
    },
    "sell": {
        "ratings": ["Sell", "Strong Sell"],
        "confirm_days": {"Sell": 2, "Strong Sell": 1},   # CHANGED v2.7: plain Sell must hold 2 nights (was 1)
        "not_rated_nights": 2,            # NEW v2.7: missing data must last 2 nights before a SELL
        "review_ratings": ["Hold"],       # keep, but flag REVIEW
        "review_regimes": ["Extreme"],
        "vol_stop_k": None,               # e.g. 2.5: sell if price < high since entry by 2.5 sigma
        "max_per_day": 1,                 # NEW v2.7: one SELL per night; extra sells wait (worst first)
        # NEW v2.9.2: swap. When the list is full and the best waiting stock scores at least
        # `swap_margin` more than the weakest holding (held >= swap_min_days), SELL the weakest and
        # BUY the waiting stock the same night. Still one BUY and at most max_per_day SELLs a night.
        "swap_margin": None,              # e.g. 0.75; None = off (the v2.7-v2.9.1 behaviour)
        "swap_min_days": 28,              # calendar days a holding is kept before it can be swapped out
        "swap_candidates": 5,             # look at the N best waiting stocks
        # NEW v2.11: rank buffer, exit side. None = off. 40 = SELL a holding whose score rank has been
        # worse than 40 for rank_exit_nights nights in a row. Enter high (rank_entry), leave only when it
        # has clearly dropped: winners stay, faded stocks go, and turnover stays low.
        "rank_exit": None,
        "rank_exit_nights": 2,            # 1 or 2 (tonight and the previous night)
    },
    # NEW v2.7: the BUY of the day. Tier by tier, the best NEW stock with room in the list is bought;
    # if none, the best stock ALREADY in the list that passes the same tier is bought again (repeat).
    # "full" = the buy rules above; the next tiers relax them only when nothing passes.
    "pick_tiers": [
        ["full", {}],
        ["relaxed", {"ratings": ["Strong Buy", "Buy"], "min_score": 3.5, "confirm_days": 1,
                     "min_momentum": "C", "max_vol_sector_pct": 90}],
        ["fallback", {"ratings": ["Strong Buy", "Buy"], "min_score": 3.5, "confirm_days": 1,
                      "min_momentum": None, "exclude_regimes": [], "max_vol_sector_pct": None,
                      "earnings_blackout_days": None}],
    ],
    "rank": {"score": 1.0, "momentum": 0.5, "vol_penalty": 0.5},
}


# ---------------------------------------------------------------------------
# NEW v2.8 (S1): research harness - does the score predict forward returns?
# ---------------------------------------------------------------------------
RESEARCH = {
    "horizons": [1, 5, 21, 63, 126],    # trading days (business days) after the rating date
    "slack_days": 4,                    # accept a later history file up to N calendar days late
    "quantiles": 5,
    "min_stocks": 20,                   # skip dates with fewer stocks
}

# NEW v2.12: 50-day and 200-day support / resistance (display only, see levels.py)
LEVELS = {"windows": [50, 200], "pivot_k": 5, "cluster_pct": 0.015}

# NEW v2.8: Bollinger bands (display only): N-day moving average +/- K standard deviations
BOLLINGER = {"n": 20, "k": 2.0, "squeeze_pct": 10, "lookback": 126}


# ---------------------------------------------------------------------------
# NEW v2.9: 5-year backtest (python -m quantrating backtest)
# ---------------------------------------------------------------------------
# The live model uses some data that has no history (forward P/E, consensus growth, analyst
# revisions). The backtest keeps the same factors, weights, percentiles, caps, hysteresis and
# signal rules, and swaps those metrics for point-in-time equivalents built from filings:
BT_FACTORS = {
    "value": {"pe_ttm": -1, "peg": -1, "ev_ebitda": -1, "ev_sales": -1, "ps_ttm": -1, "pb": -1, "p_fcf": -1},
    "growth": {"rev_growth_yoy": +1, "eps_growth_yoy": +1, "rev_cagr_3y": +1, "ebitda_growth_yoy": +1},
    "profitability": {"gross_margin": +1, "ebitda_margin": +1, "op_margin": +1, "net_margin": +1,
                      "roe": +1, "roa": +1, "fcf_margin": +1},
    "momentum": {"ret_1m": +1, "ret_3m": +1, "ret_6m": +1, "ret_9m": +1, "ret_12m": +1,
                 "ret_12m_ex1m": +1, "px_vs_sma50": +1, "px_vs_sma200": +1},
    # proxy for analyst revisions: how reported earnings / revenue moved in the last 90 days,
    # plus EPS surprises (Yahoo earnings calendar) when available
    "revisions": {"ni_chg_90d": +1, "rev_chg_90d": +1, "eps_surprise_last": +1,
                  "eps_surprise_avg4": +1, "beat_count_4q": +1},
}
BACKTEST = {
    "years": 5,
    "freq": "weekly",            # weekly (last session of each week) | daily | monthly
    "lookback_years": 2.2,       # price history before the start (12-month momentum, 2-year vol percentile)
    "cost_bps": 10,              # trading cost per buy and per sell, in basis points
    "top_n": 20,                 # "top 20 by score" basket
    "top_costs": True,           # NEW v2.9.2: charge cost_bps on the top-N basket's weekly turnover
    "horizons": [21, 63, 126, 252],
    "sec_user_agent": "",        # or set the SEC_USER_AGENT environment variable ("Name email")
    "lag_q": {"us": 45, "in": 60},   # yfinance statements: days after quarter end assumed public
    "lag_a": {"us": 75, "in": 90},   # ... after fiscal year end
    "surprises": True,           # EPS surprise history from Yahoo (one request per stock, cached)
    "max_age_days": 7,           # reuse cached downloads this long
}
