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
              "quant_rating", "reason", "signal_id", "return", "bench_return",
              "pick", "tier"]                 # NEW v2.7: BUY of the day: pick new/repeat, tier full/relaxed/fallback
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


def sell_check(pos, row, rules, sell_streak, missing_nights=99):
    """('SELL', reason) / ('REVIEW', reason) / ('KEEP', '') for an open recommendation.

    CHANGED v2.7: a SELL needs something clearly bad: Strong Sell, Sell for 2 nights in a row,
    or no rating for `not_rated_nights` nights (one missing night is only a REVIEW)."""
    s = rules["sell"]
    rating = None if row is None else row.get("quant_rating")
    if rating in ("Not Rated", None) or (isinstance(rating, float) and math.isnan(rating)):
        need = int(s.get("not_rated_nights") or 1)
        if missing_nights >= need:
            return "SELL", "not rated any more" + (f" ({need} nights)" if need > 1 else "")
        return "REVIEW", "not rated tonight (data missing; SELL if it is still missing next night)"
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


def candidates_path(market, out_root):                       # NEW v2.7
    return os.path.join(out_root, market, "candidates.csv")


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
def _sell_rank(why, row):
    """Sort key for sell candidates: worst first (NEW v2.7; rank-buffer exits after rating exits, v2.11)."""
    if why.startswith("not rated"):
        p = 0
    elif "Strong Sell" in why:
        p = 1
    elif why.startswith("rating Sell"):
        p = 2
    elif why.startswith("rank buffer"):
        p = 3
    else:
        p = 4
    score = _f((row or {}).get("quant_score"))
    return (p, 9.0 if math.isnan(score) else score)


def score_ranks(frame):
    """NEW v2.11: rank 1 = highest quant score among rated names in a frame (None if no frame)."""
    if frame is None or "quant_score" not in frame.columns:
        return {}
    sc = pd.to_numeric(frame["quant_score"], errors="coerce").dropna()
    return sc.rank(ascending=False, method="min").astype(int).to_dict()


def wash_sale_window(led, day, market, b):
    """NEW v2.11: {ticker: {"sold", "loss", "clear_on", "via"}} for stocks sold at a loss within the
    wash-sale window before `day`, including the other share classes in b["wash_sale_groups"]."""
    w = int(b.get("wash_sale_days") or 0)
    if w <= 0 or market not in (b.get("wash_sale_markets") or ["us"]) or not len(led):
        return {}
    cl = led[led["closed"].notna()]
    out = {}
    d = pd.Timestamp(day)
    groups = [set(g) for g in (b.get("wash_sale_groups") or [])]
    for _, p in cl.iterrows():
        op, cp = _f(p["open_price"]), _f(p["close_price"])
        if math.isnan(op) or math.isnan(cp) or op <= 0 or cp >= op:
            continue
        age = (d - pd.Timestamp(p["closed"])).days
        if age < 0 or age > w:
            continue
        clear = (pd.Timestamp(p["closed"]) + pd.Timedelta(days=w + 1)).strftime("%Y-%m-%d")
        t = p["ticker"]
        for name in {t}.union(*[g for g in groups if t in g]):
            cur = out.get(name)
            if cur is None or clear > cur["clear_on"]:
                out[name] = {"sold": p["closed"], "loss": cp / op - 1, "clear_on": clear, "via": t}
    return out


def step(led, ev, today, prev, day, market, bench_close=float("nan"), rules=None, sell_streaks=None,
         candidates_out=None):
    """Process one date. today/prev: rating frames indexed by ticker (prev may be None).

    CHANGED v2.7: at most `sell.max_per_day` SELLs and `buy.max_new_per_day` BUYs per night
    (defaults 1 and 1). Sells beyond the limit stay open, flagged REVIEW "SELL queued", and compete
    again the next night (worst first). With buy.daily_pick (default) there is always one BUY of the
    day: a new stock if one qualifies and fits, otherwise a repeat of the best stock already held,
    trying the rule tiers in `pick_tiers` in order."""
    rules = rules or cfg()
    b = rules["buy"]
    s_rules = rules["sell"]
    max_sell = s_rules.get("max_per_day")
    led, ev = rewind(led, ev, day)
    events = []
    sell_streaks = sell_streaks or {}
    prev_r = prev["quant_rating"] if prev is not None and "quant_rating" in prev.columns else pd.Series(dtype=object)

    rank_now, rank_prev = score_ranks(today), score_ranks(prev)      # NEW v2.11: rank buffer
    r_exit = s_rules.get("rank_exit")
    wash = wash_sale_window(led, day, market, b)                      # NEW v2.11: before tonight's sells
    wash_on = int(b.get("wash_sale_days") or 0) > 0 and market in (b.get("wash_sale_markets") or ["us"])

    def loss_note(i):
        r = _f(led.at[i, "open_return"])
        if wash_on and not math.isnan(r) and r < 0:
            clear = (pd.Timestamp(day) + pd.Timedelta(days=int(b["wash_sale_days"]) + 1)).strftime("%Y-%m-%d")
            return f" · loss sale ({r * 100:+.1f}%): no re-buy until {clear} (wash-sale window)"
        return ""

    # 1) open recommendations: update prices, then decide SELL / REVIEW / KEEP
    sells, reviews = [], []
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
        missing = 0 if row is not None else (2 if prev is not None and t not in prev.index else 1)
        if row is not None and str(row.get("quant_rating")) in ("Not Rated", "nan", "None"):   # FIX v2.10
            pr = prev_r.get(t) if t in prev_r.index else None
            missing = 2 if (prev is not None and (t not in prev.index or str(pr) in ("Not Rated", "nan", "None"))) else 1
        action, why = sell_check(led.loc[i].to_dict(), row, rules, sell_streaks.get(t, 1), missing)
        if r_exit and action != "SELL" and row is not None and t in rank_now:     # NEW v2.11: rank buffer exit
            need = int(s_rules.get("rank_exit_nights") or 1)
            rk, rp = rank_now[t], rank_prev.get(t)
            if rk > int(r_exit) and (need <= 1 or (rp is not None and rp > int(r_exit))):
                action, why = "SELL", (f"rank buffer: rank {rk} > {int(r_exit)}"
                                       + (f" ({need} nights; previous {rp})" if need > 1 else ""))
        if action == "SELL":
            sells.append((_sell_rank(why, row), str(t), i, row, why))
        elif action == "REVIEW":
            reviews.append((i, row, why))
        else:
            led.at[i, "status"] = "open"
            led.at[i, "review_reason"] = np.nan

    sells.sort(key=lambda x: (x[0], x[1]))
    n_sell_ok = len(sells) if max_sell is None else min(len(sells), int(max_sell))
    for k, (_, t, i, row, why) in enumerate(sells):
        if k < n_sell_ok:
            led.at[i, "status"] = "closed"
            led.at[i, "closed"] = day
            led.at[i, "close_price"] = led.at[i, "last_price"]
            led.at[i, "close_rating"] = row.get("quant_rating") if row else "Not Rated"
            why = why + loss_note(i)             # NEW v2.11
            led.at[i, "close_reason"] = why
            led.at[i, "review_reason"] = np.nan
            events.append(_event(day, "SELL", led.loc[i], row, why))
        else:                                   # NEW v2.7: over the daily limit -> queued
            reviews.append((i, row, f"SELL queued ({why}; limit {max_sell} sell per night)"))
    for i, row, why in reviews:
        was = led.at[i, "status"]
        old = led.at[i, "review_reason"]
        led.at[i, "status"] = "review"
        led.at[i, "review_reason"] = why
        if was != "review" or (str(why).startswith("SELL queued") and not str(old).startswith("SELL queued")):
            events.append(_event(day, "REVIEW", led.loc[i], row, why))

    # 2) buys: the BUY of the day (CHANGED v2.7)
    open_idx = {led.at[i, "ticker"]: i for i in led.index[led["closed"].isna()]}
    open_t = set(open_idx)
    recent = led[led["closed"].notna()].copy()
    cool = set()
    if len(recent) and b.get("cooldown_days"):
        age = (pd.Timestamp(day) - pd.to_datetime(recent["closed"])).dt.days
        cool = set(recent.loc[age < b["cooldown_days"], "ticker"])
    n_open = len(open_t)
    per_sector = led.loc[led["closed"].isna(), "sector"].value_counts().to_dict()

    r_entry = b.get("rank_entry")
    no_add = wash_on and b.get("wash_sale_no_add_at_loss")
    wash_wait = {}

    def ranked(tier_rules, held):
        out = []
        for t, r in today.iterrows():
            if t in cool or (t in open_t) != held:
                continue
            if not held and r_entry and rank_now.get(t, 10 ** 9) > int(r_entry):   # NEW v2.11: rank entry
                continue
            if held and no_add and _f(led.at[open_idx[t], "open_return"]) < 0:     # NEW v2.11
                continue
            rd = r.to_dict()
            ok, _, reason = buy_check(rd, prev_r.get(t), tier_rules)
            if ok and not held and t in wash:                                       # NEW v2.11: wash sale
                wash_wait[t] = (conviction(rd, tier_rules), rd, reason)
                continue
            if ok:
                out.append((conviction(rd, tier_rules), t, rd, reason))
        out.sort(key=lambda x: (-x[0], x[1]))
        return out

    def room(sec):
        return n_open < b["max_open"] and per_sector.get(sec, 0) < b["max_per_sector"]

    full_new = ranked(rules, held=False)
    buy_day = is_buy_day(day, ev, b.get("weekdays"))            # NEW v2.10

    # NEW v2.9.2: swap the weakest holding for a clearly better waiting stock
    swap_pick = None
    sw = s_rules.get("swap_margin")
    n_sold = sum(1 for e_ in events if e_["action"] == "SELL")
    if buy_day and sw is not None and full_new and (max_sell is None or n_sold < int(max_sell)):
        min_days = int(s_rules.get("swap_min_days") or 0)
        held = []
        for t in open_t:
            i = open_idx[t]
            sc = _f(today.at[t, "quant_score"]) if t in today.index else float("nan")
            if math.isnan(sc) or (pd.Timestamp(day) - pd.Timestamp(led.at[i, "opened"])).days < min_days:
                continue
            held.append((sc, str(t), i))
        held.sort()
        for c in full_new[:int(s_rules.get("swap_candidates") or 5)]:
            sec = c[2].get("sector") or ""
            if room(sec):
                break                           # a free slot: the normal BUY takes it, no swap
            cs = _f(c[2].get("quant_score"))
            out = None
            for sc, t, i in held:               # weakest first, whose removal makes room
                if (n_open - 1) < b["max_open"] and (per_sector.get(sec, 0) < b["max_per_sector"]
                                                     or (led.at[i, "sector"] or "") == sec):
                    out = (sc, t, i)
                    break
            if out is None or math.isnan(cs) or cs - out[0] < float(sw):
                continue
            sc, t, i = out
            row = today.loc[t].to_dict()
            why = f"swap: replaced by {c[1]} (score {cs:.2f} vs {sc:.2f}, margin {float(sw):.2f})" + loss_note(i)
            led.at[i, "status"] = "closed"
            led.at[i, "closed"] = day
            led.at[i, "close_price"] = led.at[i, "last_price"]
            led.at[i, "close_rating"] = row.get("quant_rating")
            led.at[i, "close_reason"] = why
            led.at[i, "review_reason"] = np.nan
            events.append(_event(day, "SELL", led.loc[i], row, why))
            open_t.discard(t)
            open_idx.pop(t, None)
            n_open -= 1
            hs = led.at[i, "sector"] or ""
            per_sector[hs] = per_sector.get(hs, 1) - 1
            cool.add(t)
            swap_pick = c
            break

    tiers = rules.get("pick_tiers") or [["full", {}]]
    if not b.get("daily_pick", True):
        tiers = [["full", {}]]
    opened, pick = [], (("new", "full", swap_pick) if swap_pick else None)
    for name, ov in ([] if (swap_pick or not buy_day) else tiers):
        tr = cfg({**{k: v for k, v in rules.items() if k != "buy"}, "buy": {**b, **ov}}) if ov else rules
        news = full_new if not ov else ranked(tr, held=False)
        for c in news:
            if room(c[2].get("sector") or ""):
                pick = ("new", name, c)
                break
        if pick or not b.get("daily_pick", True):
            break
        helds = ranked(tr, held=True)
        if helds:
            pick = ("repeat", name, helds[0])
            break

    def open_pos(c, tier):
        nonlocal led, n_open
        conv, t, rd, reason = c
        sec = rd.get("sector") or ""
        price = _f(rd.get("price"))
        row = {k: np.nan for k in LEDGER_COLS}
        why = ("" if tier == "full" else f"{tier} rules (nothing passed the full rules) · ") + f"{reason} · conviction {conv:.2f}"
        row.update({"signal_id": f"{t}-{day}", "ticker": t, "market": market, "name": rd.get("name", t), "sector": sec,
                    "status": "open", "opened": day, "open_price": price, "open_score": rd.get("quant_score"),
                    "open_rating": rd.get("quant_rating"), "open_reason": why,
                    "open_bench": bench_close, "last_date": day, "last_price": price,
                    "last_score": rd.get("quant_score"), "last_rating": rd.get("quant_rating"),
                    "last_bench": bench_close, "days_held": 0, "open_return": 0.0,
                    "bench_return": 0.0 if not math.isnan(bench_close) else np.nan,
                    "excess_return": 0.0 if not math.isnan(bench_close) else np.nan, "max_price": price,
                    "drawdown": 0.0})
        led = pd.concat([led, pd.DataFrame([row])[LEDGER_COLS]], ignore_index=True)
        e = _event(day, "BUY", led.iloc[-1], rd, why)
        e.update({"pick": "new", "tier": tier})
        events.append(e)
        per_sector[sec] = per_sector.get(sec, 0) + 1
        n_open += 1
        opened.append(t)

    if pick and pick[0] == "new":
        open_pos(pick[2], pick[1])
    elif pick:                                   # repeat: still the best stock, already in the list
        conv, t, rd, reason = pick[2]
        i = open_idx[t]
        why = (("" if pick[1] == "full" else f"{pick[1]} rules · ") + f"repeat: still the top pick, in the list since "
               f"{led.at[i, 'opened']} ({_fmt_ret(led.at[i, 'open_return'])}) · {reason} · conviction {conv:.2f}")
        e = _event(day, "BUY", led.loc[i], rd, why)
        e.update({"pick": "repeat", "tier": pick[1], "return": led.at[i, "open_return"],
                  "bench_return": led.at[i, "bench_return"]})
        events.append(e)
    # optional extra new buys (max_new_per_day > 1), full rules only
    for c in full_new:
        if not buy_day or len(opened) >= b["max_new_per_day"] or (pick and pick[0] == "repeat"):
            break
        if c[1] not in opened and room(c[2].get("sector") or ""):
            open_pos(c, "full")
    waiting = []
    for conv, t, rd, reason in full_new:
        if t in opened:
            continue
        sec = rd.get("sector") or ""
        why_wait = ("next BUY day" if not buy_day else "portfolio full" if n_open >= b["max_open"] else f"sector limit ({sec})"
                    if per_sector.get(sec, 0) >= b["max_per_sector"] else "daily limit")
        waiting.append({"ticker": t, "name": rd.get("name", t), "sector": sec, "quant_score": rd.get("quant_score"),
                        "conviction": round(conv, 3), "price": _f(rd.get("price")), "waiting_for": why_wait,
                        "reason": reason})
    for t, (conv, rd, reason) in sorted(wash_wait.items(), key=lambda x: -x[1][0]):   # NEW v2.11
        waiting.append({"ticker": t, "name": rd.get("name", t), "sector": rd.get("sector") or "",
                        "quant_score": rd.get("quant_score"), "conviction": round(conv, 3), "price": _f(rd.get("price")),
                        "waiting_for": f"wash-sale window until {wash[t]['clear_on']}"
                                       + (f" (loss sale of {wash[t]['via']})" if wash[t]["via"] != t else ""),
                        "reason": reason})
    if candidates_out is not None:              # NEW v2.7: who passed the filters but waits
        candidates_out.extend(waiting)
    if events:
        ev = pd.concat([ev, pd.DataFrame(events)[EVENT_COLS]], ignore_index=True)
    return led, ev


def is_buy_day(day, ev, weekdays):
    """NEW v2.10: may tonight issue a BUY? Always when weekdays is empty. Otherwise on those weekdays,
    and also when there has been no BUY for 7 or more days (first night, or a holiday on the BUY day)."""
    if not weekdays:
        return True
    d = pd.Timestamp(day)
    if d.weekday() in {int(x) for x in weekdays}:
        return True
    if ev is None or not len(ev):
        return True
    past = pd.to_datetime(ev.loc[ev["action"] == "BUY", "date"], errors="coerce").dropna()
    past = past[past < d]
    return (not len(past)) or (d - past.max()).days >= 7


WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _fmt_ret(v):
    v = _f(v)
    return "–" if math.isnan(v) else f"{v * 100:+.1f}%"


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
            "bench_return": pos.get("bench_return") if action != "BUY" else np.nan,
            "pick": np.nan, "tier": np.nan}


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
    waiting = []
    led, ev = step(led, ev, today, prev, day, market, bench_close, rules, streaks, candidates_out=waiting)
    if write:
        lp, ep = paths(market, out_root)
        led.to_csv(lp, index=False)
        ev.to_csv(ep, index=False)
        cols = ["ticker", "name", "sector", "quant_score", "conviction", "price", "waiting_for", "reason"]
        pd.DataFrame(waiting, columns=cols).assign(date=day).to_csv(candidates_path(market, out_root), index=False)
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


def report(market, led, ev, day=None, show=("today", "open", "summary"), cur="USD", candidates=None):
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
                tag = "BUY again" if e.get("pick") == "repeat" else "NEW BUY "
                L.append(f"{tag} {e.ticker:<12} {e.quant_rating} {_f(e.quant_score):.2f} @ {_px(e.price, cur)}  · {e.reason}")
            else:
                pos = led[led["signal_id"] == e.signal_id]
                op = pos["open_price"].iloc[0] if len(pos) else float("nan")
                od = pos["opened"].iloc[0] if len(pos) else "?"
                L.append(f"{e.action:<8} {e.ticker:<12} {e.quant_rating} · {e.reason} · bought {od} @ {_px(op, cur)} "
                         f"→ {_px(e.price, cur)} ({_pct(e['return'])}, {bname} {_pct(e.bench_return)})")
    if "today" in show and candidates is not None and len(candidates):
        L.append(f"\nAlso passed every buy filter, not bought tonight ({len(candidates)}):")
        for _, c in candidates.head(8).iterrows():
            L.append(f"  {c.ticker:<12} score {_f(c.quant_score):.2f} · conviction {_f(c.conviction):.2f} · waiting: {c.waiting_for}")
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
            "buy_days": [WEEKDAY_NAMES[int(x)] for x in (cfg()["buy"].get("weekdays") or [])],   # NEW v2.10
            "open": [pos(p) for _, p in led[led["closed"].isna()].sort_values("opened", ascending=False).iterrows()],
            "closed": [pos(p) for _, p in led[led["closed"].notna()].sort_values("closed", ascending=False).iterrows()],
            "events": [{"d": e.date, "a": e.action, "t": e.ticker, "n": e["name"], "p": _clean(e.price),
                        "sc": _clean(e.quant_score, 2), "r": e.quant_rating, "why": e.reason,
                        "ret": _clean(e["return"]), "br": _clean(e.bench_return),
                        "pk": e.pick if isinstance(e.pick, str) else None,
                        "tr": e.tier if isinstance(e.tier, str) else None} for _, e in evs.iterrows()],
            "sum": {k: (_clean(v) if isinstance(v, float) else v) for k, v in s.items()},
            "next": _next_in_line(market, out_root),                         # NEW v2.7
            "wash_sale": _wash_payload(led, as_of, market)}                  # NEW v2.11


def _wash_payload(led, as_of, market):
    """NEW v2.11: stocks sold at a loss that are inside the wash-sale window (no re-buy)."""
    b = cfg()["buy"]
    if not as_of or not int(b.get("wash_sale_days") or 0) or market not in (b.get("wash_sale_markets") or ["us"]):
        return {"on": False, "days": 0, "items": []}
    w = wash_sale_window(led, as_of, market, b)
    items = [{"t": t, "sold": v["sold"], "loss": _clean(v["loss"]), "clear": v["clear_on"], "via": v["via"]}
             for t, v in sorted(w.items(), key=lambda x: x[1]["clear_on"])]
    return {"on": True, "days": int(b["wash_sale_days"]), "items": items}


def _next_in_line(market, out_root, n=10):
    p = candidates_path(market, out_root)
    if not os.path.exists(p):
        return []
    c = pd.read_csv(p)
    return [{"t": r.ticker, "n": r["name"], "s": r.sector, "sc": _clean(r.quant_score, 2), "cv": _clean(r.conviction, 2),
             "p": _clean(r.price), "w": r.waiting_for} for _, r in c.head(n).iterrows()]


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
    if b.get("rank_entry"):                                       # NEW v2.11
        buy.append(f"a new BUY must rank in the top {b['rank_entry']} by quant score tonight")
    if int(b.get("wash_sale_days") or 0):                         # NEW v2.11
        buy.append(f"wash sale ({', '.join(m.upper() for m in b.get('wash_sale_markets') or ['us'])}): no new BUY of a stock "
                   f"sold at a loss in the last {b['wash_sale_days']} days (share classes count as the same stock)"
                   + ("; no repeat BUY of a holding below its entry price" if b.get("wash_sale_no_add_at_loss") else ""))
    wd = b.get("weekdays")
    if wd:                                                        # NEW v2.10
        buy.append("BUYs only on " + " / ".join(WEEKDAY_NAMES[int(x)] for x in wd)
                   + " (a holiday is caught up on the next session); SELLs are still checked every night")
    if b.get("daily_pick", True):
        buy.append(("one BUY on each BUY day:" if wd else "one BUY of the day, every night:") + " the highest-conviction new stock that passes; if the list is "
                   f"full ({b['max_open']} open, {b['max_per_sector']} per sector) or none qualifies, the best stock already "
                   "in the list is bought again (repeat)")
        rel = [n for n, ov in (rules.get("pick_tiers") or []) if ov]
        if rel:
            buy.append("if nothing passes these rules, the pick uses looser tiers: " + " → ".join(rel)
                       + " (Buy or better, score ≥ 3.5); the tier is shown with the signal")
    else:
        buy.append(f"at most {b['max_new_per_day']} new per night, {b['max_open']} open, {b['max_per_sector']} per sector")
    buy.append(f"no re-buy within {b['cooldown_days']} days of a sell")
    cd = s.get("confirm_days") or {}
    sell = [f"rating {r}" + (f" for {int(cd.get(r, 1))} nights in a row" if int(cd.get(r, 1)) > 1 else " (first night)")
            for r in s["ratings"]]
    nr = int(s.get("not_rated_nights") or 1)
    sell.append("no longer rated" + (f" for {nr} nights in a row" if nr > 1 else ""))
    sell.append("nothing else triggers a SELL: a Hold rating or a volatile market only flags REVIEW")
    if s.get("max_per_day") is not None:
        sell.append(f"at most {s['max_per_day']} sell per night: the worst one goes first (not rated → Strong Sell → "
                    "Sell, lowest score first); the others are flagged \"SELL queued\" and go on later nights")
    if s.get("rank_exit"):                                        # NEW v2.11
        sell.append(f"rank buffer: score rank worse than {s['rank_exit']} for {s.get('rank_exit_nights') or 1} night(s)")
    if s.get("swap_margin") is not None:                          # NEW v2.9.2 (text added in v2.10)
        sell.append(f"swap: when the list is full and a waiting stock scores at least {s['swap_margin']} more than the "
                    f"weakest holding (held {s.get('swap_min_days') or 0}+ days), that holding is sold and the new stock bought")
    if s.get("vol_stop_k"):
        sell.append(f"price more than {s['vol_stop_k']}σ below its high since entry")
    review = []
    if s.get("review_ratings"):
        review.append("rating " + " / ".join(s["review_ratings"]))
    if s.get("review_regimes"):
        review.append("volatility regime " + " / ".join(s["review_regimes"]))
    return {"buy": buy, "sell": sell, "review": review}
