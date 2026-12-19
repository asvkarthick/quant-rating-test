# Quant Rating Engine – US + India

Seeking Alpha-style quant ratings built with **yfinance**:

- **US:** every S&P 500 stock.
- **India:** Nifty stocks on the NSE.

Each stock is graded **A+ to F** on Value, Growth, Profitability, Momentum and EPS Revisions. Each grade blends **75% sector + 25% whole market**. The grades are combined into a **1–5 Quant Score**, and the result is one of Strong Buy, Buy, Hold, Sell or Strong Sell. A "weakest-link" cap applies: one very weak grade holds a stock at Hold.

A GitHub Actions workflow rates both markets every weekday night and publishes a static website on **GitHub Pages**.

> This is an educational project, not investment advice.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -v                                      # 18 tests, no network needed

# rate stocks (US tickers, or NSE tickers with .NS)
python -m quantrating rate AAPL MSFT NVDA
python -m quantrating rate RELIANCE.NS TCS.NS HDFCBANK.NS
python -m quantrating rate AAPL MSFT NVDA INTC ORCL GOOGL META AMZN TSLA JPM XOM JNJ PFE KO \
       --compare data/sa_quant_ratings_2026-12-11.csv
# -> outputs/rate/report.html, ratings_us.csv, ratings_in.csv, sa_comparison.csv

# whole markets + website
python -m quantrating nightly --market us in
python -m quantrating site --out site
python -m http.server -d site 8000                       # http://localhost:8000
```

With no network, add `--offline` to `rate` or `nightly` to use synthetic data. A demo site built that way is in `examples/demo-site/index.html`. Delete `history/` and `outputs/` before a real run so demo data is never published.

## Commands

| Command | Purpose |
|---|---|
| `python -m quantrating rate T1 T2 … [--scope sector\|market] [--compare CSV] [--offline]` | Rate tickers. A `.NS` or `.BO` suffix means India. |
| `python -m quantrating nightly --market us in [--max-age 3] [--offline]` | Rate whole universes and append to `history/` |
| `python -m quantrating site --out site [--days 365]` | Build the static website |
| `python -m quantrating universe --market us\|in [--source index\|yahoo]` | Refresh the S&P 500 or Nifty 500 list, or build a broad list from Yahoo industries |

Tuning constants (weights, sector/market blend, grade cut-offs, cap rules) are at the top of `quantrating/config.py`.

Data comes from Yahoo Finance through the unofficial yfinance library, for personal and educational use. Not affiliated with Yahoo or Seeking Alpha.
