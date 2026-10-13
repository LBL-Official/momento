"use strict";
/* ROTATIONS player / team pages: #/rotations/player/<personId>, #/rotations/team/<TRI>.
   Data: /api/rotations/view (research/nba_rotations views.py, generated from the SQLite store). Rows hold counting
   stats only; this page sums the rows that pass the filters and derives every rate from those sums.
   "—" = not available (no play-by-play / not recorded), never a zero. Read-only research: places nothing. */
(() => {
const V = { kind: null, id: null, data: null, F: null, mode: "pg", sort: {}, idx: null };
const DEF_F = () => ({ from: "", to: "", opp: "all", ha: "all", res: "all", role: "all", minpos: 25, roster: "current" });
/* the data window (shared with the Rotations page, rotations.js): which seasons / game types every table uses */
const seasonOf = y => `${y}-${String((y + 1) % 100).padStart(2, "0")}`;
const CUR_Y = (() => { const d = new Date(); return d.getMonth() >= 7 ? d.getFullYear() : d.getFullYear() - 1; })();
const CUR_S = seasonOf(CUR_Y), LAST_S = seasonOf(CUR_Y - 1);
const isReg = st => st === "regular" || st === "cup", isPo = st => st === "playoffs" || st === "play-in";
/* "this season" = this preseason until the regular season has started, then this regular season only (owner's rule) */
let REG_ON = false;
const WIN_OK = {
  cur: (s, t) => s === CUR_S && (REG_ON ? isReg(t) : t === "preseason"), cur_pre: (s, t) => s === CUR_S && t === "preseason", cur_reg: (s, t) => s === CUR_S && isReg(t),
  last_reg: (s, t) => s === LAST_S && isReg(t), last_po: (s, t) => s === LAST_S && isPo(t), last_all: (s) => s === LAST_S, all: () => true,
};
const winKey = () => (window.rotWindow ? window.rotWindow() : "cur");
const winLabel = () => { const k = winKey(); const l = (window.rotWindowLabels || {})[k] || k;
  return k === "cur" ? `${l}: ${CUR_S} ${REG_ON ? "regular season" : "preseason"}` : k.startsWith("last") ? `${l} (${LAST_S})` : k.startsWith("cur") ? `${l} (${CUR_S})` : l; };
const wtag = () => `<span class="rt-wtag" title="change it with the data window selector, top right">window: ${esc(winLabel())}</span>`;

const nz = x => x !== null && x !== undefined && !Number.isNaN(x);
const D = (x, d = 1) => nz(x) && Number.isFinite(x) ? Number(x).toFixed(d) : "—";
const P = (x, d = 1) => nz(x) && Number.isFinite(x) ? (x * 100).toFixed(d) : "—";
const S = (x, d = 1) => nz(x) && Number.isFinite(x) ? `${x > 0 ? "+" : ""}${Number(x).toFixed(d)}` : "—";
const div = (a, b) => (nz(a) && nz(b) && b !== 0) ? a / b : null;
const ix = cols => Object.fromEntries(cols.map((c, i) => [c, i]));
const plink = (pid, name) => `<a class="rv-l" href="#/rotations/player/${esc(pid)}">${esc(name || pid)}</a>`;
const tlink = tri => `<a class="rv-l" href="#/rotations/team/${esc(tri)}">${esc(tri)}</a>`;
const poss = (fga, fta, oreb, tov) => fga + 0.44 * fta - oreb + tov;

async function entityPage(kind, id) {
  G = null;
  V.kind = kind; V.id = id; V.data = null;
  try { V.F = Object.assign(DEF_F(), JSON.parse(store.get("rv_f_" + kind, "{}"))); } catch { V.F = DEF_F(); }
  V.mode = store.get("rv_mode", "pg");
  $("#view").innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn s" id="back">← back</button>
    <a class="btn s ghost" href="#/rotations">rotations</a><h1 id="rvtitle">${esc(kind.toUpperCase())} ${esc(id)}</h1>
    <span class="rt-label">RESEARCH</span><span class="faint" id="rvmeta"></span><span class="spacer"></span>
    ${window.rotWindowSelect ? window.rotWindowSelect("rvwin") : ""}
    <input id="rvsearch" class="rv-search" placeholder="find player / team" list="rvlist"><datalist id="rvlist"></datalist></div>
    <div id="rvf" class="rv-filters"></div><div id="rv"><div class="empty">loading…</div></div>`;
  $("#back").onclick = goBack;
  if (window.rotWindowBind) window.rotWindowBind("rvwin", () => draw());
  await loadIndex();
  try {
    const r = await fetch(`/api/rotations/view?kind=${kind}&id=${encodeURIComponent(id)}`);
    if (r.status === 404) { $("#rv").innerHTML = `<div class="empty">the desk server does not serve /api/rotations/view yet: it needs one restart</div>`; return; }
    const d = await r.json();
    if (!d.ready) { $("#rv").innerHTML = `<div class="empty">${esc(d.error || "no data")}</div>`; return; }
    V.data = d;
    { const g = d.games, I = ix(g.cols);
      REG_ON = ((V.idx || {}).coverage || []).some(c => c.season === CUR_S && isReg(c.stype) && c.games > 0)
        || g.rows.some(r => r[I.season] === CUR_S && isReg(r[I.stype])); }
    drawFilters(); draw();
  } catch (e) { $("#rv").innerHTML = `<div class="empty">could not load: ${esc(e)}</div>`; }
}

async function loadIndex() {
  if (!V.idx) {
    try { const r = await fetch("/api/rotations/view?kind=index"); const d = await r.json(); if (d.ready) V.idx = d; } catch {}
  }
  if (!V.idx) return;
  const dl = $("#rvlist"); if (!dl) return;
  dl.innerHTML = V.idx.teams.map(t => `<option value="${esc(t.tri)}">team</option>`).join("") +
    V.idx.players.map(p => `<option value="${esc(p.name)}">${esc(p.team || "")} · ${esc(p.seasons || "")}</option>`).join("");
  const s = $("#rvsearch");
  s.onchange = () => {
    const v = s.value.trim();
    const t = V.idx.teams.find(x => x.tri === v.toUpperCase());
    if (t) { location.hash = "#/rotations/team/" + t.tri; return; }
    const p = V.idx.players.find(x => x.name === v) || V.idx.players.find(x => (x.name || "").toLowerCase().includes(v.toLowerCase()));
    if (p) location.hash = "#/rotations/player/" + p.pid;
  };
}

/* ---------------- filters */
function rowsOf(tbl) { const I = ix(tbl.cols); return { I, rows: tbl.rows }; }
function filterRows(tbl, F, opts = {}) {
  const { I, rows } = rowsOf(tbl);
  return rows.filter(r => {
    if (!opts.allSeasons && !(WIN_OK[winKey()] || WIN_OK.cur)(r[I.season], r[I.stype])) return false;
    if (F.from && r[I.date] < F.from) return false;
    if (F.to && r[I.date] > F.to) return false;
    if (F.opp !== "all" && I.opp !== undefined && r[I.opp] !== F.opp) return false;
    if (F.ha !== "all" && I.home !== undefined && r[I.home] !== (F.ha === "home" ? 1 : 0)) return false;
    if (F.res !== "all" && I.win !== undefined && r[I.win] !== (F.res === "W" ? 1 : 0)) return false;
    if (!opts.noRole && F.role !== "all" && I.starter !== undefined && r[I.starter] !== (F.role === "start" ? 1 : 0)) return false;
    return true;
  });
}

function drawFilters() {
  const d = V.data, F = V.F, g = d.games, I = ix(g.cols);
  const opps = [...new Set(g.rows.map(r => r[I.opp]))].sort();
  const sel = (k, opts) => `<select data-f="${k}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${String(F[k]) === String(v) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  $("#rvf").innerHTML = `${V.kind === "team" ? `<span class="faint">players</span>${sel("roster", [["current", "current roster"], ["all", "everyone in the window"]])}` : ""}
    <span class="faint">from</span><input type="date" data-f="from" value="${esc(F.from)}"><span class="faint">to</span><input type="date" data-f="to" value="${esc(F.to)}">
    <span class="faint">opp</span>${sel("opp", [["all", "all"], ...opps.map(o => [o, o])])}
    ${sel("ha", [["all", "home + away"], ["home", "home"], ["away", "away"]])}
    ${sel("res", [["all", "W + L"], ["W", "wins"], ["L", "losses"]])}
    ${V.kind === "player" ? sel("role", [["all", "start + bench"], ["start", "started"], ["bench", "off bench"]]) : ""}
    ${V.kind === "team" ? `<span class="faint">lineups ≥</span>${sel("minpos", [[0, "0"], [25, "25"], [50, "50"], [100, "100"], [200, "200"]])}<span class="faint">poss</span>` : ""}
    <span class="spacer"></span>${V.kind === "player" ? `<span class="seg" id="rvmode">${[["tot", "totals"], ["pg", "per game"], ["p36", "per 36"], ["p100", "per 100"]].map(([k, l]) =>
      `<button class="btn s ${V.mode === k ? "on" : "ghost"}" data-m="${k}">${l}</button>`).join("")}</span>` : ""}
    <button class="btn s ghost" id="rvreset">reset</button>`;
  $$("#rvf [data-f]").forEach(el => el.onchange = () => { const k = el.dataset.f; F[k] = k === "minpos" ? Number(el.value) : el.value;
    store.set("rv_f_" + V.kind, JSON.stringify(F)); draw(); });
  $$("#rvmode [data-m]").forEach(b => b.onclick = () => { V.mode = b.dataset.m; store.set("rv_mode", V.mode); drawFilters(); draw(); });
  $("#rvreset").onclick = () => { V.F = DEF_F(); store.set("rv_f_" + V.kind, "{}"); drawFilters(); draw(); };
}

/* ---------------- sums + derived rates */
const OWN = ["pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf"];
const ONK = ["fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "tov", "pts"];
function sumPlayer(rows, I) {
  const s = { gp: 0, gs: 0, rost: rows.length, min: 0, pm: 0, pm_n: 0, n_own: 0, n_on: 0, on_sec: 0, cl_sec: 0, cl_pts: 0, cl_pf: 0, cl_pa: 0, n_cl: 0,
    t_pts: 0, t_opp_pts: 0, t_poss: 0, t_opp_poss: 0, t_sec: 0 };
  OWN.forEach(k => { s[k] = 0; s["u_" + k] = 0; });
  ONK.forEach(k => { s["t_" + k] = 0; s["o_" + k] = 0; });
  for (const r of rows) {
    const m = r[I.min] || 0;
    if (m <= 0) continue;
    s.gp++; if (r[I.starter]) s.gs++;
    s.min += m;
    if (nz(r[I.pm])) { s.pm += r[I.pm]; s.pm_n++; }
    if (nz(r[I.fga])) { s.n_own++; OWN.forEach(k => s[k] += r[I[k]] || 0); }
    else if (nz(r[I.pts])) s.pts += r[I.pts];
    if (nz(r[I.on_sec])) {
      s.n_on++; s.on_sec += r[I.on_sec];
      ONK.forEach(k => { s["t_" + k] += r[I[`on_${k}_t`]]; s["o_" + k] += r[I[`on_${k}_o`]]; });
      OWN.forEach(k => s["u_" + k] += r[I[k]] || 0);   // own stats over the same games as the on-court sums
      s.t_pts += r[I.t_pts]; s.t_opp_pts += r[I.t_opp_pts]; s.t_poss += r[I.t_poss]; s.t_opp_poss += r[I.t_opp_poss];
      s.t_sec += (r[I.t_minutes] || 48) * 60;
    }
    if (nz(r[I.cl_sec])) { s.n_cl++; s.cl_sec += r[I.cl_sec]; s.cl_pts += r[I.cl_pts]; s.cl_pf += r[I.cl_pf]; s.cl_pa += r[I.cl_pa]; }
  }
  const on_pt = poss(s.t_fga, s.t_fta, s.t_oreb, s.t_tov), on_po = poss(s.o_fga, s.o_fta, s.o_oreb, s.o_tov);
  const u = k => s["u_" + k];
  const a = {
    ts: div(s.pts, 2 * (s.fga + 0.44 * s.fta)), efg: div(s.fgm + 0.5 * s.fg3m, s.fga),
    fg: div(s.fgm, s.fga), fg3: div(s.fg3m, s.fg3a), ft: div(s.ftm, s.fta), par3: div(s.fg3a, s.fga), ftr: div(s.fta, s.fga),
    usg: s.n_on ? div(u("fga") + 0.44 * u("fta") + u("tov"), s.t_fga + 0.44 * s.t_fta + s.t_tov) : null,
    astp: s.n_on ? div(u("ast"), s.t_fgm - u("fgm")) : null,
    orebp: s.n_on ? div(u("oreb"), s.t_oreb + s.o_dreb) : null, drebp: s.n_on ? div(u("dreb"), s.t_dreb + s.o_oreb) : null,
    tovp: div(s.tov, s.fga + 0.44 * s.fta + s.tov), stlp: s.n_on ? div(u("stl"), on_po) : null,
    blkp: s.n_on ? div(u("blk"), s.o_fga - s.o_fg3a) : null,
    on_poss: s.n_on ? on_pt : null,
  };
  return { s, a, on_pt, on_po };
}
// on-court points (on_pts_t / on_pts_o) and the team's game totals (t_pts ...) are summed here for on/off
function playerAgg(rows, I) {
  const r = sumPlayer(rows, I), s = r.s;
  let onPF = 0, onPA = 0, tP = 0, tO = 0, tPo = 0, tOp = 0;
  for (const x of rows) if ((x[I.min] || 0) > 0 && nz(x[I.on_sec])) {
    onPF += x[I.on_pts_t]; onPA += x[I.on_pts_o]; tP += x[I.t_pts]; tO += x[I.t_opp_pts]; tPo += x[I.t_poss]; tOp += x[I.t_opp_poss];
  }
  const a = r.a;
  a.on_o = s.n_on ? div(onPF, r.on_pt) * 100 : null;
  a.on_d = s.n_on ? div(onPA, r.on_po) * 100 : null;
  a.off_o = s.n_on ? div(tP - onPF, tPo - r.on_pt) * 100 : null;
  a.off_d = s.n_on ? div(tO - onPA, tOp - r.on_po) * 100 : null;
  a.on_net = nz(a.on_o) && nz(a.on_d) ? a.on_o - a.on_d : null;
  a.off_net = nz(a.off_o) && nz(a.off_d) ? a.off_o - a.off_d : null;
  a.onoff = nz(a.on_net) && nz(a.off_net) ? a.on_net - a.off_net : null;
  a.off_poss = s.n_on ? tPo - r.on_pt : null;
  return r;
}

function scale(s, a, k) {
  const v = s[k];
  if (V.mode === "tot") return v;
  if (V.mode === "pg") return div(v, s.gp);
  if (V.mode === "p36") return div(v, s.min) * 36;
  const own = s["u_" + k];   // per 100 on-court possessions: only games with play-by-play
  return a.on_poss ? div(own, a.on_poss) * 100 : null;
}

/* ---------------- heat strip from stints */
function heatOf(stintLists, n) {
  const sec = new Array(48).fill(0);
  for (const st of stintLists) for (const [s0, e0] of st || []) {
    let s = Math.max(0, s0), e = Math.min(2880, e0), m = Math.floor(s / 60);
    while (s < e && m < 48) { const nx = Math.min(e, (m + 1) * 60); sec[m] += nx - s; s = nx; m++; }
  }
  return n ? sec.map(x => x / 60 / n) : null;
}
function heatBar(h, w = 2.6) {
  if (!h) return `<span class="faint">—</span>`;
  const W = 48 * w + 6;
  return `<svg class="rt-heat" viewBox="0 0 ${W} 11" width="${W}" height="11">${h.map((v, i) =>
    `<rect x="${(i * w + Math.floor(i / 12) * 2).toFixed(1)}" y="0" width="${(w - 0.3).toFixed(1)}" height="11" fill="var(--cyan)" opacity="${Math.max(0.05, Math.min(1, v)).toFixed(2)}"/>`).join("")}</svg>`;
}

/* ---------------- tonight's MCS inputs (from the Rotations latest.json, if loaded) */
async function tonight() {
  try { const r = await fetch("/api/rotations"); const d = await r.json(); return d.ready ? d : null; } catch { return null; }
}

/* ---------------- draw */
function draw() { if (!V.data) return; V.kind === "player" ? drawPlayer() : drawTeam(); }

function table(head, rows, cls = "") {
  return `<table class="t rv-t ${cls}"><thead><tr>${head.map(h => `<th${h.startsWith("<") ? "" : ""}>${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

function drawPlayer() {
  const d = V.data, I = ix(d.games.cols);
  $("#rvtitle").innerHTML = `${esc(d.name)} <span class="faint">${esc(d.pos || "")} ${d.jersey ? "#" + esc(d.jersey) : ""}</span> ${d.team ? tlink(d.team) : ""}`;
  $("#rvmeta").textContent = `${d.games.rows.length} games on record ${d.first_date} → ${d.last_date} · view ${new Date(d.generated).toLocaleString("en-US", { timeZone: "America/Los_Angeles" })} PT`;
  const rows = filterRows(d.games, V.F);
  const { s, a } = playerAgg(rows, I);
  const v = k => scale(s, a, k);
  const modeTxt = { tot: "totals", pg: "per game", p36: "per 36 min", p100: "per 100 on-court possessions" }[V.mode];
  const trad = table(["GP", "GS", "MIN", "PTS", "REB", "AST", "STL", "BLK", "TOV", "PF", "FGM-A", "FG%", "3PM-A", "3P%", "FTM-A", "FT%", "+/-"], [`<tr>
    <td>${s.gp}</td><td>${s.gs}</td><td>${D(V.mode === "tot" ? s.min : div(s.min, s.gp))}</td><td><b>${D(v("pts"))}</b></td>
    <td>${D(nz(v("oreb")) ? v("oreb") + v("dreb") : null)}</td><td>${D(v("ast"))}</td><td>${D(v("stl"))}</td><td>${D(v("blk"))}</td>
    <td>${D(v("tov"))}</td><td>${D(v("pf"))}</td><td>${D(v("fgm"))}-${D(v("fga"))}</td><td>${P(a.fg)}</td>
    <td>${D(v("fg3m"))}-${D(v("fg3a"))}</td><td>${P(a.fg3)}</td><td>${D(v("ftm"))}-${D(v("fta"))}</td><td>${P(a.ft)}</td>
    <td>${s.pm_n ? S(V.mode === "tot" ? s.pm : s.pm / s.pm_n) : "—"}</td></tr>`]);
  const adv = table(["TS%", "eFG%", "USG%", "AST%", "OREB%", "DREB%", "TOV%", "STL%", "BLK%", "3PAr", "FTr"], [`<tr>
    <td>${P(a.ts)}</td><td>${P(a.efg)}</td><td><b>${P(a.usg)}</b></td><td>${P(a.astp)}</td><td>${P(a.orebp)}</td><td>${P(a.drebp)}</td>
    <td>${P(a.tovp)}</td><td>${P(a.stlp)}</td><td>${P(a.blkp)}</td><td>${P(a.par3)}</td><td>${P(a.ftr)}</td></tr>`]);
  const onoff = table(["", "ORtg", "DRtg", "Net", "poss"], [
    `<tr><td class="l">on court</td><td>${D(a.on_o)}</td><td>${D(a.on_d)}</td><td class="${(a.on_net || 0) >= 0 ? "pos" : "neg"}">${S(a.on_net)}</td><td>${D(a.on_poss, 0)}</td></tr>`,
    `<tr><td class="l">off court</td><td>${D(a.off_o)}</td><td>${D(a.off_d)}</td><td class="${(a.off_net || 0) >= 0 ? "pos" : "neg"}">${S(a.off_net)}</td><td>${D(a.off_poss, 0)}</td></tr>`,
    `<tr><td class="l"><b>on − off</b></td><td></td><td></td><td class="${(a.onoff || 0) >= 0 ? "pos" : "neg"}"><b>${S(a.onoff)}</b></td><td class="faint">${s.n_on} g</td></tr>`,
    `<tr><td class="l">clutch <span class="faint">(Q4 ≤5:00 / OT, within 5)</span></td><td colspan="2">${D(s.cl_sec / 60)} min · ${s.cl_pts} pts</td><td>${S(s.cl_pf - s.cl_pa, 0)}</td><td class="faint">${s.n_cl} g</td></tr>`]);
  // rotation: heat over the filtered roster games (DNP counts as a game), quarter minutes, stint timing
  const roster = rows;
  const heat = heatOf(roster.map(r => r[I.stints]).filter(Boolean), roster.filter(r => r[I.stints]).length);
  const played = rows.filter(r => (r[I.min] || 0) > 0);
  const qm = [0, 0, 0, 0, 0]; let qn = 0;
  for (const r of played) if (r[I.q_min]) { qn++; r[I.q_min].forEach((m, i) => qm[Math.min(i, 4)] += m); }
  const starts = played.filter(r => r[I.starter] && r[I.stints] && r[I.stints].length);
  const firstOut = starts.map(r => r[I.stints][0][1] / 60).filter(x => x < 12);
  const nSt = played.filter(r => r[I.stints]).map(r => r[I.stints].length);
  const stLen = played.flatMap(r => (r[I.stints] || []).map(([x, y]) => (y - x) / 60));
  const q3 = starts.filter(r => r[I.stints].some(([x, y]) => x <= 1440 && y > 1440)).length;
  const avg = xs => xs.length ? xs.reduce((p, c) => p + c, 0) / xs.length : null;
  const rot = `<div class="rv-rot">${heatBar(heat, 4)}<div class="faint">share of ${roster.length} roster games on court, each minute (Q1 | Q2 | Q3 | Q4)</div>
    <div>minutes by quarter: ${qn ? qm.slice(0, 4).map((m, i) => `Q${i + 1} <b>${D(m / qn)}</b>`).join(" · ") + (qm[4] ? ` · OT ${D(qm[4] / qn)}` : "") : "—"}
    · stints per game <b>${D(avg(nSt))}</b> · avg stint <b>${D(avg(stLen))}</b> min
    · as a starter: first sub-out at <b>${D(avg(firstOut))}</b> min of Q1 (${firstOut.length} g), on court to open Q3 in <b>${starts.length ? P(q3 / starts.length, 0) : "—"}%</b></div></div>`;
  // recent form vs filtered average
  const lastN = n => playerAgg(played.slice(-n), I);
  const form = [["filtered", { s, a }], ["last 10", lastN(10)], ["last 5", lastN(5)]].map(([l, x]) =>
    `<tr><td class="l">${l}</td><td>${x.s.gp}</td><td>${D(div(x.s.min, x.s.gp))}</td><td>${D(div(x.s.pts, x.s.gp))}</td><td>${P(x.a.ts)}</td><td>${P(x.a.usg)}</td><td>${S(x.a.on_net)}</td></tr>`);
  // by season (historical comparison, ignores the season filter)
  const seasons = [...new Set(d.games.rows.map(r => r[I.season]))].sort().reverse();
  const bySeason = seasons.flatMap(se => ["regular", "preseason", "playoffs"].map(st => {
    const rs = d.games.rows.filter(r => r[I.season] === se && (st === "regular" ? (r[I.stype] === "regular" || r[I.stype] === "cup") : r[I.stype] === st));
    if (!rs.length) return "";
    const x = playerAgg(rs, I);
    if (!x.s.gp && !rs.length) return "";
    const tm = [...new Set(rs.map(r => r[I.tri]))].join("/");
    return `<tr><td class="l">${esc(se)} ${esc(st)}</td><td>${esc(tm)}</td><td>${x.s.gp}/${rs.length}</td><td>${x.s.gs}</td><td>${D(div(x.s.min, x.s.gp))}</td>
      <td>${D(div(x.s.pts, x.s.gp))}</td><td>${D(div(x.s.oreb + x.s.dreb, x.s.gp))}</td><td>${D(div(x.s.ast, x.s.gp))}</td>
      <td>${P(x.a.ts)}</td><td>${P(x.a.usg)}</td><td>${S(x.a.on_net)}</td><td>${S(x.a.onoff)}</td></tr>`;
  }));
  // lineups with him (same date / season / type filters)
  const L = d.lineups, LI = ix(L.cols);
  const lrows = filterRows(L, V.F, { noRole: true });
  const agg = {};
  for (const r of lrows) {
    const k = r[LI.lineup]; const x = agg[k] || (agg[k] = { g: new Set(), sec: 0, pf: 0, pa: 0, pof: 0, poa: 0, tri: r[LI.tri] });
    x.g.add(r[LI.gid]); x.sec += r[LI.sec]; x.pf += r[LI.pts_f]; x.pa += r[LI.pts_a]; x.pof += r[LI.poss_f]; x.poa += r[LI.poss_a];
  }
  const lus = Object.entries(agg).sort((p, q) => q[1].sec - p[1].sec).slice(0, 15).map(([k, x]) => {
    const net = div(x.pf, x.pof) * 100 - div(x.pa, x.poa) * 100, small = x.pof + x.poa < 100;
    return `<tr class="${small ? "rv-small" : ""}"><td class="l">${k.split("-").filter(p => p !== d.pid).map(p => plink(p, d.names[p])).join(", ")}</td>
      <td>${x.g.size}</td><td>${D(x.sec / 60)}</td><td>${D((x.pof + x.poa) / 2, 0)}</td><td>${D(div(x.pf, x.pof) * 100)}</td><td>${D(div(x.pa, x.poa) * 100)}</td>
      <td class="${net >= 0 ? "pos" : "neg"}">${S(net)}</td></tr>`;
  });
  // game log
  const log = rows.slice().reverse().map(r => {
    const m = r[I.min] || 0, dnp = m <= 0;
    const u = nz(r[I.on_fga_t]) ? div(r[I.fga] + 0.44 * r[I.fta] + r[I.tov], r[I.on_fga_t] + 0.44 * r[I.on_fta_t] + r[I.on_tov_t]) : null;
    const ts = div(r[I.pts], 2 * ((r[I.fga] || 0) + 0.44 * (r[I.fta] || 0)));
    const onn = nz(r[I.on_pts_t]) ? r[I.on_pts_t] - r[I.on_pts_o] : null;
    return `<tr class="${dnp ? "rv-dnp" : ""}"><td class="l">${esc(r[I.date])}</td><td class="l">${r[I.home] ? "vs" : "@"} ${tlink(r[I.opp])}</td>
      <td>${r[I.win] === 1 ? `<span class="pos">W</span>` : r[I.win] === 0 ? `<span class="neg">L</span>` : ""}</td><td>${r[I.starter] ? "S" : ""}</td>
      ${dnp ? `<td colspan="14" class="l faint">${esc(r[I.dnp] || r[I.status] || "DNP")}</td>` :
      `<td>${D(m)}</td><td><b>${r[I.pts] ?? "—"}</b></td><td>${nz(r[I.oreb]) ? r[I.oreb] + r[I.dreb] : "—"}</td><td>${r[I.ast] ?? "—"}</td>
      <td>${r[I.stl] ?? "—"}</td><td>${r[I.blk] ?? "—"}</td><td>${r[I.tov] ?? "—"}</td><td>${r[I.pf] ?? "—"}</td>
      <td>${r[I.fgm] ?? "—"}-${r[I.fga] ?? "—"}</td><td>${r[I.fg3m] ?? "—"}-${r[I.fg3a] ?? "—"}</td><td>${r[I.ftm] ?? "—"}-${r[I.fta] ?? "—"}</td>
      <td>${S(r[I.pm], 0)}</td><td>${P(u, 0)}</td><td>${P(ts, 0)}</td>`}
      <td>${heatBar(r[I.stints] ? heatOf([r[I.stints]], 1) : null, 1.6)}</td><td class="faint">${esc(r[I.src])}</td></tr>`;
  });
  const n0 = rows.length;
  if (!n0) {
    put($("#rv"), `<div class="empty">No ${esc(d.name)} games in ${esc(winLabel())}. Pick another data window (top right); the History table below the stats lists every season on record.</div>`);
    return;
  }
  put($("#rv"), `<div class="rv-sub">${n0} games pass the filters (${s.gp} played) · ${modeTxt} · on-court stats from ${s.n_on} games with play-by-play</div>
    <div class="rv-grid">
      <div class="box"><div class="t-title"><b>Traditional</b> ${wtag()} ${modeTxt}</div>${trad}</div>
      <div class="box"><div class="t-title"><b>Advanced</b> ${wtag()} rates from the filtered sums; USG / AST% / REB% / STL% / BLK% use on-court team totals</div>${adv}</div>
      <div class="box"><div class="t-title"><b>On / off</b> ${wtag()} per 100 possessions</div>${onoff}</div>
      <div class="box"><div class="t-title"><b>Recent form</b> ${wtag()}</div>${table(["", "GP", "MIN", "PTS", "TS%", "USG%", "on net"], form)}</div>
    </div>
    <div class="box rv-box"><div class="t-title"><b>Rotation pattern</b> ${wtag()}</div>${rot}</div>
    <div class="box rv-box" id="rvmcs"></div>
    <div class="box rv-box"><div class="t-title"><b>History</b> every season on record, ignores the window (GP/roster games)</div>${table(["", "team", "GP", "GS", "MIN", "PTS", "REB", "AST", "TS%", "USG%", "on net", "on−off"], bySeason)}</div>
    <div class="box rv-box"><div class="t-title"><b>Lineups with him</b> ${wtag()} top 15 by minutes · faint = under 100 possessions</div>${lus.length ? table(["with", "G", "MIN", "poss", "ORtg", "DRtg", "Net"], lus) : `<div class="faint">no lineup data in the filter</div>`}</div>
    <div class="box rv-box"><div class="t-title"><b>Game log</b> ${wtag()}</div>${table(["date", "opp", "", "S", "MIN", "PTS", "REB", "AST", "STL", "BLK", "TOV", "PF", "FG", "3P", "FT", "+/-", "USG", "TS", "on court", "src"], log)}</div>
    <div class="faint rt-foot">Source: NBA liveData boxscore (official line, src=box) and play-by-play (stints, on-court totals, lineups, clutch), stored in research/nba_rotations nba.sqlite.
      — = not available. Per 100 = per 100 on-court team possessions (FGA + 0.44 FTA − OREB + TOV). Small samples: check GP and possessions before reading a rate.</div>`);
  mcsBox(d.pid);
}

async function mcsBox(pid) {
  const el = $("#rvmcs"); if (!el) return;
  const t = await tonight();
  let html = `<div class="t-title"><b>In tonight's MCS</b></div><div class="faint">not on tonight's slate</div>`;
  for (const g of (t && t.games) || []) for (const tri of Object.keys(g.teams || {})) {
    const p = (g.teams[tri].roster || []).find(x => x.pid === pid);
    if (!p) continue;
    const s = ((g.mcs || {}).players || {})[pid];
    html = `<div class="t-title"><b>In tonight's MCS</b> ${esc(g.away)} @ ${esc(g.home)} · basis ${esc(g.teams[tri].basis.kind)} (${g.teams[tri].basis.n_games} g)</div>
      ${table(["expected min", "full-strength min", "pts / min", "on-off used (net/100, shrunk)", "status", "sim min (10–50–90)", "sim pts (10–50–90)", "usual rotation"],
      [`<tr><td><b>${D(p.exp_min)}</b></td><td>${D(p.full_min)}</td><td>${D(p.ppm, 3)}</td><td>${S(p.onoff, 2)}</td>
        <td>${p.out ? `<span class="neg">OUT ${esc(p.out)}</span>` : p.questionable ? `<span class="y">${esc(p.questionable)}</span>` : "available"}</td>
        <td>${s ? s.min_q.join(" / ") : "—"}</td><td>${s ? s.pts_q.join(" / ") : "—"}</td><td>${heatBar(p.heat, 2.6)}</td></tr>`])}
      <div class="faint">Expected minutes come from the basis games strictly before tonight; outs are redistributed to teammates. The MCS reads these exact numbers.</div>`;
  }
  el.innerHTML = html;
}

function drawTeam() {
  const d = V.data, F = V.F, I = ix(d.games.cols);
  $("#rvtitle").innerHTML = `${esc(d.tri)} <span class="faint">team</span>`;
  const gr = filterRows(d.games, F);
  $("#rvmeta").textContent = `${d.games.rows.length} games on record · view ${new Date(d.generated).toLocaleString("en-US", { timeZone: "America/Los_Angeles" })} PT`;
  const sum = (rows, k) => rows.reduce((p, r) => p + (r[I[k]] || 0), 0);
  const rate = rows => {
    const ps = sum(rows, "poss"), po = sum(rows, "opp_poss"), mins = sum(rows, "minutes");
    const x = k => sum(rows, k), o = k => sum(rows, "opp_" + k);
    return { n: rows.length, w: rows.filter(r => r[I.win] === 1).length, ortg: div(x("pts"), ps) * 100, drtg: div(o("pts"), po) * 100,
      pace: div((ps + po) / 2, mins) * 48, efg: div(x("fgm") + 0.5 * x("fg3m"), x("fga")), oefg: div(o("fgm") + 0.5 * o("fg3m"), o("fga")),
      tov: div(x("tov"), ps), otov: div(o("tov"), po), oreb: div(x("oreb"), x("oreb") + o("dreb")), dreb: div(x("dreb"), x("dreb") + o("oreb")),
      ftr: div(x("fta"), x("fga")), oftr: div(o("fta"), o("fga")), par3: div(x("fg3a"), x("fga")), fg3: div(x("fg3m"), x("fg3a")),
      ft: div(x("ftm"), x("fta")), ppg: div(x("pts"), rows.length), oppg: div(o("pts"), rows.length), bench: div(sum(rows, "bench_pts"), rows.length),
      ast: div(x("ast"), x("fgm")), poss: ps };
  };
  const R = rate(gr);
  const net = nz(R.ortg) ? R.ortg - R.drtg : null;
  const ratings = table(["G", "W-L", "ORtg", "DRtg", "Net", "Pace", "PPG", "Opp PPG", "Bench PPG", "poss"], [`<tr><td>${R.n}</td><td>${R.w}-${R.n - R.w}</td>
    <td>${D(R.ortg)}</td><td>${D(R.drtg)}</td><td class="${(net || 0) >= 0 ? "pos" : "neg"}"><b>${S(net)}</b></td><td>${D(R.pace)}</td>
    <td>${D(R.ppg)}</td><td>${D(R.oppg)}</td><td>${D(R.bench)}</td><td>${D(R.poss, 0)}</td></tr>`]);
  const ff = table(["", "eFG%", "TOV%", "OREB%", "FT/FGA", "3PAr", "3P%", "FT%", "AST/FGM"], [
    `<tr><td class="l">offense</td><td>${P(R.efg)}</td><td>${P(R.tov)}</td><td>${P(R.oreb)}</td><td>${P(R.ftr)}</td><td>${P(R.par3)}</td><td>${P(R.fg3)}</td><td>${P(R.ft)}</td><td>${P(R.ast)}</td></tr>`,
    `<tr><td class="l">defense (opp)</td><td>${P(R.oefg)}</td><td>${P(R.otov)}</td><td>${P(1 - (R.dreb ?? NaN))}</td><td>${P(R.oftr)}</td><td></td><td></td><td></td><td></td></tr>`]);
  // recent form: net per game sparkline + last 10
  const nets = gr.map(r => div(r[I.pts], r[I.poss]) * 100 - div(r[I.opp_pts], r[I.opp_poss]) * 100);
  const spark = (() => {
    if (!nets.length) return "";
    const W = 420, H = 46, mx = Math.max(20, ...nets.map(Math.abs)), bw = W / nets.length;
    return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${nets.map((v, i) => {
      const h = Math.abs(v) / mx * (H / 2); return `<rect x="${(i * bw).toFixed(1)}" y="${(v >= 0 ? H / 2 - h : H / 2).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${h.toFixed(1)}" fill="${v >= 0 ? "var(--green)" : "var(--red)"}" opacity=".8"/>`;
    }).join("")}<line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" stroke="var(--line2)"/></svg>`;
  })();
  const l10 = rate(gr.slice(-10)), l5 = rate(gr.slice(-5));
  const form = [["filtered", R], ["last 10", l10], ["last 5", l5]].map(([l, x]) =>
    `<tr><td class="l">${l}</td><td>${x.w}-${x.n - x.w}</td><td>${D(x.ortg)}</td><td>${D(x.drtg)}</td><td>${S(nz(x.ortg) ? x.ortg - x.drtg : null)}</td><td>${D(x.pace)}</td></tr>`);
  // by season
  const seasons = [...new Set(d.games.rows.map(r => r[I.season]))].sort().reverse();
  const bySeason = seasons.flatMap(se => ["regular", "preseason", "playoffs"].map(st => {
    const rs = d.games.rows.filter(r => r[I.season] === se && (st === "regular" ? (r[I.stype] === "regular" || r[I.stype] === "cup") : r[I.stype] === st));
    if (!rs.length) return "";
    const x = rate(rs);
    return `<tr><td class="l">${esc(se)} ${esc(st)}</td><td>${x.w}-${x.n - x.w}</td><td>${D(x.ortg)}</td><td>${D(x.drtg)}</td><td>${S(x.ortg - x.drtg)}</td><td>${D(x.pace)}</td><td>${P(x.efg)}</td><td>${P(x.oefg)}</td></tr>`;
  }));
  // opponents
  const opps = {};
  for (const r of gr) (opps[r[I.opp]] = opps[r[I.opp]] || []).push(r);
  const oppRows = Object.entries(opps).sort((a, b) => b[1].length - a[1].length).map(([o, rs]) => {
    const x = rate(rs); return `<tr><td class="l">${tlink(o)}</td><td>${x.n}</td><td>${x.w}-${x.n - x.w}</td><td>${D(x.ortg)}</td><td>${D(x.drtg)}</td><td class="${x.ortg - x.drtg >= 0 ? "pos" : "neg"}">${S(x.ortg - x.drtg)}</td></tr>`;
  });
  // players in the filtered games
  const gids = new Set(gr.map(r => r[I.gid]));
  const PI = ix(d.players.cols);
  const prow = d.players.rows.filter(r => gids.has(r[PI.gid]));
  const byP = {};
  for (const r of prow) (byP[r[PI.pid]] = byP[r[PI.pid]] || []).push(r);
  // player_game rows here lack the team totals: attach them from team_game for on/off
  const tg = Object.fromEntries(gr.map(r => [r[I.gid], r]));
  const PIx = Object.assign({}, PI, { t_pts: d.players.cols.length, t_opp_pts: d.players.cols.length + 1, t_poss: d.players.cols.length + 2,
    t_opp_poss: d.players.cols.length + 3, t_minutes: d.players.cols.length + 4 });
  const cur = new Set(d.roster || []), onlyCur = F.roster === "current" && cur.size;
  const inRoster = pid => !onlyCur || cur.has(pid);
  const players = Object.entries(byP).filter(([pid]) => inRoster(pid)).map(([pid, rs]) => {
    const rr = rs.map(r => { const t = tg[r[PI.gid]]; return r.concat([t[I.pts], t[I.opp_pts], t[I.poss], t[I.opp_poss], t[I.minutes]]); });
    const x = playerAgg(rr, PIx);
    const heat = heatOf(rs.map(r => d.stints[`${r[PI.gid]}:${pid}`]).filter(Boolean), gr.length);
    return { pid, x, heat, n: rs.length };
  }).filter(p => p.x.s.gp > 0).sort((a, b) => b.x.s.min - a.x.s.min);
  const bucket = pos => { const c = String(pos || "").toUpperCase(); return c.startsWith("C") ? "C" : /^(PG|SG|G)/.test(c) ? "G" : /^(SF|PF|F)/.test(c) ? "F" : "?"; };
  const dc = { G: [], F: [], C: [], "?": [] };
  players.forEach(p => dc[bucket((d.pos || {})[p.pid])].push(p));
  const depth = ["G", "F", "C", "?"].filter(k => dc[k].length).map(k => `<tr><td class="l"><b>${k === "?" ? "pos n/a" : k}</b></td><td class="l">${
    dc[k].slice(0, 6).map((p, i) => `${i ? "" : ""}${plink(p.pid, d.names[p.pid])} <span class="faint">${D(p.x.s.min / Math.max(1, gr.length))}</span>`).join(" · ")}</td></tr>`);
  const pRows = players.map(({ pid, x, heat }) => `<tr><td class="l">${plink(pid, d.names[pid])}</td><td>${x.s.gp}</td><td>${x.s.gs}</td>
    <td><b>${D(x.s.min / gr.length)}</b></td><td>${D(div(x.s.min, x.s.gp))}</td><td>${D(div(x.s.pts, x.s.gp))}</td><td>${D(div(x.s.oreb + x.s.dreb, x.s.gp))}</td>
    <td>${D(div(x.s.ast, x.s.gp))}</td><td>${P(x.a.ts)}</td><td>${P(x.a.usg)}</td><td>${S(x.a.on_net)}</td><td>${S(x.a.off_net)}</td>
    <td class="${(x.a.onoff || 0) >= 0 ? "pos" : "neg"}">${S(x.a.onoff)}</td><td class="faint">${D(x.a.on_poss, 0)}</td><td>${heatBar(heat, 2.2)}</td></tr>`);
  // starting fives
  const sf = {};
  for (const r of gr) { const k = (r[I.starters] || []).slice().sort().join("-"); if (!k || !k.split("-").every(inRoster)) continue; const x = sf[k] || (sf[k] = { n: 0, w: 0 }); x.n++; x.w += r[I.win] === 1; }
  const sfRows = Object.entries(sf).sort((a, b) => b[1].n - a[1].n).slice(0, 10).map(([k, x]) =>
    `<tr><td class="l">${k.split("-").map(p => plink(p, d.names[p])).join(", ")}</td><td>${x.n}</td><td>${x.w}-${x.n - x.w}</td></tr>`);
  // lineups
  const L = d.lineups, LI = ix(L.cols);
  const lr = L.rows.filter(r => gids.has(r[LI.gid]) && r[LI.lineup].split("-").every(inRoster));
  const la = {};
  for (const r of lr) { const k = r[LI.lineup]; const x = la[k] || (la[k] = { g: new Set(), sec: 0, pf: 0, pa: 0, pof: 0, poa: 0 });
    x.g.add(r[LI.gid]); x.sec += r[LI.sec]; x.pf += r[LI.pts_f]; x.pa += r[LI.pts_a]; x.pof += r[LI.poss_f]; x.poa += r[LI.poss_a]; }
  const luRows = Object.entries(la).filter(([, x]) => (x.pof + x.poa) / 2 >= F.minpos).sort((a, b) => b[1].sec - a[1].sec).slice(0, 25).map(([k, x]) => {
    const o = div(x.pf, x.pof) * 100, dd = div(x.pa, x.poa) * 100;
    return `<tr class="${(x.pof + x.poa) / 2 < 100 ? "rv-small" : ""}"><td class="l">${k.split("-").map(p => plink(p, d.names[p])).join(", ")}</td><td>${x.g.size}</td>
      <td>${D(x.sec / 60)}</td><td>${D((x.pof + x.poa) / 2, 0)}</td><td>${D(o)}</td><td>${D(dd)}</td><td class="${o - dd >= 0 ? "pos" : "neg"}">${S(o - dd)}</td></tr>`;
  });
  // quarters
  const qf = [0, 0, 0, 0], qn = gr.filter(r => r[I.q_pts]).length;
  for (const r of gr) (r[I.q_pts] || []).slice(0, 4).forEach((v, i) => qf[i] += v);
  put($("#rv"), `<div class="rv-sub">${gr.length} games in ${esc(winLabel())} pass the filters${onlyCur ? ` · players: current roster (${cur.size}, from the ${esc((d.roster_from || {}).date || "")} ${esc((d.roster_from || {}).stype || "")} boxscore)` : " · players: everyone in the window"} · possessions = FGA + 0.44 FTA − OREB + TOV, from the play-by-play</div>
    <div class="rv-grid">
      <div class="box"><div class="t-title"><b>Ratings</b> ${wtag()} per 100 possessions</div>${ratings}</div>
      <div class="box"><div class="t-title"><b>Four factors</b> ${wtag()}</div>${ff}</div>
      <div class="box"><div class="t-title"><b>Recent form</b> ${wtag()} net rating by game</div>${spark}${table(["", "W-L", "ORtg", "DRtg", "Net", "Pace"], form)}</div>
      <div class="box"><div class="t-title"><b>History</b> every season on record, ignores the window</div>${table(["", "W-L", "ORtg", "DRtg", "Net", "Pace", "eFG%", "opp eFG%"], bySeason)}</div>
    </div>
    <div class="box rv-box" id="rvmcs"></div>
    <div class="box rv-box"><div class="t-title"><b>Players</b> ${wtag()} in the filtered games · MIN/G = minutes per team game (DNP = 0) · on/off per 100 possessions · heat = share of team games on court each minute</div>
      ${table(["player", "GP", "GS", "MIN/G", "MIN/GP", "PTS", "REB", "AST", "TS%", "USG%", "on net", "off net", "on−off", "on poss", "rotation by minute"], pRows)}</div>
    <div class="rv-grid">
      <div class="box"><div class="t-title"><b>Depth chart</b> ${wtag()} by position, minutes per team game${onlyCur ? " · current roster" : ""}</div>${
        depth.length ? table(["", "players (MIN/G)"], depth) : `<div class="faint">no games in this window</div>`}</div>
      <div class="box"><div class="t-title"><b>Starting fives</b> ${wtag()}</div>${table(["five", "G", "W-L"], sfRows)}</div>
      <div class="box"><div class="t-title"><b>Points by quarter</b> ${wtag()}</div>${qn ? qf.map((v, i) => `Q${i + 1} <b>${D(v / qn)}</b>`).join(" · ") : "—"}</div>
    </div>
    <div class="box rv-box"><div class="t-title"><b>Lineups</b> ${wtag()} 5-man units, top 25 by minutes with ≥ ${F.minpos} possessions · faint = under 100 possessions</div>
      ${luRows.length ? table(["lineup", "G", "MIN", "poss", "ORtg", "DRtg", "Net"], luRows) : `<div class="faint">none in the filter</div>`}</div>
    <div class="box rv-box"><div class="t-title"><b>Opponents</b> ${wtag()}</div>${table(["opp", "G", "W-L", "ORtg", "DRtg", "Net"], oppRows)}</div>
    <div class="faint rt-foot">Source: NBA liveData boxscore + play-by-play, stored in research/nba_rotations nba.sqlite. Ratings here are raw (observed); the MCS uses them shrunk toward last season (see the box above).</div>`);
  teamMcs(d.tri);
}

async function teamMcs(tri) {
  const el = $("#rvmcs"); if (!el) return;
  const t = await tonight();
  let html = `<div class="t-title"><b>In tonight's MCS</b></div><div class="faint">not on tonight's slate</div>`;
  for (const g of (t && t.games) || []) {
    const tm = (g.teams || {})[tri]; if (!tm) continue;
    const r = tm.rating || {}, s = g.mcs || {};
    const outs = tm.roster.filter(p => p.out).map(p => `${plink(p.pid, p.nameI)} (${esc(p.out)})`).join(", ") || "none";
    html = `<div class="t-title"><b>In tonight's MCS</b> ${esc(g.away)} @ ${esc(g.home)}</div>
      ${table(["ORtg used", "DRtg used", "pace used", "games in rating", "availability shift (pts/game)", "outs", "MCS win"],
      [`<tr><td>${D(r.ortg)}</td><td>${D(r.drtg)}</td><td>${D(r.pace)}</td><td>${r.n ?? "—"}${r.through ? ` <span class="faint">through ${esc(r.through)}</span>` : ""}</td><td>${S(((s.parts || {}).avail_net48 || {})[tri], 2)}</td><td class="l">${outs}</td>
        <td><b>${s.p_home !== undefined ? P(tri === g.home ? s.p_home : 1 - s.p_home) : "—"}</b></td></tr>`])}
      <div class="faint">Ratings used = this season's games before tonight, shrunk toward last season's (regressed 1/3 to the league) with K = 1000 possessions; they differ from the raw ratings above by design.</div>`;
  }
  el.innerHTML = html;
}

window.rotEntityPage = entityPage;
/* global link helpers for the other desk pages (predictions / props / news): ids that are not an NBA personId or a
   known team code come back as plain text, so a page never links to an empty profile */
const ESPN_TRI = { GS: "GSW", NY: "NYK", SA: "SAS", NO: "NOP", UTAH: "UTA", WSH: "WAS", PHO: "PHX", BKLYN: "BKN" };
const NBA_TRI = new Set("ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS".split(" "));
const pidOf = k => { const m = /^(?:nba:)?(\d{3,10})$/.exec(String(k ?? "")); return m ? m[1] : null; };
const triOf = c => { const t = ESPN_TRI[String(c || "").toUpperCase()] || String(c || "").toUpperCase(); return NBA_TRI.has(t) ? t : null; };
window.rvPlayerLink = (key, html) => { const id = pidOf(key); return id ? `<a class="rv-l" href="#/rotations/player/${id}" title="player profile">${html}</a>` : html; };
window.rvTeamLink = (code, html) => { const t = triOf(code); return t ? `<a class="rv-l" href="#/rotations/team/${t}" title="team profile">${html ?? esc(code)}</a>` : (html ?? esc(code)); };
window.openPlayer = key => { const id = pidOf(key); if (id) location.hash = "#/rotations/player/" + id; };
window.openTeam = code => { const t = triOf(code); if (t) location.hash = "#/rotations/team/" + t; };
})();
