"""NEW v2.6: walk-through of the buy / sell signal rules on a hand-made 7-night scenario.

No network and no files: it calls quantrating.recommend.step() night by night and prints
what happens to each made-up stock. Run:  python examples/signals_demo.py
"""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from quantrating import recommend as RC  # noqa: E402

DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]
BENCH = [5000, 5020, 5010, 5050, 5040, 5075, 5060]
# ticker: (sector, momentum grade, regime, [rating per night], [price per night], [days to earnings per night])
S = {
    "AAA": ("Industrials", "A", "Normal", ["Strong Buy", "Strong Buy", "Strong Buy", "Buy", "Hold", "Sell", "Sell"],
            [100, 102, 104, 103, 99, 95, 94], [60] * 7),
    "BBB": ("Health Care", "B+", "Normal", ["Strong Buy", "Buy", "Strong Buy", "Strong Buy", "Strong Buy", "Strong Buy", "Strong Buy"],
            [50, 50.5, 51, 52, 53, 52.5, 54], [40] * 7),
    "CCC": ("Energy", "C", "Normal", ["Strong Buy"] * 7, [80] * 7, [50] * 7),
    "DDD": ("Utilities", "B", "Normal", ["Strong Buy"] * 7, [70, 70, 71, 72, 74, 73, 75], [4, 3, 2, 1, 0, -1, -2]),
    "EEE": ("Information Technology", "A+", "Extreme", ["Strong Buy"] * 7, [300, 310, 290, 320, 305, 330, 315], [30] * 7),
    "FFF": ("Financials", "A-", "Normal", ["Strong Buy", "Strong Buy", "Hold", "Strong Sell", "Strong Buy", "Strong Buy", "Strong Buy"],
            [40, 41, 39, 36, 37, 38, 39], [45] * 7),
}
SCORE = {"Strong Buy": 4.7, "Buy": 4.0, "Hold": 3.0, "Sell": 2.1, "Strong Sell": 1.3}


def night(i):
    rows = {}
    for t, (sec, mg, reg, rat, px, dte) in S.items():
        rows[t] = {"name": f"{t} Corp", "sector": sec, "quant_rating": rat[i], "quant_score": SCORE[rat[i]],
                   "momentum_grade": mg, "momentum": 80, "vol_regime": reg, "vol_sector_pct": 40,
                   "vol_1y": 0.3, "days_to_earnings": dte[i], "price": px[i]}
    return pd.DataFrame.from_dict(rows, orient="index")


def run(verbose=True):
    led, ev = pd.DataFrame(columns=RC.LEDGER_COLS), pd.DataFrame(columns=RC.EVENT_COLS)
    prev = None
    for i, d in enumerate(DAYS):
        today = night(i)
        streaks = {t: 1 for t, r in today["quant_rating"].items() if r in ("Sell", "Strong Sell")}
        led, ev = RC.step(led, ev, today, prev, d, "us", BENCH[i], RC.cfg(), streaks)
        if verbose:
            t = ev[ev["date"] == d]
            print(f"\n{d}  ratings: " + ", ".join(f"{k} {v}" for k, v in today["quant_rating"].items()))
            for _, e in t.iterrows():
                extra = "" if e.action == "BUY" else f"  (return {e['return'] * 100:+.1f}%, S&P {e['bench_return'] * 100:+.1f}%)"
                print(f"   {e.action:<6} {e.ticker}  {e.reason}{extra}")
            if not len(t):
                print("   no signals")
        prev = today
    return led, ev


if __name__ == "__main__":
    led, ev = run()
    print(RC.report("us", led, ev, day=DAYS[-1], show=("open", "closed", "summary")))
    print("\nWhy the others never got a BUY:")
    last = night(len(DAYS) - 1)
    for t in ("CCC", "EEE"):
        print(f"   {t}: " + ", ".join(RC.buy_check(last.loc[t].to_dict(), "Strong Buy", RC.cfg())[1]))
    print("   DDD: earnings within 5 days until the report on 2026-12-07, then bought on 12-08")
    print("   FFF: Strong Buy again from 12-07, but sold on 12-04, so the 10-day cool-down blocks a re-buy")
