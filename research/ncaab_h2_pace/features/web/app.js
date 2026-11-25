// NCAAB under feature lab. Everything is computed in the browser from /data.json (rows x columns).
"use strict";
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let D, COLS, IDX, ALL = [], VIEW = [], SEL = null, SORT = { k: "abs_r", dir: -1 };
let LASTCORR = [], LASTBINS = null, LASTKPI = {};
const PL = { paper_bgcolor: "#12161b", plot_bgcolor: "#12161b", font: { color: "#d7dde4", family: "ui-monospace,Menlo,monospace", size: 11 },
  margin: { l: 50, r: 16, t: 10, b: 40 }, xaxis: { gridcolor: "#222a33", zerolinecolor: "#33404d" }, yaxis: { gridcolor: "#222a33", zerolinecolor: "#33404d" } };
const CFG = { displayModeBar: false, responsive: true };
const g = (r, c) => r[IDX[c]];
const fmt = (v, d = 3) => (v == null || Number.isNaN(v) ? "–" : Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(d));

// ---------------------------------------------------------------- stats
function pearson(x, y) {
  const n = x.length; if (n < 5) return NaN;
  let mx = 0, my = 0; for (let i = 0; i < n; i++) { mx += x[i]; my += y[i]; } mx /= n; my /= n;
  let sxy = 0, sxx = 0, syy = 0;
  for (let i = 0; i < n; i++) { const a = x[i] - mx, b = y[i] - my; sxy += a * b; sxx += a * a; syy += b * b; }
  return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : NaN;
}
function ranks(a) {
  const o = a.map((v, i) => [v, i]).sort((p, q) => p[0] - q[0]); const r = new Array(a.length);
  for (let i = 0; i < o.length;) { let j = i; while (j + 1 < o.length && o[j + 1][0] === o[i][0]) j++;
    for (let k = i; k <= j; k++) r[o[k][1]] = (i + j) / 2; i = j + 1; }
  return r;
}
const spearman = (x, y) => pearson(ranks(x), ranks(y));
function pairs(rows, f, o) {
  const x = [], y = [], gid = [];
  for (const r of rows) { const a = g(r, f), b = g(r, o); if (a != null && b != null) { x.push(a); y.push(b); gid.push(g(r, "espn_id")); } }
  return { x, y, gid };
}
function rng(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); }
function clusterBoot(gid, stat, B = 300) {
  // stat(idx[]) on row indices; resample games with replacement
  const by = new Map(); gid.forEach((k, i) => { if (!by.has(k)) by.set(k, []); by.get(k).push(i); });
  const groups = [...by.values()], R = rng(20261124), vals = [];
  for (let b = 0; b < B; b++) { const idx = []; for (let j = 0; j < groups.length; j++) idx.push(...groups[Math.floor(R() * groups.length)]); const v = stat(idx); if (!Number.isNaN(v)) vals.push(v); }
  vals.sort((a, b) => a - b);
  return [vals[Math.floor(0.025 * vals.length)], vals[Math.floor(0.975 * vals.length)]];
}
const mean = (a) => a.reduce((s, v) => s + v, 0) / a.length;
function quantiles(x, k) { const s = [...x].sort((a, b) => a - b); return Array.from({ length: k - 1 }, (_, i) => s[Math.floor(((i + 1) / k) * s.length)]); }

// ---------------------------------------------------------------- filters
function filtered() {
  const wins = $$(".f-win").filter((e) => e.checked).map((e) => e.value);
  const pmin = +$("#f-pmin").value / 100, pmax = +$("#f-pmax").value / 100;
  const splits = $$(".f-sp").filter((e) => e.checked).map((e) => e.value);
  const quad = $("#f-quad").value, d0 = $("#f-d0").value, d1 = $("#f-d1d").value;
  let rows = ALL.filter((r) => wins.includes(g(r, "window")) && g(r, "no_bid") >= pmin - 1e-9 && g(r, "no_bid") <= pmax + 1e-9
    && splits.includes(g(r, "split")) && (!quad || g(r, "state_quadrant") === quad)
    && (!$("#f-mid").value || g(r, "mid_major") === +$("#f-mid").value)
    && (!$("#f-d1").checked || g(r, "d1_both") === 1) && (!$("#f-neutral").checked || g(r, "neutral") === 1)
    && (!$("#f-noneutral").checked || g(r, "neutral") !== 1) && (!$("#f-nomot").checked || g(r, "motivating") !== 1)
    && (!d0 || g(r, "sched_date") >= d0) && (!d1 || g(r, "sched_date") <= d1));
  const mode = $("#f-rows").value;
  if (mode === "first") rows = rows.filter((r) => g(r, "first_in_game") === 1);
  if (mode === "game") {
    const best = new Map();
    for (const r of rows) { const k = g(r, "espn_id"), w = g(r, "window") === "HALF" ? 0 : 1, key = [w, -g(r, "first_in_game"), Math.abs(g(r, "no_bid") - 0.425)];
      const b = best.get(k), less = (p, q) => { for (let i = 0; i < p.length; i++) if (p[i] !== q[i]) return p[i] < q[i]; return false; };
      if (!b || less(key, b.key)) best.set(k, { r, key }); }
    rows = [...best.values()].map((b) => b.r);
  }
  return rows;
}

// ---------------------------------------------------------------- KPIs
function kpis(rows) {
  const games = new Set(rows.map((r) => g(r, "espn_id"))).size;
  const pnl = rows.map((r) => g(r, "pnl_c")), u = rows.map((r) => g(r, "under")), pm = rows.map((r) => g(r, "p_under_mkt"));
  const gid = rows.map((r) => g(r, "espn_id"));
  const ci = rows.length > 10 ? clusterBoot(gid, (ix) => mean(ix.map((i) => pnl[i])), 300) : [NaN, NaN];
  const m = rows.length ? mean(pnl) : NaN;
  LASTKPI = { rows: rows.length, games, under: mean(u), mkt: mean(pm), nobid: mean(rows.map((r) => g(r, "no_bid"))), pnl: m, lo: ci[0], hi: ci[1] };
  $("#kpis").innerHTML = [["rows", rows.length], ["games", games], ["under rate", fmt(mean(u))], ["mkt P(under)", fmt(mean(pm))],
    ["mean NO bid", fmt(mean(rows.map((r) => g(r, "no_bid"))))],
    ["net ¢/contract", `<span class="${m >= 0 ? "pos" : "neg"}">${fmt(m, 2)}</span>`], ["95% CI (games)", `${fmt(ci[0], 2)} … ${fmt(ci[1], 2)}`]]
    .map(([k, v]) => `<div class="kpi"><b>${v}</b><span>${k}</span></div>`).join("");
}

// ---------------------------------------------------------------- correlation table
function corrTable(rows) {
  const out = $("#f-out").value, res = [];
  for (const [fam, feats] of Object.entries(D.families)) for (const f of Object.keys(feats)) {
    if (!(f in IDX)) continue;
    const { x, y, gid } = pairs(rows, f, out);
    const pe = pairs(rows, f, "excess");
    res.push({ fam, f, n: x.length, games: new Set(gid).size, r: pearson(x, y), rho: spearman(x, y), rex: pearson(pe.x, pe.y) });
  }
  res.forEach((d) => (d.abs_r = Math.abs(d.r) || 0));
  LASTCORR = res;
  const fams = SORT.k === "fam" ? null : 1;
  const sorted = [...res].sort((a, b) => (SORT.k === "fam" ? 0 : (a[SORT.k] - b[SORT.k]) * SORT.dir));
  const bar = (v) => (Number.isNaN(v) ? "" : `<span class="bar" style="width:${Math.min(60, Math.abs(v) * 300)}px;background:${v >= 0 ? "var(--pos)" : "var(--neg)"}"></span>`);
  const head = `<tr><th data-k="fam">feature</th><th data-k="n">n</th><th data-k="games">games</th><th data-k="r">r (${out})</th><th data-k="rho">ρ spearman</th><th data-k="rex">r (excess)</th></tr>`;
  const line = (d) => `<tr class="f${SEL === d.f ? " sel" : ""}" data-f="${d.f}"><td title="${D.families[d.fam][d.f]}">${d.f}</td><td>${d.n}</td><td>${d.games}</td><td>${fmt(d.r)}${bar(d.r)}</td><td>${fmt(d.rho)}</td><td>${fmt(d.rex)}${bar(d.rex)}</td></tr>`;
  let body = "";
  if (SORT.k === "fam") { for (const fam of Object.keys(D.families)) { body += `<tr class="fam"><td colspan="6">${fam}</td></tr>`; body += res.filter((d) => d.fam === fam).map(line).join(""); } }
  else body = sorted.map(line).join("");
  $("#ctab").innerHTML = head + body;
  $$("#ctab th").forEach((th) => (th.onclick = () => { const k = th.dataset.k; SORT = { k, dir: SORT.k === k ? -SORT.dir : -1 }; corrTable(VIEW); }));
  $$("#ctab tr.f").forEach((tr) => (tr.onclick = () => { SEL = tr.dataset.f; corrTable(VIEW); detail(VIEW); }));
}

// ---------------------------------------------------------------- feature detail
function binsOf(rows, f, k = 5) {
  const xs = rows.map((r) => g(r, f)).filter((v) => v != null);
  const uniq = [...new Set(xs)].sort((a, b) => a - b);
  let edges = uniq.length <= k ? uniq.slice(0, -1).map((v, i) => (v + uniq[i + 1]) / 2) : [...new Set(quantiles(xs, k))];
  const B = Array.from({ length: edges.length + 1 }, () => []);
  for (const r of rows) { const v = g(r, f); if (v == null) continue; let i = 0; while (i < edges.length && v > edges[i]) i++; B[i].push(r); }
  return B.filter((b) => b.length);
}
function detail(rows) {
  if (!SEL) return;
  const f = SEL, out = $("#f-out").value, fam = Object.keys(D.families).find((k) => f in D.families[k]);
  $("#d-title").textContent = `${f} · ${fam}`;
  $("#d-desc").textContent = D.families[fam][f] + ` · outcome: ${D.outcomes[out]}`;
  const { x, y, gid } = pairs(rows, f, out);
  const r = pearson(x, y), ci = x.length > 20 ? clusterBoot(gid, (ix) => pearson(ix.map((i) => x[i]), ix.map((i) => y[i])), 300) : [NaN, NaN];
  const rho = spearman(x, y);
  $("#d-stats").innerHTML = `n ${x.length} rows · ${new Set(gid).size} games · Pearson r <b>${fmt(r)}</b> [${fmt(ci[0])}, ${fmt(ci[1])}] game-clustered · Spearman ρ ${fmt(rho)}` +
    (ci[0] > 0 || ci[1] < 0 ? ` <span class="warn">CI excludes 0 (exploratory; ~${Object.values(D.families).reduce((s, v) => s + Object.keys(v).length, 0)} features tested)</span>` : "");
  const bins = binsOf(rows, f, 5), lab = [], xs = [], ur = [], pm = [], pnl = [], lo = [], hi = [], n = [], gm = [];
  for (const b of bins) {
    const v = b.map((q) => g(q, f)); lab.push(`${fmt(Math.min(...v), 2)}…${fmt(Math.max(...v), 2)}`); xs.push(mean(v));
    ur.push(mean(b.map((q) => g(q, "under")))); pm.push(mean(b.map((q) => g(q, "p_under_mkt"))));
    const p = b.map((q) => g(q, "pnl_c")), gi = b.map((q) => g(q, "espn_id")); pnl.push(mean(p));
    const c = b.length > 8 ? clusterBoot(gi, (ix) => mean(ix.map((i) => p[i])), 200) : [NaN, NaN]; lo.push(c[0]); hi.push(c[1]);
    n.push(b.length); gm.push(new Set(gi).size);
  }
  Plotly.react("d-bins", [
    { x: lab, y: pnl, type: "bar", name: "net ¢ (fill at NO bid)", marker: { color: pnl.map((v) => (v >= 0 ? "#3ecf8e" : "#ff6b6b")) },
      error_y: { type: "data", symmetric: false, array: hi.map((h, i) => h - pnl[i]), arrayminus: lo.map((l, i) => pnl[i] - l), color: "#7d8a97" }, yaxis: "y" },
    { x: lab, y: ur, type: "scatter", mode: "lines+markers", name: "under rate", yaxis: "y2", line: { color: "#4fb3ff" } },
    { x: lab, y: pm, type: "scatter", mode: "lines+markers", name: "market P(under)", yaxis: "y2", line: { color: "#f2c14e", dash: "dot" } },
  ], { ...PL, barmode: "group", legend: { orientation: "h", y: 1.12 }, yaxis: { ...PL.yaxis, title: "¢/contract" },
    yaxis2: { overlaying: "y", side: "right", range: [0, 1], gridcolor: "rgba(0,0,0,0)", title: "rate" }, margin: { ...PL.margin, r: 50, t: 24 } }, CFG);
  LASTBINS = { f, out, lab, n, gm, ur, pm, pnl, lo, hi, r, ci, rho };
  $("#d-bintab").innerHTML = `<tr><th>bin</th><th>rows</th><th>games</th><th>under</th><th>mkt P(u)</th><th>excess</th><th>net ¢</th><th>95% CI</th></tr>` +
    lab.map((l, i) => `<tr><td>${l}</td><td>${n[i]}</td><td>${gm[i]}</td><td>${fmt(ur[i])}</td><td>${fmt(pm[i])}</td><td>${fmt(ur[i] - pm[i])}</td><td class="${pnl[i] >= 0 ? "pos" : "neg"}">${fmt(pnl[i], 2)}</td><td>${fmt(lo[i], 1)} … ${fmt(hi[i], 1)}</td></tr>`).join("");
  const under = rows.filter((q) => g(q, f) != null && g(q, out) != null);
  Plotly.react("d-scatter", [{ x: under.map((q) => g(q, f)), y: under.map((q) => g(q, out) + (out === "under" ? (Math.random() - 0.5) * 0.15 : 0)), mode: "markers", type: "scattergl",
    marker: { size: 4, opacity: 0.5, color: under.map((q) => (g(q, "under") ? "#3ecf8e" : "#ff6b6b")) },
    text: under.map((q) => `${g(q, "title")} · ${g(q, "window")} · K ${g(q, "strike")}`), hoverinfo: "text+x+y" },
    { x: xs, y: bins.map((b) => mean(b.map((q) => g(q, out)))), mode: "lines+markers", line: { color: "#4fb3ff", width: 3 }, name: "bin mean" }],
    { ...PL, showlegend: false, xaxis: { ...PL.xaxis, type: "linear", title: f }, yaxis: { ...PL.yaxis, type: "linear", title: out } }, CFG);
}

// ---------------------------------------------------------------- anchor lens
function anchor(rows) {
  const c = rows.map((r) => (g(r, "under") ? "#3ecf8e" : "#ff6b6b"));
  const sc = (id, xf, yl) => {
    const x = rows.map((r) => g(r, xf)), y = rows.map((r) => g(r, "mkt_rem")); const v = x.concat(y).filter((q) => q != null);
    const lo = Math.min(...v), hi = Math.max(...v);
    Plotly.react(id, [{ x, y, mode: "markers", type: "scattergl", marker: { size: 4, opacity: 0.45, color: c } }, { x: [lo, hi], y: [lo, hi], mode: "lines", line: { color: "#7d8a97", dash: "dot" } }],
      { ...PL, showlegend: false, xaxis: { ...PL.xaxis, type: "linear", title: yl }, yaxis: { ...PL.yaxis, type: "linear", title: "market remaining" } }, CFG);
  };
  sc("a1", "pre_rem_hist", "pregame-anchor remaining"); sc("a2", "straight_rem", "straight-line remaining");
  const w = rows.map((r) => g(r, "anchor_weight")).filter((v) => v != null && v > -2 && v < 3);
  Plotly.react("a3", [{ x: w, type: "histogram", nbinsx: 50, marker: { color: "#4fb3ff" } }], { ...PL, xaxis: { ...PL.xaxis, type: "linear", title: "anchor weight" } }, CFG);
  const B = binsOf(rows.filter((r) => g(r, "anchor_weight") != null), "anchor_weight", 5);
  const lab = B.map((b) => fmt(mean(b.map((q) => g(q, "anchor_weight"))), 2));
  Plotly.react("a4", [{ x: lab, y: B.map((b) => mean(b.map((q) => g(q, "pnl_c")))), type: "bar", name: "net ¢", marker: { color: "#4fb3ff" } },
    { x: lab, y: B.map((b) => mean(b.map((q) => g(q, "excess")))), type: "scatter", mode: "lines+markers", yaxis: "y2", name: "excess", line: { color: "#f2c14e" } }],
    { ...PL, legend: { orientation: "h", y: 1.12 }, xaxis: { ...PL.xaxis, title: "anchor weight (bin mean)" }, yaxis: { ...PL.yaxis, title: "¢/contract" },
      yaxis2: { overlaying: "y", side: "right", gridcolor: "rgba(0,0,0,0)", title: "excess" }, margin: { ...PL.margin, r: 50, t: 24 } }, CFG);
}

// ---------------------------------------------------------------- game state x pace
function stateTab(rows) {
  const q = new Map();
  for (const r of rows) { const k = g(r, "state_quadrant") || "n/a"; if (!q.has(k)) q.set(k, []); q.get(k).push(r); }
  const lab = { expBO_isBO: "Expected blowout (≥12) · is blowout (≥15)", expBO_close: "Expected blowout · close (≤7)", expClose_isBO: "Expected close (<6) · is blowout",
    expClose_close: "Expected close · close", other: "Other", "n/a": "No pregame spread" };
  $("#qtab").innerHTML = `<tr><th>state</th><th>rows</th><th>games</th><th>pace ratio 1H</th><th>rem rate ÷ pregame</th><th>rem − market (pts)</th><th>under</th><th>mkt P(u)</th><th>net ¢</th></tr>` +
    [...q.entries()].map(([k, b]) => `<tr><td>${lab[k] || k}</td><td>${b.length}</td><td>${new Set(b.map((r) => g(r, "espn_id"))).size}</td><td>${fmt(mean(b.map((r) => g(r, "pace_ratio_1h")).filter((v) => v != null)))}</td>` +
      `<td>${fmt(mean(b.map((r) => g(r, "rem_rate_vs_pre")).filter((v) => v != null)))}</td><td>${fmt(mean(b.map((r) => g(r, "rem_minus_mkt")).filter((v) => v != null)), 2)}</td>` +
      `<td>${fmt(mean(b.map((r) => g(r, "under"))))}</td><td>${fmt(mean(b.map((r) => g(r, "p_under_mkt"))))}</td><td>${fmt(mean(b.map((r) => g(r, "pnl_c"))), 2)}</td></tr>`).join("");
  const line = (id, f, xl) => { const B = binsOf(rows.filter((r) => g(r, f) != null && g(r, "rem_rate_vs_pre") != null), f, 6);
    Plotly.react(id, [{ x: B.map((b) => mean(b.map((r) => g(r, f)))), y: B.map((b) => mean(b.map((r) => g(r, "rem_rate_vs_pre")))), mode: "lines+markers", name: "actual", line: { color: "#4fb3ff" } },
      { x: B.map((b) => mean(b.map((r) => g(r, f)))), y: B.map((b) => mean(b.map((r) => g(r, "mkt_rem") / g(r, "m") / g(r, "pre_ppm")).filter((v) => !Number.isNaN(v)))), mode: "lines+markers", name: "market-implied", line: { color: "#f2c14e", dash: "dot" } }],
      { ...PL, legend: { orientation: "h", y: 1.12 }, xaxis: { ...PL.xaxis, type: "linear", title: xl }, yaxis: { ...PL.yaxis, type: "linear", title: "remaining pts/min ÷ pregame" }, margin: { ...PL.margin, t: 24 } }, CFG); };
  line("s1", "abs_margin", "|margin| at signal"); line("s2", "pace_ratio_1h", "observed 1H pace ÷ pregame pace");
}

// ---------------------------------------------------------------- 2-feature grid
function heat(rows) {
  const fx = $("#h-x").value, fy = $("#h-y").value, out = $("#f-out").value;
  const rs = rows.filter((r) => g(r, fx) != null && g(r, fy) != null && g(r, out) != null);
  if (rs.length < 30) return;
  const qx = quantiles(rs.map((r) => g(r, fx)), 3), qy = quantiles(rs.map((r) => g(r, fy)), 3);
  const bin = (v, q) => (v <= q[0] ? 0 : v <= q[1] ? 1 : 2);
  const cells = [...Array(3)].map(() => [...Array(3)].map(() => []));
  for (const r of rs) cells[bin(g(r, fy), qy)][bin(g(r, fx), qx)].push(r);
  const z = cells.map((row) => row.map((c) => (c.length ? mean(c.map((r) => g(r, out))) : null)));
  const txt = cells.map((row) => row.map((c) => `${c.length ? fmt(mean(c.map((r) => g(r, out))), 2) : "–"}<br>${c.length} / ${new Set(c.map((r) => g(r, "espn_id"))).size}g`));
  const lx = ["low", "mid", "high"].map((s, i) => `${s} ${fx}`), ly = ["low", "mid", "high"].map((s) => `${s} ${fy}`);
  Plotly.react("h1", [{ z, x: lx, y: ly, type: "heatmap", colorscale: [[0, "#ff6b6b"], [0.5, "#12161b"], [1, "#3ecf8e"]], zmid: out === "under" ? 0.5 : 0, text: txt, texttemplate: "%{text}", showscale: true }],
    { ...PL, margin: { l: 140, r: 20, t: 10, b: 60 } }, CFG);
  $("#htab").innerHTML = `<tr><th></th><th>${fx} cut 1</th><th>${fx} cut 2</th></tr><tr><td>${fx}</td><td>${fmt(qx[0], 2)}</td><td>${fmt(qx[1], 2)}</td></tr><tr><td>${fy}</td><td>${fmt(qy[0], 2)}</td><td>${fmt(qy[1], 2)}</td></tr>`;
}

// ---------------------------------------------------------------- ChatGPT export
function filterText() {
  const wins = $$(".f-win").filter((e) => e.checked).map((e) => e.value).join(", ");
  const sp = $$(".f-sp").filter((e) => e.checked).map((e) => e.value).join(", ");
  const ctx = [[null, $("#f-mid").selectedOptions[0].text], ["#f-d1", "both teams D-I"], ["#f-neutral", "neutral only"], ["#f-noneutral", "exclude neutral"], ["#f-nomot", "exclude motivating games"]]
    .filter(([id]) => id === null || $(id).checked).map(([, t]) => t).join(", ");
  return `windows ${wins}; rows ${$("#f-rows").selectedOptions[0].text}; NO bid ${$("#f-pmin").value}-${$("#f-pmax").value}c; ` +
    `outcome ${$("#f-out").value}; splits ${sp}; game state ${$("#f-quad").selectedOptions[0].text}; ${ctx || "no context filters"}; ` +
    `dates ${$("#f-d0").value || "start"}..${$("#f-d1d").value || "end"}`;
}
function tableToMd(el) {
  const rows = [...el.querySelectorAll("tr")].map((tr) => [...tr.children].map((c) => c.innerText.trim().replace(/\|/g, "/")));
  if (rows.length < 2) return [];
  return ["| " + rows[0].join(" | ") + " |", "|" + rows[0].map(() => " --- |").join(""), ...rows.slice(1).map((r) => "| " + r.join(" | ") + " |")];
}
function exportMd() {
  const out = $("#f-out").value, k = LASTKPI, L = [];
  L.push("# NCAAB over-ladder NO (buy the under): feature lab export", "");
  L.push("Trade: buy NO on Kalshi KXNCAAMBTOTAL (full-game total incl. OT) when the NO best bid is 25-60c, at halftime or 2H 20:00-15:00, " +
    "first qualifying quote per game/strike/window. Fill ASSUMED at the NO bid (optimistic: real resting fills are adversely selected); maker fee 0.0175*P*(1-P).");
  L.push("Data: Nov 2-23 2026 NCAA men's games from our archive. Exploratory: features were explored on these games; any rule needs fresh games (Nov 25+) " +
    "to be confirmed. Strikes of one game are correlated, so read the games column.", "");
  L.push(`Filters: ${filterText()}`, "");
  L.push("| rows | games | under won | market P(under) | mean NO bid | net c/contract | 95% CI (games) |", "|---|---|---|---|---|---|---|");
  L.push(`| ${k.rows} | ${k.games} | ${fmt(k.under)} | ${fmt(k.mkt)} | ${fmt(k.nobid)} | ${fmt(k.pnl, 2)} | ${fmt(k.lo, 2)} .. ${fmt(k.hi, 2)} |`, "");
  L.push("Outcomes: pnl_c = net cents per contract; excess = 1{under} - market P(under) (positive = the under beat its price); under = 1/0; " +
    "rem_minus_mkt = actual remaining points - market remaining; rem_rate_vs_pre = actual remaining pts/min / pregame pts/min.", "");
  L.push(`## Correlations with ${out} (Pearson r, Spearman rho) and with excess, sorted by |r|`, "");
  L.push("| feature | family | meaning | n | games | r | rho | r(excess) |", "|---|---|---|---|---|---|---|---|");
  [...LASTCORR].sort((a, b) => (Math.abs(b.r) || 0) - (Math.abs(a.r) || 0)).forEach((d) =>
    L.push(`| ${d.f} | ${d.fam} | ${D.families[d.fam][d.f]} | ${d.n} | ${d.games} | ${fmt(d.r)} | ${fmt(d.rho)} | ${fmt(d.rex)} |`));
  L.push("", `Multiple testing: ${LASTCORR.length} features; at 95% about ${Math.round(LASTCORR.length * 0.05)} look 'significant' by chance alone.`, "");
  if (LASTBINS) {
    const b = LASTBINS;
    L.push(`## Selected feature: ${b.f} by quintile (outcome ${b.out})`, "",
      `Pearson r ${fmt(b.r)} [${fmt(b.ci[0])}, ${fmt(b.ci[1])}] game-clustered; Spearman ${fmt(b.rho)}`, "");
    L.push("| bin | rows | games | under won | market P(under) | excess | net c | 95% CI |", "|---|---|---|---|---|---|---|---|");
    b.lab.forEach((l, i) => L.push(`| ${l} | ${b.n[i]} | ${b.gm[i]} | ${fmt(b.ur[i])} | ${fmt(b.pm[i])} | ${fmt(b.ur[i] - b.pm[i])} | ${fmt(b.pnl[i], 2)} | ${fmt(b.lo[i], 1)} .. ${fmt(b.hi[i], 1)} |`));
    L.push("");
  }
  stateTab(VIEW);
  const q = tableToMd($("#qtab"));
  if (q.length) L.push("## Expected vs actual game state", "", ...q, "");
  L.push(`League constants (1H, this sample): PPP ${D.league.ppp_1h.toFixed(3)}, 3P% ${(100 * D.league.three_pct).toFixed(1)}%. Data built ${D.generated.slice(0, 16)}Z.`);
  return L.join("\n");
}
async function copyGpt() {
  const md = exportMd();
  let ok = false;
  try { await navigator.clipboard.writeText(md); ok = true; } catch (e) { /* clipboard may be blocked; the download still works */ }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
  a.download = `ncaab_under_lab_${new Date().toISOString().slice(0, 16).replace(/[:T-]/g, "")}.md`;
  a.click();
  $("#gpt-msg").textContent = ok ? "copied + downloaded" : "downloaded (clipboard blocked)";
  setTimeout(() => ($("#gpt-msg").textContent = ""), 4000);
}

// ---------------------------------------------------------------- wiring
let TAB = "corr";
function refresh() {
  VIEW = filtered(); kpis(VIEW);
  if (TAB === "corr") { corrTable(VIEW); detail(VIEW); }
  if (TAB === "anchor") anchor(VIEW);
  if (TAB === "state") stateTab(VIEW);
  if (TAB === "heat") heat(VIEW);
}
async function main() {
  D = await (await fetch("/data.json")).json();
  COLS = D.columns; IDX = Object.fromEntries(COLS.map((c, i) => [c, i])); ALL = D.rows;
  $("#f-out").innerHTML = Object.entries(D.outcomes).map(([k, v]) => `<option value="${k}" title="${v}">${k}</option>`).join("");
  const splits = [...new Set(ALL.map((r) => g(r, "split")))].sort();
  $("#f-split").innerHTML = splits.map((s) => `<label><input type="checkbox" class="f-sp" value="${s}" checked> ${s}</label>`).join("");
  const feats = Object.values(D.families).flatMap((f) => Object.keys(f)).filter((f) => f in IDX);
  $("#h-x").innerHTML = feats.map((f) => `<option${f === "abs_pre_margin" ? " selected" : ""}>${f}</option>`).join("");
  $("#h-y").innerHTML = feats.map((f) => `<option${f === "abs_margin" ? " selected" : ""}>${f}</option>`).join("");
  $("#lg").textContent = `League constants from this sample (1H): PPP ${D.league.ppp_1h.toFixed(3)}, 3P% ${(100 * D.league.three_pct).toFixed(1)}%. Data built ${D.generated.slice(0, 16)}Z.`;
  SEL = "anchor_weight";
  $("#gpt").onclick = copyGpt;
  $$("aside input, aside select, #h-x, #h-y").forEach((e) => e.addEventListener("change", refresh));
  $$(".tabs button").forEach((b) => (b.onclick = () => { TAB = b.dataset.t; $$(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
    for (const t of ["corr", "anchor", "state", "heat"]) $("#t-" + t).hidden = t !== TAB; refresh(); }));
  refresh();
}
main();
