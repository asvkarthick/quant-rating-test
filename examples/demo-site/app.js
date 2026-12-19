/* Quant Ratings static site – vanilla JS, no dependencies. */
(function () {
  "use strict";
  var RC = {"Strong Buy": "var(--sb)", "Buy": "var(--b)", "Hold": "var(--h)", "Sell": "var(--s)",
            "Strong Sell": "var(--ss)", "Not Rated": "var(--nr)"};
  var RATINGS = ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"];
  var GRADES = ["F", "D-", "D", "D+", "C-", "C", "C+", "B-", "B", "B+", "A-", "A", "A+"];
  var FNAMES = {value: "Value", growth: "Growth", profitability: "Profitability",
                momentum: "Momentum", revisions: "EPS Revisions",
                /* NEW: ETF factors */
                expenses: "Expenses", dividends: "Dividends", risk: "Risk", liquidity: "Liquidity",
                holdings: "Holdings quant"};
  var MLABEL = {
    pe_fwd: "P/E (forward)", pe_ttm: "P/E (TTM)", peg: "PEG ratio", ev_ebitda: "EV / EBITDA",
    ev_sales: "EV / Sales", ps_ttm: "Price / Sales", pb: "Price / Book", p_fcf: "Price / FCF",
    rev_growth_yoy: "Revenue growth YoY", eps_growth_yoy: "EPS growth YoY",
    rev_growth_fwd: "Revenue growth (next FY est.)", eps_growth_fwd: "EPS growth (next FY est.)",
    rev_cagr_3y: "Revenue CAGR 3y", ebitda_growth_yoy: "EBITDA growth YoY",
    gross_margin: "Gross margin", ebitda_margin: "EBITDA margin", op_margin: "Operating margin",
    net_margin: "Net margin", roe: "Return on equity", roa: "Return on assets", fcf_margin: "FCF margin",
    ret_1m: "1M return vs index", ret_3m: "3M return vs index", ret_6m: "6M return vs index",
    ret_9m: "9M return vs index", ret_12m: "12M return vs index", ret_12m_ex1m: "12-1M return vs index",
    px_vs_sma50: "Price vs 50-day avg", px_vs_sma200: "Price vs 200-day avg",
    eps_up_down_30d: "Net EPS revisions (30d)", eps_chg_fy1_90d: "FY1 EPS est. change (90d)",
    eps_chg_fy2_90d: "FY2 EPS est. change (90d)", eps_chg_q1_30d: "Qtr EPS est. change (30d)",
    rev_chg_fy1: "Revenue growth acceleration (est.)",
    /* NEW: ETF metrics */
    expense_ratio: "Expense ratio", div_yield: "Distribution yield", vol_1y: "Volatility (1y)",
    max_dd_1y: "Max drawdown (1y)", beta_3y: "Beta (3y)", log_aum: "Assets (log10 $)",
    log_dollar_volume: "Avg daily $ volume (log10)", holdings_score: "Holdings avg quant score"
  };
  /* NEW: table columns for stocks and for ETFs */
  var COLS = {
    stocks: [["t", "Stock"], ["s", "Sector", "hide-sm"], ["px", "Price", "num hide-sm"], ["sc", "Score", "num"],
             ["r", "Rating"], ["dlt", "Δ 1d", "num hide-sm"], ["d", "Days", "num hide-sm"],
             ["g0", "Val", "gh", "Value"], ["g1", "Gro", "gh", "Growth"], ["g2", "Pro", "gh", "Profitability"],
             ["g3", "Mom", "gh", "Momentum"], ["g4", "Rev", "gh", "EPS Revisions"]],
    etfs: [["t", "ETF"], ["c", "Category", "hide-sm"], ["px", "Price", "num hide-sm"], ["sc", "Score", "num"],
           ["r", "Rating"], ["dlt", "Δ 1d", "num hide-sm"], ["er", "Exp.", "num hide-sm"], ["dy", "Yield", "num hide-sm"],
           ["g0", "Mom", "gh", "Momentum"], ["g1", "Exp", "gh", "Expenses"], ["g2", "Div", "gh", "Dividends"],
           ["g3", "Risk", "gh", "Risk"], ["g4", "Liq", "gh", "Liquidity"], ["g5", "Hold", "gh", "Holdings quant score"]]
  };
  var PAGE = 100;
  var S = {market: null, kind: "stocks", index: "", tab: "all", q: "", sector: "", rating: "", sortK: "sc", asc: false, shown: PAGE};

  function $(id) { return document.getElementById(id); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]; }); }
  function gcol(g) { var i = GRADES.indexOf(g); return i < 0 ? "#b8c0c8" : "hsl(" + Math.round(i / 12 * 130) + ",55%,40%)"; }
  function chip(g) { return '<span class="g" style="background:' + gcol(g) + '">' + esc(g) + "</span>"; }
  function badge(r) { return '<span class="badge" style="background:' + (RC[r] || RC["Not Rated"]) + '">' + esc(r) + "</span>"; }
  function fmtNum(v, d) { return v == null ? "–" : Number(v).toLocaleString(undefined, {minimumFractionDigits: d, maximumFractionDigits: d}); }
  function fmtCap(v, cur) {
    if (v == null) return "–";
    if (cur === "INR") { return "₹" + fmtNum(v / 1e7, 0) + " Cr"; }
    var u = [[1e12, "T"], [1e9, "B"], [1e6, "M"]];
    for (var i = 0; i < u.length; i++) if (v >= u[i][0]) return "$" + (v / u[i][0]).toFixed(1) + u[i][1];
    return "$" + fmtNum(v, 0);
  }
  function fmtMetric(k, v, f) {
    if (v === "neg") return "negative";
    if (v == null) return "–";
    if (f === "value") return Number(v).toFixed(1) + "x";
    if (k === "eps_up_down_30d" || k === "beta_3y" || k === "log_aum" || k === "log_dollar_volume" || k === "holdings_score") return Number(v).toFixed(2);
    if (k === "expense_ratio") return (v * 100).toFixed(2) + "%";
    return (v * 100).toFixed(1) + "%";
  }
  function key() { return S.kind === "etfs" ? S.market + "_etf" : S.market; }   /* NEW */
  function data() { return window.QR && window.QR[key()]; }                     /* CHANGED */
  function hasEtf(m) { return (window.QR_ETF || []).indexOf(m) >= 0; }

  /* ---------- loading ---------- */
  function loadMarket(m, cb) {
    if (window.QR && window.QR[m]) return cb();
    var s = document.createElement("script");
    s.src = "data/" + m + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = cb;
    s.onerror = function () { $("asof").textContent = "Could not load data for " + m + "."; };
    document.body.appendChild(s);
  }

  function setMarket(m, kind) {                                       /* CHANGED: stocks or ETFs */
    S.market = m; S.sector = ""; S.rating = ""; S.index = ""; S.shown = PAGE;
    S.kind = (kind === "etfs" && hasEtf(m)) ? "etfs" : "stocks";
    if (S.kind === "etfs" && S.sortK[0] === "g") S.sortK = "sc";
    Array.prototype.forEach.call($("markets").children, function (b) { b.classList.toggle("on", b.dataset.m === m); });
    Array.prototype.forEach.call($("kinds").children, function (b) {
      b.classList.toggle("on", b.dataset.k === S.kind);
      b.disabled = b.dataset.k === "etfs" && !hasEtf(m);
    });
    buildHead();
    loadMarket(key(), function () { initMarket(); render(); openFromHash(); });
  }

  function buildHead() {                                              /* NEW */
    $("thead").innerHTML = COLS[S.kind].map(function (c) {
      return '<th data-k="' + c[0] + '"' + (c[2] ? ' class="' + c[2] + '"' : "") + (c[3] ? ' title="' + c[3] + '"' : "") + ">" + c[1] + "</th>";
    }).join("");
    Array.prototype.forEach.call(document.querySelectorAll("#tbl th"), function (th) {
      th.onclick = function () { var k = th.dataset.k; if (S.sortK === k) S.asc = !S.asc; else { S.sortK = k; S.asc = (k === "t" || k === "s" || k === "c" || k === "er"); } render(); };
    });
  }

  function initMarket() {
    var d = data(), meta = d.meta;
    var etf = S.kind === "etfs";                                         /* CHANGED: ETF view */
    $("title").textContent = "Quant Ratings · " + meta.name + (etf ? " · ETFs" : "");
    $("asof").innerHTML = "Data as of <b>" + esc(meta.as_of) + "</b> · " + d.rows.length + (etf ? " ETFs" : " stocks") + " · momentum vs " +
      esc(meta.benchmark) + " · source: " + esc(meta.source);
    var secs = {}; d.rows.forEach(function (r) { secs[etf ? r.c : r.s] = 1; });
    $("sector").innerHTML = '<option value="">' + (etf ? "All categories" : "All sectors") + "</option>" + Object.keys(secs).sort().map(function (s) {
      return "<option>" + esc(s) + "</option>"; }).join("");
    var tags = {}; if (!etf) d.rows.forEach(function (r) { (r.x || "").split(";").forEach(function (x) { if (x) tags[x] = (tags[x] || 0) + 1; }); });
    var names = window.QR_INDEX_NAMES || {};
    $("index").innerHTML = '<option value="">All indices</option>' + Object.keys(tags).sort().map(function (x) {
      return '<option value="' + esc(x) + '">' + esc(names[x] || x) + " (" + tags[x] + ")</option>"; }).join("");
    $("index").style.display = Object.keys(tags).length > 1 ? "" : "none";
    $("tabs").children[0].textContent = etf ? "All ETFs" : "All stocks";
    $("rating").value = "";
    d.rows.forEach(function (r) { r.dlt = (r.sc != null && r.ps != null) ? +(r.sc - r.ps).toFixed(2) : null; });
    var cnt = {}; d.rows.forEach(function (r) { cnt[r.r] = (cnt[r.r] || 0) + 1; });
    $("dist").innerHTML = RATINGS.map(function (r) {
      return '<button data-r="' + r + '" style="background:' + RC[r] + '"><b>' + (cnt[r] || 0) + "</b>" + r + "</button>"; }).join("");
    Array.prototype.forEach.call($("dist").children, function (b) {
      b.onclick = function () { S.rating = S.rating === b.dataset.r ? "" : b.dataset.r; $("rating").value = S.rating; S.shown = PAGE; render(); };
    });
  }

  /* ---------- table ---------- */
  function rowsForView() {
    var d = data(), q = S.q.toLowerCase();
    var rows = d.rows.filter(function (r) {
      if (S.sector && (S.kind === "etfs" ? r.c : r.s) !== S.sector) return false;     /* CHANGED */
      if (S.index && (r.x || "").split(";").indexOf(S.index) < 0) return false;      /* NEW */
      if (S.rating && r.r !== S.rating) return false;
      if (q && r.t.toLowerCase().indexOf(q) < 0 && r.n.toLowerCase().indexOf(q) < 0 &&
          (r.c || "").toLowerCase().indexOf(q) < 0) return false;
      if (S.tab === "top") return r.r === "Strong Buy";
      if (S.tab === "changes") return r.pr && r.pr !== r.r;
      return true;
    });
    var k = S.sortK, dir = S.asc ? 1 : -1;
    rows.sort(function (a, b) {
      var va, vb;
      if (k[0] === "g" && k.length === 2) { va = GRADES.indexOf(a.g[+k[1]]); vb = GRADES.indexOf(b.g[+k[1]]); }
      else if (k === "r") { va = -RATINGS.indexOf(a.r); vb = -RATINGS.indexOf(b.r); if (a.r === "Not Rated") va = -99; if (b.r === "Not Rated") vb = -99; }
      else { va = a[k]; vb = b[k]; }
      if (va == null && vb == null) return 0; if (va == null) return 1; if (vb == null) return -1;
      if (typeof va === "string") return dir * va.localeCompare(vb);
      return dir * (va - vb);
    });
    return rows;
  }

  function render() {
    var d = data(); if (!d) return;
    var rows = rowsForView(), cur = d.meta.currency;
    $("count").textContent = rows.length + " stock" + (rows.length === 1 ? "" : "s");
    var html = rows.slice(0, S.shown).map(function (r) {
      var dl = r.dlt == null ? "–" : '<span class="' + (r.dlt > 0 ? "up" : r.dlt < 0 ? "down" : "") + '">' + (r.dlt > 0 ? "+" : "") + r.dlt.toFixed(2) + "</span>";
      var ch = (r.pr && r.pr !== r.r) ? ' <small>from ' + esc(r.pr) + "</small>" : "";
      if (S.kind === "etfs") {                                          /* NEW: ETF row */
        return '<tr data-t="' + esc(r.t) + '"><td><span class="tk">' + esc(r.t.replace(/\.NS$/, "")) + '</span><span class="nm">' + esc(r.n) + "</span></td>" +
          '<td class="hide-sm">' + esc(r.c) + '</td><td class="num hide-sm">' + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + "</td>" +
          '<td class="num"><b>' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</b></td><td>" + badge(r.r) + ch + "</td>" +
          '<td class="num hide-sm">' + dl + '</td><td class="num hide-sm">' + (r.er == null ? "–" : (r.er * 100).toFixed(2) + "%") +
          '</td><td class="num hide-sm">' + (r.dy == null ? "–" : (r.dy * 100).toFixed(2) + "%") + "</td>" +
          r.g.map(function (g) { return '<td class="gc">' + chip(g) + "</td>"; }).join("") + "</tr>";
      }
      var ix = (r.x || "").indexOf("NDX100") >= 0 ? '<span class="ix" title="Nasdaq-100 member">NDX</span>' : "";
      return '<tr data-t="' + esc(r.t) + '"><td><span class="tk">' + esc(r.t.replace(/\.NS$/, "")) + "</span>" + ix + '<span class="nm">' + esc(r.n) + "</span></td>" +
        '<td class="hide-sm">' + esc(r.s) + '</td><td class="num hide-sm">' + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + "</td>" +
        '<td class="num"><b>' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</b></td><td>" + badge(r.r) + ch + "</td>" +
        '<td class="num hide-sm">' + dl + '</td><td class="num hide-sm">' + (r.d || "–") + "</td>" +
        r.g.map(function (g) { return '<td class="gc">' + chip(g) + "</td>"; }).join("") + "</tr>";
    }).join("");
    document.querySelector("#tbl tbody").innerHTML = html || '<tr><td colspan="14" class="empty">Nothing matches.</td></tr>';
    $("more").parentNode.style.display = rows.length > S.shown ? "" : "none";
    Array.prototype.forEach.call(document.querySelectorAll("#tbl th"), function (th) {
      th.classList.toggle("sorted", th.dataset.k === S.sortK); th.classList.toggle("asc", th.dataset.k === S.sortK && S.asc);
    });
    Array.prototype.forEach.call(document.querySelectorAll("#dist button"), function (b) {
      b.classList.toggle("dim", !!S.rating && S.rating !== b.dataset.r);
    });
  }

  /* ---------- detail drawer ---------- */
  function sparkline(dates, vals) {
    var pts = []; vals.forEach(function (v, i) { if (v != null) pts.push([i, v]); });
    if (pts.length < 2) return '<p class="sub">Score history appears after two or more daily runs.</p>';
    var W = 580, H = 150, P = 26, n = Math.max(vals.length - 1, 1);
    function x(i) { return P + (W - 2 * P) * i / n; } function y(v) { return H - P - (H - 2 * P) * (v - 1) / 4; }
    var bands = [[4.5, 5, "--sb"], [3.5, 4.5, "--b"], [2.5, 3.5, "--h"], [1.5, 2.5, "--s"], [1, 1.5, "--ss"]].map(function (b) {
      return '<rect x="' + P + '" y="' + y(b[1]) + '" width="' + (W - 2 * P) + '" height="' + (y(b[0]) - y(b[1])) + '" fill="var(' + b[2] + ')" opacity=".08"/>'; }).join("");
    var path = pts.map(function (p, i) { return (i ? "L" : "M") + x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1); }).join("");
    var last = pts[pts.length - 1];
    return '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" width="100%">' + bands +
      [1, 2, 3, 4, 5].map(function (v) { return '<text x="4" y="' + (y(v) + 4) + '" font-size="10" fill="#5d6b78">' + v + "</text>"; }).join("") +
      '<path d="' + path + '" fill="none" stroke="#0b6e4f" stroke-width="2"/>' +
      '<circle cx="' + x(last[0]) + '" cy="' + y(last[1]) + '" r="3.5" fill="#0b6e4f"/>' +
      '<text x="' + P + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78">' + esc(dates[0]) + "</text>" +
      '<text x="' + (W - P) + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78" text-anchor="end">' + esc(dates[dates.length - 1]) + "</text></svg>";
  }

  function openDetail(t) {
    var d = data(); if (!d) return;
    var r = d.rows.filter(function (x) { return x.t === t; })[0]; if (!r) return;
    if (S.kind === "etfs") return openEtfDetail(d, r);                  /* NEW */
    var cur = d.meta.currency, fs = d.factors;
    var fcards = fs.map(function (f, i) {
      var p = r.fp[i];
      return '<div class="fcard"><div class="lbl">' + FNAMES[f] + "</div>" + chip(r.g[i]) +
        '<div class="pbar"><i style="width:' + (p == null ? 0 : p) + '%"></i></div><small>' + (p == null ? "–" : Math.round(p) + " pct") + "</small></div>";
    }).join("");
    var mrows = "", lastF = "";
    d.metrics.forEach(function (m, i) {
      var f = d.metric_factor[i];
      if (f !== lastF) { mrows += '<tr class="fh"><td colspan="3">' + FNAMES[f] + " " + chip(r.g[fs.indexOf(f)]) + "</td></tr>"; lastF = f; }
      var p = r.mp[i];
      mrows += "<tr><td>" + esc(MLABEL[m] || m) + "</td><td>" + fmtMetric(m, r.m[i], f) + "</td><td>" +
        (p == null ? "–" : '<span class="pbar"><i style="width:' + p + '%"></i></span> ' + p) + "</td></tr>";
    });
    var prev = r.ps == null ? "" : ' <span class="sub">prev ' + r.ps.toFixed(2) + (r.pr && r.pr !== r.r ? " (" + esc(r.pr) + ")" : "") + "</span>";
    $("detail").innerHTML =
      '<div class="d-head"><h2>' + esc(r.t) + " · " + esc(r.n) + '</h2><div class="meta">' + esc(r.s) + (r.i ? " · " + esc(r.i) : "") +
      " · price " + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + " · mkt cap " + fmtCap(r.mc, cur) + "</div></div>" +
      '<div class="d-score"><span class="big">' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</span>" + badge(r.r) + prev +
      (r.d ? ' <span class="sub">· ' + r.d + " day(s) at this rating</span>" : "") + "</div>" +
      (r.cap ? '<div class="capnote">Held at Hold by the weakest-link rule: <b>' + esc(r.cap) + "</b>.</div>" : "") +
      '<div id="pchart" class="pchart"><p class="sub">Loading price chart…</p></div>' +      /* NEW v2.2 */
      '<div class="fgrid">' + fcards + "</div>" +
      '<div id="kstats"></div>' +                                                               /* NEW v2.2 */
      "<h3>Score history</h3>" + sparkline(d.hist.dates, d.hist.scores[r.t] || []) +
      "<h3>Metrics</h3><p class=\"sub\">Percentile = 75% vs. sector peers + 25% vs. the whole market (100 = best).</p>" +
      '<table class="mt"><tr><th>Metric</th><th>Value</th><th>Percentile</th></tr>' + mrows + "</table>";
    showDrawer(t);
    loadChart(S.market, t);                                                                     /* NEW v2.2 */
  }

  function showDrawer(t) {                                             /* NEW (shared) */
    $("drawer").classList.add("open"); $("shade").classList.add("open"); $("drawer").setAttribute("aria-hidden", "false");
    var h = "#" + hashKey() + "/" + t;
    if (location.hash !== h) history.replaceState(null, "", h);
  }
  function hashKey() { return S.kind === "etfs" ? S.market + "-etf" : S.market; }   /* NEW */

  function openEtfDetail(d, r) {                                       /* NEW: ETF drawer */
    var cur = d.meta.currency, fs = d.factors;
    var fcards = fs.map(function (f, i) {
      var p = r.fp[i];
      return '<div class="fcard"><div class="lbl">' + FNAMES[f] + "</div>" + chip(r.g[i]) +
        '<div class="pbar"><i style="width:' + (p == null ? 0 : p) + '%"></i></div><small>' + (p == null ? "–" : Math.round(p) + " pct") + "</small></div>";
    }).join("");
    var hrows = (r.h || []).map(function (x) {
      var mk = /\.(NS|BO)$/.test(x[0]) ? "in" : "us";
      return '<tr class="go" data-m="' + mk + '" data-t="' + esc(x[0]) + '"><td><b>' + esc(x[0].replace(/\.NS$/, "")) + "</b></td><td>" +
        (x[1] * 100).toFixed(2) + "%</td><td>" + (x[2] == null ? "–" : x[2].toFixed(2)) + "</td><td>" + (x[3] ? badge(x[3]) : '<span class="sub">not rated</span>') + "</td></tr>";
    }).join("");
    var mrows = "", lastF = "";
    d.metrics.forEach(function (m, i) {
      var f = d.metric_factor[i];
      if (f !== lastF) { mrows += '<tr class="fh"><td colspan="3">' + FNAMES[f] + " " + chip(r.g[fs.indexOf(f)]) + "</td></tr>"; lastF = f; }
      var p = r.mp[i];
      mrows += "<tr><td>" + esc(MLABEL[m] || m) + "</td><td>" + fmtMetric(m, r.m[i], f) + "</td><td>" +
        (p == null ? "–" : '<span class="pbar"><i style="width:' + p + '%"></i></span> ' + p) + "</td></tr>";
    });
    var rule = {none: "no stock holdings", yahoo: "top holdings reported by Yahoo Finance"}[r.hr] || r.hr;
    $("detail").innerHTML =
      '<div class="d-head"><h2>' + esc(r.t) + " · " + esc(r.n) + '</h2><div class="meta">' + esc(r.c) +
      " · price " + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + " · assets " + fmtCap(r.aum, cur) +
      " · expense " + (r.er == null ? "–" : (r.er * 100).toFixed(2) + "%") + " · yield " + (r.dy == null ? "–" : (r.dy * 100).toFixed(2) + "%") + "</div></div>" +
      '<div class="d-score"><span class="big">' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</span>" + badge(r.r) +
      (r.ps == null ? "" : ' <span class="sub">prev ' + r.ps.toFixed(2) + "</span>") + "</div>" +
      '<div id="pchart" class="pchart"><p class="sub">Loading price chart…</p></div>' +      /* NEW v2.2 */
      '<div class="fgrid" style="grid-template-columns:repeat(6,1fr)">' + fcards + "</div>" +
      '<div id="kstats"></div>' +                                                               /* NEW v2.2 */
      "<h3>Holdings quant</h3><p class=\"sub\">Weighted average Quant Score of the holdings: <b>" + (r.hs == null ? "–" : r.hs.toFixed(2)) +
      "</b> · " + (r.hc == null ? 0 : Math.round(r.hc * 100)) + "% of weight rated · " + r.hn + " holdings (" + esc(rule) + "). Click a holding to open its rating.</p>" +
      (hrows ? '<table class="ht"><tr><th>Holding</th><th>Weight</th><th>Score</th><th>Rating</th></tr>' + hrows + "</table>" : "") +
      "<h3>Score history</h3>" + sparkline(d.hist.dates, d.hist.scores[r.t] || []) +
      "<h3>Metrics</h3><p class=\"sub\">Percentile vs. the other ETFs of this market (100 = best).</p>" +
      '<table class="mt"><tr><th>Metric</th><th>Value</th><th>Percentile</th></tr>' + mrows + "</table>";
    Array.prototype.forEach.call(document.querySelectorAll("#detail tr.go"), function (tr) {
      tr.onclick = function () {
        var m = tr.dataset.m, t = tr.dataset.t;
        if ((window.QR_MARKETS || []).indexOf(m) < 0) return;
        history.replaceState(null, "", "#" + m + "/" + t);
        closeDrawerOnly(); setMarket(m, "stocks");
      };
    });
    showDrawer(r.t);
    loadChart(S.market, r.t);                                                                   /* NEW v2.2 */
  }
  function closeDrawerOnly() { $("drawer").classList.remove("open"); $("shade").classList.remove("open"); }
  function closeDetail() {
    $("drawer").classList.remove("open"); $("shade").classList.remove("open"); $("drawer").setAttribute("aria-hidden", "true");
    history.replaceState(null, "", "#" + hashKey());
  }
  function openFromHash() {
    var h = location.hash.replace("#", "").split("/");
    if (h[1]) openDetail(decodeURIComponent(h[1]));
  }
  function parseHash() {                                               /* NEW: #us, #us-etf, #in-etf/NIFTYBEES.NS */
    var h = location.hash.replace("#", "").split("/")[0].split("-");
    return {m: h[0], kind: h[1] === "etf" ? "etfs" : "stocks"};
  }

  /* ---------- NEW v2.2: price chart + key statistics ---------- */
  var RANGES = ["1D", "5D", "1M", "6M", "YTD", "1Y", "5Y", "All"];
  var CH = {p: null, range: "1D"};
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function safeName(t) { return t.replace(/[^A-Za-z0-9.\-]/g, "_"); }      /* = charts.safe_name() */
  function fmtD(s) { var p = s.split("-"); return MON[+p[1] - 1] + " " + (+p[2] || "") + (p[0] ? ", " + p[0] : ""); }
  function hhmm(m) { return ("0" + Math.floor(m / 60)).slice(-2) + ":" + ("0" + (m % 60)).slice(-2); }

  function loadChart(m, t) {
    window.QR_CHART = window.QR_CHART || {};
    var done = function () {
      if ($("pchart") && $("detail").dataset.t === t) {
        CH.p = window.QR_CHART[t] || null;
        if (!CH.p) { $("pchart").innerHTML = '<p class="sub">No price chart for this ticker yet (built by the nightly job).</p>'; return; }
        CH.range = (CH.p.intraday && CH.p.intraday.days.length) ? "1D" : "1Y";
        drawChart(); drawStats();
      }
    };
    $("detail").dataset.t = t;
    if (window.QR_CHART[t]) return done();
    var s = document.createElement("script");
    s.src = "data/charts/" + m + "/" + encodeURIComponent(safeName(t)) + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = done; s.onerror = done;
    document.body.appendChild(s);
  }

  function decodeDaily(e) {                      /* {s, g:[day gaps], c:[closes]} -> dates[], closes[] */
    var d = new Date(e.s + "T00:00:00Z"), dates = [];
    e.g.forEach(function (g) { d = new Date(d.getTime() + g * 864e5); dates.push(d.toISOString().slice(0, 10)); });
    return {d: dates, c: e.c};
  }

  function series(p, range) {
    var cur = p.cur === "INR" ? "₹" : "$";
    if (range === "1D" || range === "5D") {
      var days = p.intraday.days.slice(range === "1D" ? -1 : -5), x = [], y = [], lab = [];
      days.forEach(function (day) {
        day.m.forEach(function (m, i) { y.push(day.c[i]); lab.push((range === "5D" ? fmtD(day.d).replace(/, \d+$/, "") + " " : "") + hhmm(m)); });
      });
      return {y: y, lab: lab, base: days[0].pc, baseLbl: "Prev close", cur: cur,
              last: range === "1D" ? fmtD(days[0].d) + " " + hhmm(days[0].m[days[0].m.length - 1]) : lab[lab.length - 1]};
    }
    if (range === "All") {
      return {y: p.monthly.c, lab: p.monthly.d.map(function (s) { return fmtD(s + "-").replace(" ,", ""); }),
              base: p.monthly.c[0], baseLbl: "Start", cur: cur, last: fmtD(p.monthly.d[p.monthly.d.length - 1] + "-").replace(" ,", "")};
    }
    var dd = decodeDaily(p.daily), n = dd.d.length, last = new Date(dd.d[n - 1] + "T00:00:00Z"), start = 0;
    var back = {"1M": 31, "6M": 183, "1Y": 366, "5Y": 99999}[range];
    if (range === "YTD") { var yr = dd.d[n - 1].slice(0, 4); while (start < n && dd.d[start].slice(0, 4) < yr) start++; }
    else { var lim = new Date(last.getTime() - back * 864e5).toISOString().slice(0, 10); while (start < n && dd.d[start] < lim) start++; }
    var base = start > 0 ? dd.c[start - 1] : dd.c[0];
    return {y: dd.c.slice(start), lab: dd.d.slice(start).map(fmtD), base: base,
            baseLbl: range === "YTD" ? "Prev year close" : "Start", cur: cur, last: fmtD(dd.d[n - 1])};
  }

  function niceStep(span) {
    var raw = span / 4, mag = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / mag;
    return (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
  }

  function drawChart() {
    var p = CH.p, box = $("pchart"); if (!p || !box) return;
    var hasIntra = p.intraday && p.intraday.days.length, hasAll = p.monthly && p.monthly.c.length > 1;
    var s = series(p, CH.range), n = s.y.length;
    var W = Math.max(320, box.clientWidth || 580), H = 250, L = 6, R = 64, T = 12, B = 22;
    var lo = Math.min.apply(null, s.y.concat([s.base])), hi = Math.max.apply(null, s.y.concat([s.base]));
    var padv = (hi - lo) * 0.06 || hi * 0.01 || 1; lo -= padv; hi += padv;
    var X = function (i) { return L + (W - L - R) * (n < 2 ? 0 : i / (n - 1)); };
    var Y = function (v) { return T + (H - T - B) * (1 - (v - lo) / (hi - lo)); };
    var yb = Y(s.base), lastV = s.y[n - 1], up = lastV >= s.base;
    var chg = lastV - s.base, pct = s.base ? chg / s.base * 100 : 0;
    var line = s.y.map(function (v, i) { return (i ? "L" : "M") + X(i).toFixed(1) + "," + Y(v).toFixed(1); }).join("");
    var area = line + "L" + X(n - 1).toFixed(1) + "," + yb.toFixed(1) + "L" + X(0).toFixed(1) + "," + yb.toFixed(1) + "Z";
    var step = niceStep(hi - lo), grid = "";
    for (var g = Math.ceil(lo / step) * step; g <= hi; g += step) {
      var gy = Y(g), clash = Math.abs(gy - yb) < 15 || Math.abs(gy - Y(lastV)) < 15;   /* keep tags readable */
      grid += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + gy + '" y2="' + gy + '" class="cg"/>' +
              (clash ? "" : '<text x="' + (W - R + 6) + '" y="' + (gy + 4) + '" class="cy">' + fmtNum(g, 2) + "</text>");
    }
    var xl = "";
    [0, 0.25, 0.5, 0.75].forEach(function (f, k) {
      var i = Math.round(f * (n - 1));
      xl += '<text x="' + X(i) + '" y="' + (H - 6) + '" class="cx"' + (k === 0 ? ' style="text-anchor:start"' : "") + ">" + esc(s.lab[i] || "") + "</text>";
    });
    var btns = RANGES.map(function (rg) {
      var dis = ((rg === "1D" || rg === "5D") && !hasIntra) || (rg === "All" && !hasAll);
      return '<button data-rg="' + rg + '"' + (rg === CH.range ? ' class="on"' : "") + (dis ? " disabled" : "") + ">" + rg + "</button>";
    }).join("");
    box.innerHTML =
      '<div class="ch-top"><div><span class="ch-px">' + s.cur + fmtNum(lastV, 2) + '</span> <span class="' + (up ? "up" : "down") + '">' +
      (chg >= 0 ? "+" : "") + fmtNum(chg, 2) + " (" + (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%)</span> <span class=\"sub\">" + CH.range + " · " + esc(s.last) + "</span></div>" +
      '<div class="ch-rg">' + btns + "</div></div>" +
      '<svg id="psvg" viewBox="0 0 ' + W + " " + H + '" width="100%" height="' + H + '">' +
      '<defs><clipPath id="cUp"><rect x="0" y="0" width="' + W + '" height="' + yb + '"/></clipPath>' +
      '<clipPath id="cDn"><rect x="0" y="' + yb + '" width="' + W + '" height="' + (H - yb) + '"/></clipPath>' +
      '<linearGradient id="gUp" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0b8a5a" stop-opacity=".35"/><stop offset="1" stop-color="#0b8a5a" stop-opacity=".04"/></linearGradient>' +
      '<linearGradient id="gDn" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#d33a2c" stop-opacity=".35"/><stop offset="1" stop-color="#d33a2c" stop-opacity=".04"/></linearGradient></defs>' +
      grid + xl +
      '<path d="' + area + '" fill="url(#gUp)" clip-path="url(#cUp)"/><path d="' + area + '" fill="url(#gDn)" clip-path="url(#cDn)"/>' +
      '<path d="' + line + '" fill="none" stroke="#0b8a5a" stroke-width="1.6" clip-path="url(#cUp)"/>' +
      '<path d="' + line + '" fill="none" stroke="#d33a2c" stroke-width="1.6" clip-path="url(#cDn)"/>' +
      '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + yb + '" y2="' + yb + '" class="cb"/>' +
      '<g class="tag"><rect x="' + (W - R + 2) + '" y="' + (yb - 9) + '" width="' + (R - 4) + '" height="18" rx="3" fill="#3d4650"/>' +
      '<text x="' + (W - R / 2) + '" y="' + (yb + 4) + '">' + fmtNum(s.base, 2) + "</text></g>" +
      '<circle cx="' + X(n - 1) + '" cy="' + Y(lastV) + '" r="3.5" fill="' + (up ? "#0b8a5a" : "#d33a2c") + '"/>' +
      '<g class="tag"><rect x="' + (W - R + 2) + '" y="' + (Y(lastV) - 9) + '" width="' + (R - 4) + '" height="18" rx="3" fill="' + (up ? "#0b8a5a" : "#d33a2c") + '"/>' +
      '<text x="' + (W - R / 2) + '" y="' + (Y(lastV) + 4) + '">' + fmtNum(lastV, 2) + "</text></g>" +
      '<g id="hov" style="display:none"><line id="hl" y1="' + T + '" y2="' + (H - B) + '" class="ch"/><circle id="hc" r="4"/>' +
      '<rect id="hb" y="0" height="18" rx="3" fill="#14202b"/><text id="ht" y="13" fill="#fff" font-size="11" text-anchor="middle"></text></g>' +
      '<rect x="' + L + '" y="' + T + '" width="' + (W - L - R) + '" height="' + (H - T - B) + '" fill="transparent" id="hz"/></svg>' +
      '<div class="ch-foot sub">Dashed line: ' + esc(s.baseLbl) + " " + s.cur + fmtNum(s.base, 2) +
      (CH.range === "1D" || CH.range === "5D" ? " · 5-minute prices, exchange time" : CH.range === "All" ? " · monthly closes" : " · daily closes") + "</div>";
    Array.prototype.forEach.call(box.querySelectorAll(".ch-rg button"), function (b) {
      b.onclick = function () { if (!b.disabled) { CH.range = b.dataset.rg; drawChart(); } };
    });
    var svg = $("psvg"), hz = $("hz");
    function move(ev) {
      var pt = ev.touches ? ev.touches[0] : ev, rc = svg.getBoundingClientRect();
      var mx = (pt.clientX - rc.left) * W / rc.width;
      var i = Math.max(0, Math.min(n - 1, Math.round((mx - L) / (W - L - R) * (n - 1))));
      var cx = X(i), cy = Y(s.y[i]), txt = s.cur + fmtNum(s.y[i], 2) + "  " + (s.lab[i] || "");
      $("hov").style.display = ""; $("hl").setAttribute("x1", cx); $("hl").setAttribute("x2", cx);
      $("hc").setAttribute("cx", cx); $("hc").setAttribute("cy", cy); $("hc").setAttribute("fill", s.y[i] >= s.base ? "#0b8a5a" : "#d33a2c");
      var tw = txt.length * 6.2 + 14, tx = Math.max(tw / 2, Math.min(W - R - tw / 2, cx));
      $("hb").setAttribute("x", tx - tw / 2); $("hb").setAttribute("width", tw); $("ht").setAttribute("x", tx); $("ht").textContent = txt;
    }
    hz.addEventListener("mousemove", move); hz.addEventListener("touchmove", move, {passive: true});
    hz.addEventListener("mouseleave", function () { $("hov").style.display = "none"; });
  }

  function drawStats() {
    var p = CH.p, box = $("kstats"); if (!p || !box) return;
    var html = '<h3>Key statistics</h3><div class="kgrid">' + p.stats.map(function (sec) {
      return '<div class="kcard"><h4>' + esc(sec.h) + '</h4><table class="kt">' + sec.rows.map(function (r) {
        return "<tr><td>" + esc(r[0]) + "</td><td>" + esc(r[1]) + "</td></tr>"; }).join("") + "</table></div>";
    }).join("") + "</div>";
    if (p.divs && p.divs.length) {
      var cur = p.cur === "INR" ? "₹" : "$";
      html += '<h4 class="kdh">Recent dividends</h4><table class="kt kdiv"><tr><th>Ex-date</th><th>Amount</th></tr>' +
        p.divs.slice().reverse().slice(0, 8).map(function (d) { return "<tr><td>" + fmtD(d[0]) + "</td><td>" + cur + fmtNum(d[1], d[1] < 1 ? 4 : 2) + "</td></tr>"; }).join("") + "</table>";
    }
    box.innerHTML = html;
  }
  window.addEventListener("resize", function () { if ($("drawer").classList.contains("open")) drawChart(); });

  /* ---------- wiring ---------- */
  function init() {
    var ms = window.QR_MARKETS || [];
    var NAMES = {us: "🇺🇸 US", "in": "🇮🇳 India"};
    $("markets").innerHTML = ms.map(function (m) { return '<button data-m="' + m + '">' + (NAMES[m] || m) + "</button>"; }).join("");
    Array.prototype.forEach.call($("markets").children, function (b) { b.onclick = function () { history.replaceState(null, "", "#" + b.dataset.m + (S.kind === "etfs" && hasEtf(b.dataset.m) ? "-etf" : "")); setMarket(b.dataset.m, S.kind); }; });
    Array.prototype.forEach.call($("kinds").children, function (b) {     /* NEW */
      b.onclick = function () { if (b.disabled) return; history.replaceState(null, "", "#" + S.market + (b.dataset.k === "etfs" ? "-etf" : "")); setMarket(S.market, b.dataset.k); };
    });
    $("index").onchange = function () { S.index = this.value; S.shown = PAGE; render(); };   /* NEW */
    $("built").textContent = window.QR_BUILT ? "Site built " + window.QR_BUILT : "";
    $("q").oninput = function () { S.q = this.value; S.shown = PAGE; render(); };
    $("sector").onchange = function () { S.sector = this.value; S.shown = PAGE; render(); };
    $("rating").onchange = function () { S.rating = this.value; S.shown = PAGE; render(); };
    $("more").onclick = function () { S.shown += PAGE; render(); };
    Array.prototype.forEach.call($("tabs").children, function (b) {
      b.onclick = function () { S.tab = b.dataset.tab; S.shown = PAGE;
        Array.prototype.forEach.call($("tabs").children, function (x) { x.classList.toggle("on", x === b); }); render(); };
    });
    document.querySelector("#tbl tbody").onclick = function (e) { var tr = e.target.closest("tr[data-t]"); if (tr) openDetail(tr.dataset.t); };
    $("close").onclick = closeDetail; $("shade").onclick = closeDetail;
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeDetail(); });
    if (!ms.length) { $("asof").textContent = "No data yet – run the nightly job."; return; }
    var ph = parseHash();                                                /* CHANGED */
    setMarket(ms.indexOf(ph.m) >= 0 ? ph.m : ms[0], ph.kind);
  }
  document.addEventListener("DOMContentLoaded", init);
})();
