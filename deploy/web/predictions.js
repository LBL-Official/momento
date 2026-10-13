"use strict";
/* PREDICTIONS page: every site / author's pregame pick for today's and tomorrow's NBA games, the consensus,
   the exchange price, and each author's graded record with a 95% interval. Read-only: it places nothing.
   Data: /api/predictions (the scraper's latest.json, research/nba_predictions); the live stream only carries
   the header and the file's stamp, so the page re-fetches when a new run lands. Uses app.js's helpers.
   latest.json["lines"] = the 30-second line poller's per-game movement (nba_predictions/lines.py), merged in when
   a line moves (and every 5 min), so the page updates within ~30 s; latest.json["articles"] = prediction articles + parsed picks. */
(() => {
const PR = { tab: null, data: null, stamp: null, open: new Set(), bmk: "all", bkind: "all", bmin: 0, asite: "all", date: null };

function predictionsPage() {
  G = null;
  PR.tab = PR.tab || store.get("pred_tab", "slate");
  $("#view").innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn s" id="back">← back</button>
      <a class="btn s ghost" href="#/">home</a><h1>PREDICTIONS</h1><span class="faint" id="prgen"></span><span class="spacer"></span>
      <span class="seg" id="prtabs">${["slate", "articles", "results", "benchmarks", "sources"].map(t =>
        `<button class="btn s ${PR.tab === t ? "on" : "ghost"}" data-t="${t}">${t}</button>`).join("")}</span></div>
    <div id="pr"><div class="empty">loading predictions…</div></div>`;
  $("#back").onclick = goBack;
  $$("#prtabs [data-t]").forEach(b => b.onclick = () => { PR.tab = b.dataset.t; store.set("pred_tab", PR.tab);
    $$("#prtabs [data-t]").forEach(x => x.className = "btn s " + (x === b ? "on" : "ghost")); drawPred(); });
  PR.stamp = null;
  stream("predictions", {}, d => { if (d.stamp !== PR.stamp) { PR.stamp = d.stamp; loadPred(); } });
}

async function loadPred() {
  try {
    const r = await fetch("/api/predictions");
    const d = await r.json();
    if (!d.ready) { $("#pr").innerHTML = `<div class="empty">${esc(d.error || "no predictions yet: run the scraper")}</div>`; return; }
    PR.data = d; drawPred();
  } catch (e) { $("#pr").innerHTML = `<div class="empty">could not load predictions: ${esc(e)}</div>`; }
}

const pp = x => x === null || x === undefined ? "--" : `${(x * 100).toFixed(1)}%`;
const p0 = x => x === null || x === undefined ? "--" : `${Math.round(x * 100)}%`;
const ln = x => x === null || x === undefined ? "" : (x > 0 ? "+" : "") + x;
const ptTime = iso => new Date(iso).toLocaleString("en-US", { timeZone: "America/Los_Angeles", weekday: "short", hour: "numeric", minute: "2-digit" });
const KIND = { expert: "exp", model: "mdl", market: "mkt", public: "pub" };

function drawPred() {
  const d = PR.data; if (!d) return;
  $("#prgen").textContent = `last run ${d.last_run ? ptTime(d.last_run) : "--"} PT · ${d.n_picks} captures · ${d.n_graded} graded`;
  ({ slate: drawSlate, articles: drawArticles, results: drawResults, benchmarks: drawBench, sources: drawSources })[PR.tab]();
}

function sideName(g, side) { return side === "home" ? g.home : side === "away" ? g.away : side; }
function pickText(g, p) {
  if (p.market === "total") return `${p.side === "over" ? "O" : "U"} ${p.line ?? ""}`;
  return `${sideName(g, p.side)}${p.market === "spread" && p.line !== null ? " " + ln(p.line) : p.market === "moneyline" ? " ML" : ""}`;
}
function resMark(p) { return p.result === "W" ? `<b class="pos">W</b>` : p.result === "L" ? `<b class="neg">L</b>` : p.result === "P" ? `<b class="dim">P</b>` : `<span class="faint">·</span>`; }
function benchOf(p) { return (PR.data.benchmarks || []).find(b => b.source === p.source && b.author === p.author && b.market === p.market); }
function recText(b) {
  if (!b || !b.n) return `<span class="faint">no record${b && b.retro_n ? ` (${b.retro_n} retro)` : ""}</span>`;
  return `${b.w}-${b.l}${b.p ? "-" + b.p : ""} · ${p0(b.hit)} <span class="faint">[${p0(b.ci_lo)}–${p0(b.ci_hi)}]</span>`;
}

/* one market column of a game card */
function mktBox(g, mkt) {
  const c = (g.consensus || {})[mkt] || {}, first = mkt === "total" ? "over" : "home", second = mkt === "total" ? "under" : "away";
  const v1 = (c.votes || {})[first] || [], v2 = (c.votes || {})[second] || [];
  const cl = g.close || {};
  const ref = mkt === "spread" ? (cl.spread_home !== null && cl.spread_home !== undefined ? `${g.home} ${ln(cl.spread_home)}` : "")
            : mkt === "total" ? (cl.total ? `${cl.total}` : "") : (cl.ml_home ? `${g.away} ${ln(cl.ml_away)} / ${g.home} ${ln(cl.ml_home)}` : "");
  const lab1 = mkt === "total" ? "over" : g.home, lab2 = mkt === "total" ? "under" : g.away;
  const n = v1.length + v2.length, sh = n ? v1.length / n : null;
  const lean = c.weighted_lean || 0;
  let rows = "";
  if (mkt === "moneyline") {
    const mp = c.market_prob_home || {};
    const k = mp["market:kalshi"], pm = mp["market:polymarket"], bk = mp["market:books-median"] ?? mp["market:Draft Kings"];
    const mdl = c.model_prob_home;
    rows += `<tr><td class="l">Kalshi ${esc(g.home)}</td><td><b>${pp(k)}</b></td></tr>
      <tr><td class="l">Polymarket / books</td><td>${pp(pm)} / ${pp(bk)}</td></tr>
      <tr><td class="l">Models avg (${c.n_models || 0})</td><td><b>${pp(mdl)}</b>${mdl !== null && mdl !== undefined && k !== undefined
        ? ` <span class="${mdl - k >= 0 ? "pos" : "neg"}">${mdl - k >= 0 ? "+" : ""}${((mdl - k) * 100).toFixed(1)}</span>` : ""}</td></tr>`;
  }
  rows += `<tr><td class="l">Picks ${esc(lab1)} / ${esc(lab2)}</td><td><b>${v1.length}</b> / <b>${v2.length}</b>${sh === null ? "" : ` <span class="faint">(${p0(sh)})</span>`}</td></tr>
    <tr><td class="l">Record-weighted</td><td class="${lean > 0 ? "pos" : lean < 0 ? "neg" : "faint"}">${lean === 0 ? "even" : `${lean > 0 ? lab1 : lab2} ${Math.abs(lean).toFixed(2)}`}</td></tr>`;
  for (const pu of c.public || []) rows += `<tr><td class="l">Public (${esc(pu.source)})</td><td>${esc(pu.side === "home" ? g.home : pu.side === "away" ? g.away : pu.side)} ${p0(pu.share)}</td></tr>`;
  return `<div class="pr-m"><div class="pr-mh"><b>${mkt.toUpperCase()}</b><span class="faint">${esc(ref)}</span></div>
    <table class="t pr-kv"><tbody>${rows}</tbody></table></div>`;
}

function gameCard(g) {
  const fin = g.status === "STATUS_FINAL" && g.home_score !== null;
  const open = PR.open.has(g.event_id);
  const nonPub = (g.picks || []).filter(p => p.kind !== "public");
  const head = `<div class="pr-gh" data-g="${esc(g.event_id)}"><b>${esc(g.away)} @ ${esc(g.home)}</b>
    <span class="faint">${(window.rvTeamLink || ((c, h) => h))(g.away, esc(g.away_name))} at ${(window.rvTeamLink || ((c, h) => h))(g.home, esc(g.home_name))}</span><span class="spacer"></span>
    ${g.season_type !== "regular" ? `<span class="pr-tag">${esc(g.season_type)}</span>` : ""}
    ${fin ? `<b>${g.away_score}–${g.home_score} F</b>` : `<span>${ptTime(g.tip)} PT</span>`}
    ${steamBadges(g)}<span class="faint">${nonPub.length} picks · ${new Set(nonPub.map(p => p.source)).size} sites${nArt(g) ? ` · ${nArt(g)} articles` : ""}</span><span class="faint">${open ? "▾" : "▸"}</span></div>`;
  const body = linesStrip(g) + `<div class="pr-ms">${["moneyline", "spread", "total"].map(m => mktBox(g, m)).join("")}</div>`;
  const detail = open ? `<table class="t pr-picks"><thead><tr><th class="l">Site</th><th class="l">Author</th><th>Kind</th><th>Market</th>
      <th class="l">Pick</th><th>Prob</th><th class="l">Author record (this market)</th><th>Captured</th><th>Res</th></tr></thead><tbody>
      ${(g.picks || []).map(p => `<tr><td class="l">${esc(p.source)}</td><td class="l">${safeUrl(p.url) ? `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.author)}</a>` : esc(p.author)}${p.note ? ` <span class="faint">${esc(p.note)}</span>` : ""}</td>
        <td class="faint">${KIND[p.kind] || p.kind}</td><td class="faint">${p.market}</td><td class="l"><b>${esc(pickText(g, p))}</b></td>
        <td>${p.prob === null ? (p.weight !== null && p.weight !== undefined ? `<span class="faint">${p0(p.weight)} bets</span>` : "") : pp(p.prob)}</td>
        <td class="l">${recText(benchOf(p))}</td><td class="${p.capture === "pre_tip" ? "faint" : "y"}">${p.capture === "pre_tip" ? "pre-tip" : "after tip"}</td><td>${resMark(p)}</td></tr>`).join("")}
      </tbody></table>${linesDetail(g)}${gameArticles(g)}` : "";
  return `<div class="box pr-g">${head}${body}${detail}</div>`;
}

function bindCards() {
  $$("#pr [data-g]").forEach(h => h.onclick = () => { const id = h.dataset.g; PR.open.has(id) ? PR.open.delete(id) : PR.open.add(id); drawPred(); });
}

/* ---------------- date navigation (slate + articles): PR.date = the chosen slate, null = follow the live one */
const isFinal = g => g.status === "STATUS_FINAL" && g.home_score !== null && g.home_score !== undefined;
const ptToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" });
function slateDates() { return [...new Set(PR.data.games.map(g => g.game_date))].sort(); }
/* the live slate: the owner's (Pacific) day until all of its games are final, then the next day with games */
function liveDate() {
  const ds = slateDates(), t = ptToday();
  const open = ds.find(x => x >= t && PR.data.games.some(g => g.game_date === x && !isFinal(g)));
  return open || ds.filter(x => x >= t)[0] || ds[ds.length - 1];
}
function curDate() { const ds = slateDates(); return PR.date && ds.includes(PR.date) ? PR.date : liveDate(); }
function dayLabel(x) { return new Date(x + "T12:00:00Z").toLocaleDateString("en-US", { timeZone: "UTC", weekday: "short", month: "numeric", day: "numeric" }); }
function dateNav() {
  const ds = slateDates(), cur = curDate(), i = ds.indexOf(cur), live = liveDate();
  const info = x => { const gs = PR.data.games.filter(g => g.game_date === x), f = gs.filter(isFinal).length;
    return `${dayLabel(x)} · ${gs.length} game${gs.length === 1 ? "" : "s"}${f === gs.length ? " · final" : f ? ` · ${f} final` : ""}${x === live ? " · live slate" : ""}`; };
  return `<div class="row pr-dnav"><button class="btn s ${i > 0 ? "" : "ghost"}" id="dprev" ${i > 0 ? "" : "disabled"}>‹ ${i > 0 ? esc(dayLabel(ds[i - 1])) : ""}</button>
    <select id="dsel">${ds.map(x => `<option value="${esc(x)}" ${x === cur ? "selected" : ""}>${esc(info(x))}</option>`).join("")}</select>
    <button class="btn s ${i < ds.length - 1 ? "" : "ghost"}" id="dnext" ${i < ds.length - 1 ? "" : "disabled"}>${i < ds.length - 1 ? esc(dayLabel(ds[i + 1])) : ""} ›</button>
    ${cur !== live ? `<button class="btn s" id="dlive">→ live slate (${esc(dayLabel(live))})</button>` : `<span class="faint">live slate${cur > ptToday() ? ": today's games are final" : ""}</span>`}
    <span class="faint">← → keys</span></div>`;
}
function bindDateNav(redraw) {
  const ds = slateDates(), go = x => { PR.date = x === liveDate() ? null : x; redraw(); };
  const i = ds.indexOf(curDate());
  if ($("#dprev")) $("#dprev").onclick = () => i > 0 && go(ds[i - 1]);
  if ($("#dnext")) $("#dnext").onclick = () => i < ds.length - 1 && go(ds[i + 1]);
  if ($("#dsel")) $("#dsel").onchange = e => go(e.target.value);
  if ($("#dlive")) $("#dlive").onclick = () => { PR.date = null; redraw(); };
}
document.addEventListener("keydown", e => {
  if (!location.hash.startsWith("#/predictions") || !["slate", "articles"].includes(PR.tab) || !PR.data) return;
  if (e.target.closest && e.target.closest("input, select, textarea")) return;
  if (e.key === "ArrowLeft" && $("#dprev")) $("#dprev").click();
  if (e.key === "ArrowRight" && $("#dnext")) $("#dnext").click();
});

function drawSlate() {
  const d = PR.data, day = curDate(), games = d.games.filter(g => g.game_date === day);
  const done = games.filter(g => isFinal(g));
  const graded = games.flatMap(g => (g.picks || []).filter(p => p.result && p.kind !== "public"));
  const w = graded.filter(p => p.result === "W").length, l = graded.filter(p => p.result === "L").length;
  $("#pr").innerHTML = dateNav() + (games.length ? `<h2 class="pr-day">${esc(dayLabel(day))} · ${games.length} games${done.length ? ` · ${done.length} final` : ""}${graded.length ? ` · picks graded <b>${w}-${l}</b>` : ""}</h2>${games.map(gameCard).join("")}`
    + `<div class="faint pr-foot">Models avg = mean stated win probability of the model sources for ${"the home team"}; the coloured number is models minus the Kalshi mid at the last capture.
       Record-weighted = sum over authors of log-odds of their shrunk hit rate (Beta(${d.prior},${d.prior}) prior), so authors without a record count 0. Research context, not an order signal.</div>`
    : `<div class="empty">no NBA games on this date</div>`);
  bindDateNav(drawSlate);
  bindCards();
}

function drawResults() {
  const d = PR.data, games = d.games.filter(g => g.game_date < d.today || g.status === "STATUS_FINAL").reverse();
  $("#pr").innerHTML = games.length ? games.map(g => {
    const done = (g.picks || []).filter(p => p.result && p.kind !== "public");
    const w = done.filter(p => p.result === "W").length, l = done.filter(p => p.result === "L").length;
    return gameCard(g).replace(`<div class="pr-ms">`, `<div class="pr-sum">${done.length ? `picks graded <b>${w}-${l}</b> (${p0(w / Math.max(1, w + l))})` : "nothing graded"}</div><div class="pr-ms">`);
  }).join("") : `<div class="empty">no graded games yet</div>`;
  bindCards();
}

function ciBar(b) {
  if (b.ci_lo === null) return "";
  const x = v => (v * 100).toFixed(1);
  return `<svg class="pr-ci" viewBox="0 0 100 10" preserveAspectRatio="none" aria-label="95% interval ${p0(b.ci_lo)} to ${p0(b.ci_hi)}">
    <line x1="50" x2="50" y1="0" y2="10" stroke="var(--line2)"/><line x1="52.4" x2="52.4" y1="0" y2="10" stroke="var(--faint)" stroke-dasharray="1 1"/>
    <rect x="${x(b.ci_lo)}" y="3" width="${x(b.ci_hi - b.ci_lo)}" height="4" fill="${b.ci_lo > 0.5 ? "var(--green)" : b.ci_hi < 0.5 ? "var(--red)" : "var(--dim)"}" opacity=".75"/>
    <rect x="${x(b.hit) - 0.6}" y="1" width="1.2" height="8" fill="var(--white)"/></svg>`;
}

function drawBench() {
  const d = PR.data;
  const rows = d.benchmarks.filter(b => (PR.bmk === "all" || b.market === PR.bmk) && (PR.bkind === "all" || b.kind === PR.bkind) && b.n >= PR.bmin);
  const sel = (id, v, opts) => `<select id="${id}">${opts.map(o => `<option ${o === String(v) ? "selected" : ""}>${o}</option>`).join("")}</select>`;
  $("#pr").innerHTML = `<div class="row" style="margin-bottom:8px">market ${sel("bmk", PR.bmk, ["all", "moneyline", "spread", "total"])}
      kind ${sel("bkind", PR.bkind, ["all", "expert", "model", "market", "public"])} min graded ${sel("bmin", PR.bmin, ["0", "5", "20", "50", "100"])}
      <span class="spacer"></span><span class="faint">pre-tip captures only · interval = Wilson 95% · dashed line = 52.4% (−110 breakeven)</span></div>
    <div class="box"><table class="t pr-bench"><thead><tr><th class="l">Author</th><th class="l">Site</th><th>Kind</th><th>Market</th><th>W-L-P</th>
      <th>Hit</th><th>95% interval</th><th style="width:140px"></th><th>Shrunk</th><th>Brier</th><th>Last 30</th><th>Retro</th></tr></thead><tbody>
      ${rows.map(b => `<tr><td class="l"><b>${esc(b.author)}</b></td><td class="l faint">${esc(b.source)}</td><td class="faint">${KIND[b.kind] || b.kind}</td><td class="faint">${b.market}</td>
        <td>${b.w}-${b.l}${b.p ? "-" + b.p : ""}</td><td><b>${pp(b.hit)}</b></td><td class="faint">${b.ci_lo === null ? "" : `${p0(b.ci_lo)}–${p0(b.ci_hi)}`}</td>
        <td>${ciBar(b)}</td><td>${pp(b.skill)}</td><td>${b.brier === null ? "" : b.brier.toFixed(3)}</td>
        <td>${b.last30 && b.last30.n ? `${b.last30.w}-${b.last30.l}` : ""}</td><td class="faint">${b.retro_n || ""}</td></tr>`).join("") || `<tr><td class="l faint" colspan="12">nothing graded yet</td></tr>`}
      </tbody></table></div>
    <div class="faint pr-foot">Each author's record counts only predictions captured before tip. "Retro" = picks first seen after tip (e.g. a run made after the games),
      graded for display but kept out of the record. Shrunk = (W + ${d.prior}) / (N + ${2 * d.prior}): what the consensus weights by. Brier only where the site states a probability (lower is better; 0.25 = coin flip).</div>`;
  for (const [id, k] of [["bmk", "bmk"], ["bkind", "bkind"], ["bmin", "bmin"]])
    $("#" + id).onchange = e => { PR[k] = k === "bmin" ? Number(e.target.value) : e.target.value; drawBench(); };
}

function drawSources() {
  const d = PR.data;
  $("#pr").innerHTML = `<div class="box"><table class="t"><thead><tr><th class="l">Source</th><th class="l">Name</th><th>Status</th><th>Picks</th><th>Authors</th>
      <th>Games</th><th>Slate</th><th>ms</th><th class="l">Last run</th><th class="l">Error</th></tr></thead><tbody>
    ${d.sources.map(s => `<tr><td class="l"><b>${esc(s.source)}</b></td><td class="l faint">${esc(s.name)}</td>
      <td>${s.ok ? (s.picks ? `<b class="pos">ok</b>` : `<span class="y">empty</span>`) : `<b class="neg">error</b>`}</td><td>${s.picks}</td><td>${s.authors ?? ""}</td>
      <td>${s.games ?? ""}</td><td class="faint">${esc(s.date)}</td><td class="faint">${s.ms}</td><td class="l faint">${s.at ? ptTime(s.at) : ""}</td>
      <td class="l faint">${esc(s.error || "")}</td></tr>`).join("")}</tbody></table></div>
    <div class="faint pr-foot">"empty" = the site answered but had nothing for that slate (common in preseason). Scraper: research/nba_predictions · data ~/MomentoArchive/predictions/data.</div>` + linesStatus();
}

/* ---------------- line movement (latest.json.lines, the 30-second poller) */
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : null;   // a feed could carry a javascript: URL
const LN = g => ((PR.data.lines || {}).games || {})[g.event_id];
const c1 = x => x === null || x === undefined ? "--" : `${(x * 100).toFixed(1)}¢`;
const dl = (x, unit = "") => x === null || x === undefined || x === 0 ? "" : ` <span class="${x > 0 ? "pos" : "neg"}">${x > 0 ? "+" : ""}${+x.toFixed(2)}${unit}</span>`;
const kf = x => x === null || x === undefined ? "--" : Math.abs(x) >= 1000 ? `${(x / 1000).toFixed(1)}k` : `${Math.round(x)}`;
const hm = t => new Date(typeof t === "number" ? t * 1000 : t).toLocaleTimeString("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit" });
const STEAM_LABEL = { spread: "spread", total: "total", kalshi: "Kalshi", pm: "Poly", k_spread: "K spread", k_total: "K total" };

/* inline sparkline of series column i (time in column 0); dashed line at tip */
function spark(L, i, tipIso, f = v => v) {
  const rows = (L.series || []).filter(r => r[i] !== null && r[i] !== undefined);
  if (rows.length < 2) return `<span class="faint pr-nos">${rows.length ? "1 poll so far" : "no data"}</span>`;
  const W = 132, H = 26, t0 = L.series[0][0], t1 = L.series[L.series.length - 1][0] || t0 + 1;
  let lo = Math.min(...rows.map(r => r[i])), hi = Math.max(...rows.map(r => r[i]));
  if (hi === lo) { lo -= 1e-6; hi += 1e-6; }
  const X = t => ((t - t0) / Math.max(1, t1 - t0) * (W - 4) + 2).toFixed(1), Y = v => (H - 3 - (v - lo) / (hi - lo) * (H - 6)).toFixed(1);
  const tip = Date.parse(tipIso) / 1000, last = rows[rows.length - 1];
  /* gaps (poller asleep / off / offline): shaded; a source with no history there (books, ESPN, ladders) gets its
     line broken at the gap instead of a straight line through it; Kalshi / Polymarket were backfilled */
  const src = (L.series_src || [])[i], gaps = L.gaps || [];
  const cut = gaps.filter(g => !(g.backfilled || []).includes(src)).map(g => g.to_ts);
  const segs = [[]];
  for (const r of rows) { if (segs[segs.length - 1].length && cut.some(c => segs[segs.length - 1].slice(-1)[0][0] < c && r[0] >= c)) segs.push([]); segs[segs.length - 1].push(r); }
  const shade = gaps.map(g => { const a = Math.max(t0, g.from_ts), b = Math.min(t1, g.to_ts); return b > a
    ? `<rect x="${X(a)}" y="0" width="${Math.max(1, X(b) - X(a))}" height="${H}" fill="var(--yellow-soft)"><title>no polls ${esc(hm(g.from_ts))}–${esc(hm(g.to_ts))} PT (${g.minutes} min)${(g.backfilled || []).includes(src) ? ", backfilled from history" : ", no history for this line"}</title></rect>` : ""; }).join("");
  return `<svg class="pr-sp" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><title>${esc(f(rows[0][i]))} → ${esc(f(last[i]))} · low ${esc(f(lo))} high ${esc(f(hi))} · ${rows.length} points</title>
    ${shade}${tip > t0 && tip < t1 ? `<line x1="${X(tip)}" x2="${X(tip)}" y1="0" y2="${H}" stroke="var(--faint)" stroke-dasharray="2 2"/>` : ""}
    ${segs.filter(sg => sg.length).map(sg => sg.length === 1 ? `<circle cx="${X(sg[0][0])}" cy="${Y(sg[0][i])}" r="1" fill="var(--cyan)"/>`
      : `<polyline fill="none" stroke="var(--cyan)" stroke-width="1.3" points="${sg.map(r => `${X(r[0])},${Y(r[i])}`).join(" ")}"/>`).join("")}
    <circle cx="${X(last[0])}" cy="${Y(last[i])}" r="2" fill="var(--white)"/></svg>`;
}

function steamBadges(g) {
  const L = LN(g); if (!L || !(L.steam || []).length) return "";
  const s = L.steam.slice(-3).map(x => `${STEAM_LABEL[x.metric] || x.metric} ${x.delta > 0 ? "+" : ""}${x.metric === "kalshi" || x.metric === "pm" ? (x.delta * 100).toFixed(0) + "¢" : x.delta} ${hm(x.t)}`);
  return `<span class="pr-steam" title="steam = a move of ≥ the threshold within ${PR.data.lines.steam_rules.window_min} min before tip">STEAM ${esc(s.join(" · "))}</span>`;
}

function linesStrip(g) {
  const L = LN(g); if (!L) return "";
  const m = L.move || {}, v = L.volume || {}, pu = L.public, home = g.home;
  const sp = m.spread || {}, to = m.total || {}, k = m.kalshi || {}, es = m.espn || {};
  const sgn = x => x === null || x === undefined ? "--" : (x > 0 ? "+" : "") + x;
  const openNow = (o, n, f = sgn) => `${o === null || o === undefined ? "" : `${f(o)} → `}<b>${f(n)}</b>${dl(o === null || o === undefined || n === null || n === undefined ? null : n - o)}`;
  const ks = L.kalshi_spread || {}, kt = L.kalshi_total || {}, pm = L.pm || {};
  const pc = x => x == null ? "--" : `${x}%`;
  const drift = (key, lab) => pu && (pu.now[key + "_tickets"] != null || pu.now[key + "_money"] != null)
    ? `<tr><td class="l">${lab}</td><td>${pc(pu.now[key + "_tickets"])} / ${pc(pu.now[key + "_money"])}${dl((pu.drift || {})[key + "_tickets"], "")}</td></tr>` : "";
  return `<div class="pr-ln">
    <div class="pr-lc"><div class="pr-lh">KALSHI ${esc(home)} <span class="faint">mid</span></div>${spark(L, 1, g.tip, c1)}
      <div>${c1(k.first)} → <b>${c1(k.now)}</b>${dl(k.chg === null || k.chg === undefined ? null : k.chg * 100, "¢")}</div>
      <div class="faint">vol ${kf(v.kalshi)}${v.kalshi_1h ? ` (+${kf(v.kalshi_1h)} 1h)` : ""} · OI ${kf(v.kalshi_oi)} · Poly ${c1((pm || {}).mid)} vol ${kf(v.pm)}</div></div>
    <div class="pr-lc"><div class="pr-lh">SPREAD ${esc(home)} <span class="faint">books median</span></div>${spark(L, 2, g.tip, sgn)}
      <div>${openNow(sp.open ?? sp.first, sp.now)} <span class="faint">${sp.open !== undefined && sp.open !== null ? "open→now" : "first→now"}</span></div>
      <div class="faint">Kalshi fair ${sgn(ks.fair_home)} · Poly ${pm.spread ? `${sgn(pm.spread.line_home)} @${c1(pm.spread.p_home)}` : "--"} · ESPN ${sgn(es.spread)}</div></div>
    <div class="pr-lc"><div class="pr-lh">TOTAL <span class="faint">books median</span></div>${spark(L, 3, g.tip, x => x)}
      <div>${openNow(to.open ?? to.first, to.now, x => x ?? "--")} <span class="faint">${to.open !== undefined && to.open !== null ? "open→now" : "first→now"}</span></div>
      <div class="faint">Kalshi fair ${kt.fair ?? "--"} · Poly ${pm.total ? `${pm.total.line} @${c1(pm.total.p_over)} o` : "--"} · ESPN ${es.total ?? "--"}</div></div>
    <div class="pr-lc"><div class="pr-lh">PUBLIC <span class="faint">tickets / money, drift since first poll</span></div>
      <table class="t pr-kv"><tbody>${drift("ml_home", `ML ${esc(home)}`)}${drift("spread_home", `ATS ${esc(home)}`)}${drift("over", "Over")}
      ${pu ? "" : `<tr><td class="l faint">no splits yet</td><td></td></tr>`}</tbody></table>
      <div class="faint">${pu && pu.num_bets ? `${pu.num_bets} bets tracked · ` : ""}${L.polls} polls, last ${hm(L.last_t)}</div></div>
  </div>${gapNote(L)}`;
}

function gapNote(L) {
  const gs = L.gaps || []; if (!gs.length) return "";
  const tot = gs.reduce((n, x) => n + (x.minutes || 0), 0), g = gs[gs.length - 1];
  return `<div class="pr-gap">${gs.length} gap${gs.length > 1 ? "s" : ""} in polling (${Math.round(tot)} min; last ${esc(hm(g.from_ts))}–${esc(hm(g.to_ts))} PT):
    ${(g.backfilled || []).length ? `${esc(g.backfilled.join(", "))} backfilled from history` : "nothing backfilled"} · no history for ${esc((g.missing || []).join(", "))} (shaded, not interpolated)</div>`;
}

function linesDetail(g) {
  const L = LN(g); if (!L) return "";
  const B = L.books || {}, sgn = x => x === null || x === undefined ? "" : (x > 0 ? "+" : "") + x;
  const books = Object.entries(B).sort(([a], [b]) => (a === "Open") - (b === "Open") || (a === "Consensus") - (b === "Consensus"));
  const steam = (L.steam || []).map(x => `<tr><td class="l">${hm(x.t)}</td><td class="l">${STEAM_LABEL[x.metric] || x.metric}</td>
      <td>${x.metric === "kalshi" || x.metric === "pm" ? `${c1(x.from)} → ${c1(x.to)}` : `${x.from} → ${x.to}`}</td><td>${x.minutes} min</td></tr>`).join("");
  return `<div class="pr-ld"><table class="t pr-books"><thead><tr><th class="l">Book</th><th>ML ${esc(g.away)}</th><th>ML ${esc(g.home)}</th>
      <th>Spread ${esc(g.home)}</th><th>odds</th><th>Total</th><th>o / u</th></tr></thead><tbody>
      ${books.map(([n, b]) => `<tr class="${n === "Open" || n === "Consensus" ? "faint" : ""}"><td class="l">${esc(n)}</td><td>${sgn(b.ml_away)}</td><td>${sgn(b.ml_home)}</td>
        <td><b>${sgn(b.spread_home)}</b></td><td class="faint">${sgn(b.spread_home_odds)}</td><td><b>${b.total ?? ""}</b></td>
        <td class="faint">${sgn(b.over_odds)} / ${sgn(b.under_odds)}</td></tr>`).join("") || `<tr><td class="l faint" colspan="7">no book lines</td></tr>`}
      </tbody></table>
    <div style="min-width:0">${steam ? `<table class="t pr-books"><thead><tr><th class="l">Steam (pre-tip)</th><th class="l">Market</th><th>Move</th><th>In</th></tr></thead>
      <tbody>${steam}</tbody></table>` : `<div class="faint">Steam (pre-tip): none, no move of ≥1 pt spread / ≥2 pt total / ≥3¢ exchange within ${PR.data.lines.steam_rules.window_min} min.</div>`}
      <div class="faint pr-foot">Kalshi ${esc((L.kalshi || {}).ticker || "")} bid/ask ${c1((L.kalshi || {}).bid)}/${c1((L.kalshi || {}).ask)} last ${c1((L.kalshi || {}).last)} ·
        spread ladder vol ${kf((L.volume || {}).k_spread_vol)} · total ladder vol ${kf((L.volume || {}).k_total_vol)} · Poly liq ${kf((L.volume || {}).pm_liq)}.
        Kalshi fair = where the spread / total ladder's two-sided mids cross 50%.</div></div></div>`;
}

/* ---------------- articles (latest.json.articles) */
const artsOf = g => (PR.data.articles || []).filter(a => a.event_id === g.event_id);
const nArt = g => artsOf(g).length;
function artPick(g, a, p) {
  const gp = (g.picks || []).find(x => x.source === p.source && x.author === p.author && x.market === p.market);
  return `<span class="pr-chip">${esc(pickText(g, p))}${gp ? " " + resMark(gp) : ""}</span>`;
}
function artRow(g, a) {
  const pub = a.published ? ptTime(a.published) : "";
  const rec = a.picks && a.picks.length ? recText(benchOf(a.picks[0])) : "";
  return `<div class="pr-art"><div class="pr-arth"><span class="pr-site">${esc(a.site)}</span>
      ${safeUrl(a.url) ? `<a href="${esc(a.url)}" target="_blank" rel="noopener noreferrer"><b>${esc(a.title || a.url)}</b></a>` : `<b>${esc(a.title || a.url)}</b>`}</div>
    <div class="pr-artm"><span>${a.author ? esc(a.author) : `<span class="faint">no byline</span>`}</span><span class="faint">${esc(pub)}${pub ? " PT" : ""}</span>
      ${(a.picks || []).map(p => artPick(g, a, p)).join("")}${a.picks && a.picks.length ? `<span class="faint">${rec}</span>` : `<span class="faint">no pick parsed</span>`}</div>
    ${a.excerpt ? `<div class="faint pr-exc">${esc(a.excerpt)}</div>` : ""}</div>`;
}
function gameArticles(g) {
  const as = artsOf(g);
  return as.length ? `<div class="pr-arts">${as.map(a => artRow(g, a)).join("")}</div>` : "";
}

function drawArticles() {
  const d = PR.data, arts = d.articles || [];
  const sites = [...new Set(arts.map(a => a.site))].sort();
  const day = curDate(), games = d.games.filter(g => g.game_date === day);
  const sel = (id, v, opts) => `<select id="${id}">${opts.map(o => `<option ${o === v ? "selected" : ""}>${o}</option>`).join("")}</select>`;
  const blocks = games.map(g => {
    const as = artsOf(g).filter(a => PR.asite === "all" || a.site === PR.asite);
    if (!as.length) return "";
    const np = as.reduce((n, a) => n + (a.picks || []).length, 0);
    return `<div class="box pr-g"><div class="pr-gh" style="cursor:default"><b>${esc(g.away)} @ ${esc(g.home)}</b><span class="faint">${esc(g.game_date)} · ${ptTime(g.tip)} PT</span>
      <span class="spacer"></span>${steamBadges(g)}<span class="faint">${as.length} articles · ${np} picks</span></div><div class="pr-arts">${as.map(a => artRow(g, a)).join("")}</div></div>`;
  }).join("");
  const st = d.article_sites || [];
  $("#pr").innerHTML = dateNav() + `<div class="row" style="margin-bottom:8px">site ${sel("asite", PR.asite, ["all", ...sites])}
      <span class="spacer"></span><span class="faint">${arts.length} articles on the page's games · title, byline, time and the page's own summary only</span></div>
    ${blocks || `<div class="empty">no prediction articles captured for this date yet</div>`}
    <div class="box" style="margin-top:10px"><table class="t"><thead><tr><th class="l">Site</th><th>Status</th><th>Articles</th><th>Picks</th><th>Authors</th><th class="l">Slate</th><th class="l">Last run</th><th class="l">Error</th></tr></thead><tbody>
      ${st.map(s => `<tr><td class="l"><b>${esc(s.site)}</b> <span class="faint">${esc(s.name)}</span></td><td>${s.ok ? (s.articles ? `<b class="pos">ok</b>` : `<span class="y">empty</span>`) : `<b class="neg">error</b>`}</td>
        <td>${s.articles}</td><td>${s.picks}</td><td>${s.authors ?? ""}</td><td class="l faint">${esc(s.date)}</td><td class="l faint">${s.at ? ptTime(s.at) : ""}</td><td class="l faint">${esc(s.error || "")}</td></tr>`).join("") || `<tr><td class="l faint" colspan="8">article capture has not run yet (it runs with the daily scrape)</td></tr>`}
    </tbody></table></div>
    <div class="faint pr-foot">Picks are parsed from each article's stated pick ("Pick:", "Best bet:", "Prediction:" ...) and graded like any author: source = &lt;site&gt;.art, author = the byline. Articles without a byline keep no record. Paywalled / login pages are skipped, never bypassed.</div>`;
  bindDateNav(drawArticles);
  $("#asite").onchange = e => { PR.asite = e.target.value; drawArticles(); };
}

function linesStatus() {
  const L = PR.data.lines; if (!L || !L.last_poll) return `<div class="faint pr-foot">Line poller: no poll yet (launchd com.momento.predictions.lines, every 30 s).</div>`;
  const p = L.last_poll;
  return `<div class="box" style="margin-top:10px"><table class="t"><thead><tr><th class="l">Line poll ${esc(hm(p.t))} PT</th><th>Status</th><th>ms</th><th class="l">Error</th></tr></thead><tbody>
    ${Object.entries(p.sources).map(([k, s]) => `<tr><td class="l">${esc(k)}</td><td>${s.ok ? `<b class="pos">ok</b>` : `<b class="neg">error</b>`}</td><td class="faint">${s.ms}</td><td class="l faint">${esc(s.error || "")}</td></tr>`).join("")}
    </tbody></table><div class="faint pr-foot">${p.live} open games · ${p.requests} requests · ${kf(p.bytes / 1024)} KB · coverage ${esc(Object.entries(p.coverage).map(([k, v]) => `${k} ${v}`).join(", "))}</div></div>`;
}

window.predictionsPage = predictionsPage;
})();
