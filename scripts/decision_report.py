#!/usr/bin/env python3
"""v2.11 - turn the runs of scripts/decide.sh into decisions, with rules fixed in advance.

    python scripts/decision_report.py decision        # writes decision/decision.json and decision.html

Main measure: the 1/N-per-slot account (each position 1/N of the money, cash in empty slots),
averaged over the periods that were run (in-sample 2022-2026, out-of-sample 2017-2021).

  noise    (v2.11) today's rules with the start moved by 0-4 weeks. The bar for "material" is
           max(0.5 % a year, the average spread (standard deviation) of CAGR between those runs).
  material a gain of at least the bar in EVERY period and a mean t-statistic of at least 1.
  size     the smallest N within the bar and 0.05 Sharpe of the best N   (fewer stocks, fewer trades)
  cadence  daily if BUY every day is materially better, Fridays if Fridays are; otherwise $PREFER
  checks   2-week SELL confirmations only if materially better than 2 nights (today)
  exit     (v2.11) the best of: off, swap (margin x min days) and rank buffer (exit band M,
           entry "filters" or "top N"), if its gain over "off" is material and its drawdown at most
           3 points worse. Near-ties (0.3 %) go to the variant with fewer trades a year. Otherwise off.
  final    the chosen rules vs today's rules; the cost of the wash-sale rule (chosen vs chosen_nowash);
           the pass rules vs SPY / RSP from compare_experiments.py.
Model output for an educational project, not investment advice.
"""
import glob
import html
import json
import math
import os
import re
import sys

import pandas as pd

MODEL = "signals_slots"          # 1/N per slot
MATERIAL_MIN, T_MIN, TIE, DD_SLACK = 0.005, 1.0, 0.003, 0.03
SIZE_SHARPE_TOL = 0.05
FRI = ["--rule", "buy.weekdays=[4]"]
BATCH = FRI + ["--rule", "buy.max_new_per_day=5"]
SLOW = ["--rule", 'sell.confirm_days={"Sell":10,"Strong Sell":5}']


def cap(n):
    return max(4, math.ceil(1.5 * n / 11))


def load(d):
    p = os.path.join(d, "us", "summary.json")
    if not os.path.exists(p):
        return None
    s = json.load(open(p))
    eq = pd.read_csv(os.path.join(d, "us", "equity.csv"), index_col=0, parse_dates=True)
    R = eq.drop(columns=["n_positions"], errors="ignore")
    R = R / R.shift(1).fillna(1.0) - 1
    col = MODEL if MODEL in R.columns else "signals"
    st = s["stats"].get(col) or s["stats"]["signals"]
    return {"s": s, "r": R[col], "cagr": st["cagr"], "sharpe": st["sharpe"], "dd": st["max_dd"],
            "vs_spy": st.get("excess_cagr"), "eq_cagr": s["stats"]["signals"]["cagr"],
            "tr": s["trades"].get("trades_per_year"), "fill": s["trades"].get("days_to_full"),
            "sells": s["trades"].get("n_sell_events"), "offline": bool(s.get("offline")),
            "version": s.get("version"), "model": col}


def diff(a, b):
    j = pd.concat([a["r"], b["r"]], axis=1, join="inner").dropna()
    if len(j) < 60:
        return float("nan"), float("nan")
    d = j.iloc[:, 0] - j.iloc[:, 1]
    c = lambda x: (1 + x).prod() ** (252 / len(x)) - 1
    t = d.mean() / d.std() * math.sqrt(len(d)) if d.std() > 0 else float("nan")
    return c(j.iloc[:, 0]) - c(j.iloc[:, 1]), t


def periods(root, stage):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(root, stage, "*")) if os.path.isdir(p))


def material(effects, bar):
    """effects: [(delta, t)] per period -> +1 / -1 / 0."""
    if not effects or any(d != d for d, _ in effects):
        return 0
    mt = sum(t for _, t in effects) / len(effects)
    if all(d >= bar for d, _ in effects) and mt >= T_MIN:
        return 1
    if all(d <= -bar for d, _ in effects) and mt <= -T_MIN:
        return -1
    return 0


pc = lambda v: "–" if v is None or v != v else f"{v * 100:+.1f}%"
nm = lambda v, k=2: "–" if v is None or v != v else f"{v:.{k}f}"
E = html.escape


def exit_rules(name, size):
    """Backtest --rule arguments for an exit-stage variant name."""
    m = re.match(r"swap_m([0-9.]+)_d(\d+)$", name)
    if m:
        return ["--rule", f"sell.swap_margin={m.group(1)}", "--rule", f"sell.swap_min_days={m.group(2)}"], \
               {"swap_margin": float(m.group(1)), "swap_min_days": int(m.group(2))}, {}
    m = re.match(r"buf_M(\d+)_(filters|top)$", name)
    if m:
        a = ["--rule", f"sell.rank_exit={m.group(1)}", "--rule", "sell.rank_exit_nights=2", "--rule", "sell.max_per_day=3"]
        buy = {}
        if m.group(2) == "top":
            a += ["--rule", f"buy.rank_entry={size}"]
            buy = {"rank_entry": size}
        return a, {"rank_exit": int(m.group(1)), "rank_exit_nights": 2, "max_per_day": 3}, buy
    return [], {}, {}


def describe_exit(name, size):
    m = re.match(r"swap_m([0-9.]+)_d(\d+)$", name)
    if m:
        return f"swap when a waiting stock scores at least {m.group(1)} more than the weakest holding, held {m.group(2)}+ days"
    m = re.match(r"buf_M(\d+)_(filters|top)$", name)
    if m:
        ent = f"new BUYs only from the top {size} by score" if m.group(2) == "top" else "new BUYs by the usual filters"
        return f"rank buffer: SELL a holding ranked worse than {m.group(1)} for 2 nights ({ent}; up to 3 SELLs a night)"
    return "no extra exit rule (SELL on the rating only)"


def main(argv=None):
    root = (argv or sys.argv[1:] or ["decision"])[0]
    prefer = os.environ.get("PREFER", "daily")
    dec, html_parts = {}, []
    synthetic, versions = False, set()

    def note(x):
        print(x)

    def seen(r):
        nonlocal synthetic
        synthetic |= r["offline"]
        versions.add(r["version"])

    # ---------------- 0. noise floor
    bar = MATERIAL_MIN
    P = periods(root, "noise")
    sds, rows = [], ""
    for p in P:
        rs = [load(d) for d in sorted(glob.glob(os.path.join(root, "noise", p, "w*")))]
        rs = [r for r in rs if r]
        for r in rs:
            seen(r)
        if len(rs) >= 2:
            c = pd.Series([r["cagr"] for r in rs])
            sds.append(float(c.std()))
            rows += (f"<tr><td>{E(p)}</td><td>{len(rs)}</td><td>{pc(c.min())}</td><td>{pc(c.mean())}</td><td>{pc(c.max())}</td>"
                     f"<td><b>{pc(c.std())}</b></td></tr>")
    if sds:
        noise = sum(sds) / len(sds)
        bar = max(MATERIAL_MIN, noise)
        why = (f"run-to-run spread {pc(noise)} a year, so a change must gain at least {pc(bar)} a year in every period"
               + (" (the 0.5% minimum)" if bar == MATERIAL_MIN else ""))
        dec.update(noise=noise, material=bar, noise_reason=why)
        note(f"NOISE    -> {why}")
        html_parts.append(f"<h2>0 · Noise floor</h2><p class=v>→ <b>{E(why)}</b></p><table><tr><th>Period</th><th>Runs</th>"
                          f"<th>Min CAGR</th><th>Mean</th><th>Max</th><th>Std dev</th></tr>{rows}</table>"
                          "<p><small>Today's rules with the start date moved by 0–4 weeks. Nothing else changes, so this spread is luck.</small></p>")
    else:
        dec.update(material=bar)
    size_tol = bar

    # ---------------- 1. size
    P = periods(root, "size")
    runs = {}
    for p in P:
        for d in glob.glob(os.path.join(root, "size", p, "N*")):
            n = int(re.sub(r"\D", "", os.path.basename(d)) or 0)
            r = load(d)
            if r:
                runs[(p, n)] = r
                seen(r)
    if runs:
        Ns = sorted({n for _, n in runs})
        rows, score = "", {}
        for n in Ns:
            rs = [runs[(p, n)] for p in P if (p, n) in runs]
            if len(rs) < len(P):
                continue
            score[n] = (sum(r["cagr"] for r in rs) / len(rs), sum(r["sharpe"] for r in rs) / len(rs))
            cells = "".join(f"<td>{pc(runs[(p, n)]['cagr'])}<br><small>Sharpe {nm(runs[(p, n)]['sharpe'])} · DD {pc(runs[(p, n)]['dd'])} · "
                            f"eq {pc(runs[(p, n)]['eq_cagr'])}</small></td>" for p in P)
            rows += f"<tr><td><b>{n}</b> <small>(cap {cap(n)}/sector)</small></td>{cells}<td><b>{pc(score[n][0])}</b></td><td>{nm(score[n][1])}</td></tr>"
        if score:
            bc = max(v[0] for v in score.values())
            bs = max(v[1] for v in score.values())
            ok = [n for n in sorted(score) if score[n][0] >= bc - size_tol and score[n][1] >= bs - SIZE_SHARPE_TOL]
            n_star = ok[0] if ok else max(score, key=lambda n: score[n][0])
            why = (f"{n_star} stocks: the smallest list within {pc(size_tol)} a year and {SIZE_SHARPE_TOL} Sharpe of the best "
                   f"(best mean CAGR {pc(bc)}, best mean Sharpe {nm(bs)})" if ok else f"{n_star}: the highest mean CAGR")
            if n_star == max(score):
                why += f". It is the largest size tested: also try SIZES=\"{n_star} {n_star + 20} {n_star + 40}\""
            dec.update(size=n_star, size_cap=cap(n_star), size_reason=why,
                       rules_size=["--rule", f"buy.max_open={n_star}", "--rule", f"buy.max_per_sector={cap(n_star)}"])
            note(f"SIZE     -> {why}")
            html_parts.append(f"<h2>1 · How many stocks</h2><p class=v>→ <b>{E(why)}</b></p><table><tr><th>N</th>"
                              + "".join(f"<th>{E(p)}</th>" for p in P) + f"<th>mean CAGR</th><th>mean Sharpe</th></tr>{rows}</table>"
                              "<p><small>Weekly scoring. Confirmed on daily scoring in the final check.</small></p>")

    # ---------------- 2. cadence
    P = periods(root, "cadence")
    cad = {(p, v): load(os.path.join(root, "cadence", p, v)) for p in P for v in ("D1", "D2", "D3", "D4", "D5")}
    cad = {k: v for k, v in cad.items() if v}
    for r in cad.values():
        seen(r)
    if P and all((p, v) in cad for p in P for v in ("D1", "D2", "D3", "D4")):
        eff = {"cad": [], "spd": [], "batch": []}
        rows = ""
        for p in P:
            g = lambda v: cad[(p, v)]
            c1, c2 = diff(g("D1"), g("D2")), diff(g("D3"), g("D4"))
            s1, s2 = diff(g("D1"), g("D3")), diff(g("D2"), g("D4"))
            eff["cad"].append(((c1[0] + c2[0]) / 2, (c1[1] + c2[1]) / 2))
            eff["spd"].append(((s1[0] + s2[0]) / 2, (s1[1] + s2[1]) / 2))
            if (p, "D5") in cad:
                eff["batch"].append(diff(g("D5"), g("D2")))
            for v in ("D1", "D2", "D3", "D4", "D5"):
                if (p, v) in cad:
                    r = cad[(p, v)]
                    rows += (f"<tr><td>{E(p)}</td><td><b>{v}</b></td><td>{pc(r['cagr'])}</td><td>{nm(r['sharpe'])}</td><td>{pc(r['dd'])}</td>"
                             f"<td>{pc(r['vs_spy'])}</td><td>{nm(r['fill'], 0)}</td><td>{nm(r['tr'], 0)}</td></tr>")
        mc, ms = material(eff["cad"], bar), material(eff["spd"], bar)
        if mc > 0:
            choice, args, why = "daily", [], "BUY every day is materially better in every period"
        elif mc < 0:
            bt = eff["batch"]
            batch_ok = bt and all(d == d and d >= -TIE for d, _ in bt)
            choice, args = ("batch", BATCH) if batch_ok else ("fridays", FRI)
            why = "BUY on Fridays is materially better in every period" + (" (the Friday batch is as good as one BUY)" if batch_ok else "")
        else:
            choice, args = ("daily", []) if prefer == "daily" else ("batch", BATCH)
            why = f"no material difference, so PREFER={prefer}: " + ("keep a BUY every day (the live site today)" if prefer == "daily"
                                                                        else "a Friday batch of up to 5 new stocks (one order list a week)")
        spd_why = ("2-week SELL confirmations are materially better" if ms < 0 else
                   "2-night SELL confirmations are materially better (today)" if ms > 0 else
                   "no material difference: keep 2-night SELL confirmations (today)")
        dec.update(cadence=choice, cadence_reason=why, rules_cadence=args,
                   check="slow" if ms < 0 else "fast", check_reason=spd_why, rules_check=SLOW if ms < 0 else [],
                   cadence_effects={k: [[float(a), float(b)] for a, b in v] for k, v in eff.items()})
        note(f"CADENCE  -> {choice}: {why}  [effect per period: " + ", ".join(f"{pc(d)} t {nm(t, 1)}" for d, t in eff["cad"]) + "]")
        note(f"CHECKS   -> {dec['check']}: {spd_why}  [" + ", ".join(f"{pc(d)} t {nm(t, 1)}" for d, t in eff["spd"]) + "]")
        html_parts.append(
            f"<h2>2 · BUY every day or on Fridays</h2><p class=v>→ <b>{E(choice)}</b>: {E(why)}<br>→ SELL checks: <b>{dec['check']}</b>: {E(spd_why)}</p>"
            "<table><tr><th>Effect (1/N slots)</th>" + "".join(f"<th>{E(p)}</th>" for p in P) + "</tr>"
            + "".join(f"<tr><td>{lab}</td>" + "".join(f"<td>{pc(d)} <small>t {nm(t, 1)}</small></td>" for d, t in eff[k]) + "</tr>"
                      for k, lab in (("cad", "BUY cadence: daily − Fridays"), ("spd", "checks: 2 nights − 2 weeks"), ("batch", "Friday batch − one Friday BUY")))
            + "</table><table><tr><th>Period</th><th>Run</th><th>CAGR</th><th>Sharpe</th><th>Max DD</th><th>vs SPY</th><th>Days to fill</th><th>Trades / yr</th></tr>"
            + rows + "</table><p><small>D1 every day · D2 Fridays · D3 every day, 2-week checks · D4 Fridays, 2-week checks · D5 Friday batch</small></p>")

    # ---------------- 3. exit (off / swap / rank buffer)
    stage = "exit" if periods(root, "exit") else "swap"          # v2.10.1 folders still readable
    P = periods(root, stage)
    ex = {}
    for p in P:
        for d in glob.glob(os.path.join(root, stage, p, "*")):
            if os.path.isdir(d):
                r = load(d)
                if r:
                    name = os.path.basename(d)
                    if stage == "swap" and name != "off":
                        name = "swap_" + name
                    ex[(p, name)] = r
                    seen(r)
    if P and all((p, "off") in ex for p in P):
        size = dec.get("size") or 0
        names = sorted({v for _, v in ex if v != "off"}, key=lambda v: (v.split("_")[0], v))
        cand, rows = [], ""
        for v in names:
            if not all((p, v) in ex for p in P):
                continue
            ef = [diff(ex[(p, v)], ex[(p, "off")]) for p in P]
            dd_ok = all(ex[(p, v)]["dd"] >= ex[(p, "off")]["dd"] - DD_SLACK for p in P)
            mean = sum(d for d, _ in ef) / len(ef)
            trades = sum((ex[(p, v)]["tr"] or 0) for p in P) / len(P)
            ok = material(ef, bar) > 0 and dd_ok
            cand.append((mean, trades, v, ok))
            fam = "swap" if v.startswith("swap") else "buffer"
            rows += (f"<tr{' class=ok' if ok else ''}><td>{fam}</td><td>{E(describe_exit(v, size))}</td>"
                     + "".join(f"<td>{pc(ex[(p, v)]['cagr'])}<br><small>vs off {pc(d)} · t {nm(t, 1)} · {nm(ex[(p, v)]['tr'], 0)} trades/yr · DD {pc(ex[(p, v)]['dd'])}</small></td>"
                               for p, (d, t) in zip(P, ef)) + f"<td><b>{pc(mean)}</b></td></tr>")
        off_cells = "".join(f"<td>{pc(ex[(p, 'off')]['cagr'])}<br><small>{nm(ex[(p, 'off')]['tr'], 0)} trades/yr · DD {pc(ex[(p, 'off')]['dd'])}</small></td>" for p in P)
        good = [c for c in cand if c[3]]
        if good:
            best = max(c[0] for c in good)
            near = sorted([c for c in good if c[0] >= best - TIE], key=lambda c: c[1])
            mean, trades, v, _ = near[0]
            args, sell, buy = exit_rules(v, size)
            why = f"{describe_exit(v, size)}: {pc(mean)} a year vs no extra exit rule, material in every period"
            dec.update(exit=v, exit_reason=why, rules_exit=args, exit_sell=sell, exit_buy=buy)
        else:
            why = "no exit rule is materially better than SELL-on-rating in every period: keep both the swap and the rank buffer off"
            dec.update(exit=None, exit_reason=why, rules_exit=[], exit_sell={}, exit_buy={})
        note(f"EXIT     -> {why}")
        html_parts.append(f"<h2>3 · How to replace holdings</h2><p class=v>→ <b>{E(why)}</b></p><table><tr><th>Family</th><th>Rule</th>"
                          + "".join(f"<th>{E(p)}</th>" for p in P) + "<th>mean gain</th></tr>"
                          + f"<tr><td>off</td><td>SELL on the rating only (today)</td>{off_cells}<td>–</td></tr>{rows}</table>"
                          f"<p><small>Green = at least {pc(bar)} a year better than off in every period, mean t ≥ 1, drawdown no more than 3 points worse. "
                          "Near-ties go to the rule with fewer trades.</small></p>")

    if all(k in dec for k in ("rules_size", "rules_cadence", "rules_exit")):
        dec["rules_all"] = dec["rules_size"] + dec["rules_cadence"] + dec.get("rules_check", []) + dec["rules_exit"]

    # ---------------- 4. final
    P = periods(root, "final")
    fin = {(p, v): load(os.path.join(root, "final", p, v)) for p in P for v in ("today", "chosen", "chosen_nowash")}
    for r in fin.values():
        if r:
            seen(r)
    if P and all(fin.get((p, v)) for p in P for v in ("today", "chosen")):
        ef = [diff(fin[(p, "chosen")], fin[(p, "today")]) for p in P]
        wash = [diff(fin[(p, "chosen")], fin[(p, "chosen_nowash")]) if fin.get((p, "chosen_nowash")) else (float("nan"), float("nan"))
                for p in P]
        conf = None
        cp = os.path.join(root, "final", "comparison.csv")
        if os.path.exists(cp):
            c = pd.read_csv(cp)
            row = c[c.variant == "chosen · 1/N slots"]
            if not len(row):
                row = c[c.variant == "chosen"]
            if len(row) and "confirmed" in row:
                conf = bool(row["confirmed"].iloc[0] is True or str(row["confirmed"].iloc[0]) == "True")
        better = material(ef, bar) > 0
        if better:
            verdict = ("ADOPT: the chosen rules are materially better than today's"
                       + (" and the 1/N account passes every rule vs SPY / RSP in every period" if conf else
                          "; the 1/N account does NOT pass every rule vs SPY / RSP (see final/comparison.html), "
                          "so they improve the engine but don't prove it beats the indices"))
        else:
            verdict = "KEEP TODAY'S RULES: the chosen rules are not materially better than today's in every period"
        wash_txt = ("with vs without the wash-sale rule: " + ", ".join(f"{p} {pc(d)} a year" for p, (d, _) in zip(P, wash))
                    + " (a tax rule for US accounts, so it stays on either way; India is not affected)") if all(d == d for d, _ in wash) else ""
        dec.update(final={"effects": [[float(a), float(b)] for a, b in ef], "confirmed_vs_indices": conf, "adopt": better,
                          "wash_effect": [[float(a), float(b)] for a, b in wash]}, final_verdict=verdict, wash_reason=wash_txt)
        note(f"FINAL    -> {verdict}  [" + ", ".join(f"{p}: {pc(d)} t {nm(t, 1)}" for p, (d, t) in zip(P, ef)) + "]")
        if wash_txt:
            note(f"WASH     -> {wash_txt}")
        rows = "".join(f"<tr><td>{E(p)}</td><td>{pc(fin[(p, 'today')]['cagr'])}</td><td>{pc(fin[(p, 'chosen')]['cagr'])}</td><td>{pc(d)} <small>t {nm(t, 1)}</small></td>"
                       f"<td>{pc(fin[(p, 'chosen')]['vs_spy'])}</td><td>{nm(fin[(p, 'chosen')]['sharpe'])}</td><td>{pc(fin[(p, 'chosen')]['dd'])}</td>"
                       f"<td>{pc(fin[(p, 'chosen_nowash')]['cagr']) if fin.get((p, 'chosen_nowash')) else '–'}</td></tr>"
                       for p, (d, t) in zip(P, ef))
        html_parts.append(f"<h2>4 · Final check</h2><p class=v>→ <b>{E(verdict)}</b>" + (f"<br>→ {E(wash_txt)}" if wash_txt else "") +
                          "</p><table><tr><th>Period</th><th>Today</th><th>Chosen</th>"
                          f"<th>Difference</th><th>Chosen vs SPY</th><th>Sharpe</th><th>Max DD</th><th>Chosen, no wash-sale rule</th></tr>{rows}</table>"
                          "<p><small>Pass rules vs SPY / QQQ / RSP: final/comparison.html</small></p>")

    # ---------------- config snippet
    if "size" in dec:
        buy = [f'"max_open": {dec["size"]}', f'"max_per_sector": {dec["size_cap"]}']
        if dec.get("cadence") in ("fridays", "batch"):
            buy.append('"weekdays": [4]')
        if dec.get("cadence") == "batch":
            buy.append('"max_new_per_day": 5')
        for k, v in (dec.get("exit_buy") or {}).items():
            buy.append(f'"{k}": {v}')
        sell = []
        if dec.get("check") == "slow":
            sell.append('"confirm_days": {"Sell": 10, "Strong Sell": 5}')
        for k, v in (dec.get("exit_sell") or {}).items():
            sell.append(f'"{k}": {v}')
        dec["config_snippet"] = ("# quantrating/config.py, RECOMMEND (change only these keys)\n"
                                 f'"buy":  {{ ..., {", ".join(buy)}, ... }},\n'
                                 + (f'"sell": {{ ..., {", ".join(sell)}, ... }},\n' if sell else '# "sell": unchanged\n'))
        if dec.get("final") and not dec["final"]["adopt"]:
            dec["config_snippet"] = "# FINAL says KEEP TODAY'S RULES: change nothing. For reference, the tested set was:\n" + dec["config_snippet"]
    dec["synthetic"] = synthetic
    dec["versions"] = sorted(v for v in versions if v)
    if len(dec["versions"]) > 1:
        note(f"WARNING  -> runs from different versions {dec['versions']}: re-run with FORCE=1 so all use one version")
    if synthetic:
        note("WARNING  -> SYNTHETIC DATA (--offline): these decisions only test the scripts")
    with open(os.path.join(root, "decision.json"), "w") as f:
        json.dump(dec, f, indent=1)
    head = ("<p class=warn><b>Synthetic data (--offline): these decisions only test the scripts.</b></p>" if synthetic else "")
    if len(dec["versions"]) > 1:
        head += (f"<p class=warn><b>Runs from different versions {E(', '.join(dec['versions']))}:</b> "
                 "re-run with FORCE=1 so that every run uses the same code and data.</p>")
    snip = f"<h2>Config</h2><pre>{E(dec.get('config_snippet', ''))}</pre>" if dec.get("config_snippet") else ""
    doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Signal-rule decision</title><style>"
           "body{font-family:system-ui,sans-serif;max-width:1150px;margin:24px auto;padding:0 16px;color:#1f1a10;background:#fbf7ec}"
           "h1,h2{color:#6e5210}h2{border-bottom:2px solid #c9a227;padding-bottom:4px}"
           "table{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0;background:#fffdf7}td,th{border-bottom:1px solid #eadfbf;padding:6px 8px;text-align:right}"
           "th{background:#f8f0d8;color:#6e5210}td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}"
           "tr.ok td{background:#e6f6ec}.v{font-size:15px}.warn{background:#fdeceb;padding:8px 12px;border-radius:6px}"
           "pre{background:#1c150a;color:#f1e3b5;padding:10px;border-radius:6px}</style></head><body><h1>Signal-rule decision</h1>" + head
           + "".join(html_parts) + snip
           + f"<p><small>Main measure: the 1/N-per-slot account. Material = at least {pc(bar)} a year in every period and a mean t of at least 1. "
             "Model output for an educational project, not investment advice.</small></p></body></html>")
    with open(os.path.join(root, "decision.html"), "w") as f:
        f.write(doc)
    if dec.get("config_snippet"):
        print("\n" + dec["config_snippet"])
    print(f"wrote {root}/decision.json and {root}/decision.html")


if __name__ == "__main__":
    main()
