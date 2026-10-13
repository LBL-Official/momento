"use strict";
/* ROTATIONS page: per team roster minutes (last season, preseason, L5 / L10), the usual rotation as a
   minute-by-minute heat strip, depth and ratings; in a live game the on-court five, minutes vs usual by now,
   fouls and rotation alerts; and the Monte Carlo game simulator next to the Kalshi price and the Predictions
   consensus. Read-only research: it places nothing. Data: /api/rotations (research/nba_rotations latest.json,
   rewritten every 30 s during games); the stream carries only the file stamp. Uses app.js helpers. */
(() => {
const RT = { data: null, stamp: null, open: new Set(), win: "cur", err: null };
/* one data window behind every average, depth figure, MPG, rotation strip and simulator input; shared with the
   player / team pages (rotations_views.js) and remembered per viewer */
const WIN_LABELS = { cur: "this season", cur_pre: "this preseason", cur_reg: "this regular season", last_reg: "last regular season",
  last_po: "last playoffs", last_all: "last season (all)", all: "all seasons" };
window.rotWindow = () => { const w = store.get("rot_window", "cur"); return WIN_LABELS[w] ? w : "cur"; };
window.rotWindowSelect = (id, onChange) => `<span class="rt-win"><span class="faint">data window</span><select id="${id}" title="the games behind every average, depth chart, MPG, rotation strip and simulator input on these pages">${
  Object.entries(WIN_LABELS).map(([k, l]) => `<option value="${k}" ${window.rotWindow() === k ? "selected" : ""}>${l}${k === "cur" ? " (default)" : ""}</option>`).join("")}</select></span>`;
window.rotWindowBind = (id, onChange) => { const el = document.getElementById(id); if (el) el.onchange = () => { store.set("rot_window", el.value); onChange(el.value); }; };
window.rotWindowLabels = WIN_LABELS;

function rotationsPage() {
  const m = /^#\/rotations\/(player|team)\/([^/?]+)/.exec(location.hash);
  if (m) return window.rotEntityPage(m[1], decodeURIComponent(m[2]));   // web/rotations_views.js
  G = null;
  try { RT.open = new Set(JSON.parse(store.get("rot_open", "[]"))); } catch { RT.open = new Set(); }
  RT.win = window.rotWindow();
  $("#view").innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn s" id="back">← back</button>
      <a class="btn s ghost" href="#/">home</a><h1>ROTATIONS</h1><span id="rtlabel" class="rt-label"></span>
      <span class="faint" id="rtgen"></span><span class="spacer"></span>
      ${window.rotWindowSelect("rtwin")}</div>
    <div id="rt"><div class="empty">loading rotations…</div></div>`;
  $("#back").onclick = goBack;
  window.rotWindowBind("rtwin", w => { RT.win = w; draw(); });
  RT.stamp = null;
  load();
  stream("rotations", {}, d => { if (d.stamp !== RT.stamp) { RT.stamp = d.stamp; load(); } });
}

async function load() {
  try {
    const r = await fetch("/api/rotations");
    if (r.status === 404) { $("#rt").innerHTML = `<div class="empty">the desk server does not serve /api/rotations yet: it needs one restart to load the new endpoint</div>`; return; }
    const d = await r.json();
    if (!d.ready) { $("#rt").innerHTML = `<div class="empty">${esc(d.error || "no rotations data yet")}</div>`; return; }
    RT.data = d; draw();
  } catch (e) { $("#rt").innerHTML = `<div class="empty">could not load rotations: ${esc(e)}</div>`; }
}

const pct = x => x === null || x === undefined ? "--" : `${(x * 100).toFixed(1)}%`;
const f1 = x => x === null || x === undefined ? "--" : Number(x).toFixed(1);
const sg = x => x === null || x === undefined ? "--" : `${x > 0 ? "+" : ""}${Number(x).toFixed(1)}`;
const ptT = iso => iso ? new Date(iso).toLocaleString("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit" }) : "--";
const clk = c => { const m = /PT(\d+)M([\d.]+)S/.exec(c || ""); return m ? `${+m[1]}:${String(Math.floor(+m[2])).padStart(2, "0")}` : ""; };

function draw() {
  const d = RT.data; if (!d) return;
  const lab = $("#rtlabel"); lab.textContent = d.label || "RESEARCH"; lab.className = "rt-label" + (d.calibration && d.calibration.validated && !/MARKET BETTER/.test(d.label) ? " ok" : "");
  $("#rtgen").textContent = `updated ${ptT(d.generated)} PT · ${d.mode || ""} · ${d.date}`;
  const games = d.games || [];
  if (!games.length) { put($("#rt"), `<div class="empty">no NBA games on the ${esc(d.date)} slate</div>${foot(d)}`); return; }
  put($("#rt"), games.map(gameCard).join("") + foot(d));
  $$("#rt .rt-gh").forEach(h => h.onclick = () => { const id = h.dataset.g, g = games.find(x => x.gid === id);
    if (isOpen(g)) { RT.open.delete(id); RT.open.add("x" + id); } else { RT.open.add(id); RT.open.delete("x" + id); }
    store.set("rot_open", JSON.stringify([...RT.open])); draw(); });
}

function statusText(g) {
  if (g.status === 2 && g.state) return `<b class="pos">LIVE</b> Q${g.state.period} ${clk(g.state.clock)} · ${g.away} ${g.state.away_pts} – ${g.home} ${g.state.home_pts}` +
    (g.state.reconstructed_after_gap_s ? ` <span class="y" title="polls were missed (sleep / offline); stints, minutes and on-court history were rebuilt from the full play-by-play">rebuilt after ${Math.round(g.state.reconstructed_after_gap_s / 60)} min gap</span>` : "");
  if (g.final) return `<span class="dim">FINAL</span> ${g.away} ${g.final.away} – ${g.home} ${g.final.home}`;
  return `<span class="dim">tip ${ptT(g.tip)} PT</span>`;
}

/* a live game opens by itself until it is closed ("x" + gid remembers that) */
const isOpen = g => !RT.open.has("x" + g.gid) && (RT.open.has(g.gid) || g.status === 2);
/* the game as seen through the selected data window (the default window is the top level of the record) */
function inWindow(g) {
  const w = RT.win, alt = (g.windows || {})[w];
  if (w === (g.window || "cur") || !alt) return g;
  return Object.assign({}, g, { teams: alt.teams, mcs: alt.mcs, edge: alt.edge });
}
function gameCard(g0) {
  const g = inWindow(g0);
  const open = isOpen(g);
  const s = g.mcs, e = g.edge || {}, p = g.predictions || {};
  const edgeCell = e.edge_home === undefined || e.edge_home === null ? `<span class="faint">no price</span>`
    : `<span class="${e.edge_home >= 0 ? "pos" : "neg"}">${e.edge_home >= 0 ? "+" : ""}${(e.edge_home * 100).toFixed(1)}</span>`;
  const head = `<div class="rt-gh" data-g="${esc(g.gid)}"><b>${esc(g.away)} @ ${esc(g.home)}</b><span class="rt-tag">${esc(g.stype)}</span>${statusText(g)}
    <span class="spacer"></span>
    ${s ? `<span class="kv"><small>MCS ${esc(g.home)}</small><b>${pct(s.p_home)}</b></span>` : ""}
    <span class="kv"><small>${esc(e.vs || "Kalshi")}</small><b>${e.market_home !== undefined ? pct(e.market_home) : (g.kalshi && g.kalshi.mid !== null ? pct(g.kalshi.mid) : "--")}</b></span>
    <span class="kv" title="MCS minus market. The backtest says the market is the better forecast: a gap is more likely model error than edge."><small>MCS−mkt</small>${edgeCell}</span>
    <span class="kv"><small>models</small><b>${pct(p.models)}</b></span>
    <span class="faint">${open ? "▾" : "▸"}</span></div>`;
  if (!open) return `<div class="box rt-g">${head}</div>`;
  const teams = [g.away, g.home].map(t => teamPanel(g, g.teams[t], t === g.home)).join("");
  return `<div class="box rt-g">${head}${mcsPanel(g)}<div class="rt-teams">${teams}</div></div>`;
}

function mcsPanel(g) {
  const s = g.mcs; if (!s) return "";
  const p = g.predictions || {}, k = g.kalshi || {}, ln = g.lines || {};
  const q = s.margin_q, tq = s.total_q;
  const hist = histSvg(s.margin_hist);
  const parts = s.parts || {};
  const cover = s.p_home_cover !== undefined ? `<tr><td class="l">P(${esc(g.home)} ${ln.spread_home > 0 ? "+" : ""}${ln.spread_home} covers)</td><td><b>${pct(s.p_home_cover)}</b></td></tr>` : "";
  const over = s.p_over !== undefined ? `<tr><td class="l">P(over ${ln.total})</td><td><b>${pct(s.p_over)}</b></td></tr>` : "";
  return `<div class="rt-mcs">
    <div><table class="rt-kv"><tbody>
      <tr><td class="l">MCS ${esc(g.home)} win</td><td><b>${pct(s.p_home)}</b> <span class="faint">(${s.n} sims, OT ${pct(s.p_ot)})</span></td></tr>
      <tr><td class="l">Kalshi ${esc(g.home)} ${g.status === 2 ? "live mid" : "mid"}</td><td>${k.mid !== undefined && k.mid !== null ? pct(k.mid) : "--"} <span class="faint">${k.bid ? `${(k.bid * 100).toFixed(0)}/${(k.ask * 100).toFixed(0)}¢` : ""}</span></td></tr>
      <tr><td class="l">Kalshi at tip / Polymarket / books</td><td>${pct(p.kalshi_tip)} / ${pct(p.polymarket)} / ${pct(p.books)}</td></tr>
      <tr><td class="l">Prediction models avg (${p.n_models || 0})</td><td>${pct(p.models)}</td></tr>
      ${cover}${over}
    </tbody></table></div>
    <div><table class="rt-kv"><tbody>
      <tr><td class="l">Margin ${esc(g.home)} (5/25/50/75/95)</td><td>${q.map(x => (x > 0 ? "+" : "") + x).join(" / ")}</td></tr>
      <tr><td class="l">Total (5/25/50/75/95)</td><td>${tq.join(" / ")}</td></tr>
      <tr><td class="l">Expected score</td><td>${esc(g.away)} ${s.away_mean} – ${esc(g.home)} ${s.home_mean}</td></tr>
      <tr><td class="l">ppp ${esc(g.home)} / ${esc(g.away)} · pace</td><td>${s.ppp_home} / ${s.ppp_away} · ${parts.pace}</td></tr>
      <tr><td class="l">Availability shift (pts/game)</td><td>${Object.entries(parts.avail_net48 || {}).map(([t, v]) => `${esc(t)} ${sg(v)}`).join(" · ")}</td></tr>
    </tbody></table></div>
    <div class="rt-hist">${hist}<div class="faint">simulated final margin, ${esc(g.home)} view</div></div>
  </div>`;
}

function histSvg(h) {
  if (!h) return "";
  const W = 260, H = 54, n = h.p.length, mx = Math.max(...h.p, 1e-9), bw = W / n;
  const zero = (0 - h.lo) / h.w * bw;
  return `<svg class="rt-hsvg" viewBox="0 0 ${W} ${H + 10}" width="${W}" height="${H + 10}">${h.p.map((p, i) => {
    const x = i * bw, hh = p / mx * H, pos = h.lo + i * h.w >= 0;
    return `<rect x="${x.toFixed(1)}" y="${(H - hh).toFixed(1)}" width="${(bw - 0.6).toFixed(1)}" height="${hh.toFixed(1)}" fill="${pos ? "var(--green)" : "var(--red)"}" opacity=".75"/>`;
  }).join("")}<line x1="${zero}" x2="${zero}" y1="0" y2="${H}" stroke="var(--dim)"/>
  <text x="0" y="${H + 9}" fill="var(--faint)" font-size="8">${h.lo}</text><text x="${W}" y="${H + 9}" fill="var(--faint)" font-size="8" text-anchor="end">+${h.lo + n * h.w}</text></svg>`;
}

function heatSvg(heat, now) {
  if (!heat) return `<span class="faint">--</span>`;
  const cw = 2.6, W = 48 * cw + 6, H = 11;
  let s = `<svg class="rt-heat" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">`;
  heat.forEach((v, i) => {
    const x = i * cw + Math.floor(i / 12) * 2;
    s += `<rect x="${x.toFixed(1)}" y="0" width="${(cw - 0.3).toFixed(1)}" height="${H}" fill="var(--cyan)" opacity="${Math.max(0.05, v).toFixed(2)}"/>`;
  });
  if (now !== null && now !== undefined && now < 48) { const x = now * cw + Math.floor(now / 12) * 2; s += `<line x1="${x}" x2="${x}" y1="0" y2="${H}" stroke="var(--yellow)" stroke-width="1"/>`; }
  return s + "</svg>";
}

function teamPanel(g, t, isHome) {
  if (!t) return "";
  const r = t.rating || {}, dp = t.depth || {}, lv = t.live;
  const nowMin = g.state ? g.state.elapsed_s / 60 : null;
  const sim = (g.mcs || {}).players || {};
  const liveRows = lv ? Object.fromEntries(lv.rows.map(x => [x.pid, x])) : {};
  const basisTxt = t.basis.label || t.window_label || t.basis.kind;
  const shown = t.roster.filter(p => (p.exp_min || 0) > 0 || (p.w_n || 0) > 0 || liveRows[p.pid] || p.out);
  const rows = shown.map(p => {
    const L = liveRows[p.pid], s = sim[p.pid];
    const heat = p.heat;
    const flag = p.out ? `<span class="neg" title="${esc(p.out)}">OUT</span>` : p.questionable ? `<span class="y" title="${esc(p.questionable)}">Q</span>` : "";
    const on = L && L.on ? `<span class="rt-on">●</span>` : "";
    const live = lv ? `<td>${L ? f1(L.min) : "--"}</td><td class="faint">${L && L.usual_now !== null ? f1(L.usual_now) : "--"}</td>
      <td class="${L && L.delta !== null ? (L.delta >= 3 ? "pos" : L.delta <= -3 ? "neg" : "") : ""}">${L ? sg(L.delta) : "--"}</td>
      <td class="${L && L.foul_trouble ? "neg" : ""}">${L ? L.pf : "--"}</td><td>${L ? L.pts : "--"}</td>` : "";
    return `<tr class="${p.out ? "rt-out" : ""}"><td class="l">${on}<a class="rv-l" href="#/rotations/player/${esc(p.pid)}">${esc(p.nameI || p.name || p.pid)}</a> ${flag}</td><td class="faint">${esc(p.pos || "")}</td>
      <td class="faint">${esc(p.role)}</td><td><b>${f1(p.exp_min)}</b>${p.est_from ? `<span class="y" title="no game in this window: estimated from ${esc(p.est_from)}">*</span>` : ""}</td>
      <td>${p.w_mpg !== null && p.w_mpg !== undefined ? f1(p.w_mpg) : "--"}<span class="faint">${p.w_gp ? "·" + p.w_gp : ""}</span></td>
      <td>${f1(p.l5)}</td><td>${f1(p.l10)}</td>
      <td>${p.start_rate !== null && p.start_rate !== undefined ? Math.round(p.start_rate * 100) + "%" : "--"}</td>
      <td>${heatSvg(heat, nowMin)}</td>${live}
      <td class="faint">${s ? `${s.min_q[1]} <span class="faint">(${s.min_q[0]}–${s.min_q[2]})</span>` : "--"}</td>
      <td class="faint">${s ? `${s.pts_q[1]} <span class="faint">(${s.pts_q[0]}–${s.pts_q[2]})</span>` : "--"}</td></tr>`;
  }).join("");
  const alerts = lv && lv.alerts.length ? `<div class="rt-alerts">${lv.garbage ? `<div class="faint">garbage time: minutes alerts muted</div>` : ""}${lv.alerts.map(a =>
    `<div class="rt-al rt-${esc(a.kind.replace(/\s/g, "-"))}"><b>${esc(a.kind)}</b> ${esc(a.text)}</div>`).join("")}</div>` : "";
  return `<div class="rt-team"><div class="rt-th"><b><a class="rv-l" href="#/rotations/team/${esc(t.tri)}">${esc(t.tri)}</a></b> <span class="faint">${isHome ? "home" : "away"}</span>
      <span class="faint">ORtg</span> ${f1(r.ortg)} <span class="faint">DRtg</span> ${f1(r.drtg)} <span class="faint">net</span> <span class="${(r.net || 0) >= 0 ? "pos" : "neg"}">${sg(r.net)}</span>
      <span class="faint">pace</span> ${f1(r.pace)} <span class="faint">· depth ≥10 min</span> ${dp.n10 ?? "--"} <span class="faint">≥20</span> ${dp.n20 ?? "--"}
      <span class="spacer"></span><span class="rt-wtag" title="every figure in this panel and the simulator inputs come from these games">window: ${esc(basisTxt)} · ${t.basis.n_games} g${t.basis.through ? " through " + esc(t.basis.through) : ""}</span>
      <span class="faint" title="team ratings used by the simulator">ratings: ${esc(r.basis || basisTxt)}</span></div>
    ${depthChart(shown)}
    ${alerts}
    <table class="t rt-tbl"><thead><tr><th class="l">player</th><th>pos</th><th>role</th><th title="expected minutes tonight (outs redistributed)">exp</th>
      <th title="minutes per game played in the data window · games played">MPG·GP</th><th title="last 5 games this season">L5</th><th title="last 10 games this season">L10</th><th title="share of roster games started, in the window">start</th>
      <th class="l" title="share of games on court in each minute, Q1..Q4">rotation by minute</th>
      ${lv ? `<th>min</th><th title="usual minutes by this point">usual</th><th>Δ</th><th>PF</th><th>PTS</th>` : ""}
      <th title="MCS minutes median (10–90%)">sim min</th><th title="MCS points median (10–90%)">sim pts</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

/* depth chart: current roster by position, ordered by expected minutes tonight (window minutes as the tie-break) */
const posBucket = pos => { const c = String(pos || "").toUpperCase(); return c.startsWith("C") ? "C" : /^(PG|SG|G)/.test(c) ? "G" : /^(SF|PF|F)/.test(c) ? "F" : "?"; };
function depthChart(players) {
  const b = { G: [], F: [], C: [], "?": [] };
  players.filter(p => !p.out && ((p.exp_min || 0) > 0 || (p.w_mpg_roster || 0) > 0)).forEach(p => b[posBucket(p.pos)].push(p));
  const cell = k => b[k].sort((x, y) => (y.exp_min || 0) - (x.exp_min || 0) || (y.w_mpg_roster || 0) - (x.w_mpg_roster || 0))
    .map((p, i) => `<span class="${i < (k === "C" ? 1 : 2) ? "" : "faint"}">${esc(p.nameI || p.pid)} <small>${f1(p.exp_min)}</small></span>`).join(", ");
  return `<div class="rt-depth"><b>depth</b> ${["G", "F", "C"].map(k => `<span class="faint">${k}</span> ${cell(k) || "--"}`).join(" · ")}${b["?"].length ? ` · <span class="faint">pos n/a</span> ${cell("?")}` : ""}</div>`;
}

function foot(d) {
  const c = d.calibration, h = c && c.summary;
  let bt = `<b class="y">MCS not validated yet.</b> Uncalibrated defaults; do not read the edge column as an edge.`;
  if (h) {
    const k = h.vs_kalshi_tip || {}, l = h.live_end_q2 || {};
    bt = `<b>Backtest</b> (${esc(c.source)}): pregame Brier MCS <b>${k.brier_mcs_p ?? "--"}</b> vs Kalshi at tip <b>${k.brier_kalshi_tip ?? "--"}</b> (n=${k.n ?? "--"}); ` +
      `halftime Brier MCS ${l.brier_mcs ?? "--"} vs Kalshi ${l.brier_kalshi ?? "--"}; margin MAE MCS ${h.margin_mae ? h.margin_mae.mcs : "--"} vs DraftKings spread ${h.margin_mae ? h.margin_mae.dk_spread : "--"}. ` +
      (k.brier_mcs_p !== undefined && k.brier_kalshi_tip !== undefined && k.brier_mcs_p > k.brier_kalshi_tip ? `<b class="y">The market beat the MCS: a gap is more likely MCS error than edge.</b>` : "");
  }
  const src = d.sources || {}, sn = src.stats_nba || {};
  return `<div class="faint rt-foot">${bt}<br>Research only; places nothing. Minutes and rotations rebuilt from NBA liveData play-by-play (S3 mirror of cdn.nba.com).
    stats.nba.com: ${sn.available === false ? "blocked from this machine (" + esc((sn.last_error || "").slice(0, 80)) + ")" : sn.got ? "ok" : "not used"}.
    Heat strip = share of roster games on court in each minute (Q1 | Q2 | Q3 | Q4); yellow line = now. "exp" = expected minutes tonight, outs (inactive list / injury news) redistributed.
    Package research/nba_rotations · data ~/MomentoArchive/rotations/data.</div>`;
}

window.rotationsPage = rotationsPage;
})();
