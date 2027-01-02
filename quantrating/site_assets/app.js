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
             ["v", "Vol 1Y", "num hide-sm", "1-year volatility; dot = 20-day volatility regime"],      /* NEW v2.4 */
             ["ne", "Earnings", "hide-sm", "Next earnings date (~ = estimated date; BMO before open, AMC after close)"],  /* NEW v2.5 */
             ["g0", "Val", "gh", "Value"], ["g1", "Gro", "gh", "Growth"], ["g2", "Pro", "gh", "Profitability"],
             ["g3", "Mom", "gh", "Momentum"], ["g4", "Rev", "gh", "EPS Revisions"]],
    etfs: [["t", "ETF"], ["c", "Category", "hide-sm"], ["px", "Price", "num hide-sm"], ["sc", "Score", "num"],
           ["r", "Rating"], ["dlt", "Δ 1d", "num hide-sm"], ["er", "Exp.", "num hide-sm"], ["dy", "Yield", "num hide-sm"],
           ["v", "Vol 1Y", "num hide-sm", "1-year volatility; dot = 20-day volatility regime"],        /* NEW v2.4 */
           ["g0", "Mom", "gh", "Momentum"], ["g1", "Exp", "gh", "Expenses"], ["g2", "Div", "gh", "Dividends"],
           ["g3", "Risk", "gh", "Risk"], ["g4", "Liq", "gh", "Liquidity"], ["g5", "Hold", "gh", "Holdings quant score"]]
  };
  var PAGE = 100;
  var S = {market: null, kind: "stocks", index: "", volr: "", earn: 0, tab: "all", q: "", sector: "", rating: "", sortK: "sc", asc: false, shown: PAGE};
  /* NEW v2.4: volatility regime colours + table cell */
  var VREG = {Calm: "#4f9d74", Normal: "#9aa5b1", Elevated: "#d9a21b", Extreme: "#b3261e"};
  function volCell(r) {
    if (r.v == null) return '<td class="num hide-sm">–</td>';
    var tip = "1y " + (r.v * 100).toFixed(1) + "% · 20d " + (r.v20 == null ? "–" : (r.v20 * 100).toFixed(1) + "%") +
              (r.vr ? " · " + r.vr + (r.vp == null ? "" : " (" + r.vp + "th pct of own history)") : "");
    return '<td class="num hide-sm" title="' + esc(tip) + '">' + (r.v * 100).toFixed(1) + "%" +
           (r.vr ? ' <span class="vd" style="background:' + (VREG[r.vr] || "#9aa5b1") + '"></span>' : "") + "</td>";
  }

  /* NEW v2.5: earnings helpers */
  var TML = {BMO: "before market open", AMC: "after market close", DMH: "during market hours", "": "time not announced"};
  function todayIso() { var n = new Date(); return new Date(n.getTime() - n.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); }
  function daysTo(iso) { return iso ? Math.round((Date.parse(iso + "T00:00:00Z") - Date.parse(todayIso() + "T00:00:00Z")) / 864e5) : null; }
  function ordn(n) { n = Math.round(n); var s = (n % 100 >= 11 && n % 100 <= 13) ? "th" : ({1: "st", 2: "nd", 3: "rd"}[n % 10] || "th"); return n + s; }
  function earnCell(r) {
    if (!r.ne) return '<td class="hide-sm">–</td>';
    var dd = daysTo(r.ne), p = r.ne.split("-");
    var when = dd < 0 ? "reported?" : dd === 0 ? "today" : dd === 1 ? "tomorrow" : "in " + dd + "d";
    var tip = fmtD(r.ne) + " · " + TML[r.et || ""] + (r.ee === 1 ? " · estimated date" : r.ee === 0 ? " · confirmed" : "");
    return '<td class="hide-sm ecell' + (dd >= 0 && dd <= 7 ? " soon" : "") + '" title="' + esc(tip) + '">' +
      (r.ee === 1 ? "~" : "") + MON[+p[1] - 1] + " " + (+p[2]) + (r.et ? ' <span class="etm">' + r.et + "</span>" : "") +
      '<small>' + when + "</small></td>";
  }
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
    S.market = m; S.sector = ""; S.rating = ""; S.index = ""; S.volr = ""; S.shown = PAGE;
    if ($("volr")) $("volr").value = "";                                                    /* NEW v2.4 */
    S.earn = 0; if ($("earnf")) $("earnf").value = "0";                                     /* NEW v2.5 */
    S.kind = (kind === "etfs" && hasEtf(m)) ? "etfs" : "stocks";
    if (S.kind === "etfs" && S.sortK[0] === "g") S.sortK = "sc";
    Array.prototype.forEach.call($("markets").children, function (b) { b.classList.toggle("on", b.dataset.m === m); });
    Array.prototype.forEach.call($("kinds").children, function (b) {
      b.classList.toggle("on", b.dataset.k === S.kind);
      b.disabled = b.dataset.k === "etfs" && !hasEtf(m);
    });
    buildHead();
    loadSignals(m, function () { if (S.tab === "signals") render(); });   /* NEW v2.6: small file, prefetch */
    loadResearch(m, function () { if (S.tab === "research") render(); });  /* NEW v2.8 */
    loadMarket(key(), function () { initMarket(); render(); openFromHash(); });
  }

  function buildHead() {                                              /* NEW */
    $("thead").innerHTML = COLS[S.kind].map(function (c) {
      return '<th data-k="' + c[0] + '"' + (c[2] ? ' class="' + c[2] + '"' : "") + (c[3] ? ' title="' + c[3] + '"' : "") + ">" + c[1] + "</th>";
    }).join("");
    Array.prototype.forEach.call(document.querySelectorAll("#tbl th"), function (th) {
      th.onclick = function () { var k = th.dataset.k; if (S.sortK === k) S.asc = !S.asc; else { S.sortK = k; S.asc = (k === "t" || k === "s" || k === "c" || k === "er" || k === "ne"); } render(); };
    });
  }

  function initMarket() {
    var d = data(), meta = d.meta;
    var etf = S.kind === "etfs";                                         /* CHANGED: ETF view */
    $("title").textContent = "Quant Ratings · " + meta.name + (etf ? " · ETFs" : "");
    $("sigtab").style.display = etf ? "none" : "";                                 /* NEW v2.6: stocks only */
    if ($("restab")) $("restab").style.display = etf ? "none" : "";                 /* NEW v2.8 */
    if (etf && (S.tab === "signals" || S.tab === "research")) {
      S.tab = "all";
      Array.prototype.forEach.call($("tabs").children, function (x) { x.classList.toggle("on", x.dataset.tab === "all"); });
    }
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
    $("earnf").style.display = etf ? "none" : "";                                 /* NEW v2.5: stocks only */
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
      if (S.volr && r.vr !== S.volr) return false;                                      /* NEW v2.4 */
      if (S.earn && S.kind !== "etfs") {                                                /* NEW v2.5 */
        var ed = daysTo(r.ne); if (ed == null || ed < 0 || ed > S.earn) return false;
      }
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
    var sigView = S.tab === "signals" && S.kind !== "etfs";                 /* NEW v2.6 */
    var resView = S.tab === "research" && S.kind !== "etfs";                /* NEW v2.8 */
    [".filters", ".tablewrap", ".more"].forEach(function (q) { var el = document.querySelector(q); if (el) el.style.display = (sigView || resView) ? "none" : ""; });
    $("signals").style.display = sigView ? "" : "none";
    if ($("research")) $("research").style.display = resView ? "" : "none";
    if (sigView) return renderSignals();
    if (resView) return renderResearch();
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
          '</td><td class="num hide-sm">' + (r.dy == null ? "–" : (r.dy * 100).toFixed(2) + "%") + "</td>" + volCell(r) +
          r.g.map(function (g) { return '<td class="gc">' + chip(g) + "</td>"; }).join("") + "</tr>";
      }
      var ix = (r.x || "").indexOf("NDX100") >= 0 ? '<span class="ix" title="Nasdaq-100 member">NDX</span>' : "";
      return '<tr data-t="' + esc(r.t) + '"><td><span class="tk">' + esc(r.t.replace(/\.NS$/, "")) + "</span>" + ix + '<span class="nm">' + esc(r.n) + "</span></td>" +
        '<td class="hide-sm">' + esc(r.s) + '</td><td class="num hide-sm">' + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + "</td>" +
        '<td class="num"><b>' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</b></td><td>" + badge(r.r) + ch +
        (r.hd ? ' <span class="hmark" title="Rating kept by hysteresis (today\'s score alone: ' + esc(r.rr || "") + ')">≈</span>' : "") + "</td>" +   /* NEW v2.8 */
        '<td class="num hide-sm">' + dl + '</td><td class="num hide-sm">' + (r.d || "–") + "</td>" + volCell(r) + earnCell(r) +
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
      '<path d="' + path + '" fill="none" stroke="#b8860b" stroke-width="2"/>' +
      '<circle cx="' + x(last[0]) + '" cy="' + y(last[1]) + '" r="3.5" fill="#b8860b"/>' +
      '<text x="' + P + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78">' + esc(dates[0]) + "</text>" +
      '<text x="' + (W - P) + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78" text-anchor="end">' + esc(dates[dates.length - 1]) + "</text></svg>";
  }

  /* ---------- NEW v2.8 (S3): explain the score as a waterfall ---------- */
  function explainHTML(d, r) {
    var x = r.xp; if (!x) return "";
    var m = d.meta, fs = d.factors, W = 600, H = 230, T = 22, B = 46;
    var bars = [{l: "average", v: 50, tot: true}], cur = 50, wm = 50;
    var SH = {value: "Value", growth: "Growth", profitability: "Profit.", momentum: "Momentum", revisions: "Revisions"};
    fs.forEach(function (f, i) { if (x.c[i] != null) { bars.push({l: SH[f] || FNAMES[f], g: r.g[i], v: x.c[i]}); wm += x.c[i]; } });
    if (x.ra != null && x.sa != null) { bars.push({l: "risk", v: x.ra}); bars.push({l: "size", v: x.sa}); }
    else if (x.cm != null) bars.push({l: "risk + size", v: x.cm - wm});
    bars.push({l: "composite", v: x.cm, tot: true});
    var vals = [50, x.cm], run = 50;
    bars.slice(1, -1).forEach(function (b) { run += b.v; vals.push(run); });
    var lo = Math.min(40, Math.min.apply(null, vals) - 4), hi = Math.max.apply(null, vals) + 6;
    var bw = (W - 20) / bars.length, Y = function (v) { return T + (H - T - B) * (1 - (v - lo) / (hi - lo)); };
    var svg = "";
    bars.forEach(function (b, i) {
      var x0 = 10 + i * bw + 6, w = bw - 12, a, z, col;
      if (b.tot) { a = lo; z = b.v; col = i ? "#1f5fa8" : "#9aa5b1"; cur = b.v; }
      else { a = cur; z = cur + b.v; col = b.v >= 0 ? "#2f8f5b" : "#b3261e"; cur = z; }
      var y1 = Y(Math.max(a, z)), h = Math.max(2, Math.abs(Y(a) - Y(z)));
      svg += '<rect x="' + x0 + '" y="' + y1 + '" width="' + w + '" height="' + h + '" rx="3" fill="' + col + '"/>' +
        '<text x="' + (x0 + w / 2) + '" y="' + (y1 - 5) + '" text-anchor="middle" font-size="11" font-weight="700" fill="' + (b.tot ? "#14202b" : col) + '">' +
        (b.tot ? b.v.toFixed(1) : (b.v >= 0 ? "+" : "") + b.v.toFixed(1)) + "</text>" +
        '<text x="' + (x0 + w / 2) + '" y="' + (H - B + 16) + '" text-anchor="middle" font-size="10.5" fill="#3d4a56">' + esc(b.l) + "</text>" +
        (b.g ? '<text x="' + (x0 + w / 2) + '" y="' + (H - B + 30) + '" text-anchor="middle" font-size="10.5" font-weight="700" fill="#3d4a56">' + esc(b.g) + "</text>" : "");
    });
    var raw = x.z == null ? null : 3 + 2 * Math.tanh(m.score_k * x.z);
    var note = "z = (" + x.cm.toFixed(2) + " − " + (m.comp_mean == null ? "?" : m.comp_mean.toFixed(2)) + ") / " + (m.comp_sd == null ? "?" : m.comp_sd.toFixed(2)) +
      (x.z == null ? "" : " = " + x.z.toFixed(2) + " → 3 + 2·tanh(" + m.score_k + "·z) = <b>" + raw.toFixed(2) + "</b>");
    if (r.cap) note += " → capped at " + m.hold_cap + " (" + esc(r.cap) + ")";
    if (r.hd) note += '<br><span class="held">Rating kept at <b>' + esc(r.r) + "</b> by hysteresis: today's score alone gives " + esc(r.rr || "") +
      " (a rating changes once the score is more than " + m.hysteresis + " past the band edge).</span>";
    return "<h3>Why this score</h3><p class=\"sub\">Each factor adds (weight share) × (its percentile − 50) to an average stock's 50; " +
      "the risk and size adjustments follow; the composite is then compared with the market.</p>" +
      '<svg class="wfall" viewBox="0 0 ' + W + " " + H + '" width="100%">' + svg + "</svg><p class=\"sub\">" + note + "</p>";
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
    var mrows = "", lastF = "", mark = {};                              /* NEW v2.8: best / weakest metrics */
    fs.forEach(function (f) {
      var ix = []; d.metric_factor.forEach(function (mf, i) { if (mf === f && r.mp[i] != null) ix.push(i); });
      ix.sort(function (a, b) { return r.mp[b] - r.mp[a]; });
      if (ix.length > 2) { ix.slice(0, 2).forEach(function (i) { mark[i] = "best"; }); ix.slice(-2).forEach(function (i) { mark[i] = "worst"; }); }
    });
    d.metrics.forEach(function (m, i) {
      var f = d.metric_factor[i];
      if (f !== lastF) { mrows += '<tr class="fh"><td colspan="3">' + FNAMES[f] + " " + chip(r.g[fs.indexOf(f)]) + "</td></tr>"; lastF = f; }
      var p = r.mp[i];
      mrows += '<tr' + (mark[i] ? ' class="mk-' + mark[i] + '"' : "") + "><td>" + esc(MLABEL[m] || m) + (mark[i] === "best" ? ' <span class="mk up">▲</span>' : mark[i] === "worst" ? ' <span class="mk down">▼</span>' : "") +
        "</td><td>" + fmtMetric(m, r.m[i], f) + "</td><td>" +
        (p == null ? "–" : '<span class="pbar"><i style="width:' + p + '%"></i></span> ' + p) + "</td></tr>";
    });
    var prev = r.ps == null ? "" : ' <span class="sub">prev ' + r.ps.toFixed(2) + (r.pr && r.pr !== r.r ? " (" + esc(r.pr) + ")" : "") + "</span>";
    $("detail").innerHTML =
      '<div class="d-head"><h2>' + esc(r.t) + " · " + esc(r.n) + '</h2><div class="meta">' + esc(r.s) + (r.i ? " · " + esc(r.i) : "") +
      " · price " + (cur === "INR" ? "₹" : "$") + fmtNum(r.px, 2) + " · mkt cap " + fmtCap(r.mc, cur) + "</div></div>" +
      '<div class="d-score"><span class="big">' + (r.sc == null ? "–" : r.sc.toFixed(2)) + "</span>" + badge(r.r) + prev +
      (r.d ? ' <span class="sub">· ' + r.d + " day(s) at this rating</span>" : "") + "</div>" +
      (r.cap ? '<div class="capnote">Held at Hold by the weakest-link rule: <b>' + esc(r.cap) + "</b>.</div>" : "") +
      sigBadge(r.t, cur) +                                                                        /* NEW v2.6 */
      '<div id="pchart" class="pchart"><p class="sub">Loading price chart…</p></div>' +      /* NEW v2.2 */
      '<div class="fgrid">' + fcards + "</div>" +
      '<div class="xpl">' + explainHTML(d, r) + "</div>" +                                        /* NEW v2.8 (S3) */
      '<div id="kstats"></div>' +                                                               /* NEW v2.2 */
      '<div id="earn" class="earn"></div>' +                                                    /* NEW v2.5 */
      '<div id="qhist" class="qhist"><h3>Quant rating history</h3><p class="sub">Loading…</p></div>' +   /* CHANGED v2.3 */
      "<h3>Metrics</h3><p class=\"sub\">Percentile vs. industry peers (weight n/(n+" + (d.meta.industry_k || 20) + ")), then 75% sector + 25% market (100 = best). ▲ strongest and ▼ weakest two of each factor.</p>" +
      '<table class="mt"><tr><th>Metric</th><th>Value</th><th>Percentile</th></tr>' + mrows + "</table>";
    showDrawer(t);
    loadChart(S.market, t);                                                                     /* NEW v2.2 */
    loadHist(key(), t, d.hist.dates, d.hist.scores[t] || []);                                   /* NEW v2.3 */
  }

  /* ---------- NEW v2.8 (S1): research - does the score predict returns? ---------- */
  var RESH = null;
  function loadBacktest(m, cb) {                                       /* NEW v2.9 */
    window.QR_BT = window.QR_BT || {};
    if (m in window.QR_BT) return cb && cb();
    var s = document.createElement("script");
    s.src = "data/backtest_" + m + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = function () { if (!(m in window.QR_BT)) window.QR_BT[m] = null; if (cb) cb(); };
    s.onerror = function () { window.QR_BT[m] = null; if (cb) cb(); };
    document.body.appendChild(s);
  }
  function loadResearch(m, cb) {
    loadBacktest(m, function () { if (S.tab === "research") render(); });
    window.QR_RES = window.QR_RES || {};
    if (m in window.QR_RES) return cb && cb();
    var s = document.createElement("script");
    s.src = "data/research_" + m + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = function () { if (!(m in window.QR_RES)) window.QR_RES[m] = null; if (cb) cb(); };
    s.onerror = function () { window.QR_RES[m] = null; if (cb) cb(); };
    document.body.appendChild(s);
  }
  function hbars(labels, vals, fmt) {                                  /* signed horizontal bars */
    var mx = Math.max.apply(null, vals.map(function (v) { return Math.abs(v || 0); }).concat([1e-9]));
    return '<table class="rbars">' + labels.map(function (l, i) {
      var v = vals[i], w = v == null ? 0 : Math.abs(v) / mx * 48;
      return "<tr><td>" + esc(l) + '</td><td class="rbc"><span class="rbz"></span>' + (v == null ? "" :
        '<i class="' + (v >= 0 ? "pos" : "neg") + '" style="width:' + w + "%;" + (v >= 0 ? "left:50%" : "right:50%") + '"></i>') +
        '</td><td class="num">' + (v == null ? "–" : fmt(v)) + "</td></tr>";
    }).join("") + "</table>";
  }
  function renderResearch() {
    var box = $("research"), rep = (window.QR_RES || {})[S.market];
    if (!rep) { box.innerHTML = '<p class="sub">No research report yet: it is built by the nightly job from history/.</p>'; return; }
    var pc = function (v) { return v == null ? "–" : (v > 0 ? "+" : "") + (v * 100).toFixed(2) + "%"; };
    var nm = function (v, d) { return v == null ? "–" : (v > 0 ? "+" : "") + v.toFixed(d == null ? 3 : d); };
    var hs = rep.horizons.filter(function (h) { return h.n_dates; });
    if (RESH == null || !hs.some(function (h) { return h.h === RESH; })) RESH = hs.length ? hs[hs.length - 1].h : null;
    var stat = {collecting: "collecting history – no complete return windows yet", early: "early – too few independent dates for conclusions", ok: "enough independent dates for a first read"}[rep.status];
    var html = '<div class="rhead"><h3>Does the quant score predict returns?</h3><p class="sub">Point-in-time test on ' + rep.n_priced + " priced nights (" +
      esc(rep.first || "–") + " → " + esc(rep.last || "–") + "). Status: <b>" + esc(stat || rep.status) + "</b>. Returns are measured against " +
      (hs.length && hs[0].basis === "index" ? "the index" : "the universe average (index closes are stored from v2.8 on)") + ".</p></div>";
    html += '<table class="stab rtab"><tr><th>Horizon</th><th>Dates</th><th>Independent</th><th>Mean rank IC</th><th>IC t-stat</th><th>IC &gt; 0</th><th>Top − bottom quintile</th></tr>' +
      rep.horizons.map(function (h) {
        if (!h.n_dates) return '<tr class="dim"><td>' + h.h + ' d</td><td colspan="6" class="sub">waiting: needs ' + h.h + " trading days after a rating date</td></tr>";
        return '<tr data-h="' + h.h + '"' + (h.h === RESH ? ' class="on"' : "") + "><td><b>" + h.h + " d</b></td><td>" + h.n_dates + "</td><td>" + h.n_independent + "</td><td>" +
          nm(h.mean_ic) + "</td><td>" + nm(h.t_stat, 2) + "</td><td>" + (h.hit_rate == null ? "–" : Math.round(h.hit_rate * 100) + "%") + "</td><td>" + pc(h.spread) + "</td></tr>";
      }).join("") + "</table>";
    var H = rep.horizons.filter(function (h) { return h.h === RESH; })[0];
    if (H) {
      var ics = H.dates.filter(function (x) { return x.ic != null; });
      html += '<div class="rgrid"><div class="rcard"><h4>Score quintiles · ' + H.h + "-day excess return</h4>" +
        hbars(["Q1 lowest", "Q2", "Q3", "Q4", "Q5 highest"], H.quantiles, pc) + "</div>" +
        '<div class="rcard"><h4>By rating · ' + H.h + "-day excess return</h4>" +
        hbars(Object.keys(H.by_rating), Object.keys(H.by_rating).map(function (k) { return H.by_rating[k]; }), pc) + "</div>" +
        '<div class="rcard"><h4>Factor rank IC · ' + H.h + " d</h4>" +
        hbars(Object.keys(H.factor_ic), Object.keys(H.factor_ic).map(function (k) { return H.factor_ic[k]; }), function (v) { return nm(v); }) + "</div>" +
        '<div class="rcard"><h4>IC by rating date · ' + H.h + " d</h4>" +
        hbars(ics.map(function (x) { return fmtD(x.d); }), ics.map(function (x) { return x.ic; }), function (v) { return nm(v); }) + "</div></div>";
    }
    var st = rep.stability || {};
    html += '<p class="sub">Stability: <b>' + (st.mean_flip == null ? "–" : (st.mean_flip * 100).toFixed(1) + "%") + "</b> of stocks change rating per night" +
      (st.mean_flip_raw == null ? "" : " (" + (st.mean_flip_raw * 100).toFixed(1) + "% before hysteresis)") +
      (st.top_turnover == null ? "" : " · top quintile turnover " + (st.top_turnover * 100).toFixed(1) + "% per night") + ".</p>" +
      '<p class="sub">Rank IC = Spearman correlation of tonight\'s scores with each stock\'s return over the next h trading days. ' +
      "0.02–0.05 is useful for equity factors; the t-stat uses non-overlapping dates only. Short horizons and few dates are mostly noise. Educational project, not investment advice.</p>";
    var bt = (window.QR_BT || {})[S.market];                          /* NEW v2.9: link to the backtest */
    if (bt) {
      var sg = bt.signals || {}, ix = bt.index || {};
      html = '<div class="rcard btlink"><b>' + (bt.offline ? "Backtest (synthetic demo data)" : "5-year backtest") + "</b> · " + esc(bt.start) + " → " + esc(bt.end) +
        " · signal portfolio " + pc(sg.cagr) + " a year vs " + esc(bt.benchmark_name || "index") + " " + pc(ix.cagr) + " · max drawdown " + pc(sg.max_dd) +
        ' · <a href="backtest/' + S.market + '.html" target="_blank" rel="noopener">open the full report</a></div>' + html;
    }
    box.innerHTML = html;
    Array.prototype.forEach.call(box.querySelectorAll(".rtab tr[data-h]"), function (tr) { tr.onclick = function () { RESH = +tr.dataset.h; renderResearch(); }; });
  }

  /* ---------- NEW v2.6: buy / sell signals ---------- */
  var SIGV = "tonight";
  function loadSignals(m, cb) {
    window.QR_SIG = window.QR_SIG || {};
    if (m in window.QR_SIG) return cb && cb();
    var s = document.createElement("script");
    s.src = "data/signals_" + m + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = function () { if (!(m in window.QR_SIG)) window.QR_SIG[m] = null; if (cb) cb(); };
    s.onerror = function () { window.QR_SIG[m] = null; if (cb) cb(); };
    document.body.appendChild(s);
  }
  function pctS(v) {
    if (v == null) return "–";
    v = Math.round(v * 1000) / 1000;                                   /* -0.0% -> 0.0% */
    return '<span class="' + (v > 0 ? "up" : v < 0 ? "down" : "") + '">' + (v > 0 ? "+" : "") + (v === 0 ? "0.0" : (v * 100).toFixed(1)) + "%</span>";
  }
  function moneyS(v, cur) { return v == null ? "–" : (cur === "INR" ? "₹" : "$") + fmtNum(v, 2); }
  function actChip(a) { return '<span class="sact ' + a.toLowerCase() + '">' + a + "</span>"; }
  function pickTag(e) {                                                  /* NEW v2.7 */
    if (e.a !== "BUY" || !e.pk) return "";
    return '<span class="spk">' + (e.pk === "repeat" ? "again" : "new") + (e.tr && e.tr !== "full" ? " · " + esc(e.tr) : "") + "</span>";
  }
  function sigBadge(t, cur) {
    var p = (window.QR_SIG || {})[S.market]; if (!p) return "";
    var o = p.open.filter(function (x) { return x.t === t; })[0];
    if (o) return '<div class="sigbadge ' + (o.st === "review" ? "rv" : "op") + '">' + actChip(o.st === "review" ? "REVIEW" : "BUY") +
      " Model buy signal since <b>" + esc(fmtD(o.od)) + "</b> at " + moneyS(o.op, cur) + " · " + pctS(o.ret) + " (" + esc(data().meta.benchmark) + " " + pctS(o.br) + ")" +
      (o.rv ? " · review: " + esc(o.rv) : "") + ' <span class="sub">· educational only</span></div>';
    var c = p.closed.filter(function (x) { return x.t === t; })[0];
    if (c && daysTo(c.cd) >= -30) return '<div class="sigbadge cl">' + actChip("SELL") + " Model sell signal on <b>" + esc(fmtD(c.cd)) + "</b> (" + esc(c.cr) +
      ") · held " + c.dh + " days · " + pctS(c.ret) + ' <span class="sub">· educational only</span></div>';
    return "";
  }
  function renderSignals() {
    var box = $("signals"), m = S.market, d = data(), cur = d.meta.currency;
    if (!window.QR_SIG || !(m in window.QR_SIG)) { box.innerHTML = '<p class="sub">Loading signals…</p>'; return loadSignals(m, render); }
    var p = window.QR_SIG[m];
    $("count").textContent = "";
    if (!p) { box.innerHTML = '<div class="sigwarn">No signals yet for this market. They start after two nightly runs with v2.6 or later.</div>'; return; }
    var s = p.sum, tonight = p.events.filter(function (e) { return e.d === p.asof; });
    var views = [["tonight", "Tonight (" + tonight.length + ")"], ["open", "Open (" + p.open.length + ")"], ["closed", "Closed (" + p.closed.length + ")"],
                 ["events", "All signals (" + p.events.length + ")"], ["rules", "Rules"]];
    var kp = function (v, l) { return '<div class="skpi"><b>' + v + "</b><span>" + l + "</span></div>"; };
    var html = '<div class="sigwarn">⚠ ' + esc(p.disclaimer) + " Signals follow fixed rules on the quant rating, momentum and volatility; they do not know your situation.</div>" +
      '<div class="skpis">' + kp(p.open.length, "open") + kp(s.review, "under review") + kp(s.closed, "closed") +
      kp(s.win_rate == null ? "–" : Math.round(s.win_rate * 100) + "%", "closed with a gain") + kp(s.avg_return == null ? "–" : pctS(s.avg_return), "avg closed return") +
      kp(s.avg_excess == null ? "–" : pctS(s.avg_excess), "vs index (closed)") + kp(s.open_avg_return == null ? "–" : pctS(s.open_avg_return), "avg open return") + "</div>" +
      '<div class="svtabs">' + views.map(function (v) { return '<button data-v="' + v[0] + '"' + (SIGV === v[0] ? ' class="on"' : "") + ">" + v[1] + "</button>"; }).join("") + "</div>";
    var evRow = function (e) {
      return '<tr data-t="' + esc(e.t) + '"><td>' + esc(fmtD(e.d)) + "</td><td>" + actChip(e.a) + pickTag(e) + '</td><td><span class="tk">' + esc(e.t.replace(/\.NS$/, "")) + '</span><span class="nm">' + esc(e.n) +
        "</span></td><td>" + badge(e.r) + '</td><td class="num">' + (e.sc == null ? "–" : e.sc.toFixed(2)) + '</td><td class="num">' + moneyS(e.p, cur) +
        '</td><td class="num">' + (e.a === "BUY" && e.pk !== "repeat" ? "" : pctS(e.ret)) + '</td><td class="swhy">' + esc(e.why) + "</td></tr>";
    };
    var evHead = '<tr><th>Date</th><th>Signal</th><th>Stock</th><th>Rating</th><th class="num">Score</th><th class="num">Price</th><th class="num">Return</th><th>Reason</th></tr>';
    var body = "";
    if (SIGV === "tonight") {
      var bod = tonight.filter(function (e) { return e.a === "BUY"; })[0];   /* NEW v2.7: BUY of the day */
      if (bod) body += '<div class="sbod" data-t="' + esc(bod.t) + '"><div class="sbod-h">' + actChip("BUY") + " BUY of the day · " + esc(fmtD(p.asof)) + "</div>" +
        '<div class="sbod-t"><span class="tk">' + esc(bod.t.replace(/\.NS$/, "")) + '</span> <span class="nm">' + esc(bod.n) + "</span> " + badge(bod.r) +
        " " + (bod.sc == null ? "" : bod.sc.toFixed(2)) + " · " + moneyS(bod.p, cur) + "</div>" +
        '<div class="sub">' + (bod.pk === "repeat" ? "" : "New pick: added to the open list. ") +
        (bod.tr && bod.tr !== "full" ? "Chosen with the " + esc(bod.tr) + " rules because no stock passed the full rules tonight. " : "") + esc(bod.why) + "</div></div>";
      if (!bod && p.buy_days && p.buy_days.length)                          /* NEW v2.10: BUY days */
        body += '<div class="sbod"><div class="sbod-h">No BUY tonight</div><div class="sub">BUYs are issued on ' + esc(p.buy_days.join(" / ")) +
          ". SELLs are still checked every night.</div></div>";
      body += tonight.length ? '<table class="stab">' + evHead + tonight.map(evRow).join("") + "</table>" : '<p class="sub sgap">No new signals on ' + esc(fmtD(p.asof)) + ".</p>";
      if (p.next && p.next.length) {                                        /* NEW v2.7: next in line */
        body += '<h4 class="snext">Also passed every buy filter, waiting (' + (p.buy_days && p.buy_days.length ? "one BUY per BUY day" : "one BUY per night") + ')</h4><table class="stab"><tr><th>#</th><th>Stock</th><th class="num">Score</th>' +
          '<th class="num">Conviction</th><th class="num">Price</th><th>Waiting for</th></tr>' + p.next.map(function (c, k) {
            return '<tr data-t="' + esc(c.t) + '"><td>' + (k + 1) + '</td><td><span class="tk">' + esc(c.t.replace(/\.NS$/, "")) + '</span><span class="nm">' + esc(c.n) + "</span></td>" +
              '<td class="num">' + (c.sc == null ? "–" : c.sc.toFixed(2)) + '</td><td class="num">' + (c.cv == null ? "–" : c.cv.toFixed(2)) + '</td><td class="num">' + moneyS(c.p, cur) +
              "</td><td>" + esc(c.w) + "</td></tr>";
          }).join("") + "</table>";
      }
      if (p.wash_sale && p.wash_sale.on && p.wash_sale.items.length) {       /* NEW v2.11: wash-sale window */
        body += '<div class="swash"><h4>Wash-sale window · no re-buy for ' + p.wash_sale.days + ' days after a loss sale</h4><table class="stab"><tr><th>Stock</th><th>Sold</th>' +
          '<th class="num">Loss</th><th>Can be bought again from</th></tr>' + p.wash_sale.items.map(function (w) {
            return '<tr data-t="' + esc(w.t) + '"><td><span class="tk">' + esc(w.t) + "</span>" + (w.via !== w.t ? '<span class="nm">other share class of ' + esc(w.via) + "</span>" : "") +
              "</td><td>" + esc(fmtD(w.sold)) + '</td><td class="num">' + pctS(w.loss) + "</td><td><b>" + esc(fmtD(w.clear)) + "</b></td></tr>";
          }).join("") + '</table><p class="sub">US rule: a loss is disallowed if the same (or a substantially identical) stock is bought within 30 days before or after the sale. Not tax advice.</p></div>';
      }
    }
    else if (SIGV === "events") body = '<table class="stab">' + evHead + p.events.map(evRow).join("") + "</table>";
    else if (SIGV === "open" || SIGV === "closed") {
      var list = SIGV === "open" ? p.open : p.closed;
      body = list.length ? '<table class="stab"><tr><th>Stock</th><th>Status</th><th>Opened</th><th class="num">Entry</th><th class="num">' + (SIGV === "open" ? "Now" : "Exit") +
        '</th><th class="num">Return</th><th class="num">Index</th><th class="num">Excess</th><th class="num">Days</th><th>Rating</th><th>' + (SIGV === "open" ? "Note" : "Closed · reason") + "</th></tr>" +
        list.map(function (o) {
          return '<tr data-t="' + esc(o.t) + '"><td><span class="tk">' + esc(o.t.replace(/\.NS$/, "")) + '</span><span class="nm">' + esc(o.n) + "</span></td><td>" +
            actChip(o.st === "closed" ? "SELL" : o.st === "review" ? "REVIEW" : "BUY") + "</td><td>" + esc(fmtD(o.od)) + '</td><td class="num">' + moneyS(o.op, cur) +
            '</td><td class="num">' + moneyS(o.st === "closed" ? o.cp : o.lp, cur) + '</td><td class="num">' + pctS(o.ret) + '</td><td class="num">' + pctS(o.br) +
            '</td><td class="num">' + pctS(o.ex) + '</td><td class="num">' + (o.dh == null ? "–" : o.dh) + "</td><td>" + badge(o.lr) + '</td><td class="swhy">' +
            esc(o.st === "closed" ? fmtD(o.cd) + " · " + o.cr : (o.rv || o.why)) + "</td></tr>";
        }).join("") + "</table>" : '<p class="sub">None yet.</p>';
    } else {
      var li = function (xs) { return "<ul>" + xs.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>"; };
      body = '<div class="srules"><div><h4>BUY when all of these hold</h4>' + li(p.rules.buy) + '</div><div><h4>SELL an open buy when</h4>' + li(p.rules.sell) +
        '</div><div><h4>REVIEW (keep, flagged) when</h4>' + li(p.rules.review) + '<p class="sub">Entry and exit prices are the closing prices on the signal night. Returns ignore dividends, costs and taxes.</p></div></div>';
    }
    box.innerHTML = html + '<div class="swrap">' + body + "</div>";
    Array.prototype.forEach.call(box.querySelectorAll(".svtabs button"), function (b) { b.onclick = function () { SIGV = b.dataset.v; renderSignals(); }; });
    Array.prototype.forEach.call(box.querySelectorAll("tr[data-t], .sbod[data-t]"), function (tr) { tr.onclick = function () { openDetail(tr.dataset.t); }; });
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
      '<div id="qhist" class="qhist"><h3>Quant rating history</h3><p class="sub">Loading…</p></div>' +   /* CHANGED v2.3 */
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
    loadHist(key(), r.t, d.hist.dates, d.hist.scores[r.t] || []);                               /* NEW v2.3 */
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
  var CH = {p: null, range: "1D", bb: false, ma: true, sr: true};      /* bb: NEW v2.8 · ma, sr: NEW v2.12 */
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
        drawChart(); drawStats(); drawEarn();                                     /* CHANGED v2.5 */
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
    return {y: dd.c.slice(start), lab: dd.d.slice(start).map(fmtD), iso: dd.d.slice(start), base: base,   /* iso: NEW v2.5 */
            st: start, all: dd.c,                                                                        /* NEW v2.8 */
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
    var bb = (CH.bb && s.all) ? bollinger(s.all, s.st, 20, 2) : null;                       /* NEW v2.8 */
    var ext = bb ? bb.up.concat(bb.lo).filter(function (v) { return v != null; }) : [];
    /* NEW v2.12: 50 / 200-day moving averages and support / resistance */
    var ma = (CH.ma && s.all) ? {m50: smaLine(s.all, s.st, 50), m200: smaLine(s.all, s.st, 200)} : null;
    var lastPx = s.y[n - 1], lvl = [];
    if (CH.sr && s.all && p.lv && p.lv.sr) {
      [["50", "#b8860b"], ["200", "#1f5fa8"]].forEach(function (w) {
        var e = p.lv.sr[w[0]]; if (!e) return;
        if (e.s && e.s.v) lvl.push({v: e.s.v, lab: "S" + w[0], col: w[1], dash: "6 4", t: e.s.t});
        if (e.r && e.r.v) lvl.push({v: e.r.v, lab: "R" + w[0], col: w[1], dash: "2 3", t: e.r.t});
      });
      lvl = lvl.filter(function (x) { return Math.abs(x.v / lastPx - 1) <= 0.3; });   /* keep the chart readable */
    }
    if (ma) ext = ext.concat(ma.m50, ma.m200).filter(function (v) { return v != null; });
    ext = ext.concat(lvl.map(function (x) { return x.v; }));
    var lo = Math.min.apply(null, s.y.concat([s.base], ext)), hi = Math.max.apply(null, s.y.concat([s.base], ext));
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
    var emk = "";                                                      /* NEW v2.5: earnings markers */
    if (s.iso && p.earn && p.earn.q) {
      p.earn.q.forEach(function (q) {
        if (!q.d || q.d < s.iso[0] || q.d > s.iso[n - 1]) return;
        var i = 0; while (i < n - 1 && s.iso[i] < q.d) i++;
        var col = q.r === "beat" ? "#0b8a5a" : q.r === "miss" ? "#d33a2c" : "#7b8794", ex = X(i), ey = H - B - 9;
        emk += '<g class="emk"><line x1="' + ex + '" x2="' + ex + '" y1="' + T + '" y2="' + (ey - 7) + '" stroke="' + col + '" stroke-opacity=".25" stroke-dasharray="2 3"/>' +
          '<circle cx="' + ex + '" cy="' + ey + '" r="7" fill="#fff" stroke="' + col + '" stroke-width="1.5"/>' +
          '<text x="' + ex + '" y="' + (ey + 3.5) + '" text-anchor="middle" font-size="9.5" font-weight="700" fill="' + col + '">E</text></g>';
      });
    }
    var bbsvg = "";                                                    /* NEW v2.8: Bollinger bands */
    if (bb) {
      var pth = function (arr) { var d = "", on = false; arr.forEach(function (v, i) { if (v == null) { on = false; return; } d += (on ? "L" : "M") + X(i).toFixed(1) + "," + Y(v).toFixed(1); on = true; }); return d; };
      var band = "", first = -1;
      bb.up.forEach(function (v, i) { if (v != null && first < 0) first = i; });
      if (first >= 0) {
        for (var i2 = first; i2 < n; i2++) band += (i2 === first ? "M" : "L") + X(i2).toFixed(1) + "," + Y(bb.up[i2]).toFixed(1);
        for (var j2 = n - 1; j2 >= first; j2--) band += "L" + X(j2).toFixed(1) + "," + Y(bb.lo[j2]).toFixed(1);
        band += "Z";
      }
      bbsvg = '<path d="' + band + '" fill="#6b4fb3" fill-opacity=".07"/>' +
        '<path d="' + pth(bb.up) + '" fill="none" stroke="#6b4fb3" stroke-width="1" stroke-dasharray="4 3"/>' +
        '<path d="' + pth(bb.lo) + '" fill="none" stroke="#6b4fb3" stroke-width="1" stroke-dasharray="4 3"/>' +
        '<path d="' + pth(bb.mid) + '" fill="none" stroke="#6b4fb3" stroke-opacity=".6" stroke-width="1"/>';
    }
    var lvsvg = "";                                                    /* NEW v2.12 */
    if (ma) {
      var pth2 = function (arr) { var d = "", on = false; arr.forEach(function (v, i) { if (v == null) { on = false; return; } d += (on ? "L" : "M") + X(i).toFixed(1) + "," + Y(v).toFixed(1); on = true; }); return d; };
      lvsvg += '<path d="' + pth2(ma.m50) + '" fill="none" stroke="#b8860b" stroke-width="1.3" stroke-opacity=".9"/>' +
               '<path d="' + pth2(ma.m200) + '" fill="none" stroke="#1f5fa8" stroke-width="1.3" stroke-opacity=".9"/>';
    }
    var used = {l: [], r: []};                                          /* 50-day labels left, 200-day right */
    lvl.forEach(function (x) {
      var y = Y(x.v), side = x.lab.slice(1) === "50" ? "l" : "r", ty = y - 3;
      used[side].forEach(function (u) { if (Math.abs(u - ty) < 12) ty = u - 12; });
      used[side].push(ty);
      lvsvg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y.toFixed(1) + '" y2="' + y.toFixed(1) + '" stroke="' + x.col + '" stroke-width="1.2" stroke-dasharray="' + x.dash + '"/>' +
        '<text x="' + (side === "l" ? L + 4 : W - R - 4) + '" y="' + ty.toFixed(1) + '" text-anchor="' + (side === "l" ? "start" : "end") +
        '" font-size="10" font-weight="700" fill="' + x.col + '" paint-order="stroke" stroke="#fffdf7" stroke-width="3">' +
        x.lab + " " + fmtNum(x.v, 2) + "</text>";
    });
    var canBB = !!s.all;
    var btns = RANGES.map(function (rg) {
      var dis = ((rg === "1D" || rg === "5D") && !hasIntra) || (rg === "All" && !hasAll);
      return '<button data-rg="' + rg + '"' + (rg === CH.range ? ' class="on"' : "") + (dis ? " disabled" : "") + ">" + rg + "</button>";
    }).join("");
    box.innerHTML =
      '<div class="ch-top"><div><span class="ch-px">' + s.cur + fmtNum(lastV, 2) + '</span> <span class="' + (up ? "up" : "down") + '">' +
      (chg >= 0 ? "+" : "") + fmtNum(chg, 2) + " (" + (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%)</span> <span class=\"sub\">" + CH.range + " · " + esc(s.last) + "</span></div>" +
      '<div class="ch-rg">' + btns + (canBB ? '<button data-bb="1" class="bbt' + (CH.bb ? " on" : "") + '" title="Bollinger bands: 20-day average ± 2 standard deviations">BB</button>' +
        '<button data-ma="1" class="bbt' + (CH.ma ? " on" : "") + '" title="50-day (gold) and 200-day (blue) moving averages">MA</button>' +
        (p.lv ? '<button data-sr="1" class="bbt' + (CH.sr ? " on" : "") + '" title="50-day and 200-day support (dashed) and resistance (dotted)">S/R</button>' : "") : "") + "</div></div>" +
      '<svg id="psvg" viewBox="0 0 ' + W + " " + H + '" width="100%" height="' + H + '">' +
      '<defs><clipPath id="cUp"><rect x="0" y="0" width="' + W + '" height="' + yb + '"/></clipPath>' +
      '<clipPath id="cDn"><rect x="0" y="' + yb + '" width="' + W + '" height="' + (H - yb) + '"/></clipPath>' +
      '<linearGradient id="gUp" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0b8a5a" stop-opacity=".35"/><stop offset="1" stop-color="#0b8a5a" stop-opacity=".04"/></linearGradient>' +
      '<linearGradient id="gDn" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#d33a2c" stop-opacity=".35"/><stop offset="1" stop-color="#d33a2c" stop-opacity=".04"/></linearGradient></defs>' +
      grid + xl + bbsvg + lvsvg +
      '<path d="' + area + '" fill="url(#gUp)" clip-path="url(#cUp)"/><path d="' + area + '" fill="url(#gDn)" clip-path="url(#cDn)"/>' +
      '<path d="' + line + '" fill="none" stroke="#0b8a5a" stroke-width="1.6" clip-path="url(#cUp)"/>' +
      '<path d="' + line + '" fill="none" stroke="#d33a2c" stroke-width="1.6" clip-path="url(#cDn)"/>' +
      '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + yb + '" y2="' + yb + '" class="cb"/>' + emk +
      '<g class="tag"><rect x="' + (W - R + 2) + '" y="' + (yb - 9) + '" width="' + (R - 4) + '" height="18" rx="3" fill="#3d4650"/>' +
      '<text x="' + (W - R / 2) + '" y="' + (yb + 4) + '">' + fmtNum(s.base, 2) + "</text></g>" +
      '<circle cx="' + X(n - 1) + '" cy="' + Y(lastV) + '" r="3.5" fill="' + (up ? "#0b8a5a" : "#d33a2c") + '"/>' +
      '<g class="tag"><rect x="' + (W - R + 2) + '" y="' + (Y(lastV) - 9) + '" width="' + (R - 4) + '" height="18" rx="3" fill="' + (up ? "#0b8a5a" : "#d33a2c") + '"/>' +
      '<text x="' + (W - R / 2) + '" y="' + (Y(lastV) + 4) + '">' + fmtNum(lastV, 2) + "</text></g>" +
      '<g id="hov" style="display:none"><line id="hl" y1="' + T + '" y2="' + (H - B) + '" class="ch"/><circle id="hc" r="4"/>' +
      '<rect id="hb" y="0" height="18" rx="3" fill="#14202b"/><text id="ht" y="13" fill="#fff" font-size="11" text-anchor="middle"></text></g>' +
      '<rect x="' + L + '" y="' + T + '" width="' + (W - L - R) + '" height="' + (H - T - B) + '" fill="transparent" id="hz"/></svg>' +
      '<div class="ch-foot sub">Dashed line: ' + esc(s.baseLbl) + " " + s.cur + fmtNum(s.base, 2) +
      (CH.range === "1D" || CH.range === "5D" ? " · 5-minute prices, exchange time" : CH.range === "All" ? " · monthly closes" : " · daily closes") +
      (emk ? ' · <b style="color:#0b8a5a">E</b> earnings beat, <b style="color:#d33a2c">E</b> miss' : "") +      /* NEW v2.5 */
      (bb ? ' · <span style="color:#6b4fb3">Bollinger 20, 2σ</span>' + (bb.pb == null ? "" : " (%B " + bb.pb.toFixed(2) + ")") : "") +   /* NEW v2.8 */
      (ma ? ' · <span style="color:#b8860b">50-day</span> / <span style="color:#1f5fa8">200-day</span> average' : "") +                    /* NEW v2.12 */
      (lvl.length ? " · S support (dashed), R resistance (dotted)" : "") + "</div>";
    Array.prototype.forEach.call(box.querySelectorAll(".ch-rg button"), function (b) {
      b.onclick = function () {
        if (b.disabled) return;
        if (b.dataset.bb) CH.bb = !CH.bb;                                                  /* NEW v2.8 */
        else if (b.dataset.ma) CH.ma = !CH.ma;                                             /* NEW v2.12 */
        else if (b.dataset.sr) CH.sr = !CH.sr;
        else CH.range = b.dataset.rg;
        drawChart();
      };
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

  /* NEW v2.12: n-day simple moving average of closes c, for the points c[start..] (null while < n closes) */
  function smaLine(c, start, n) {
    var out = [], sm = 0;
    for (var i = 0; i < c.length; i++) {
      sm += c[i]; if (i >= n) sm -= c[i - n];
      if (i >= start) out.push(i >= n - 1 ? sm / n : null);
    }
    return out;
  }

  /* NEW v2.8: Bollinger bands for closes c[start..]: mid = n-day mean, bands = mid ± k·σ (population) */
  function bollinger(c, start, n, k) {
    var mid = [], up = [], lo = [], pb = null;
    for (var i = start; i < c.length; i++) {
      if (i < n - 1) { mid.push(null); up.push(null); lo.push(null); continue; }
      var sm = 0, sq = 0;
      for (var j = i - n + 1; j <= i; j++) sm += c[j];
      var m = sm / n;
      for (j = i - n + 1; j <= i; j++) sq += (c[j] - m) * (c[j] - m);
      var sd = Math.sqrt(sq / n);
      mid.push(m); up.push(m + k * sd); lo.push(m - k * sd);
    }
    var L = up.length - 1;
    if (L >= 0 && up[L] != null && up[L] > lo[L]) pb = (c[c.length - 1] - lo[L]) / (up[L] - lo[L]);
    return {mid: mid, up: up, lo: lo, pb: pb};
  }

  function drawStats() {
    var p = CH.p, box = $("kstats"); if (!p || !box) return;
    var html = '<h3>Key statistics</h3><div class="kgrid">' + p.stats.map(function (sec) {
      var isVol = sec.h === "Volatility" && p.vol;                                       /* NEW v2.4 */
      var head = isVol && p.vol.regime ? ' <span class="vreg" style="background:' + (VREG[p.vol.regime] || "#9aa5b1") + '">' +
        esc(p.vol.regime) + (p.vol.pct == null ? "" : " · " + ordn(p.vol.pct) + " pct") + "</span>" : "";
      return '<div class="kcard' + (isVol ? " kvol" : "") + '"><h4>' + esc(sec.h) + head + '</h4><table class="kt">' + sec.rows.map(function (r) {
        return "<tr><td>" + esc(r[0]) + "</td><td>" + esc(r[1]) + "</td></tr>"; }).join("") + "</table>" +
        (isVol ? volSpark(p.vol) : "") + "</div>";
    }).join("") + "</div>";
    if (p.divs && p.divs.length) {
      var cur = p.cur === "INR" ? "₹" : "$";
      html += '<h4 class="kdh">Recent dividends</h4><table class="kt kdiv"><tr><th>Ex-date</th><th>Amount</th></tr>' +
        p.divs.slice().reverse().slice(0, 8).map(function (d) { return "<tr><td>" + fmtD(d[0]) + "</td><td>" + cur + fmtNum(d[1], d[1] < 1 ? 4 : 2) + "</td></tr>"; }).join("") + "</table>";
    }
    box.innerHTML = html;
  }
  /* NEW v2.5: earnings panel - next report, EPS estimate vs actual (last 8 quarters), price reaction */
  var WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  function drawEarn() {
    var p = CH.p, box = $("earn"); if (!box) return;
    var e = p && p.earn; if (!e) { box.innerHTML = ""; return; }
    var cur = p.cur === "INR" ? "₹" : "$";
    var money = function (v) { return v == null ? "–" : (v < 0 ? "-" : "") + cur + fmtNum(Math.abs(v), 2); };
    var big = function (v) {
      if (v == null) return "–";
      var u = cur === "₹" ? [[1e12, "T"], [1e9, "B"], [1e7, " Cr"]] : [[1e12, "T"], [1e9, "B"], [1e6, "M"]];
      for (var k = 0; k < u.length; k++) if (Math.abs(v) >= u[k][0]) return cur + fmtNum(v / u[k][0], 2) + u[k][1];
      return cur + fmtNum(v, 0);
    };
    var pctS = function (v, d) { return v == null ? "–" : (v > 0 ? "+" : "") + v.toFixed(d == null ? 1 : d) + "%"; };
    var html = "<h3>Earnings</h3>", n = e.next;
    if (n) {
      var dd = daysTo(n.d), wd = WD[new Date(n.d + "T00:00:00Z").getUTCDay()];
      var flag = n.est === true ? '<span class="eflag est">Estimated date</span>' : n.est === false ? '<span class="eflag ok">Confirmed</span>' : "";
      var g = (n.eps != null && n.ya != null && n.ya !== 0) ? (n.eps / Math.abs(n.ya) - 1) * 100 * (n.ya < 0 ? -1 : 1) : null;
      var rg = (n.rev != null && n.rya) ? (n.rev / n.rya - 1) * 100 : null;
      html += '<div class="enext"><div class="ecount"><span class="big">' + (dd == null || dd < 0 ? "–" : dd) + '</span><span class="sub">' +
        (dd === 1 ? "day" : "days") + '</span></div><div class="edate"><div class="sub">Next report</div><b>' + wd + ", " + esc(fmtD(n.d)) + "</b>" +
        (n.e ? " – " + esc(fmtD(n.e)) : "") + "<div>" + esc(TML[n.tm || ""]) + " " + flag + "</div></div>" +
        '<table class="kt econs"><tr><td>Consensus EPS</td><td>' + money(n.eps) + (n.lo != null ? ' <span class="sub">(' + money(n.lo) + " – " + money(n.hi) + ")</span>" : "") + "</td></tr>" +
        (n.na != null ? "<tr><td>Analysts</td><td>" + n.na + "</td></tr>" : "") +
        (n.ya != null ? "<tr><td>Year-ago EPS</td><td>" + money(n.ya) + (g == null ? "" : ' <span class="sub">(' + pctS(g) + " expected)</span>") + "</td></tr>" : "") +
        (n.rev != null ? "<tr><td>Revenue estimate</td><td>" + big(n.rev) + (rg == null ? "" : ' <span class="sub">(' + pctS(rg) + " YoY)</span>") + "</td></tr>" : "") +
        "</table></div>";
    } else {
      html += '<p class="sub">Next report date not announced yet.</p>';
    }
    var q = e.q || [];
    if (q.length) {
      var s = e.sum || {};
      html += '<div class="esum">' + (s.n ? "<b>Beat " + s.beats + " of " + s.n + "</b> · missed " + s.misses + (s.inline ? " · in line " + s.inline : "") +
        " · avg surprise " + pctS(s.avg_surprise_pct) + (s.streak ? " · beat streak " + s.streak : "") : "No estimates to compare") +
        (s.n_moves ? " · avg move after earnings ±" + (s.avg_abs_move * 100).toFixed(1) + "%" + (s.avg_move_sigma != null ? " (" + s.avg_move_sigma.toFixed(1) + "× a normal day)" : "") +
          ", up " + s.up_moves + " of " + s.n_moves : "") + "</div>";
      html += '<div id="esvgw">' + epsChart(q, n, money) + "</div>";
      var sd = function (iso) { var p = iso.split("-"); return MON[+p[1] - 1] + " " + (+p[2]) + " '" + p[0].slice(2); };
      html += '<div class="etw"><table class="kt etab"><tr><th>Quarter</th><th>Reported</th><th class="hide-sm">Time</th><th>Estimate</th><th>Actual</th><th>Surprise</th><th>Price move</th><th class="hide-sm">vs normal day</th></tr>' +
        q.slice().reverse().map(function (r) {
          var cls = r.r === "beat" ? "up" : r.r === "miss" ? "down" : "";
          return "<tr><td>" + esc(r.p) + "</td><td>" + (r.d ? esc(sd(r.d)) : "–") + '</td><td class="hide-sm">' + (r.tm || "–") + "</td><td>" + money(r.e) +
            '</td><td class="' + cls + '"><b>' + money(r.a) + '</b></td><td class="' + cls + '">' + pctS(r.s) + (r.r ? ' <span class="eres ' + r.r + '">' + r.r + "</span>" : "") +
            '</td><td class="' + (r.mv > 0 ? "up" : r.mv < 0 ? "down" : "") + '">' + (r.mv == null ? "–" : pctS(r.mv * 100)) +
            '</td><td class="hide-sm">' + (r.x == null ? "–" : r.x.toFixed(1) + "×") + "</td></tr>";
        }).join("") + "</table></div>";
      html += '<p class="sub enote">Price move: last close before the report → first close after it (after-close reports: the next day; unknown time: two days). ' +
        "A normal day = the 60-day standard deviation of daily moves before the report." +
        (e.src && e.src.length === 1 && e.src[0] === "earnings_history" ? " Yahoo only has the last 4 quarters for this stock." : "") + "</p>";
    } else {
      html += '<p class="sub">No reported quarters found.</p>';
    }
    box.innerHTML = html;
  }
  function epsChart(q, n, money) {
    var box = $("earn"), W = Math.max(320, (box && box.clientWidth) || 580), H = 210, L = 52, R = 10, T = 24, B = 36;
    var nxt = n && n.eps != null, slots = q.length + (nxt ? 1 : 0), vals = [];
    q.forEach(function (r) { if (r.e != null) vals.push(r.e); if (r.a != null) vals.push(r.a); });
    if (nxt) vals.push(n.eps);
    if (!vals.length) return "";
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals), pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.1 || 0.1;
    lo -= pad; hi += pad;
    var X = function (i) { return L + (W - L - R) * (i + 0.5) / slots; }, Y = function (v) { return T + (H - T - B) * (1 - (v - lo) / (hi - lo)); };
    var narrow = (W - L - R) / slots < 50;                              /* phones: two-line labels, no % text */
    var step = niceStep(hi - lo), out = "";
    for (var g = Math.ceil(lo / step) * step; g <= hi; g += step) {
      out += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(g) + '" y2="' + Y(g) + '" class="cg"/><text x="' + (L - 6) + '" y="' + (Y(g) + 4) + '" class="cy" text-anchor="end">' + money(+g.toFixed(6)) + "</text>";
    }
    if (lo < 0 && hi > 0) out += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(0) + '" y2="' + Y(0) + '" stroke="#9aa5b1"/>';
    q.forEach(function (r, i) {
      var x = X(i), col = r.r === "beat" ? "#0b8a5a" : r.r === "miss" ? "#d33a2c" : r.r === "inline" ? "#7b8794" : "#1f5fa8";
      var tip = r.p + (r.d ? " · reported " + fmtD(r.d) : "") + " · estimate " + money(r.e) + " · actual " + money(r.a) + (r.s != null ? " (" + (r.s > 0 ? "+" : "") + r.s.toFixed(1) + "%)" : "");
      if (r.e != null && r.a != null) out += '<line x1="' + x + '" x2="' + x + '" y1="' + Y(r.e) + '" y2="' + Y(r.a) + '" stroke="' + col + '" stroke-width="2" stroke-opacity=".45"/>';
      if (r.e != null) out += '<circle cx="' + x + '" cy="' + Y(r.e) + '" r="6.5" fill="#fff" stroke="#7b8794" stroke-width="2"><title>' + esc(tip) + "</title></circle>";
      if (r.a != null) out += '<circle cx="' + x + '" cy="' + Y(r.a) + '" r="6.5" fill="' + col + '"><title>' + esc(tip) + "</title></circle>";
      if (r.s != null && !narrow) {
        var top = Math.min(r.e != null ? Y(r.e) : 1e9, r.a != null ? Y(r.a) : 1e9);
        out += '<text x="' + x + '" y="' + Math.max(11, top - 11) + '" text-anchor="middle" font-size="10.5" font-weight="700" fill="' + col + '">' + (r.s > 0 ? "+" : "") + r.s.toFixed(1) + "%</text>";
      }
      var pp = (r.p || "").split(" ");
      out += narrow
        ? '<text x="' + x + '" y="' + (H - 20) + '" text-anchor="middle" class="cx">' + esc(pp[0]) + '</text><text x="' + x + '" y="' + (H - 7) + '" text-anchor="middle" font-size="9.5" fill="#5d6b78">' + esc(pp[1] || "") + "</text>"
        : '<text x="' + x + '" y="' + (H - 20) + '" text-anchor="middle" class="cx">' + esc(r.p) + "</text>" +
          (r.d ? '<text x="' + x + '" y="' + (H - 6) + '" text-anchor="middle" font-size="9.5" fill="#5d6b78">' + esc(fmtD(r.d).replace(/, \d+$/, "")) + "</text>" : "");
    });
    if (nxt) {
      var x = X(q.length);
      out += '<circle cx="' + x + '" cy="' + Y(n.eps) + '" r="6.5" fill="#fff" stroke="#1f5fa8" stroke-width="2" stroke-dasharray="3 2"><title>Next: consensus ' + esc(money(n.eps)) + "</title></circle>" +
        (narrow ? "" : '<text x="' + x + '" y="' + Math.max(11, Y(n.eps) - 11) + '" text-anchor="middle" font-size="10.5" fill="#1f5fa8">' + esc(money(n.eps)) + "</text>") +
        '<text x="' + x + '" y="' + (H - 20) + '" text-anchor="middle" class="cx" style="fill:#1f5fa8;font-weight:700">Next</text>' +
        (narrow ? "" : '<text x="' + x + '" y="' + (H - 6) + '" text-anchor="middle" font-size="9.5" fill="#1f5fa8">' + esc(fmtD(n.d).replace(/, \d+$/, "")) + "</text>");
    }
    var lg = '<g font-size="10.5" fill="#5d6b78"><circle cx="' + (L + 6) + '" cy="9" r="5" fill="#fff" stroke="#7b8794" stroke-width="2"/><text x="' + (L + 15) + '" y="13">Estimate</text>' +
      '<circle cx="' + (L + 80) + '" cy="9" r="5" fill="#0b8a5a"/><text x="' + (L + 89) + '" y="13">Actual (beat)</text>' +
      '<circle cx="' + (L + 172) + '" cy="9" r="5" fill="#d33a2c"/><text x="' + (L + 181) + '" y="13">Actual (miss)</text></g>';
    return '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" height="' + H + '" class="esvg">' + lg + out + "</svg>";
  }

  function volSpark(v) {                                               /* NEW v2.4: rolling 20d vol, 1 year */
    var s = v.series; if (!s || s.v.length < 3) return "";
    var W = 300, H = 74, L = 4, R = 40, T = 6, B = 14, n = s.v.length;
    var lo = Math.min.apply(null, s.v), hi = Math.max.apply(null, s.v); if (hi - lo < 1e-6) { hi += 0.01; lo -= 0.01; }
    var X = function (i) { return L + (W - L - R) * i / (n - 1); }, Y = function (x) { return T + (H - T - B) * (1 - (x - lo) / (hi - lo)); };
    var path = s.v.map(function (x, i) { return (i ? "L" : "M") + X(i).toFixed(1) + "," + Y(x).toFixed(1); }).join("");
    var ref = v.hv1y != null && v.hv1y > lo && v.hv1y < hi ? '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + Y(v.hv1y) + '" y2="' + Y(v.hv1y) + '" stroke="#7b8794" stroke-dasharray="3 3"/>' +
      '<text x="' + (W - R + 3) + '" y="' + (Y(v.hv1y) + 3) + '" font-size="9" fill="#5d6b78">1y ' + (v.hv1y * 100).toFixed(0) + "%</text>" : "";
    var last = s.v[n - 1];
    return '<div class="vsp"><div class="sub">20-day volatility, last 12 months</div><svg viewBox="0 0 ' + W + " " + H + '" width="100%" height="' + H + '">' + ref +
      '<path d="' + path + '" fill="none" stroke="' + (VREG[v.regime] || "#1f5fa8") + '" stroke-width="1.8"/>' +
      '<circle cx="' + X(n - 1) + '" cy="' + Y(last) + '" r="3" fill="' + (VREG[v.regime] || "#1f5fa8") + '"/>' +
      '<text x="' + (W - R + 3) + '" y="' + (Y(last) + 3) + '" font-size="9.5" font-weight="700" fill="#14202b">' + (last * 100).toFixed(0) + "%</text>" +
      '<text x="' + L + '" y="' + (H - 2) + '" font-size="9" fill="#5d6b78">' + fmtD(s.d[0]) + "</text>" +
      '<text x="' + (W - R) + '" y="' + (H - 2) + '" font-size="9" fill="#5d6b78" text-anchor="end">' + fmtD(s.d[n - 1]) + "</text></svg></div>";
  }

  window.addEventListener("resize", function () { if ($("drawer").classList.contains("open")) { drawChart(); drawHist(); } });

  /* ---------- NEW v2.3: quant rating history (per-ticker file data/hist/<key>/<T>.js) ---------- */
  var HS = {h: null, k: "", t: "", range: "All", onlyChanges: false, all: false};
  var RRANK = {"Strong Sell": 1, "Sell": 2, "Hold": 3, "Buy": 4, "Strong Buy": 5};
  var RCOL = {"Strong Buy": "#0b6e4f", "Buy": "#4f9d74", "Hold": "#c9971a", "Sell": "#d9682b", "Strong Sell": "#b3261e", "Not Rated": "#9aa5b1"};

  function loadHist(k, t, fbDates, fbScores) {
    window.QR_HIST = window.QR_HIST || {};
    var id = k + ":" + t;
    HS.k = k; HS.t = t; HS.h = null; HS.range = "All"; HS.onlyChanges = false; HS.all = false;
    var done = function () {
      if (HS.t !== t || !$("qhist")) return;
      HS.h = window.QR_HIST[id] || null;
      if (!HS.h) {                                   /* site built without history files: score-only fallback */
        $("qhist").innerHTML = "<h3>Quant rating history</h3>" + sparkline(fbDates, fbScores);
        return;
      }
      drawHist();
    };
    if (window.QR_HIST[id]) return done();
    var s = document.createElement("script");
    s.src = "data/hist/" + k + "/" + encodeURIComponent(safeName(t)) + ".js?v=" + encodeURIComponent(window.QR_BUILT || "");
    s.onload = done; s.onerror = done;
    document.body.appendChild(s);
  }

  function histRows() {                             /* points with data inside the selected range */
    var h = HS.h, out = [], back = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366}[HS.range];
    var lastD = h.dates[h.dates.length - 1], lim = back ? new Date(new Date(lastD + "T00:00:00Z").getTime() - back * 864e5).toISOString().slice(0, 10) : "";
    var prev = null;
    h.dates.forEach(function (d, i) {
      if (h.sc[i] == null && !h.r[i]) return;
      var row = {d: d, sc: h.sc[i], r: h.r[i] || "Not Rated", g: (h.g[i] || "").split(","), prev: prev};
      row.ev = !prev ? "First" : (prev.r === row.r ? "" : ((RRANK[row.r] || 0) > (RRANK[prev.r] || 0) ? "Upgrade" : "Downgrade"));
      row.dg = prev ? row.g.map(function (x, j) { return x !== prev.g[j]; }) : row.g.map(function () { return false; });
      prev = row;
      if (!lim || d >= lim) out.push(row);
    });
    return out;
  }

  function drawHist() {
    var box = $("qhist"); if (!box || !HS.h) return;
    var h = HS.h, rows = histRows(), n = rows.length, fn = h.factors;
    if (!n) { box.innerHTML = '<h3>Quant rating history</h3><p class="sub">No history in this range.</p>'; return; }
    var last = rows[n - 1], first = rows[0];
    var since = last, i0 = n - 1;
    while (i0 > 0 && rows[i0 - 1].r === last.r) { i0--; } since = rows[i0];
    var ups = rows.filter(function (x) { return x.ev === "Upgrade"; }).length, dns = rows.filter(function (x) { return x.ev === "Downgrade"; }).length;
    var total = h.dates.filter(function (d, i) { return h.sc[i] != null || h.r[i]; }).length;
    var btns = ["1M", "3M", "6M", "1Y", "All"].map(function (rg) { return '<button data-hr="' + rg + '"' + (rg === HS.range ? ' class="on"' : "") + ">" + rg + "</button>"; }).join("");
    /* chart */
    var W = Math.max(320, box.clientWidth || 580), H = 190, L = 30, R = 10, T = 10, B = 22;
    var X = function (i) { return L + (W - L - R) * (n < 2 ? 0.5 : i / (n - 1)); };
    var Y = function (v) { return T + (H - T - B) * (1 - (v - 1) / 4); };
    var bands = [[4.5, 5, "Strong Buy"], [3.5, 4.5, "Buy"], [2.5, 3.5, "Hold"], [1.5, 2.5, "Sell"], [1, 1.5, "Strong Sell"]].map(function (b) {
      return '<rect x="' + L + '" y="' + Y(b[1]) + '" width="' + (W - L - R) + '" height="' + (Y(b[0]) - Y(b[1])) + '" fill="' + RCOL[b[2]] + '" opacity=".08"/>' +
        '<text x="' + (L + 4) + '" y="' + (Y(b[1]) + 11) + '" font-size="9.5" fill="' + RCOL[b[2]] + '" opacity=".9">' + b[2] + "</text>";
    }).join("");
    var axis = [1, 2, 3, 4, 5].map(function (v) { return '<text x="4" y="' + (Y(v) + 4) + '" font-size="10" fill="#5d6b78">' + v + "</text>"; }).join("");
    var pts = rows.map(function (x, i) { return x.sc == null ? null : [X(i), Y(x.sc)]; });
    var path = "", pen = false;
    pts.forEach(function (p) { if (!p) { pen = false; return; } path += (pen ? "L" : "M") + p[0].toFixed(1) + "," + p[1].toFixed(1); pen = true; });
    var dots = rows.map(function (x, i) {
      if (x.sc == null) return "";
      var p = pts[i], m = "";
      if (x.ev === "Upgrade") m = '<path d="M' + p[0] + "," + (p[1] - 13) + " l5,8 l-10,0 z" + '" fill="#0b8a5a"/>';
      if (x.ev === "Downgrade") m = '<path d="M' + p[0] + "," + (p[1] + 13) + " l5,-8 l-10,0 z" + '" fill="#d33a2c"/>';
      return '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="' + (n > 60 ? 2 : 3.2) + '" fill="' + RCOL[x.r] + '"/>' + m;
    }).join("");
    var xl = n > 1 ? '<text x="' + L + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78">' + fmtD(first.d) + "</text>" +
      '<text x="' + (W - R) + '" y="' + (H - 6) + '" font-size="10" fill="#5d6b78" text-anchor="end">' + fmtD(last.d) + "</text>" : "";
    var svg = '<svg id="hsvg" viewBox="0 0 ' + W + " " + H + '" width="100%" height="' + H + '">' + bands + axis + xl +
      '<path d="' + path + '" fill="none" stroke="#14202b" stroke-width="1.5" opacity=".75"/>' + dots +
      '<g id="hhov" style="display:none"><line id="hhl" y1="' + T + '" y2="' + (H - B) + '" stroke="#14202b" stroke-dasharray="2 2"/>' +
      '<rect id="hhb" y="0" height="18" rx="3" fill="#14202b"/><text id="hht" y="13" fill="#fff" font-size="11" text-anchor="middle"></text></g>' +
      '<rect id="hhz" x="' + L + '" y="' + T + '" width="' + (W - L - R) + '" height="' + (H - T - B) + '" fill="transparent"/></svg>';
    /* table (newest first) */
    var list = rows.slice().reverse().filter(function (x) { return !HS.onlyChanges || x.ev || x.dg.some(Boolean); });
    var shown = HS.all ? list : list.slice(0, 30);
    var trs = shown.map(function (x) {
      var dl = (x.prev && x.sc != null && x.prev.sc != null) ? +(x.sc - x.prev.sc).toFixed(2) : null;
      var ev = x.ev === "Upgrade" ? '<span class="up">▲ Upgrade</span><br><small>from ' + esc(x.prev.r) + "</small>"
             : x.ev === "Downgrade" ? '<span class="down">▼ Downgrade</span><br><small>from ' + esc(x.prev.r) + "</small>"
             : x.ev === "First" ? '<span class="sub">first rating</span>' : "";
      return '<tr class="' + (x.ev === "Upgrade" || x.ev === "Downgrade" ? "chg" : "") + '"><td>' + fmtD(x.d) + "</td><td>" + badge(x.r) + "</td>" +
        '<td class="num">' + (x.sc == null ? "–" : x.sc.toFixed(2)) + '</td><td class="num">' +
        (dl == null ? "" : '<span class="' + (dl > 0 ? "up" : dl < 0 ? "down" : "") + '">' + (dl > 0 ? "+" : "") + dl.toFixed(2) + "</span>") + "</td>" +
        x.g.map(function (g, j) { return '<td class="gc' + (x.dg[j] ? " gchg" : "") + '"' + (x.dg[j] ? ' title="was ' + esc(x.prev.g[j]) + '"' : "") + ">" + chip(g) + "</td>"; }).join("") +
        "<td>" + ev + "</td></tr>";
    }).join("");
    var AB = {value: "Val", growth: "Gro", profitability: "Pro", momentum: "Mom", revisions: "Rev",
              expenses: "Exp", dividends: "Div", risk: "Risk", liquidity: "Liq", holdings: "Hold"};
    var fh = fn.map(function (f) { return '<th class="gh" title="' + esc(FNAMES[f] || f) + '">' + esc(AB[f] || f) + "</th>"; }).join("");
    box.innerHTML = '<div class="hs-top"><h3>Quant rating history</h3><div class="ch-rg">' + btns + "</div></div>" +
      '<p class="sub">' + badge(last.r) + " since <b>" + fmtD(since.d) + "</b> (" + (n - i0) + " rating day" + (n - i0 === 1 ? "" : "s") + ") · score " +
      (first.sc == null ? "–" : first.sc.toFixed(2)) + " → <b>" + (last.sc == null ? "–" : last.sc.toFixed(2)) + "</b> · " +
      '<span class="up">' + ups + " upgrade" + (ups === 1 ? "" : "s") + '</span>, <span class="down">' + dns + " downgrade" + (dns === 1 ? "" : "s") + "</span> · " +
      n + " of " + total + " dates</p>" + svg +
      '<label class="hs-only"><input type="checkbox" id="honly"' + (HS.onlyChanges ? " checked" : "") + "> Only dates where the rating or a grade changed</label>" +
      '<div class="tablewrap hs-tw"><table class="hst"><thead><tr><th>Date</th><th>Rating</th><th class="num">Score</th><th class="num">Δ</th>' + fh + "<th>Change</th></tr></thead><tbody>" +
      (trs || '<tr><td colspan="12" class="sub">No changes in this range.</td></tr>') + "</tbody></table></div>" +
      (list.length > shown.length ? '<div class="more"><button id="hall">Show all ' + list.length + " dates</button></div>" : "") +
      '<p class="sub hs-note">Outlined grades changed vs. the previous date (hover to see the old grade). Ratings are saved by the nightly job in <code>history/' + esc(HS.k) + "/</code>.</p>";
    Array.prototype.forEach.call(box.querySelectorAll("[data-hr]"), function (b) { b.onclick = function () { HS.range = b.dataset.hr; drawHist(); }; });
    $("honly").onchange = function () { HS.onlyChanges = this.checked; drawHist(); };
    if ($("hall")) $("hall").onclick = function () { HS.all = true; drawHist(); };
    var hsvg = $("hsvg"), hz = $("hhz");
    function mv(ev) {
      var p = ev.touches ? ev.touches[0] : ev, rc = hsvg.getBoundingClientRect(), mx = (p.clientX - rc.left) * W / rc.width;
      var i = Math.max(0, Math.min(n - 1, Math.round((mx - L) / (W - L - R) * (n - 1)))), x = rows[i];
      var txt = fmtD(x.d) + " · " + x.r + " " + (x.sc == null ? "" : x.sc.toFixed(2)) + " · " + fn.map(function (f, j) { return (FNAMES[f] || f).slice(0, 3) + " " + x.g[j]; }).join(" ");
      var cx = X(i), tw = txt.length * 5.9 + 14, tx = Math.max(L + tw / 2, Math.min(W - R - tw / 2, cx));
      $("hhov").style.display = ""; $("hhl").setAttribute("x1", cx); $("hhl").setAttribute("x2", cx);
      $("hhb").setAttribute("x", tx - tw / 2); $("hhb").setAttribute("width", tw); $("hht").setAttribute("x", tx); $("hht").textContent = txt;
    }
    hz.addEventListener("mousemove", mv); hz.addEventListener("touchmove", mv, {passive: true});
    hz.addEventListener("mouseleave", function () { $("hhov").style.display = "none"; });
  }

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
    $("volr").onchange = function () { S.volr = this.value; S.shown = PAGE; render(); };     /* NEW v2.4 */
    $("earnf").onchange = function () { S.earn = +this.value; S.shown = PAGE; render(); };   /* NEW v2.5 */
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
