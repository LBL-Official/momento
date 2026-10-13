"use strict";
/* NEWS page: ranked NBA injury / lineup / rotation / transaction feed from research/nba_news (launchd
   com.momento.news.feed). Read-only: it places nothing. Data: /api/news (the feed's latest.json); the live stream
   carries only the file's stamp, so the page re-fetches when the daemon writes. If the desk predates /api/news
   the page polls it every 5 s and says so. Uses app.js's helpers ($, $$, esc, store, stream, goBack). */
(() => {
const NW = { tab: null, data: null, stamp: null, game: "all", cat: "all", min: 0, sort: "urgent", seen: new Set(),
             open: new Set(), timer: null, fallback: false };
const CAT = { starter_out: "STARTER OUT", lineup_change: "LINEUP", starter_in: "STARTER IN", injury_status: "INJURY",
              minutes_restriction: "MIN LIMIT", rest: "REST", trade_signing: "TRANSACTION", rotation: "ROTATION", general: "NEWS" };
const SRC = { nba_injury_report: "NBA injury report", nba_lineups: "NBA.com lineups", espn_injuries: "ESPN injuries",
              espn_news: "ESPN news", rotowire_lineups: "RotoWire lineups", rotowire_news: "RotoWire", bluesky: "Bluesky",
              realgm_wiretap: "RealGM", cbs_nba: "CBS", x: "X" };

function newsPage() {
  G = null;
  NW.tab = NW.tab || store.get("news_tab", "feed");
  NW.game = store.get("news_game", "all"); NW.cat = store.get("news_cat", "all");
  NW.min = Number(store.get("news_min", "0")); NW.sort = store.get("news_sort", "urgent");
  $("#view").innerHTML = `<div class="row" style="margin-bottom:8px"><button class="btn s" id="back">← back</button>
      <a class="btn s ghost" href="#/">home</a><h1>NEWS</h1><span class="faint" id="nwgen"></span><span class="spacer"></span>
      <span class="seg" id="nwtabs">${["feed", "sources"].map(t =>
        `<button class="btn s ${NW.tab === t ? "on" : "ghost"}" data-t="${t}">${t}</button>`).join("")}</span></div>
    <div id="nwbar"></div><div id="nw"><div class="empty">loading news…</div></div>`;
  $("#back").onclick = goBack;
  $$("#nwtabs [data-t]").forEach(b => b.onclick = () => { NW.tab = b.dataset.t; store.set("news_tab", NW.tab);
    $$("#nwtabs [data-t]").forEach(x => x.className = "btn s " + (x === b ? "on" : "ghost")); draw(); });
  NW.stamp = null; NW.fallback = false;
  if (NW.timer) { clearInterval(NW.timer); NW.timer = null; }
  stream("news", {}, d => {
    if (location.hash.indexOf("#/news") !== 0) return;
    if (d.stamp === undefined) { startFallback(); return; }       // a desk without the news view
    if (d.stamp !== NW.stamp) { NW.stamp = d.stamp; load(); }
  });
  load();
  // minutes-to-tip and ages move even when nothing new lands
  NW.clock = NW.clock || setInterval(() => { if (location.hash.indexOf("#/news") === 0 && NW.data && NW.tab === "feed") draw(); }, 15000);
}
window.newsPage = newsPage;

function startFallback() {
  if (NW.fallback) return;
  NW.fallback = true;
  NW.timer = setInterval(() => { if (location.hash.indexOf("#/news") === 0) load(); else { clearInterval(NW.timer); NW.timer = null; } }, 5000);
}

async function load() {
  try {
    const r = await fetch("/api/news");
    if (r.status === 404) { $("#nw").innerHTML = `<div class="empty">this desk process predates the NEWS endpoint (/api/news): restart the desk to load it</div>`; return; }
    const d = await r.json();
    if (!d.ready) { $("#nw").innerHTML = `<div class="empty">${esc(d.error || "no news yet: the feed daemon has not written")}</div>`; return; }
    NW.data = d; draw();
  } catch (e) { $("#nw").innerHTML = `<div class="empty">could not load news: ${esc(e)}</div>`; }
}

const ptTime = iso => new Date(iso).toLocaleTimeString("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit" });
const ptDay = iso => new Date(iso).toLocaleString("en-US", { timeZone: "America/Los_Angeles", weekday: "short", hour: "numeric", minute: "2-digit" });
function ago(iso) {
  const s = (Date.now() - new Date(iso)) / 1000;
  return s < 60 ? `${Math.max(0, Math.round(s))}s` : s < 3600 ? `${Math.round(s / 60)}m` : s < 86400 ? `${(s / 3600).toFixed(s < 36000 ? 1 : 0)}h` : `${Math.round(s / 86400)}d`;
}
function dur(s) {
  if (s === null || s === undefined) return "";
  const a = Math.abs(s);
  return a < 90 ? `${Math.round(s)}s` : a < 5400 ? `${Math.round(s / 60)}m` : `${(s / 3600).toFixed(1)}h`;
}
function tipTag(g) {
  if (!g) return "";
  if (g.state === "in") return `<b class="neg">LIVE</b> <span class="faint">${esc(g.detail || "")}</span>`;
  if (g.state === "post") return `<span class="faint">final</span>`;
  const m = (new Date(g.tip) - Date.now()) / 60000;
  const t = m < 0 ? "tip" : m < 120 ? `T-${Math.round(m)}m` : m < 2880 ? `T-${(m / 60).toFixed(1)}h` : ptDay(g.tip);
  return `<span class="${m < 90 ? "y" : "dim"}">${t}</span>`;
}
const gname = g => `${g.away}@${g.home}`;
function games() { const m = {}; for (const g of (NW.data && NW.data.slate) || []) m[g.event_id] = g; return m; }
function ucls(u) { return u >= 70 ? "nw-u3" : u >= 45 ? "nw-u2" : u >= 25 ? "nw-u1" : "nw-u0"; }

function draw() {
  const d = NW.data; if (!d) return;
  $("#nwgen").textContent = `updated ${ago(d.generated_at)} ago · ${d.items.length} stories · ${d.players_indexed} players indexed`;
  if (NW.tab === "sources") { $("#nwbar").innerHTML = ""; return drawSources(); }
  drawBar(); drawFeed();
}

function filtered() {
  const gm = games();
  return NW.data.items.filter(v => {
    if (NW.game === "slate" && !(v.event_id && gm[v.event_id] && gm[v.event_id].state !== "post")) return false;
    if (NW.game !== "all" && NW.game !== "slate" && v.event_id !== NW.game) return false;
    if (NW.cat !== "all" && (NW.cat === "avail" ? !["starter_out", "starter_in", "injury_status", "rest", "minutes_restriction"].includes(v.category) : v.category !== NW.cat)) return false;
    return v.urgency >= NW.min;
  });
}

function drawBar() {
  const gm = games(), cnt = {};
  for (const v of NW.data.items) if (v.event_id) cnt[v.event_id] = (cnt[v.event_id] || 0) + 1;
  const live = (NW.data.slate || []).filter(g => g.state !== "post" || (Date.now() - new Date(g.tip)) < 4 * 3600e3);
  if (NW.game !== "all" && NW.game !== "slate" && !gm[NW.game]) NW.game = "all";
  const chip = (k, label, extra) => `<button class="btn s ${NW.game === k ? "on" : "ghost"}" data-g="${esc(k)}">${label}${extra || ""}</button>`;
  const opts = (cur, list) => list.map(([k, l]) => `<option value="${k}"${String(cur) === String(k) ? " selected" : ""}>${l}</option>`).join("");
  put($("#nwbar"), `<div class="nw-games">${chip("all", "all")}${chip("slate", "slate games")}${live.map(g =>
      chip(g.event_id, `${esc(gname(g))} `, `${tipTag(g)}${cnt[g.event_id] ? ` <span class="faint">${cnt[g.event_id]}</span>` : ""}`)).join("")}</div>
    <div class="nw-filt">type <select id="nwcat">${opts(NW.cat, [["all", "all"], ["avail", "availability"], ...Object.entries(CAT)])}</select>
    urgency ≥ <select id="nwmin">${opts(NW.min, [[0, "any"], [25, "25"], [45, "45"], [70, "70"]])}</select>
    order <select id="nwsort">${opts(NW.sort, [["urgent", "urgent first"], ["newest", "newest"]])}</select>
    <span class="faint">urgent first = urgency ≥ 60 in the last 3 h, newest first, then everything newest first</span></div>`);
  $$("#nwbar [data-g]").forEach(b => b.onclick = () => { NW.game = b.dataset.g; store.set("news_game", NW.game); draw(); });
  $("#nwcat").onchange = e => { NW.cat = e.target.value; store.set("news_cat", NW.cat); draw(); };
  $("#nwmin").onchange = e => { NW.min = Number(e.target.value); store.set("news_min", String(NW.min)); draw(); };
  $("#nwsort").onchange = e => { NW.sort = e.target.value; store.set("news_sort", NW.sort); draw(); };
}

function playersHtml(v) {
  return (v.players || []).map(p => `<span class="nw-p">${(window.rvPlayerLink || ((k, h) => h))(p.nba_id, esc(p.name))}${p.team ? ` <span class="faint">${(window.rvTeamLink || ((c, h) => h))(p.team, esc(p.team))}</span>` : ""}${
    p.mpg ? ` <span class="faint">${p.mpg}m</span>` : ""}${p.starter ? ` <span class="nw-st">S</span>` : ""}</span>`).join(" ");
}

function drawFeed() {
  const gm = games();
  let list = filtered();
  if (NW.sort === "newest") list = [...list].sort((a, b) => new Date(b.first_seen) - new Date(a.first_seen));
  const first = NW.seen.size === 0;
  const rows = list.slice(0, 300).map(v => {
    const g = gm[v.event_id], fresh = !first && !NW.seen.has(v.cid);
    const corr = v.corroborations || [];
    const lat = v.latency_s !== null && v.latency_s !== undefined && !(v.extra || {}).backfill
      ? `<span class="faint" title="first seen by the feed after the source's own timestamp">+${dur(v.latency_s)} after post</span>` : "";
    const cites = (v.extra || {}).cited ? ` <span class="faint">(cites ${esc(v.extra.cited)})</span>` : "";
    const open = NW.open.has(v.cid);
    return `<div class="nw-i${fresh ? " nw-new" : ""}" data-c="${esc(v.cid)}">
      <div class="nw-l"><b class="nw-u ${ucls(v.urgency)}">${v.urgency}</b><span class="faint" title="${esc(v.first_seen)}">${ago(v.first_seen)}</span></div>
      <div class="nw-b">
        <div class="nw-h"><span class="nw-cat nw-${esc(v.category)}">${CAT[v.category] || esc(v.category)}${v.status ? " · " + esc(v.status) : ""}</span>
          ${g ? `<span class="nw-g">${esc(gname(g))} ${tipTag(g)}</span>` : (v.teams || []).length ? `<span class="faint">${esc(v.teams.join(" "))}</span>` : ""}
          ${v.url ? `<a href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">${esc(v.headline)}</a>` : `<span>${esc(v.headline)}</span>`}</div>
        ${v.excerpt && v.excerpt !== v.headline ? `<div class="nw-x">${esc(v.excerpt)}</div>` : ""}
        <div class="nw-m">${playersHtml(v)} <span class="dim">${esc(SRC[v.source] || v.source)}</span> · ${esc(v.author || "")}
          <span class="nw-t${v.tier}">T${v.tier}</span> · ${ptTime(v.first_seen)} PT ${lat}${cites}
          ${corr.length ? ` · <a class="nw-more" data-o="${esc(v.cid)}">${open ? "▾" : "▸"} +${corr.length} corroboration${corr.length > 1 ? "s" : ""}</a>` : ""}</div>
        ${open ? `<div class="nw-corr">${corr.map(c => `<div><span class="faint">+${dur(c.lag_s)}</span> ${esc(SRC[c.source] || c.source)} · ${esc(c.author || "")} T${c.tier} ·
          ${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">${esc(c.headline || "")}</a>` : esc(c.headline || "")}</div>`).join("")}</div>` : ""}
      </div></div>`;
  }).join("");
  put($("#nw"), rows || `<div class="empty">nothing matches these filters yet</div>`);
  for (const v of list) NW.seen.add(v.cid);
  $$("#nw [data-o]").forEach(a => a.onclick = e => { e.preventDefault(); const c = a.dataset.o;
    NW.open.has(c) ? NW.open.delete(c) : NW.open.add(c); drawFeed(); });
}

function drawSources() {
  const d = NW.data, lat = d.latency || {};
  const rows = Object.entries(d.sources || {}).map(([id, h]) => {
    const l = lat[id] || {};
    const state = h.disabled ? `<span class="faint">${esc(h.disabled)}</span>`
      : h.last_error && (!h.last_ok || h.last_error_at > h.last_ok) ? `<span class="neg">${esc(h.last_error)}</span>`
      : h.last_ok ? `<span class="pos">ok</span> <span class="faint">${ago(h.last_ok)} ago</span>` : `<span class="faint">waiting</span>`;
    const extra = id === "bluesky" ? ` <span class="faint">${h.accounts || 0} accounts${Object.keys(h.account_errors || {}).length ? `, ${Object.keys(h.account_errors).length} failing` : ""}</span>`
      : id === "nba_injury_report" && h.last_report ? ` <a class="faint" href="${esc(h.last_report)}" target="_blank" rel="noopener noreferrer">last report</a>` : "";
    return `<tr><td class="l">${esc(SRC[id] || id)}</td><td>${h.cadence_s ? h.cadence_s + "s" : ""}</td><td>T${h.tier ?? ""}</td>
      <td>${h.polls ?? ""}</td><td>${h.items ?? ""}</td><td>${h.errors ?? ""}</td>
      <td>${l.median_latency_s !== null && l.median_latency_s !== undefined ? dur(l.median_latency_s) : "--"} <span class="faint">(n ${l.n || 0})</span></td>
      <td>${l.first_share !== null && l.first_share !== undefined ? Math.round(l.first_share * 100) + "%" : "--"} <span class="faint">of ${l.shared_clusters || 0}</span></td>
      <td>${l.median_lag_when_late_s ? dur(l.median_lag_when_late_s) : "--"}</td><td class="l">${state}${extra}</td></tr>`;
  }).join("");
  const reps = (d.reporters || []).map(r => `<tr><td class="l">${esc(r.name)}</td><td class="l faint">${esc(r.platform)} ${esc(r.handle)}</td>
    <td>T${r.tier}</td><td class="l">${esc((r.teams || []).join(" "))}</td><td class="l faint">${esc(r.kind || "")}</td><td>${r.enabled === false ? "off" : "on"}</td></tr>`).join("");
  put($("#nw"), `<table class="nw-tab"><tr><th class="l">source</th><th>every</th><th>tier</th><th>polls</th><th>items</th><th>errors</th>
      <th>median post→seen</th><th>first in shared</th><th>lag when late</th><th class="l">state</th></tr>${rows}</table>
    <p class="faint nw-foot">post→seen = when the feed first saw an item minus the source's own timestamp (post createdAt, report slot, ESPN update time); backfilled items from a source's first poll are excluded. first in shared = how often this source was first among stories more than one source carried. Counters reset when the daemon restarts.</p>
    <h3 class="nw-h3">Reporter list <span class="faint">(edit research/nba_news/sources.json, or ~/MomentoArchive/news/sources.json for a hot reload)</span></h3>
    <table class="nw-tab"><tr><th class="l">name</th><th class="l">account</th><th>tier</th><th class="l">teams</th><th class="l">kind</th><th>on</th></tr>${reps}</table>`);
}
})();
