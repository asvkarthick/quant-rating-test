"""NEW (v2.4): volatility metrics for stocks and ETFs.

Two groups:
  close_vol_metrics(close, bench)  - from (adjusted) daily closes; computed by the nightly job
      hv_20d, hv_60d, vol_1y (= hv over 252 days), downside_dev_1y, max_dd_1y, beta_1y,
      hv20_pct (today's 20-day vol as a percentile of its own rolling history), vol_regime
  ohlc_vol_metrics(daily)          - from daily Open/High/Low/Close; computed by `charts`
      parkinson_20d, garman_klass_20d, atr_14d, atr_pct_14d, hv20 percentile over 5 years,
      rolling 20-day volatility series for the website sparkline
Plus expected_move() and an optional, US-only implied_vol_30d() from the option chain.

All volatilities are annualised standard deviations of daily log returns (x sqrt(252)).
"""
import math

import numpy as np
import pandas as pd

TD = 252
ANN = math.sqrt(TD)
# percentile of today's 20-day volatility within the stock's own history -> regime
REGIMES = [(20, "Calm"), (70, "Normal"), (90, "Elevated"), (101, "Extreme")]


def regime(pct):
    if pct is None or (isinstance(pct, float) and math.isnan(pct)):
        return ""
    for cut, name in REGIMES:
        if pct < cut:
            return name
    return "Extreme"


def _log_returns(close):
    close = close.dropna()
    close = close[close > 0]
    return np.log(close).diff().dropna()


def hv(returns, n):
    """Annualised volatility of the last n daily log returns (NaN if not enough data)."""
    r = returns.iloc[-n:]
    return float(r.std() * ANN) if len(r) >= max(10, int(n * 0.8)) else float("nan")


def rolling_hv(returns, n=20):
    return returns.rolling(n).std() * ANN


def percentile_of_last(series, min_obs=120):
    """Percentile (0..100) of the last value within the series' own history."""
    s = series.dropna()
    if len(s) < min_obs:
        return float("nan")
    return float((s.iloc[:-1] < s.iloc[-1]).mean() * 100)


def max_drawdown(close, n=TD):
    s = close.dropna().iloc[-n:]
    if len(s) < 20:
        return float("nan")
    return float((s / s.cummax() - 1).min())


def downside_deviation(returns, n=TD):
    r = returns.iloc[-n:]
    if len(r) < 20:
        return float("nan")
    return float(math.sqrt((np.minimum(r, 0) ** 2).mean()) * ANN)


def beta(returns, bench_returns, n=TD):
    """Beta vs. the benchmark over the last n common days."""
    if bench_returns is None or len(bench_returns) == 0:
        return float("nan")
    j = pd.concat([returns, bench_returns], axis=1, join="inner").dropna().iloc[-n:]
    if len(j) < 60 or j.iloc[:, 1].var() == 0:
        return float("nan")
    return float(j.iloc[:, 0].cov(j.iloc[:, 1]) / j.iloc[:, 1].var())


def close_vol_metrics(close, bench=None):
    """Volatility metrics from daily closes (the nightly job's 2-year adjusted prices)."""
    r = _log_returns(close)
    br = _log_returns(bench) if bench is not None and len(bench) else None
    pct = percentile_of_last(rolling_hv(r, 20))
    return {
        "hv_20d": hv(r, 20), "hv_60d": hv(r, 60), "vol_1y": hv(r, TD),
        "downside_dev_1y": downside_deviation(r), "max_dd_1y": max_drawdown(close),
        "beta_1y": beta(r, br), "hv20_pct": pct, "vol_regime": regime(pct),
    }


def ohlc_vol_metrics(daily):
    """Range-based volatility from daily OHLC (not dividend-adjusted is fine: ratios only)."""
    d = daily.dropna(subset=["Close"])
    out = {"parkinson_20d": float("nan"), "garman_klass_20d": float("nan"),
           "atr_14d": float("nan"), "atr_pct_14d": float("nan"), "hv20_pct_5y": float("nan"),
           "hv20_series": None}
    if len(d) < 30 or not {"High", "Low", "Open"} <= set(d.columns):
        return out
    h, l, o, c = d["High"], d["Low"], d["Open"], d["Close"]
    ok = (h > 0) & (l > 0) & (o > 0) & (c > 0) & (h >= l)
    hl = np.log(h[ok] / l[ok])
    co = np.log(c[ok] / o[ok])
    last20 = hl.iloc[-20:]
    if len(last20) >= 15:
        out["parkinson_20d"] = float(math.sqrt((last20 ** 2).mean() / (4 * math.log(2)) * TD))
        gk = (0.5 * hl ** 2 - (2 * math.log(2) - 1) * co ** 2).iloc[-20:].mean()
        out["garman_klass_20d"] = float(math.sqrt(max(gk, 0) * TD))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(span=14, adjust=False).mean()
    out["atr_14d"] = float(atr.iloc[-1])
    out["atr_pct_14d"] = float(atr.iloc[-1] / c.iloc[-1])
    roll = rolling_hv(_log_returns(c), 20)
    out["hv20_pct_5y"] = percentile_of_last(roll)
    # weekly-sampled rolling 20d vol for the last year (website sparkline)
    last = roll.dropna().iloc[-TD:]
    if len(last) > 10:
        wk = last.iloc[::5]
        if wk.index[-1] != last.index[-1]:
            wk = pd.concat([wk, last.iloc[-1:]])
        out["hv20_series"] = {"d": [pd.Timestamp(i).strftime("%Y-%m-%d") for i in wk.index],
                              "v": [round(float(x), 4) for x in wk.values]}
    return out


def expected_move(price, sigma, days):
    """1-standard-deviation price move over `days` trading days."""
    if price is None or sigma is None or any(map(lambda x: isinstance(x, float) and math.isnan(x), (price, sigma))):
        return float("nan")
    return float(price * sigma * math.sqrt(days / TD))


def implied_vol_30d(ticker):
    """US only (optional, `charts --iv`): average at-the-money IV of the expiry nearest 30 days."""
    import yfinance as yf
    t = yf.Ticker(ticker)
    exps = t.options
    if not exps:
        return float("nan")
    today = pd.Timestamp.today().normalize()
    exp = min(exps, key=lambda e: abs((pd.Timestamp(e) - today).days - 30))
    ch = t.option_chain(exp)
    px = float(t.fast_info["last_price"])

    def atm(df):
        df = df[(df["impliedVolatility"] > 0.01) & (df["impliedVolatility"] < 5)]
        if df.empty:
            return float("nan")
        return float(df.iloc[(df["strike"] - px).abs().argsort()[:2]]["impliedVolatility"].mean())

    vals = [v for v in (atm(ch.calls), atm(ch.puts)) if not math.isnan(v)]
    return float(sum(vals) / len(vals)) if vals else float("nan")
