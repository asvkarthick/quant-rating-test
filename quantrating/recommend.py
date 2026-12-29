"""NEW v2.6: buy / sell recommendation signals on top of the quant ratings.

Each night, after the ratings are written, `update()`:

1. re-opens the ledger as it was *before* today (so running twice on the same date gives the
   same result, e.g. the daily run and the India-only run),
2. applies the SELL rules to every open recommendation
   (rating Sell / Strong Sell -> SELL; not rated -> SELL; optional volatility stop),
3. flags REVIEW for open recommendations rated Hold or in an Extreme volatility regime,
4. applies the BUY rules to all other stocks, ranks the candidates by conviction and opens
   the best ones within the limits (new per night, open in total, per sector, cool-down),
5. writes outputs/<m>/recommendations.csv (one row per recommendation) and
   outputs/<m>/signals.csv (one row per BUY / SELL / REVIEW event).

These are model signals for an educational project, not investment advice.
"""
import json
import math
import os
from datetime import datetime

import numpy as np
import pandas as pd

from . import config as C
from .data import fnum, log
from .scoring import grade_rank

LEDGER_COLS = ["signal_id", "ticker", "market", "name", "sector", "status",
               "opened", "open_price", "open_score", "open_rating", "open_reason", "open_bench",
               "last_date", "last_price", "last_score", "last_rating", "last_bench",
               "days_held", "open_return", "bench_return", "excess_return",
               "max_price", "drawdown", "review_reason",
               "closed", "close_price", "close_rating", "close_reason"]
EVENT_COLS = ["date", "action", "ticker", "name", "sector", "price", "quant_score",
              "quant_rating", "reason", "signal_id", "return", "bench_return"]
TEXT_COLS = ["signal_id", "ticker", "market", "name", "sector", "status", "opened", "open_rating", "open_reason",
             "last_date", "last_rating", "review_reason", "closed", "close_rating", "close_reason"]
DISCLAIMER = "Model output for an educational project - not investment advice."


def cfg(overrides=None):
    """Rules from config.RECOMMEND, with optional nested overrides."""
    c = json.loads(json.dumps(C.RECOMMEND))
    for k, v in (overrides or {}).items():
        if isinstance(v, dict):
            c[k].update(v)
        else:
            c[k] = v
    return c


def _f(v):
    return fnum(v)


def _nan(v):
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and v == "")


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
def buy_check(row, prev_rating, rules):
    """(passes, reasons_failed, reason_text) for one stock. Missing optional data never blocks."""
    b = rules["buy"]
    fails = []
    rating = row.get("quant_rating")
    if rating not in b["ratings"]:
        fails.append(f"rating {rating}")
    score = _f(row.get("quant_score"))
    if b.get("min_score") is not None and not (score >= b["min_score"]):
        fails.append(f"score {score:.2f}")
    mg = row.get("momentum_grade")
    if b.get("min_momentum") and (not isinstance(mg, str) or grade_rank(mg) < grade_rank(b["min_momentum"])):
        fails.append(f"momentum {mg}")
    rg = row.get("revisions_grade")
    if b.get("min_revisions") and (not isinstance(rg, str) or grade_rank(rg) < grade_rank(b["min_revisions"])):
        fails.append(f"revisions {rg}")
    reg = row.get("vol_regime")
    if isinstance(reg, str) and reg in (b.get("exclude_regimes") or []):
        fails.append(f"volatility {reg}")
    vsp = _f(row.get("vol_sector_pct"))
    if b.get("max_vol_sector_pct") is not None and not math.isnan(vsp) and vsp > b["max_vol_sector_pct"]:
        fails.append(f"vol {vsp:.0f}th pct of sector")
    v1 = _f(row.get("vol_1y"))
    if b.get("max_vol_1y") is not None and not math.isnan(v1) and v1 > b["max_vol_1y"]:
        fails.append(f"vol 1y {v1:.0%}")
    dte = _f(row.get("days_to_earnings"))
    if b.get("earnings_blackout_days") and not math.isnan(dte) and 0 <= dte <= b["earnings_blackout_days"]:
        fails.append(f"earnings in {int(dte)}d")
    if b.get("confirm_days", 1) >= 2 and prev_rating not in b["ratings"]:
        fails.append("not confirmed (yesterday " + (prev_rating if isinstance(prev_rating, str) else "n/a") + ")")
    price = _f(row.get("price"))
    if math.isnan(price) or price <= 0:
        fails.append("no price")
    parts = [f"{rating} {score:.2f}" + (" 2 nights" if b.get("confirm_days", 1) >= 2 else ""),
             f"momentum {mg}"]
    if not math.isnan(v1):
        parts.append(f"vol {v1:.0%}" + ("" if math.isnan(vsp) else f" ({vsp:.0f}th pct)")
                     + (f" {reg}" if isinstance(reg, str) and reg else ""))
    if not math.isnan(dte) and dte >= 0:
        parts.append(f"earnings in {int(dte)}d")
    return not fails, fails, " · ".join(parts)


def conviction(row, rules):
    w = rules["rank"]
    s = _f(row.get("quant_score"))
    m = _f(row.get("momentum"))
    v = _f(row.get("vol_sector_pct"))
    return (w["score"] * s + w["momentum"] * (0 if math.isnan(m) else m / 100)
            - w["vol_penalty"] * (0.5 if math.isnan(v) else v / 100))


def sell_check(pos, row, rules, sell_streak):
    """('SELL', reason) / ('REVIEW', reason) / ('KEEP', '') for an open recommendation."""
    s = rules["sell"]
    if row is None:
        return "SELL", "not rated any more"
    rating = row.get("quant_rating")
    if rating in ("Not Rated", None) or (isinstance(rating, float) and math.isnan(rating)):
        return "SELL", "not rated any more"
    if rating in s["ratings"]:
        need = int((s.get("confirm_days") or {}).get(rating, 1))
        if sell_streak >= need:
            return "SELL", f"rating {rating}" + (f" {sell_streak} nights" if need > 1 else "")
    k = s.get("vol_stop_k")
    if k:
        price, mx = _f(row.get("price")), _f(pos.get("max_price"))
        vol = _f(row.get("vol_1y"))
        days = max(1, int(_f(pos.get("days_held")) or 1))
        if not any(math.isnan(x) for x in (price, mx, vol)) and mx > 0:
            limit = -k * vol * math.sqrt(days / 252)
            if price / mx - 1 < limit:
                return "SELL", f"volatility stop ({price / mx - 1:+.1%} from high, limit {limit:+.1%})"
    why = []
    if rating in (s.get("review_ratings") or []):
        why.append(f"rating {rating}")
    if rating in s["ratings"]:
        why.append(f"rating {rating} (waiting for confirmation)")
    reg = row.get("vol_regime")
    if isinstance(reg, str) and reg in (s.get("review_regimes") or []):
        why.append(f"volatility {reg}")
    if why:
        return "REVIEW", " · ".join(why)
    return "KEEP", ""


# ---------------------------------------------------------------------------
# Ledger I/O
# ---------------------------------------------------------------------------
def paths(market, out_root):
    d = os.path.join(out_root, market)
    return os.path.join(d, "recommendations.csv"), os.path.join(d, "signals.csv")


def load_ledger(market, out_root):
    lp, ep = paths(market, out_root)
    led = pd.read_csv(lp, dtype={"signal_id": str}) if os.path.exists(lp) else pd.DataFrame(columns=LEDGER_COLS)
    ev = pd.read_csv(ep) if os.path.exists(ep) else pd.DataFrame(columns=EVENT_COLS)
    for c in LEDGER_COLS:
        if c not in led.columns:
            led[c] = np.nan
    for c in TEXT_COLS:                    # an all-empty CSV column comes back as float
        led[c] = led[c].astype(object).where(led[c].notna(), np.nan)
    for c in EVENT_COLS:
        if c not in ev.columns:
            ev[c] = np.nan
    return led[LEDGER_COLS], ev[EVENT_COLS]


def rewind(led, ev, day):
    """Ledger and events as they were before `day` (idempotent re-runs)."""
    led = led.copy()
    led = led[~(led["opened"].astype(str) >= day)]
    reopen = led["closed"].notna() & (led["closed"].astype(str) >= day)
    for c in ("closed", "close_price", "close_rating", "close_reason"):
        led[c] = led[c].astype(object)
        led.loc[reopen, c] = np.nan
    led.loc[reopen, "status"] = "open"
    ev = ev[~(ev["date"].astype(str) >= day)].copy()
    return led.reset_index(drop=True), ev


# ---------------------------------------------------------------------------
# One night
# ---------------------------------------------------------------------------
def step(led, ev, today, prev, day, market, bench_close=float("nan"), rules=None, sell_streaks=None):
    """Process one date. today/prev: rating frames indexed by ticker (prev may be None)."""
    rules = rules or cfg()
    b = rules["buy"]
    led, ev = rewind(led, ev, day)
    events = []
    sell_streaks = sell_streaks or {}
    prev_r = prev["quant_rating"] if prev is not None and "quant_rating" in prev.columns else pd.Series(dtype=object)

    # 1) open recommendations: SELL / REVIEW / KEEP
    for i in led.index[led["closed"].isna()]:
        pos = led.loc[i]
        t = pos["ticker"]
        row = today.loc[t].to_dict() if t in today.index else None
        price = _f(row.get("price")) if row else float("nan")
        if row is not None and not math.isnan(price):
            led.at[i, "last_date"] = day
            led.at[i, "last_price"] = price
            led.at[i, "last_score"] = row.get("quant_score")
            led.at[i, "last_rating"] = row.get("quant_rating")
            mx = _f(pos["max_price"])
            led.at[i, "max_price"] = price if math.isnan(mx) else max(mx, price)
            led.at[i, "drawdown"] = price / led.at[i, "max_price"] - 1
        if not math.isnan(bench_close):
            led.at[i, "last_bench"] = bench_close
        led.at[i, "days_held"] = (pd.Timestamp(day) - pd.Timestamp(pos["opened"])).days
        _returns(led, i)
        action, why = sell_check(led.loc[i].to_dict(), row, rules, sell_streaks.get(t, 1))
        if action == "SELL":
            led.at[i, "status"] = "closed"
            led.at[i, "closed"] = day
            led.at[i, "close_price"] = led.at[i, "last_price"]
            led.at[i, "close_rating"] = row.get("quant_rating") if row else "Not Rated"
            led.at[i, "close_reason"] = why
            led.at[i, "review_reason"] = np.nan
            events.append(_event(day, "SELL", led.loc[i], row, why))
        elif action == "REVIEW":
            was = led.at[i, "status"]
            led.at[i, "status"] = "review"
            led.at[i, "review_reason"] = why
            if was != "review":
                events.append(_event(day, "REVIEW", led.loc[i], row, why))
        else:
            led.at[i, "status"] = "open"
            led.at[i, "review_reason"] = np.nan

    # 2) candidates
    open_t = set(led.loc[led["closed"].isna(), "ticker"])
    recent = led[led["closed"].notna()].copy()
    cool = set()
    if len(recent) and b.get("cooldown_days"):
        age = (pd.Timestamp(day) - pd.to_datetime(recent["closed"])).dt.days
        cool = set(recent.loc[age < b["cooldown_days"], "ticker"])
    cands = []
    for t, r in today.iterrows():
        if t in open_t or t in cool:
            continue
        rd = r.to_dict()
        ok, _, reason = buy_check(rd, prev_r.get(t), rules)
        if ok:
            cands.append((conviction(rd, rules), t, rd, reason))
    cands.sort(key=lambda x: (-x[0], x[1]))
    n_open = len(open_t)
    per_sector = led.loc[led["closed"].isna(), "sector"].value_counts().to_dict()
    new = 0
    for conv, t, rd, reason in cands:
        if new >= b["max_new_per_day"] or n_open >= b["max_open"]:
            break
        sec = rd.get("sector") or ""
        if per_sector.get(sec, 0) >= b["max_per_sector"]:
            continue
        price = _f(rd.get("price"))
        sid = f"{t}-{day}"
        row = {c: np.nan for c in LEDGER_COLS}
        row.update({"signal_id": sid, "ticker": t, "market": market, "name": rd.get("name", t), "sector": sec,
                    "status": "open", "opened": day, "open_price": price, "open_score": rd.get("quant_score"),
                    "open_rating": rd.get("quant_rating"), "open_reason": f"{reason} · conviction {conv:.2f}",
                    "open_bench": bench_close, "last_date": day, "last_price": price,
                    "last_score": rd.get("quant_score"), "last_rating": rd.get("quant_rating"),
                    "last_bench": bench_close, "days_held": 0, "open_return": 0.0,
                    "bench_return": 0.0 if not math.isnan(bench_close) else np.nan,
                    "excess_return": 0.0 if not math.isnan(bench_close) else np.nan, "max_price": price,
                    "drawdown": 0.0})
        led = pd.concat([led, pd.DataFrame([row])[LEDGER_COLS]], ignore_index=True)
        events.append(_event(day, "BUY", led.iloc[-1], rd, row["open_reason"]))
        per_sector[sec] = per_sector.get(sec, 0) + 1
        n_open += 1
        new += 1
    if events:
        ev = pd.concat([ev, pd.DataFrame(events)[EVENT_COLS]], ignore_index=True)
    return led, ev


def _returns(led, i):
    op, lp = _f(led.at[i, "open_price"]), _f(led.at[i, "last_price"])
    ob, lb = _f(led.at[i, "open_bench"]), _f(led.at[i, "last_bench"])
    r = lp / op - 1 if op and not math.isnan(op) and not math.isnan(lp) else float("nan")
    br = lb / ob - 1 if ob and not math.isnan(ob) and not math.isnan(lb) else float("nan")
    led.at[i, "open_return"] = r
    led.at[i, "bench_return"] = br
    led.at[i, "excess_return"] = r - br if not (math.isnan(r) or math.isnan(br)) else np.nan


def _event(day, action, pos, row, reason):
    row = row or {}
    return {"date": day, "action": action, "ticker": pos["ticker"], "name": pos["name"], "sector": pos["sector"],
            "price": _f(row.get("price")) if row else pos.get("last_price"),
            "quant_score": row.get("quant_score"), "quant_rating": row.get("quant_rating", "Not Rated"),
            "reason": reason, "signal_id": pos["signal_id"],
            "return": pos.get("open_return") if action != "BUY" else np.nan,
            "bench_return": pos.get("bench_return") if action != "BUY" else np.nan}


def _sell_streaks(market, day, today, rules, history_root):
    """Consecutive nights, up to and including today, each stock has been rated in the sell set."""
    sells = set(rules["sell"]["ratings"])
    need = max([int(v) for v in (rules["sell"].get("confirm_days") or {}).values()] + [1])
    out = {t: 1 for t, r in today["quant_rating"].items() if r in sells}
    if need <= 1 or not out:
        return out
    hd = os.path.join(history_root, market)
    dates = sorted(f[:-4] for f in os.listdir(hd) if f.endswith(".csv") and f[:-4] < day) if os.path.isdir(hd) else []
    alive = set(out)
    for d in reversed(dates[-(need - 1):]):
        h = pd.read_csv(os.path.join(hd, d + ".csv"), index_col=0)["quant_rating"]
        for t in list(alive):
            if h.get(t) in sells:
                out[t] += 1
            else:
                alive.discard(t)
    return out


def latest_processed(led, ev):
    """Latest date the ledger has processed (None if empty)."""
    ds = [str(x) for x in list(led["last_date"].dropna()) + list(ev["date"].dropna())]
    return max(ds) if ds else None


def previous_ratings(market, day, history_root):
    hd = os.path.join(history_root, market)
    if not os.path.isdir(hd):
        return None, None
    dates = sorted(f[:-4] for f in os.listdir(hd) if f.endswith(".csv") and f[:-4] < day)
    if not dates:
        return None, None
    return pd.read_csv(os.path.join(hd, dates[-1] + ".csv"), index_col=0), dates[-1]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------
def update(market, out_root, history_root, day=None, bench_close=None, rules=None, write=True, today=None):
    """Run the signal step for one market on its latest ratings (called by run_nightly)."""
    rules = rules or cfg()
    od = os.path.join(out_root, market)
    meta = json.load(open(os.path.join(od, "meta.json"))) if os.path.exists(os.path.join(od, "meta.json")) else {}
    day = day or meta.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    if bench_close is None:
        bench_close = _f(meta.get("bench_close"))
    if today is None:
        today = pd.read_csv(os.path.join(od, "latest_ratings.csv"), index_col=0)
    prev, prev_day = previous_ratings(market, day, history_root)
    led, ev = load_ledger(market, out_root)
    done = latest_processed(led, ev)                          # NEW v2.6.1: never rewind into the past
    if done and day < done:
        log(f"[{market}] signals: ratings dated {day} are older than the ledger ({done}); ledger left unchanged")
        return led, ev
    streaks = _sell_streaks(market, day, today, rules, history_root)
    led, ev = step(led, ev, today, prev, day, market, bench_close, rules, streaks)
    if write:
        lp, ep = paths(market, out_root)
        led.to_csv(lp, index=False)
        ev.to_csv(ep, index=False)
    t = ev[ev["date"] == day]
    log(f"[{market}] signals {day}: {int((t.action == 'BUY').sum())} buy, {int((t.action == 'SELL').sum())} sell, "
        f"{int((t.action == 'REVIEW').sum())} review · open {int(led['closed'].isna().sum())}"
        + ("" if prev_day else " (no earlier history: buys need 2 nights)"))
    return led, ev


def replay(market, history_root, since=None, until=None, rules=None, bench=None):
    """Rebuild a ledger from history/<m>/*.csv alone (for comparing rules; nothing is written)."""
    rules = rules or cfg()
    hd = os.path.join(history_root, market)
    dates = sorted(f[:-4] for f in os.listdir(hd) if f.endswith(".csv"))
    dates = [d for d in dates if (not since or d >= since) and (not until or d <= until)]
    led = pd.DataFrame(columns=LEDGER_COLS)
    ev = pd.DataFrame(columns=EVENT_COLS)
    prev = None
    streak = {}
    for d in dates:
        today = pd.read_csv(os.path.join(hd, d + ".csv"), index_col=0)
        streak = {t: streak.get(t, 0) + 1 for t, r in today["quant_rating"].items() if r in rules["sell"]["ratings"]}
        bc = _f((bench or {}).get(d))
        led, ev = step(led, ev, today, prev, d, market, bc, rules, streak)
        prev = today
    return led, ev


def summary(led):
    c = led[led["closed"].notna()]
    o = led[led["closed"].isna()]
    r = pd.to_numeric(c["open_return"], errors="coerce").dropna()
    ex = pd.to_numeric(c["excess_return"], errors="coerce").dropna()
    orr = pd.to_numeric(o["open_return"], errors="coerce").dropna()
    return {"open": int(len(o)), "review": int((o["status"] == "review").sum()), "closed": int(len(c)),
            "wins": int((r > 0).sum()), "win_rate": float((r > 0).mean()) if len(r) else float("nan"),
            "avg_return": float(r.mean()) if len(r) else float("nan"),
            "median_return": float(r.median()) if len(r) else float("nan"),
            "avg_excess": float(ex.mean()) if len(ex) else float("nan"),
            "avg_days": float(pd.to_numeric(c["days_held"], errors="coerce").mean()) if len(c) else float("nan"),
            "open_avg_return": float(orr.mean()) if len(orr) else float("nan")}


# ---------------------------------------------------------------------------
# Text report (CLI)
# ---------------------------------------------------------------------------
def _pct(v, nd=1):
    v = _f(v)
    return "–" if math.isnan(v) else f"{v * 100:+.{nd}f}%"


def _px(v, cur):
    v = _f(v)
    return "–" if math.isnan(v) else ("₹" if cur == "INR" else "$") + f"{v:,.2f}"


def report(market, led, ev, day=None, show=("today", "open", "summary"), cur="USD"):
    name = C.MARKETS[market]["name"]
    bname = C.MARKETS[market].get("benchmark_name", C.MARKETS[market]["benchmark"])
    if not day:
        lds = led["last_date"].dropna().astype(str)
        day = max(list(lds) + ([str(ev["date"].max())] if len(ev) else [])) if (len(lds) or len(ev)) else ""
    L = [f"\n=== Signals · {name} · {day} ===", DISCLAIMER]
    if "today" in show:
        t = ev[ev["date"].astype(str) == day]
        if not len(t):
            L.append("No new signals tonight.")
        for _, e in t.sort_values("action").iterrows():
            if e.action == "BUY":
                L.append(f"NEW BUY  {e.ticker:<12} {e.quant_rating} {_f(e.quant_score):.2f} @ {_px(e.price, cur)}  · {e.reason}")
            else:
                pos = led[led["signal_id"] == e.signal_id]
                op = pos["open_price"].iloc[0] if len(pos) else float("nan")
                od = pos["opened"].iloc[0] if len(pos) else "?"
                L.append(f"{e.action:<8} {e.ticker:<12} {e.quant_rating} · {e.reason} · bought {od} @ {_px(op, cur)} "
                         f"→ {_px(e.price, cur)} ({_pct(e['return'])}, {bname} {_pct(e.bench_return)})")
    if "open" in show:
        o = led[led["closed"].isna()]
        L.append(f"\nOpen recommendations ({len(o)}):")
        if len(o):
            o = o.sort_values("opened")
            for _, p in o.iterrows():
                flag = f"  REVIEW: {p.review_reason}" if p.status == "review" else ""
                L.append(f"  {p.ticker:<12} since {p.opened} @ {_px(p.open_price, cur):>10} → {_px(p.last_price, cur):>10} "
                         f"{_pct(p.open_return):>7} (excess vs {bname} {_pct(p.excess_return)})  now {p.last_rating}{flag}")
    if "closed" in show:
        c = led[led["closed"].notna()].sort_values("closed")
        L.append(f"\nClosed recommendations ({len(c)}):")
        for _, p in c.iterrows():
            L.append(f"  {p.ticker:<12} {p.opened} → {p.closed} ({int(_f(p.days_held))}d) {_pct(p.open_return):>7} "
                     f"(excess {_pct(p.excess_return)})  {p.close_reason}")
    if "summary" in show:
        s = summary(led)
        wr = "–" if math.isnan(s["win_rate"]) else f"{s['win_rate']:.0%}"
        L.append(f"\nOpen {s['open']} (review {s['review']}) · closed {s['closed']} · win rate {wr} · "
                 f"avg closed return {_pct(s['avg_return'])} (excess vs {bname} {_pct(s['avg_excess'])}) · "
                 f"avg open return {_pct(s['open_avg_return'])}")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# Website payload
# ---------------------------------------------------------------------------
def _clean(v, nd=4):
    v = _f(v)
    return None if math.isnan(v) else round(v, nd)


def site_payload(market, out_root, days=90):
    led, ev = load_ledger(market, out_root)
    if not len(led) and not len(ev):
        return None
    meta_p = os.path.join(out_root, market, "meta.json")
    as_of = json.load(open(meta_p)).get("as_of") if os.path.exists(meta_p) else None

    def pos(p):
        return {"id": p["signal_id"], "t": p["ticker"], "n": p["name"], "s": p["sector"], "st": p["status"],
                "od": p["opened"], "op": _clean(p["open_price"]), "os": _clean(p["open_score"], 2),
                "or": p["open_rating"], "why": p["open_reason"] if isinstance(p["open_reason"], str) else "",
                "ld": p["last_date"], "lp": _clean(p["last_price"]), "lr": p["last_rating"],
                "ret": _clean(p["open_return"]), "br": _clean(p["bench_return"]), "ex": _clean(p["excess_return"]),
                "dh": _clean(p["days_held"], 0), "rv": p["review_reason"] if isinstance(p["review_reason"], str) else "",
                "cd": p["closed"] if isinstance(p["closed"], str) else None, "cp": _clean(p["close_price"]),
                "cr": p["close_reason"] if isinstance(p["close_reason"], str) else ""}
    cut = (pd.Timestamp(as_of or datetime.now()) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    evs = ev[ev["date"].astype(str) >= cut].sort_values(["date", "action"], ascending=[False, True])
    s = summary(led)
    return {"asof": as_of, "disclaimer": DISCLAIMER,
            "rules": _rules_text(cfg()),
            "open": [pos(p) for _, p in led[led["closed"].isna()].sort_values("opened", ascending=False).iterrows()],
            "closed": [pos(p) for _, p in led[led["closed"].notna()].sort_values("closed", ascending=False).iterrows()],
            "events": [{"d": e.date, "a": e.action, "t": e.ticker, "n": e["name"], "p": _clean(e.price),
                        "sc": _clean(e.quant_score, 2), "r": e.quant_rating, "why": e.reason,
                        "ret": _clean(e["return"]), "br": _clean(e.bench_return)} for _, e in evs.iterrows()],
            "sum": {k: (_clean(v) if isinstance(v, float) else v) for k, v in s.items()}}


def _rules_text(rules):
    b, s = rules["buy"], rules["sell"]
    buy = [f"rating {' / '.join(b['ratings'])}" + (f" (score ≥ {b['min_score']})" if b.get("min_score") else "")
           + (f" for {b['confirm_days']} nights in a row" if b.get("confirm_days", 1) > 1 else "")]
    if b.get("min_momentum"):
        buy.append(f"momentum grade ≥ {b['min_momentum']}")
    if b.get("min_revisions"):
        buy.append(f"revisions grade ≥ {b['min_revisions']}")
    if b.get("exclude_regimes"):
        buy.append("volatility regime not " + " / ".join(b["exclude_regimes"]))
    if b.get("max_vol_sector_pct") is not None:
        buy.append(f"1-year volatility ≤ {b['max_vol_sector_pct']}th percentile of its sector")
    if b.get("max_vol_1y") is not None:
        buy.append(f"1-year volatility ≤ {b['max_vol_1y']:.0%}")
    if b.get("earnings_blackout_days"):
        buy.append(f"no earnings report in the next {b['earnings_blackout_days']} days")
    buy.append(f"at most {b['max_new_per_day']} new per night, {b['max_open']} open, {b['max_per_sector']} per sector; "
               f"no re-buy within {b['cooldown_days']} days of a sell")
    sell = [f"rating {' / '.join(s['ratings'])}", "no longer rated"]
    if s.get("vol_stop_k"):
        sell.append(f"price more than {s['vol_stop_k']}σ below its high since entry")
    review = []
    if s.get("review_ratings"):
        review.append("rating " + " / ".join(s["review_ratings"]))
    if s.get("review_regimes"):
        review.append("volatility regime " + " / ".join(s["review_regimes"]))
    return {"buy": buy, "sell": sell, "review": review}
