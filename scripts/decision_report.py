#!/usr/bin/env python3
"""NEW v2.10.1 - turn the runs of scripts/decide.sh into decisions, with rules fixed in advance.

    python scripts/decision_report.py decision        # writes decision/decision.json and decision.html

The main measure is the 1/N-per-slot account (each position 1/N of the money, cash in empty slots),
averaged over the periods that were run (in-sample 2022-2026, out-of-sample 2017-2021).
"Material" = at least 0.5 % a year in EVERY period and a mean t-statistic of at least 1.

  size     the smallest N within 0.5 % a year and 0.05 Sharpe of the best N   (fewer stocks, fewer trades)
  cadence  daily if BUY every day is materially better, Fridays if Fridays are; otherwise $PREFER
           (daily = today's live site, weekly = the Friday batch D5, which fills as fast as daily)
  checks   2-week SELL confirmations only if materially better than 2 nights (today)
  swap     the margin / min-days pair with the best mean gain over "off", if the gain is material and
           the drawdown is at most 3 points worse; near-ties (0.3 %) go to the larger margin and the
           longer minimum hold (fewer trades). Otherwise off.
  final    the chosen rules vs today's rules, and the pass rules vs SPY / RSP (compare_experiments.py)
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
MATERIAL, T_MIN, TIE, DD_SLACK = 0.005, 1.0, 0.003, 0.03
SIZE_CAGR_TOL, SIZE_SHARPE_TOL = 0.005, 0.05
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
            "offline": bool(s.get("offline")), "version": s.get("version"), "model": col}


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


def material(effects):
    """effects: [(delta, t)] per period -> +1 / -1 / 0."""
    if not effects or any(d != d for d, _ in effects):
        return 0
    mt = sum(t for _, t in effects) / len(effects)
    if all(d >= MATERIAL for d, _ in effects) and mt >= T_MIN:
        return 1
    if all(d <= -MATERIAL for d, _ in effects) and mt <= -T_MIN:
        return -1
    return 0


pc = lambda v: "–" if v is None or v != v else f"{v * 100:+.1f}%"
nm = lambda v, k=2: "–" if v is None or v != v else f"{v:.{k}f}"
E = html.escape


def main(argv=None):
    root = (argv or sys.argv[1:] or ["decision"])[0]
    prefer = os.environ.get("PREFER", "daily")
    dec, html_parts, log = {}, [], []
    synthetic, versions = False, set()

    def note(x):
        log.append(x)
        print(x)

    # ---------------- 1. size
    P = periods(root, "size")
    runs = {}
    for p in P:
        for d in glob.glob(os.path.join(root, "size", p, "N*")):
            n = int(re.sub(r"\D", "", os.path.basename(d)) or 0)
            r = load(d)
            if r:
                runs[(p, n)] = r
                synthetic |= r["offline"]
                versions.add(r["version"])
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
            ok = [n for n in sorted(score) if score[n][0] >= bc - SIZE_CAGR_TOL and score[n][1] >= bs - SIZE_SHARPE_TOL]
            n_star = ok[0] if ok else max(score, key=lambda n: score[n][0])
            edge = n_star == max(score)
            why = (f"{n_star} stocks: the smallest list within {SIZE_CAGR_TOL:.1%} a year and {SIZE_SHARPE_TOL} Sharpe of the best "
                   f"(best mean CAGR {pc(bc)}, best mean Sharpe {nm(bs)})" if ok else f"{n_star}: the highest mean CAGR")
            if edge:
                why += f". It is the largest size tested: also try SIZES=\"{n_star} {n_star + 20} {n_star + 40}\""
            dec.update(size=n_star, size_cap=cap(n_star), size_reason=why,
                       rules_size=["--rule", f"buy.max_open={n_star}", "--rule", f"buy.max_per_sector={cap(n_star)}"])
            note(f"SIZE     -> {why}")
            html_parts.append(f"<h2>1 · How many stocks</h2><p class=v>→ <b>{E(why)}</b></p><table><tr><th>N</th>"
                              + "".join(f"<th>{E(p)}</th>" for p in P) + f"<th>mean CAGR</th><th>mean Sharpe</th></tr>{rows}</table>")

    # ---------------- 2. cadence
    P = periods(root, "cadence")
    cad = {(p, v): load(os.path.join(root, "cadence", p, v)) for p in P for v in ("D1", "D2", "D3", "D4", "D5")}
    cad = {k: v for k, v in cad.items() if v}
    for r in cad.values():
        synthetic |= r["offline"]
        versions.add(r["version"])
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
        mc, ms = material(eff["cad"]), material(eff["spd"])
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

    # ---------------- 3. swap
    P = periods(root, "swap")
    sw = {}
    for p in P:
        for d in glob.glob(os.path.join(root, "swap", p, "*")):
            if os.path.isdir(d):
                r = load(d)
                if r:
                    sw[(p, os.path.basename(d))] = r
                    synthetic |= r["offline"]
                    versions.add(r["version"])
    if P and all((p, "off") in sw for p in P):
        names = sorted({v for _, v in sw if v != "off"})
        cand, rows = [], ""
        for v in names:
            if not all((p, v) in sw for p in P):
                continue
            m = re.match(r"m([0-9.]+)_d(\d+)", v)
            ef = [diff(sw[(p, v)], sw[(p, "off")]) for p in P]
            dd_ok = all(sw[(p, v)]["dd"] >= sw[(p, "off")]["dd"] - DD_SLACK for p in P)
            mean = sum(d for d, _ in ef) / len(ef)
            ok = material(ef) > 0 and dd_ok
            cand.append((mean, float(m.group(1)), int(m.group(2)), v, ok))
            rows += (f"<tr{' class=ok' if ok else ''}><td><b>{m.group(1)}</b></td><td>{m.group(2)}</td>"
                     + "".join(f"<td>{pc(sw[(p, v)]['cagr'])}<br><small>vs off {pc(d)} · t {nm(t, 1)} · {nm(sw[(p, v)]['tr'], 0)} trades/yr</small></td>"
                               for p, (d, t) in zip(P, ef)) + f"<td><b>{pc(mean)}</b></td></tr>")
        off_cells = "".join(f"<td>{pc(sw[(p, 'off')]['cagr'])}<br><small>{nm(sw[(p, 'off')]['tr'], 0)} trades/yr</small></td>" for p in P)
        good = [c for c in cand if c[4]]
        if good:
            best = max(c[0] for c in good)
            near = [c for c in good if c[0] >= best - TIE]
            near.sort(key=lambda c: (-c[1], -c[2]))
            mean, mg, md, v, _ = near[0]
            why = (f"swap when a waiting stock scores at least {mg} more than the weakest holding, held {md}+ days "
                   f"({pc(mean)} a year vs no swap, material in every period)")
            dec.update(swap={"margin": mg, "min_days": md}, swap_reason=why,
                       rules_swap=["--rule", f"sell.swap_margin={mg}", "--rule", f"sell.swap_min_days={md}"])
        else:
            why = "no swap setting is materially better than no swap in every period: keep the swap off"
            dec.update(swap=None, swap_reason=why, rules_swap=[])
        note(f"SWAP     -> {why}")
        html_parts.append(f"<h2>3 · When to swap</h2><p class=v>→ <b>{E(why)}</b></p><table><tr><th>Margin</th><th>Min days</th>"
                          + "".join(f"<th>{E(p)}</th>" for p in P) + "<th>mean gain</th></tr>"
                          + f"<tr><td>off</td><td>–</td>{off_cells}<td>–</td></tr>{rows}</table>"
                          "<p><small>Green = material gain in every period and drawdown no more than 3 points worse.</small></p>")

    if all(k in dec for k in ("rules_size", "rules_cadence", "rules_swap")):
        dec["rules_all"] = dec["rules_size"] + dec["rules_cadence"] + dec.get("rules_check", []) + dec["rules_swap"]

    # ---------------- 4. final
    P = periods(root, "final")
    fin = {(p, v): load(os.path.join(root, "final", p, v)) for p in P for v in ("today", "chosen")}
    if P and all(fin.get((p, v)) for p in P for v in ("today", "chosen")):
        ef = [diff(fin[(p, "chosen")], fin[(p, "today")]) for p in P]
        conf = None
        cp = os.path.join(root, "final", "comparison.csv")
        if os.path.exists(cp):
            c = pd.read_csv(cp)
            row = c[c.variant == "chosen · 1/N slots"]
            if not len(row):
                row = c[c.variant == "chosen"]
            if len(row) and "confirmed" in row:
                conf = bool(row["confirmed"].iloc[0])
        better = material(ef) > 0
        verdict = ("ADOPT: the chosen rules are materially better than today's" + (" and the 1/N account passes every rule vs SPY / RSP in every period" if conf else
                   "; the 1/N account does NOT pass every rule vs SPY / RSP (see final/comparison.html), so they improve the engine but don't prove it beats the indices")) if better else \
                  "KEEP TODAY'S RULES: the chosen rules are not materially better than today's in every period"
        dec.update(final={"effects": [[float(a), float(b)] for a, b in ef], "confirmed_vs_indices": conf, "adopt": better}, final_verdict=verdict)
        note(f"FINAL    -> {verdict}  [" + ", ".join(f"{p}: {pc(d)} t {nm(t, 1)}" for p, (d, t) in zip(P, ef)) + "]")
        rows = "".join(f"<tr><td>{E(p)}</td><td>{pc(fin[(p, 'today')]['cagr'])}</td><td>{pc(fin[(p, 'chosen')]['cagr'])}</td><td>{pc(d)} <small>t {nm(t, 1)}</small></td>"
                       f"<td>{pc(fin[(p, 'chosen')]['vs_spy'])}</td><td>{nm(fin[(p, 'chosen')]['sharpe'])}</td><td>{pc(fin[(p, 'chosen')]['dd'])}</td></tr>"
                       for p, (d, t) in zip(P, ef))
        html_parts.append(f"<h2>4 · Final check</h2><p class=v>→ <b>{E(verdict)}</b></p><table><tr><th>Period</th><th>Today</th><th>Chosen</th>"
                          f"<th>Difference</th><th>Chosen vs SPY</th><th>Sharpe</th><th>Max DD</th></tr>{rows}</table>"
                          "<p><small>Pass rules vs SPY / QQQ / RSP: final/comparison.html</small></p>")

    # ---------------- config snippet
    if "size" in dec:
        buy = [f'"max_open": {dec["size"]}', f'"max_per_sector": {dec["size_cap"]}']
        if dec.get("cadence") in ("fridays", "batch"):
            buy.append('"weekdays": [4]')
        if dec.get("cadence") == "batch":
            buy.append('"max_new_per_day": 5')
        sell = []
        if dec.get("check") == "slow":
            sell.append('"confirm_days": {"Sell": 10, "Strong Sell": 5}')
        if dec.get("swap"):
            sell += [f'"swap_margin": {dec["swap"]["margin"]}', f'"swap_min_days": {dec["swap"]["min_days"]}']
        dec["config_snippet"] = ("# quantrating/config.py, RECOMMEND (change only these keys)\n"
                                 f'"buy":  {{ ..., {", ".join(buy)}, ... }},\n'
                                 + (f'"sell": {{ ..., {", ".join(sell)}, ... }},\n' if sell else '# "sell": unchanged\n'))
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
           "body{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#14202b}"
           "table{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0}td,th{border-bottom:1px solid #e3e8ee;padding:6px 8px;text-align:right}"
           "td:first-child,th:first-child{text-align:left}tr.ok td{background:#e6f6ec}.v{font-size:15px}.warn{background:#fdeceb;padding:8px 12px;border-radius:6px}"
           "pre{background:#f4f6f8;padding:10px;border-radius:6px}</style></head><body><h1>Signal-rule decision</h1>" + head
           + "".join(html_parts) + snip
           + "<p><small>Main measure: the 1/N-per-slot account. Material = at least 0.5% a year in every period and a mean t of at least 1. "
             "Model output for an educational project, not investment advice.</small></p></body></html>")
    with open(os.path.join(root, "decision.html"), "w") as f:
        f.write(doc)
    if dec.get("config_snippet"):
        print("\n" + dec["config_snippet"])
    print(f"wrote {root}/decision.json and {root}/decision.html")


if __name__ == "__main__":
    main()
