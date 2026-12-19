"""Demo only: create ~6 months of SYNTHETIC rating history so the website's
rating-history panel has something to show without waiting for real nightly runs.

    python -m quantrating nightly --offline --as-of 2026-12-11
    python examples/make_demo_history.py --days 130          # writes history/<key>/<date>.csv
    python -m quantrating site --out site

Never run this in your real repo before committing: it would mix fake dates into history/.
"""
import argparse
import os
import sys
import zlib

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quantrating import config as C            # noqa: E402
from quantrating.engine import HISTORY_ROOT     # noqa: E402
from quantrating.scoring import to_rating       # noqa: E402

GR = C.GRADE_ORDER                              # F .. A+


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=130, help="business days to create before the latest file")
    a = ap.parse_args()
    for key in ("us", "in", "us_etf", "in_etf"):
        d = os.path.join(HISTORY_ROOT, key)
        files = sorted(f for f in os.listdir(d) if f.endswith(".csv")) if os.path.isdir(d) else []
        if not files:
            continue
        last = pd.read_csv(os.path.join(d, files[-1]), index_col=0)
        end = pd.Timestamp(files[0][:-4])
        dates = pd.bdate_range(end=end - pd.Timedelta(days=1), periods=a.days)
        gcols = [c for c in last.columns if c.endswith("_grade")]
        state = last.copy()
        frames = {}
        for dt in reversed(dates):                         # walk backwards from the oldest real file
            for t in state.index:
                r = np.random.default_rng(zlib.crc32(f"{t}{dt.date()}".encode()))
                s = state.at[t, "quant_score"]
                if pd.notna(s):
                    s = float(np.clip(s + r.normal(0, 0.06) + (3 - s) * 0.01, 1, 5))
                    state.at[t, "quant_score"] = round(s, 2)
                    state.at[t, "quant_rating"] = to_rating(s)
                for g in gcols:
                    if r.random() < 0.04 and state.at[t, g] in GR:
                        i = GR.index(state.at[t, g]) + int(r.choice([-1, 1]))
                        state.at[t, g] = GR[max(0, min(len(GR) - 1, i))]
            frames[dt.strftime("%Y-%m-%d")] = state.copy()
        for ds, f in frames.items():
            f.to_csv(os.path.join(d, f"{ds}.csv"))
        print(f"{key}: wrote {len(frames)} synthetic dates before {files[0][:-4]}")


if __name__ == "__main__":
    main()
