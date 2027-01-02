# Quant Rating Engine – US + India

Seeking Alpha-style quant ratings built with **yfinance**:

- **US:** every S&P 500 stock plus every Nasdaq-100 (QQQ) member, 518 stocks in total.
- **India:** Nifty stocks on the NSE.
- **ETFs:** 42 popular US ETFs (QQQ, VOO, SPY, SMH, SCHD, sector SPDRs…) and 8 Indian ETFs (NIFTYBEES, BANKBEES, MON100…).

Each stock is graded **A+ to F** on Value, Growth, Profitability, Momentum and EPS Revisions. Each grade blends **75% sector + 25% whole market**, and (v2.8) the stock's **industry** with weight n/(n+20). The grades are combined into a **1–5 Quant Score**, and the result is one of Strong Buy, Buy, Hold, Sell or Strong Sell. A "weakest-link" cap applies: one very weak grade holds a stock at Hold.

ETFs are graded on Momentum, Expenses, Dividends, Risk, Liquidity and Holdings quant. Holdings quant is the weighted Quant Score of the fund's stocks, taken from this engine's own stock ratings.

A GitHub Actions workflow rates both markets every night and publishes a static website on **GitHub Pages**. Each stock or ETF page shows:

- a **price chart** (1D · 5D · 1M · 6M · YTD · 1Y · 5Y · All)
- a **quant rating history** panel: a score chart with upgrade and downgrade markers, plus a table of the rating and grades on every date
- a **Volatility card** (v2.4): historical volatility 20d/60d/1y, Parkinson and Garman–Klass, ATR, beta, 1-year max drawdown, downside deviation, volatility rank in sector, the 20-day volatility percentile with a regime badge (Calm · Normal · Elevated · Extreme), a 12-month sparkline and the ±1σ expected move for 1 week and 1 month
- an **Earnings panel** (v2.5): next report date with a countdown, before open / after close, whether the date is confirmed or estimated, consensus EPS and revenue; a chart and table of the **last 8 quarters of estimated vs actual EPS** with the surprise, the price move after each report and how that compares with a normal day; "E" markers on the price chart
- **buy / sell signals** (v2.6): a Signals tab and a `recommend` command. A stock gets a model BUY after two nights as Strong Buy with momentum ≥ B-, volatility not Extreme or in its sector's top 20%, and no earnings within 5 days (v2.7: one BUY of the day every night: the highest-conviction new stock, or, when none qualifies or the list is full (20 open, 4 per sector), the best stock already held again; looser rule tiers are used only when nothing passes). An open BUY gets a SELL only when something is clearly wrong (v2.7: Strong Sell, Sell for 2 nights in a row, or no rating for 2 nights; at most one SELL per night, worst first, the rest wait as "SELL queued"), and a REVIEW flag at Hold or Extreme volatility. Stocks that pass every filter but wait are listed in `outputs/<m>/candidates.csv` and on the Signals tab. Every signal is tracked with its return against the index in `outputs/<m>/recommendations.csv` (model output for an educational project, not investment advice)
- **v2.8:** a **Research** tab and `research` command (does the score predict returns? rank IC, IC t-stat, quintile spreads, returns by rating, factor IC, rating stability); **stable ratings** (hysteresis: a rating changes only when the score is more than 0.10 past the band edge; the raw rating is kept in `quant_rating_raw`); a **Why this score** waterfall on every stock page and an `explain` command; **Bollinger bands** (20-day, 2σ) as a chart overlay (BB button) and in the Volatility card (%B, bandwidth, squeeze)
- **v2.9: 5-year backtest** (`backtest` command and a manual **Backtest** workflow). It replays the same model and the same BUY / SELL rules on every week of the last 5 years, using point-in-time data only: ~7 years of Yahoo prices, and SEC filings used from the day after they were filed (yfinance statements with a reporting lag otherwise). It compares the signal portfolio, the top 20 by score and every rating basket with the index (CAGR, Sharpe, drawdown, alpha, rank IC, returns by rating) and writes `backtest/<m>/report.html`, linked from the Research tab
- **v2.12: support & resistance**: 50-day and 200-day support and resistance (pivot zones), 50 / 200-day averages and golden / death cross on each stock page, with MA and S/R chart buttons. Display only. See `CHANGES_v2.12.md`
- **v2.11: rank buffer, wash sale, gold theme**: `sell.rank_exit` / `buy.rank_entry` (enter near the top of the ranking, leave only after a clear drop), a US wash-sale rule (no re-buy within 30 days of a loss sale, share classes included), a gold website theme, and decision pipeline v2 (noise floor, exit stage with swap vs rank buffer, wash-sale cost, frozen data). See `CHANGES_v2.11.md` and `docs/quant-rating-engine-v2.11-rank-buffer-wash-sale.html`
- **v2.10.1: decision pipeline** (`scripts/decide.sh`, `scripts/decision_report.py`): decides the list size, the BUY cadence, the SELL confirmation speed and the swap rule with fixed rules, in-sample and out-of-sample, and prints the `config.py` keys to change. See `CHANGES_v2.10.1.md` and `docs/quant-rating-engine-v2.10.1-decision-pipeline.html`
- **v2.10: BUY cadence** (`buy.weekdays`, `scripts/run_cadence.sh`, `scripts/cadence_report.py`): tests whether a BUY every day or a BUY on Fridays works better, on daily scoring like the live site, separating the BUY cadence from the confirmation speed, with equal-weight and 1/N-slot capital models. See `CHANGES_v2.10.md` and `docs/quant-rating-engine-v2.10-buy-cadence.html`
- **v2.9.2: experiments** (`scripts/run_experiments.sh`, `scripts/compare_experiments.py`). They test the rule changes recommended after the 5-year backtests: a bigger list, selling after 2 weeks at Hold, a **swap** rule (`sell.swap_margin`: replace the weakest holding with a clearly better waiting stock), a momentum-heavy weight set (`--weights`), and the top-N basket after costs (`--top-n`). Each runs in-sample and out-of-sample (2017–2021) and is compared with SPY, QQQ and RSP against fixed pass rules. See `CHANGES_v2.9.2.md` and `docs/quant-rating-engine-v2.9.2-experiments.html`
- a **key-statistics table**: 52-week range, market cap, P/E, EPS, dividends, analyst targets and the next earnings date, or AUM and expense ratio for ETFs

> Documentation in `docs/`: `quant-rating-engine-v2.html` (algorithm and GitHub Pages hosting), `-v2.1-nasdaq100-etfs.html`, `-v2.2-charts-stats.html`, `-v2.3-rating-history.html`, `-v2.4-volatility.html`, `-v2.5-earnings.html`, `-v2.6-signals.html`, `-v2.7-daily-buy-signals.html`, `-v2.8-research-explain-industry-bollinger.html` and `-v2.9-backtest.html` (each with code diffs).

The table on the site has a **Vol 1Y** column with a regime dot, and a volatility filter. Volatility is **information only**: the quant score is unchanged (it already uses 1-year volatility as a small risk penalty). The table also has an **Earnings** column (next report date) and an "earnings in 7 / 14 / 30 days" filter.
> This is an educational project, not investment advice.

## Decide the signal rules (v2.11)

```bash
export SEC_USER_AGENT="Your Name you@example.com"; export XDG_CACHE_HOME=/data/$USER/.cache
EXTRA_ARGS="--offline --limit 40 --years 1" IS_START=2025-12-30 SIZES="10 20" MARGINS=1.0 BUFFERS=2 \
  ENTRY="filters top" JITTER="0 1" PERIODS=is OUT=/tmp/dec JOBS=3 bash scripts/decide.sh all   # smoke test
OUT=decision-v211 JOBS=4 nohup bash scripts/decide.sh all > decide.log 2>&1 &                 # real (~2.5 h)
python scripts/decision_report.py decision-v211                                                # report again
```

## Decide the signal rules (v2.10.1)

```bash
EXTRA_ARGS="--offline --limit 40 --years 1" SIZES="10 20" MARGINS=0.75 MINDAYS=28 PERIODS=is \
  OUT=/tmp/dec JOBS=2 bash scripts/decide.sh all             # smoke test (synthetic)
JOBS=4 nohup bash scripts/decide.sh all > decide.log 2>&1 &   # the real decision (~2 h with 4 jobs)
python scripts/decision_report.py decision                   # decision/decision.html
```

## BUY cadence (v2.10)

```bash
EXTRA_ARGS="--offline --limit 40 --years 1" OUT=/tmp/cad bash scripts/run_cadence.sh   # smoke test
nohup bash scripts/run_cadence.sh > cadence.log 2>&1 &          # today's rules, 5 years, ~1 h
SET=e4 bash scripts/run_cadence.sh                              # 40 open + swap
PERIODS=oos SET="today e4" bash scripts/run_cadence.sh          # 2017-2021
python scripts/cadence_report.py cadence                        # verdict again; cadence/cadence_report.html
```

## Experiments (v2.9.2)

```bash
export SEC_USER_AGENT="Your Name you@example.com"
export XDG_CACHE_HOME=/data/$USER/.cache            # a writable cache (see v2.9.1)
EXTRA_ARGS="--offline --limit 60" ONLY="E0 E4" OUT=/tmp/smoke bash scripts/run_experiments.sh is   # smoke test
bash scripts/run_experiments.sh                     # E0–E7, in-sample + out-of-sample (~40–60 min)
DAILY=1 ONLY="E0 E4" bash scripts/run_experiments.sh is   # daily frequency, like the live site
python scripts/compare_experiments.py experiments   # table again; experiments/comparison.html
```

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -v                                      # 97 tests, no network needed

# rate stocks (US tickers, or NSE tickers with .NS)
python -m quantrating rate AAPL MSFT NVDA
python -m quantrating rate RELIANCE.NS TCS.NS HDFCBANK.NS
python -m quantrating rate --index NDX100                # every QQQ holding
python -m quantrating rate QQQ SMH VOO NIFTYBEES.NS      # ETFs
python -m quantrating rate AAPL MSFT NVDA INTC ORCL GOOGL META AMZN TSLA JPM XOM JNJ PFE KO \
       --compare data/sa_quant_ratings_2026-12-11.csv
# -> outputs/rate/report.html, ratings_us.csv, ratings_in.csv, etf_ratings_us.csv, sa_comparison.csv

# rating history (read from history/, saved by every nightly run)
python -m quantrating history AAPL MSFT --days 30        # a ticker's ratings and grades over time
python -m quantrating history QQQ --changes-only         # only dates where something changed
python -m quantrating history --market us --days 7       # every upgrade/downgrade in the last week
python -m quantrating history --market in --summary      # number of Strong Buys, Buys… per date

# whole markets + website + price charts
python -m quantrating nightly --market us in
python -m quantrating site --out site
python -m quantrating charts --out site/data/charts      # price charts + key statistics
python -m http.server -d site 8000                       # http://localhost:8000
```

With no network, add `--offline` to `rate`, `nightly` or `charts` to use synthetic data. `examples/make_demo_history.py` adds months of synthetic history for a demo; never run it in your real repo. A demo site built that way is in `examples/demo-site/index.html`. Delete `history/` and `outputs/` before a real run so demo data is never published.

## Commands

| Command | Purpose |
|---|---|
| `python -m quantrating rate T1 T2 … [--index NDX100] [--etf] [--scope sector\|market] [--compare CSV] [--offline]` | Rate stocks or ETFs. A `.NS` or `.BO` suffix means India. |
| `python -m quantrating nightly --market us in [--max-age 3] [--no-etfs] [--no-signals] [--offline]` | Rate whole universes and ETFs, append to `history/` (now with prices) and update the buy / sell signals |
| `python -m quantrating site --out site [--days 365]` | Build the static website |
| `python -m quantrating charts [--market us in] [--out site/data/charts] [--iv] [--offline]` | Price-chart data, key statistics and the Volatility card for every stock and ETF (run after `site`). `--iv` adds 30-day implied volatility from US option chains (slower: about 2 more requests per stock). Earnings data is fetched for every stock (cached 20 h in `.cache/earnings/`); `--no-earnings` skips it. |
| `python -m quantrating history [TICKER…] [--days N\|--all\|--since D] [--changes-only] [--market us\|in --summary] [--csv FILE]` | Rating history of tickers, or all rating changes of a market |
| `python -m quantrating earnings T1 T2 … [--quarters 8] [--csv FILE] [--refresh] [--offline]` | Next earnings date and the last 8 quarters of EPS estimate vs actual, surprise and price move |
| `python -m quantrating earnings --market us\|in [--days 14]` | Upcoming earnings calendar from the latest nightly results |
| `python -m quantrating recommend [--market us in] [--open\|--closed] [--csv FILE]` | Buy / sell signals: tonight's new ones, open and closed recommendations, track record |
| `python -m quantrating recommend --update [--dry-run]` · `--replay [--since D]` | Recompute tonight's signals (nightly does this) · rebuild signals from `history/` into `replay_*.csv` |
| `python -m quantrating research [--market us in] [--horizon 1 5 21] [--write] [--csv FILE]` | v2.8: does the score predict forward returns? (nightly writes `outputs/<m>/research.json`) |
| `python -m quantrating explain T1 T2 …` | v2.8: factor-by-factor breakdown of a quant score |
| `python -m quantrating backtest [--market us\|in] [--years 5] [--freq weekly\|daily\|monthly] [--rule buy.max_open=40] [--offline] [--limit N]` | v2.9: replay the model and signals on past data (set `SEC_USER_AGENT="Your Name you@example.com"` first; see `docs/quant-rating-engine-v2.9-backtest.html`) |
| `python -m quantrating universe --market us\|in [--source index\|ndx100\|yahoo]` | Refresh the S&P 500, Nasdaq-100 or Nifty 500 list, or build a broad list from Yahoo industries |

**Troubleshooting (v2.9.1):** `OperationalError('unable to open database file')` on every download means yfinance cannot write its SQLite cache (default `~/.cache/py-yfinance`). The engine now uses `.cache/yfinance` (or the temp folder) automatically; to choose the folder yourself: `export QR_YF_CACHE=/a/local/folder`.

Tuning constants (weights, sector/market blend, `INDUSTRY_K`, `RATING_HYSTERESIS`, grade cut-offs, cap rules, `RESEARCH`, `BOLLINGER`) are in `quantrating/config.py`.

Data comes from Yahoo Finance through the unofficial yfinance library, for personal and educational use. Not affiliated with Yahoo or Seeking Alpha.
