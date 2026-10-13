"use strict";
/* PROPS page: NBA player props across the DFS pick'em boards (PrizePicks, Underdog, Sleeper, Dabble), the books
   (FanDuel, Pinnacle, Action Network's DK / MGM / Caesars / bet365 / BetRivers) and the exchanges (Kalshi,
   Polymarket): every board's line per player stat, its open -> now movement, the cross-board consensus, boards
   that sit off the books, and prop-pick authors graded on the box score. Read-only: it places nothing.
   Data: /api/props (summary) and /api/props?game=<NBA gameId> (one game), the research/nba_props poller's files.
   The live stream carries only the header and the file stamp; the page re-fetches when a poll lands. */
(() => {
const PP = { tab: null, data: null, stamp: null, open: new Set(), games: {}, row: null, stat: "all", q: "", flagsOnly: false,
             akind: "all", astat: "all", amin: 0, timer: null };
const TABS = ["board", "edges", "results", "authors", "boards", "sources"];

function propsPage() {
  G = null;
  PP.tab = PP.tab || store.get("props_tab", "board");
  $("#view").innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn s" id="back">← back</button>
      <a class="btn s ghost" href="#/">home</a><h1>PROPS</h1><span class="faint" id="ppgen"></span><span class="spacer"></span>
      <span class="seg" id="pptabs">${TABS.map(t => `<button class="btn s ${PP.tab === t ? "on" : "ghost"}" data-t="${t}">${t}</button>`).join("")}</span></div>
    <div id="pp"><div class="empty">loading props…</div></div>`;
  $("#back").onclick = goBack;
  $$("#pptabs [data-t]").forEach(b => b.onclick = () => { PP.tab = b.dataset.t; store.set("props_tab", PP.tab);
    $$("#pptabs [data-t]").forEach(x => x.className = "btn s " + (x === b ? "on" : "ghost")); draw(); });
  PP.stamp = null; PP.games = {};
  if (PP.timer) { clearInterval(PP.timer); PP.timer = null; }
  stream("props", {}, d => {
    if (d.stamp === undefined) {   // a desk started before the props endpoint existed: poll instead of the stamp
      if (!PP.timer) { load(); PP.timer = setInterval(() => { if (location.hash.startsWith("#/props")) load(); else { clearInterval(PP.timer); PP.timer = null; } }, 60000); }
      return;
    }
    if (d.stamp !== PP.stamp) { PP.stamp = d.stamp; PP.games = {}; load(); }
  });
}

async function load() {
  try {
    const r = await fetch("/api/props");
    if (r.status === 404) { $("#pp").innerHTML = `<div class="empty">this desk process predates the PROPS endpoint: it serves /api/props after its next restart</div>`; return; }
    const d = await r.json();
    if (!d.ready) { $("#pp").innerHTML = `<div class="empty">${esc(d.error || "no props yet: the poller has not run")}</div>`; return; }
    PP.data = d; draw();
    for (const id of PP.open) loadGame(id, true);
  } catch (e) { $("#pp").innerHTML = `<div class="empty">could not load props: ${esc(e)}</div>`; }
}

async function loadGame(id, force) {
  if (PP.games[id] && !force) return draw();
  try {
    const r = await fetch("/api/props?game=" + encodeURIComponent(id));
    const d = await r.json();
    if (d.ready) PP.games[id] = d;
  } catch (e) { toast("could not load game props: " + e, false); }
  draw();
}

/* ---------------- helpers */
const p0 = x => x === null || x === undefined ? "--" : `${Math.round(x * 100)}%`;
const pp1 = x => x === null || x === undefined ? "--" : `${(x * 100).toFixed(1)}%`;
const ln = x => x === null || x === undefined ? "--" : (Number.isInteger(x) ? String(x) : x.toFixed(1));
const sg = x => (x > 0 ? "+" : "") + (Number.isInteger(x) ? x : x.toFixed(1));
const ptTime = iso => new Date(iso).toLocaleString("en-US", { timeZone: "America/Los_Angeles", weekday: "short", month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });
const ago = iso => { const s = (Date.now() - new Date(iso).getTime()) / 1000; return s < 90 ? `${Math.round(s)}s` : s < 5400 ? `${Math.round(s / 60)}m` : s < 172800 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`; };
const STAT = () => (PP.data && PP.data.stats) || {};
const statName = s => STAT()[s] || (s.startsWith("q1_") ? "1Q " + (STAT()[s.slice(3)] || s.slice(3)) : s.startsWith("h1_") ? "1H " + (STAT()[s.slice(3)] || s.slice(3)) : s.replace(/^x:/, ""));
const SITE = { prizepicks: "PP", underdog: "UD", sleeper: "SLP", dabble: "DAB", kalshi: "KAL", polymarket: "POLY",
               "book:fanduel": "FD", "book:pinnacle": "PIN", "book:draftkings": "DK", "book:betmgm": "MGM", "book:caesars": "CZR",
               "book:bet365": "365", "book:betrivers": "BRV", "book:betrivers-ny": "BRV-NY" };
const siteAbbr = s => SITE[s] || s.replace(/^book:/, "");
const siteOrder = s => (s.startsWith("book:") ? 0 : ["kalshi", "polymarket"].includes(s) ? 2 : 1) + s;
const price = x => x === null || x === undefined ? "" : typeof x === "number" ? (x > 0 ? "+" + x : String(x)) : String(x);
function resMark(r) { return r === "W" ? `<b class="pos">W</b>` : r === "L" ? `<b class="neg">L</b>` : r === "P" ? `<b class="dim">P</b>` : r === "V" ? `<span class="faint">void</span>` : `<span class="faint">·</span>`; }

function draw() {
  const d = PP.data; if (!d) return;
  $("#ppgen").innerHTML = (d.net && d.net.online === false ? `<span class="pp-flag">OFFLINE since ${esc(ptTime(d.net.since))} · polls paused, re-checking every 15 s</span> ` : "")
    + esc(`last poll ${d.last_run ? ptTime(d.last_run) : "--"} PT · ${d.n_lines_live} live lines · ${d.n_picks} picks · ${d.n_graded} graded`);
  ({ board: drawBoard, edges: drawEdges, results: drawResults, authors: drawAuthors, boards: drawBoards, sources: drawSources })[PP.tab]();
}

/* ---------------- one game: players x stats x boards */
function cell(b, flag) {
  if (!b) return `<td class="pp-c faint">·</td>`;
  const mv = b.open !== null && b.line !== null && b.line !== b.open ? b.line - b.open : 0;
  const cls = b.pulled ? "faint pp-pulled" : flag ? (flag.soft_side === "over" ? "pp-soft-o" : "pp-soft-u") : "";
  const tip = `${b.kind} · open ${ln(b.open)} (${ptTime(b.first_seen)})${b.moves ? ` · ${b.moves} move${b.moves > 1 ? "s" : ""}` : ""}`
            + `${b.over !== null && b.over !== undefined ? ` · o ${price(b.over)} / u ${price(b.under)}` : ""}${b.p_over !== null && b.p_over !== undefined ? ` · P(over) ${pp1(b.p_over)}` : ""}`
            + `${b.pulled ? ` · pulled ${ptTime(b.pulled)}` : ` · seen ${ago(b.last_seen)} ago`}${flag ? ` · ${sg(flag.diff)} vs ${flag.basis} ${ln(flag.ref)}` : ""}`;
  return `<td class="pp-c ${cls}" title="${esc(tip)}"><b>${ln(b.line)}</b>${mv ? `<span class="${mv > 0 ? "pos" : "neg"} pp-mv">${mv > 0 ? "▲" : "▼"}${Math.abs(mv) % 1 ? Math.abs(mv).toFixed(1) : Math.abs(mv)}</span>` : ""}${b.p_over !== null && b.p_over !== undefined && b.kind !== "dfs" ? `<small class="faint">${p0(b.p_over)}</small>` : ""}</td>`;
}

function spark(hist, lo, hi) {
  /* step chart of the line; a null point (pulled, or a gap while the poller was asleep / offline) lifts the pen,
     so a hole shows as a hole (dashed faint baseline) instead of being drawn through */
  if (hist.filter(h => h[1] !== null).length < 2 && !hist.some(h => h[1] === null)) return "";
  if (!hist.length) return "";
  const t0 = new Date(hist[0][0]).getTime(), t1 = Math.max(t0 + 1, Date.now());
  const X = t => ((new Date(t).getTime() - t0) / (t1 - t0) * 200).toFixed(1);
  const y = v => (hi === lo ? 10 : 18 - (v - lo) / (hi - lo) * 16).toFixed(1);
  let d = "", holes = "", cur = null, holeAt = null;
  for (const h of hist) {
    if (h[1] === null) { if (cur !== null) d += `H${X(h[0])}`; cur = null; holeAt = h[0]; continue; }
    if (holeAt !== null) { holes += `<line x1="${X(holeAt)}" x2="${X(h[0])}" y1="19" y2="19" stroke="var(--yellow)" stroke-dasharray="2 2" vector-effect="non-scaling-stroke"/>`; holeAt = null; }
    d += cur === null ? `M${X(h[0])},${y(h[1])}` : `H${X(h[0])}V${y(h[1])}`;
    cur = h[1];
  }
  if (cur !== null) d += "H200";
  return `<svg class="pp-sp" viewBox="0 0 200 20" preserveAspectRatio="none">${holes}<path d="${d}" fill="none" stroke="var(--cyan)" stroke-width="1.4" vector-effect="non-scaling-stroke"/></svg>`;
}

function rowDetail(gid, r) {
  const sites = Object.keys(r.boards).sort((a, b) => siteOrder(a).localeCompare(siteOrder(b)));
  const all = sites.flatMap(s => (r.history[s] || []).map(h => h[1]).filter(v => v !== null));
  const lo = Math.min(...all), hi = Math.max(...all);
  const hist = `<table class="t pp-hist"><thead><tr><th class="l">Board</th><th>Open</th><th>Now</th><th>Moves</th><th>Over / Under</th><th>P(over)</th><th class="l">Movement (first seen → now; <span class="y">- -</span> = not polled)</th><th class="l">First seen</th><th class="l">Last change</th></tr></thead><tbody>
    ${sites.map(s => { const b = r.boards[s]; return `<tr><td class="l"><b>${esc(siteAbbr(s))}</b> <span class="faint">${esc(s)}</span></td><td>${ln(b.open)}</td><td><b>${ln(b.line)}</b>${b.pulled ? ` <span class="faint">pulled</span>` : ""}</td><td>${b.moves || ""}</td>
      <td class="faint">${b.over !== null && b.over !== undefined ? `${esc(price(b.over))} / ${esc(price(b.under))}` : ""}</td><td>${b.p_over !== null && b.p_over !== undefined ? `${pp1(b.open_p_over)} → <b>${pp1(b.p_over)}</b>` : ""}</td>
      <td class="l">${spark(r.history[s] || [], lo, hi)}</td><td class="l faint">${ptTime(b.first_seen)}</td><td class="l faint">${ago(b.last_change)} ago</td></tr>`; }).join("")}</tbody></table>`;
  const alts = r.alts.length ? `<div class="pp-alts"><span class="faint">alternates:</span> ${r.alts.map(a => `<span class="pp-chip">${esc(siteAbbr(a.site))} ${esc(a.variant)} <b>${ln(a.line)}</b>${a.p_over !== null && a.p_over !== undefined ? ` ${p0(a.p_over)}` : ""}</span>`).join(" ")}</div>` : "";
  const picks = r.picks.length ? `<table class="t pp-picks"><thead><tr><th class="l">Source</th><th class="l">Author</th><th>Kind</th><th class="l">Pick</th><th>Prob</th><th>Proj</th><th class="l">Author record (this stat)</th><th>Captured</th><th>Actual</th><th>Res</th></tr></thead><tbody>
    ${r.picks.map(p => `<tr><td class="l faint">${esc(p.source)}</td><td class="l">${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.author)}</a>` : esc(p.author)}${p.note ? ` <span class="faint">${esc(p.note)}</span>` : ""}</td>
      <td class="faint">${esc(p.kind)}</td><td class="l"><b>${p.side === "over" ? "O" : "U"} ${ln(p.line)}</b></td><td>${p.prob === null ? "" : pp1(p.prob)}</td><td>${p.proj === null ? "" : ln(p.proj)}</td>
      <td class="l">${recText(p.record)}</td><td class="${p.capture === "pre_tip" ? "faint" : "y"}">${p.capture === "pre_tip" ? "pre-tip" : "after tip"}</td><td>${p.actual ?? ""}</td><td>${resMark(p.result)}</td></tr>`).join("")}</tbody></table>` : "";
  return `<tr class="pp-det"><td colspan="99">${hist}${alts}${picks}</td></tr>`;
}

function recText(b) {
  if (!b || !b.n) return `<span class="faint">no record</span>`;
  return `${b.w}-${b.l}${b.p ? "-" + b.p : ""} · ${p0(b.hit)} <span class="faint">[${p0(b.ci_lo)}–${p0(b.ci_hi)}]</span>`;
}

function gameTable(g, v) {
  const q = PP.q.trim().toLowerCase();
  const sites = (v.sites || []).slice().sort((a, b) => siteOrder(a).localeCompare(siteOrder(b)));
  let body = "", nrows = 0;
  for (const p of v.players) {
    if (q && !(p.name || "").toLowerCase().includes(q) && !(p.team || "").toLowerCase().includes(q)) continue;
    const rs = p.stats.filter(r => (PP.stat === "all" || r.stat === PP.stat) && (!PP.flagsOnly || r.flags.length));
    rs.forEach((r, i) => {
      nrows++;
      const fl = Object.fromEntries(r.flags.map(f => [f.site, f]));
      const key = `${g.game_id}|${p.pkey}|${r.stat}`;
      const npk = r.picks.filter(x => x.kind !== "public");
      const ov = npk.filter(x => x.side === "over").length, un = npk.length - ov;
      const pub = r.picks.find(x => x.kind === "public");
      body += `<tr class="pp-r${PP.row === key ? " on" : ""}" data-row="${esc(key)}">
        <td class="l pp-pl">${i === 0 ? `<b>${(window.rvPlayerLink || ((k, h) => h))(p.pkey, esc(p.name))}</b> <span class="faint">${(window.rvTeamLink || ((c, h) => h))(p.team, esc(p.team || ""))}</span>${p.matched ? "" : ` <span class="y" title="not matched to an NBA personId">?</span>`}` : ""}</td>
        <td class="l">${esc(statName(r.stat))}</td>
        <td><b>${ln(r.consensus)}</b>${r.lo !== r.hi ? `<small class="faint">${ln(r.lo)}–${ln(r.hi)}</small>` : ""}</td>
        <td>${r.book_median === null ? `<span class="faint">--</span>` : `${ln(r.book_median)}${r.book_p_over !== null ? `<small class="faint">o ${p0(r.book_p_over)}</small>` : ""}`}</td>
        ${sites.map(s => cell(r.boards[s], fl[s])).join("")}
        <td>${npk.length ? `<span class="pos">${ov}o</span>/<span class="neg">${un}u</span>` : ""}${pub ? ` <span class="faint" title="${esc(pub.author + " " + (pub.note || ""))}">pub ${pub.side[0]}</span>` : ""}</td>
        ${v.final ? `<td>${r.actual === null ? `<span class="faint">${esc(r.actual_status || "")}</span>` : `<b class="${r.consensus !== null && r.actual > r.consensus ? "pos" : r.consensus !== null && r.actual < r.consensus ? "neg" : ""}">${r.actual}</b>`}</td>` : ""}
      </tr>${PP.row === key ? rowDetail(g.game_id, r) : ""}`;
    });
  }
  return `<div class="pp-scroll"><table class="t pp-tab"><thead><tr><th class="l">Player</th><th class="l">Stat</th><th title="median of every board's main line">Cons</th><th title="median book line · de-vigged P(over) at it">Books</th>
    ${sites.map(s => `<th title="${esc(s)}">${esc(siteAbbr(s))}</th>`).join("")}<th title="prop-pick authors over / under; public = crowd side">Picks</th>${v.final ? "<th>Actual</th>" : ""}</tr></thead>
    <tbody>${body || `<tr><td class="l faint" colspan="99">${nrows ? "" : "nothing matches the filter"}</td></tr>`}</tbody></table></div>`;
}

function gameCard(g) {
  const open = PP.open.has(g.game_id);
  const v = PP.games[g.game_id];
  const head = `<div class="pp-gh" data-g="${esc(g.game_id)}"><b>${esc(g.away)} @ ${esc(g.home)}</b>
    <span class="faint">${esc(g.away_name)} at ${esc(g.home_name)}</span><span class="spacer"></span>
    ${g.season_type !== "regular" ? `<span class="pp-tag">${esc(g.season_type)}</span>` : ""}
    ${g.final ? `<b>final</b>` : g.started ? `<span class="y">${esc(g.status_text || "live")}</span>` : `<span>${ptTime(g.tip)} PT</span>`}
    <span class="faint">${g.n_players} players · ${g.n_lines} lines · ${g.sites.map(siteAbbr).join(" ")}</span>
    ${g.n_flags ? `<span class="pp-flag">${g.n_flags} off-market</span>` : ""}${g.n_picks ? `<span class="faint">${g.n_picks} picks</span>` : ""}
    <span class="faint">${open ? "▾" : "▸"}</span></div>`;
  return `<div class="box pp-g">${head}${open ? (v ? gameTable(g, v) : `<div class="empty">loading…</div>`) : ""}</div>`;
}

function filters() {
  const stats = ["all", ...Object.keys(STAT())];
  return `<div class="row pp-flt">stat <select id="ppstat">${stats.map(s => `<option value="${esc(s)}" ${s === PP.stat ? "selected" : ""}>${esc(s === "all" ? "all" : statName(s))}</option>`).join("")}</select>
    player <input id="ppq" value="${esc(PP.q)}" placeholder="name or team" autocomplete="off">
    <label><input type="checkbox" id="ppflag" ${PP.flagsOnly ? "checked" : ""}> off-market only</label>
    <span class="spacer"></span><span class="faint">hover a line for open / prices / last seen · click a row for its movement, alternates and picks</span></div>`;
}

function bind() {
  $$("#pp [data-g]").forEach(h => h.onclick = () => { const id = h.dataset.g; if (PP.open.has(id)) PP.open.delete(id); else { PP.open.add(id); loadGame(id); } draw(); });
  $$("#pp [data-row]").forEach(h => h.onclick = () => { PP.row = PP.row === h.dataset.row ? null : h.dataset.row; draw(); });
  const s = $("#ppstat"); if (s) s.onchange = e => { PP.stat = e.target.value; draw(); };
  const q = $("#ppq"); if (q) q.oninput = e => { PP.q = e.target.value; const pos = e.target.selectionStart; draw(); const n = $("#ppq"); n.focus(); n.setSelectionRange(pos, pos); };
  const f = $("#ppflag"); if (f) f.onchange = e => { PP.flagsOnly = e.target.checked; draw(); };
}

function gamesList(games, empty) {
  const byDate = {};
  for (const g of games) (byDate[g.game_date] = byDate[g.game_date] || []).push(g);
  return games.length ? Object.entries(byDate).map(([dt, gs]) => `<h2 class="pp-day">${esc(dt)} · ${gs.length} game${gs.length === 1 ? "" : "s"} with lines</h2>${gs.map(gameCard).join("")}`).join("")
    : `<div class="empty">${empty}</div>`;
}

function drawBoard() {
  const d = PP.data, games = d.games.filter(g => !g.final);
  $("#pp").innerHTML = filters() + gamesList(games, "no props posted yet for upcoming games (preseason boards are thin; the poller checks every 5 minutes)")
    + `<div class="faint pp-foot">Cons = median of every board's main line (each book, DFS board and exchange counts once). Books = median book line, with the books' mean de-vigged
      over probability at that line. A highlighted line sits off the books (or, with no books, off the other boards) by ≥ 1 (≥ 0.5 on stats under 10): green = the over is the soft side there, red = the under.
      ▲▼ = move since the board first posted it. DFS boards price no single pick (PrizePicks / Dabble), so they show the line only; Underdog and books show P(over). Research context, not an order signal.</div>`;
  bind();
}

function drawResults() {
  const d = PP.data, games = d.games.filter(g => g.final || g.started).reverse();
  $("#pp").innerHTML = filters() + gamesList(games, "no finished games with lines yet") + `<div class="faint pp-foot">Actual = the cdn.nba.com box score; green = over the consensus line. A player who did not play voids his props.</div>`;
  bind();
}

function drawEdges() {
  const f = PP.data.flags || [];
  $("#pp").innerHTML = `<div class="box"><table class="t pp-edges"><thead><tr><th class="l">Tip (PT)</th><th class="l">Game</th><th class="l">Player</th><th class="l">Stat</th>
      <th class="l">Board</th><th>Line</th><th>Ref</th><th>Diff</th><th>Soft side</th><th>Books P(over)</th><th>Cons</th></tr></thead><tbody>
    ${f.map(x => `<tr><td class="l faint">${ptTime(x.tip)}</td><td class="l">${esc(x.away)} @ ${esc(x.home)}</td><td class="l"><b>${(window.rvPlayerLink || ((k, h) => h))(x.pkey, esc(x.name))}</b> <span class="faint">${(window.rvTeamLink || ((c, h) => h))(x.team, esc(x.team || ""))}</span></td>
      <td class="l">${esc(statName(x.stat))}</td><td class="l"><b>${esc(siteAbbr(x.site))}</b></td><td><b>${ln(x.line)}</b></td><td>${ln(x.ref)} <span class="faint">${esc(x.basis)}</span></td>
      <td class="${x.diff < 0 ? "pos" : "neg"}">${sg(x.diff)}</td><td class="${x.soft_side === "over" ? "pos" : "neg"}">${x.soft_side}</td>
      <td>${x.book_p_over === null ? "" : pp1(x.book_p_over)}</td><td>${ln(x.consensus)}</td></tr>`).join("") || `<tr><td class="l faint" colspan="11">no board sits off the market right now</td></tr>`}
    </tbody></table></div>
    <div class="faint pp-foot">Upcoming games only, biggest gap first (relative to the line). "Soft side" = the side the off-market line favours: a PrizePicks 24.5 against a 26.5 book median makes the over the cheap side.
      A gap is not a fill or an edge after payout: pick'em payouts and the book's own hold still apply. Ref "books" = book median; "boards" = the other boards when no book prices the stat.</div>`;
}

function ciBar(b) {
  if (b.ci_lo === null) return "";
  const x = v => (v * 100).toFixed(1);
  return `<svg class="pp-ci" viewBox="0 0 100 10" preserveAspectRatio="none" aria-label="95% interval ${p0(b.ci_lo)} to ${p0(b.ci_hi)}">
    <line x1="50" x2="50" y1="0" y2="10" stroke="var(--line2)"/>
    <rect x="${x(b.ci_lo)}" y="3" width="${x(b.ci_hi - b.ci_lo)}" height="4" fill="${b.ci_lo > 0.5 ? "var(--green)" : b.ci_hi < 0.5 ? "var(--red)" : "var(--dim)"}" opacity=".75"/>
    <rect x="${x(b.hit ?? b.over_rate) - 0.6}" y="1" width="1.2" height="8" fill="var(--white)"/></svg>`;
}

function drawAuthors() {
  const d = PP.data;
  const stats = ["all", ...new Set(d.authors.map(b => b.market).filter(m => m !== "all"))];
  const rows = d.authors.filter(b => b.market === PP.astat && (PP.akind === "all" || b.kind === PP.akind) && b.n >= PP.amin);
  const sel = (id, v, opts, lab) => `<select id="${id}">${opts.map(o => `<option value="${esc(o)}" ${String(o) === String(v) ? "selected" : ""}>${esc(lab ? lab(o) : o)}</option>`).join("")}</select>`;
  $("#pp").innerHTML = `<div class="row" style="margin-bottom:8px">stat ${sel("pastat", PP.astat, stats, s => s === "all" ? "all stats" : statName(s))}
      kind ${sel("pakind", PP.akind, ["all", "expert", "model", "public"])} min graded ${sel("pamin", PP.amin, [0, 5, 20, 50, 100])}
      <span class="spacer"></span><span class="faint">pre-tip picks only · Wilson 95% interval · voids excluded</span></div>
    <div class="box"><table class="t pp-bench"><thead><tr><th class="l">Author</th><th class="l">Source</th><th>Kind</th><th>Stat</th><th>W-L-P</th><th>Hit</th><th>95% interval</th><th style="width:140px"></th>
      <th>Shrunk</th><th>Brier</th><th>Last 30</th><th>Retro</th></tr></thead><tbody>
      ${rows.map(b => `<tr><td class="l"><b>${esc(b.author)}</b></td><td class="l faint">${esc(b.source)}</td><td class="faint">${esc(b.kind)}</td><td class="faint">${esc(b.market === "all" ? "all" : statName(b.market))}</td>
        <td>${b.w}-${b.l}${b.p ? "-" + b.p : ""}</td><td><b>${pp1(b.hit)}</b></td><td class="faint">${b.ci_lo === null ? "" : `${p0(b.ci_lo)}–${p0(b.ci_hi)}`}</td><td>${ciBar(b)}</td>
        <td>${pp1(b.skill)}</td><td>${b.brier === null ? "" : b.brier.toFixed(3)}</td><td>${b.last30 && b.last30.n ? `${b.last30.w}-${b.last30.l}` : ""}</td><td class="faint">${b.retro_n || ""}</td></tr>`).join("")
        || `<tr><td class="l faint" colspan="12">nothing graded yet: prop picks are graded once the game's box score is final (preseason has few prop articles; they ramp up from 10/20)</td></tr>`}
    </tbody></table></div>
    <div class="faint pp-foot">Same benchmark as the PREDICTIONS page (research/nba_predictions/grade.py): latest pre-tip pick per author / player / stat, W-L-P against the box score,
      shrunk = (W + ${d.prior}) / (N + ${2 * d.prior}). "sleeper-users" / "actionnet-public" = the crowd's majority side. Retro = first seen after tip, never counted.</div>`;
  for (const [id, k] of [["pastat", "astat"], ["pakind", "akind"], ["pamin", "amin"]])
    $("#" + id).onchange = e => { PP[k] = k === "amin" ? Number(e.target.value) : e.target.value; drawAuthors(); };
}

function drawBoards() {
  const b = PP.data.boards || [];
  $("#pp").innerHTML = `<div class="box"><table class="t pp-bench"><thead><tr><th class="l">Board</th><th>Kind</th><th class="l">Stat</th><th>N</th><th>Over hit</th><th>95% interval</th><th style="width:140px"></th>
      <th>Pushes</th><th title="mean of actual − line">Bias</th><th title="mean |actual − line|">MAE</th></tr></thead><tbody>
    ${b.map(x => `<tr><td class="l"><b>${esc(siteAbbr(x.site))}</b> <span class="faint">${esc(x.site)}</span></td><td class="faint">${esc(x.kind)}</td><td class="l">${esc(x.stat === "all" ? "all stats" : statName(x.stat))}</td>
      <td>${x.n}</td><td><b>${pp1(x.over_rate)}</b></td><td class="faint">${x.ci_lo === null ? "" : `${p0(x.ci_lo)}–${p0(x.ci_hi)}`}</td><td>${ciBar(x)}</td><td class="faint">${x.pushes || ""}</td>
      <td class="${x.mean_miss > 0 ? "pos" : x.mean_miss < 0 ? "neg" : ""}">${sg(x.mean_miss)}</td><td>${x.mae.toFixed(2)}</td></tr>`).join("")
      || `<tr><td class="l faint" colspan="10">no graded lines yet: each board's last pre-tip line is scored once its game's box score is final</td></tr>`}
    </tbody></table></div>
    <div class="faint pp-foot">How well each board sets its lines: its last pre-tip main line on every player stat against the box score. A fair line hits the over ~50% (inside the interval);
      a board whose overs hit well above 50% is setting low lines (the over is the soft side there). Bias = mean actual − line; MAE = mean absolute miss.</div>`;
}

function drawSources() {
  const d = PP.data;
  $("#pp").innerHTML = `<div class="box"><table class="t"><thead><tr><th class="l">Source</th><th class="l">Name</th><th>Kind</th><th>Status</th><th>Lines</th><th>Picks</th><th>Players</th>
      <th>Games</th><th>Unmatched</th><th>Req</th><th>ms</th><th class="l">Last poll</th><th class="l">Error / what it is</th></tr></thead><tbody>
    ${d.sources.map(s => `<tr><td class="l"><b>${esc(s.source)}</b></td><td class="l faint">${esc(s.name)}</td><td class="faint">${esc(s.kind)}</td>
      <td>${s.ok === null || s.ok === undefined ? `<span class="faint">not run</span>` : s.ok ? (s.lines || s.picks ? `<b class="pos">ok</b>` : `<span class="y">empty</span>`) : `<b class="neg">error</b>`}</td>
      <td>${s.lines ?? ""}</td><td>${s.picks ?? ""}</td><td>${s.players ?? ""}</td><td>${s.games ?? ""}</td><td class="${s.unmatched ? "y" : "faint"}">${s.unmatched ?? ""}</td>
      <td class="faint">${s.requests ?? ""}</td><td class="faint">${s.ms ?? ""}</td><td class="l faint">${s.at ? ptTime(s.at) : ""}</td>
      <td class="l faint pp-doc">${esc(s.error || s.doc || "")}</td></tr>`).join("")}</tbody></table></div>
    ${(d.gaps || []).length ? `<h2 class="pp-day">Recent gaps <span class="faint">(the poller was asleep / off / offline: boards keep no history, so these stretches are holes)</span></h2>
    <div class="box"><table class="t"><tbody>${d.gaps.slice().reverse().map(g => `<tr><td class="l"><b>${esc(g.source)}</b></td><td class="l">${ptTime(g.from)} → ${ptTime(g.to)}</td>
      <td class="faint">${g.lines} lines</td><td class="l faint">${g.backfilled ? `backfilled ${g.backfilled} points` : g.backfill_error ? esc(g.backfill_error) : "no history to backfill"}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <h2 class="pp-day">Not available</h2><div class="box"><table class="t"><tbody>${(d.unavailable || []).map(u => `<tr><td class="l"><b>${esc(u.site)}</b></td><td class="l faint">${esc(u.why)}</td></tr>`).join("")}</tbody></table></div>
    <h2 class="pp-day">Unmatched players <span class="faint">(no NBA personId yet: tracked under their name)</span></h2>
    <div class="box"><table class="t"><tbody>${(d.unmatched || []).map(u => `<tr><td class="l">${esc(u.name)}</td><td class="l faint">${esc(u.site)}</td><td class="faint">${esc(u.team || "")}</td><td class="faint">${u.n}×</td></tr>`).join("")
      || `<tr><td class="l faint">every player is matched</td></tr>`}</tbody></table></div>
    <div class="faint pp-foot">"empty" = the site answered with nothing for these games (preseason boards are thin; books post props close to tip). Poller: research/nba_props · data ~/MomentoArchive/props/data · every 5 minutes (articles every 30).</div>`;
}

window.propsPage = propsPage;
})();
