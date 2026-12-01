import { Game, Session, bisectRight } from './engine.js';
import { TimeChart, drawStrike, drawTotals, drawEquity, fmtT } from './charts.js';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const f1 = (x, n = 1) => (x === null || x === undefined || Number.isNaN(x) ? '–' : Number(x).toFixed(n));
const money = (x) => (x === null || x === undefined ? '–' : (x < -0.004 ? '−$' : '$') + Math.abs(x).toFixed(2));
const cls = (x) => (x > 0.005 ? 'pos' : x < -0.005 ? 'neg' : '');
const store = { get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } } };

const A = { idx: null, stats: null, g: null, s: null, sel: 3, qty: +(store.get('rp-qty') || 100), vmode: 'full', slowAt: 0, lastFills: 0, drag: null, lastDom: '', hist: [] };
let SCROLLDOM = true;
A.market = 'total'; A.c2 = 'total'; A.qaUi = 0;

// ---------------------------------------------------------------- data
async function getJSON(url) { const r = await fetch(url); if (!r.ok) throw new Error(url + ' ' + r.status); return r.json(); }
async function getPack(file) {
  const r = await fetch(file); if (!r.ok) throw new Error(file + ' ' + r.status);
  if (file.endsWith('.gz') && typeof DecompressionStream !== 'undefined') { const ds = r.body.pipeThrough(new DecompressionStream('gzip')); return JSON.parse(await new Response(ds).text()); }
  return JSON.parse(await r.text());
}
function toast(msg, kind = '') { const d = document.createElement('div'); d.className = 'toast ' + kind; d.textContent = msg; $('toasts').appendChild(d); setTimeout(() => d.remove(), 3600); }

// ---------------------------------------------------------------- theme / help
(function () {
  const t = store.get('rp-theme') || 'dark'; document.documentElement.dataset.theme = t;
  const sync = () => document.querySelectorAll('#theme button').forEach((b) => b.classList.toggle('on', b.dataset.v === document.documentElement.dataset.theme));
  document.querySelectorAll('#theme button').forEach((b) => (b.onclick = () => { document.documentElement.dataset.theme = b.dataset.v; store.set('rp-theme', b.dataset.v); sync(); A.slowAt = 0; }));
  sync();
})();
$('helpbtn').onclick = () => ($('help').style.display = 'flex'); $('hclose').onclick = () => { $('help').style.display = 'none'; store.set('rp-help', '1'); };

// ---------------------------------------------------------------- picker
function featured() { return A.idx.games.filter((g) => g.pin && g.pin.n_live > 500 && g.fidelity === 'prints' && g.gap_half !== null && g.final_total).sort((a, b) => b.gap_half - a.gap_half).slice(0, 6); }
function card(g) {
  const pin = g.pin && g.pin.matched ? (g.pin.n_live > 50 ? '<span class="tag ok">PINNACLE LIVE</span>' : '<span class="tag warn">PINNACLE PREGAME</span>') : '<span class="tag">no Pinnacle</span>';
  return `<div class="card" data-id="${g.id}"><b>${esc(g.label)}</b><div class="note">${g.date} · final ${g.final_total ?? '–'}</div><div style="margin:6px 0"><span class="big">${g.gap_half === null ? '–' : (g.gap_half * 100).toFixed(0) + '%'}</span> <span class="note">gap at the half</span></div>${g.fidelity === 'prints' ? '<span class="tag ok">PRINT FILLS</span>' : '<span class="tag warn">QUOTE-CROSS</span>'}${pin}</div>`;
}
function renderPicker() {
  const q = $('q').value.toLowerCase(), src = document.querySelector('#fsrc .on').dataset.v, pl = $('fpin').checked, gp = $('fgap').checked;
  const L = A.idx.games.filter((g) => (src === 'all' || g.source === src) && (!pl || (g.pin && g.pin.n_live > 50)) && (!gp || (g.gap_half !== null && g.gap_half >= 0.3)) && (!q || (g.label + g.date + (g.pin?.home || '') + (g.pin?.away || '')).toLowerCase().includes(q)));
  $('gcount').textContent = L.length + ' games'; $('featt').textContent = q || pl || gp || src !== 'all' ? '' : 'Featured: live Pinnacle + prints, biggest halftime gaps';
  const F = q || pl || gp || src !== 'all' ? [] : featured();
  $('cards').innerHTML = F.map(card).join('') + L.slice(0, 240).filter((g) => !F.includes(g)).map(card).join('');
  document.querySelectorAll('#cards .card').forEach((c) => (c.onclick = () => { $('overlay').style.display = 'none'; openGame(c.dataset.id); }));
}
$('pickbtn').onclick = () => { $('overlay').style.display = 'flex'; renderPicker(); }; $('pclose').onclick = () => ($('overlay').style.display = 'none');
['q', 'fpin', 'fgap'].forEach((i) => ($(i).oninput = renderPicker)); document.querySelectorAll('#fsrc button').forEach((b) => (b.onclick = () => { document.querySelectorAll('#fsrc button').forEach((x) => x.classList.toggle('on', x === b)); renderPicker(); }));

// ---------------------------------------------------------------- open a game
async function openGame(id) {
  const row = A.idx.games.find((g) => g.id === id); if (!row) return toast('unknown game', 'bad');
  $('title').textContent = 'Loading ' + row.label + ' …';
  try { const p = await getPack(row.file); A.g = new Game(p, A.stats); } catch (e) { $('title').textContent = 'Could not load: ' + e.message; return; }
  A.s = new Session(A.g); A.s.qa = A.qaUi; A.market = 'total'; syncTabs(); A.lastFills = 0; A.sel = defaultStrike(); A.vmode = 'full'; document.querySelectorAll('#vmode button').forEach((b) => b.classList.toggle('on', b.dataset.v === 'full'));
  store.set('rp-game', id); history.replaceState(null, '', '#game=' + encodeURIComponent(id)); SCROLLDOM = true;
  const g = A.g; $('title').textContent = g.title + '  ·  ' + g.p.date;
  $('tags').innerHTML = (g.hasPrints ? '<span class="tag ok">PRINT FILLS</span>' : '<span class="tag warn">QUOTE-CROSS FILLS · LOW FIDELITY</span>') + '<span class="tag warn">L1 ONLY</span>' + (g.pin ? (g.p.pin.meta.n_live > 50 ? '<span class="tag ok">PINNACLE LIVE</span>' : '<span class="tag warn">PINNACLE PREGAME ONLY</span>') : '<span class="tag red">NO PINNACLE</span>') + (g.p.holdout ? '<span class="tag">FORWARD DATE · rehearsal only</span>' : '');
  $('lat').textContent = A.s.lat.toFixed(1); g.series();
  $('assume').innerHTML = `<h4><span>Assumptions</span></h4><div class="note"><b>Resting orders</b> fill from archived ${g.hasPrints ? '<b>prints</b>: conservative = strictly through your price, optimistic = at-or-through; each print used once; queue position unknown.' : '<b>quote crosses</b> (no prints in this source): conservative = archived NO ask strictly through your bid, optimistic = at-or-through, sized by the displayed size; expect few fills.'}<br><b>Latency</b> ${A.s.lat.toFixed(1)} s each way, post-only checked at entry and arrival, cancel race (cons bound still fills 1 s after an effective cancel). <b>Takers</b> at the visible L1 at arrival; ${g.sizesKnown ? 'size capped at the displayed size.' : 'conservative = what prints support in 5 s, optimistic = full size.'} No depth beyond L1 exists in the archive. <b>Fees</b> maker 0.0175·p(1−p), taker 0.07·p(1−p), per fill, rounded up to the cent. P&amp;L marks long NO at the NO bid (nothing bid = 0), before exit fees. Source: ${esc(g.p.note)}${g.p.n_block ? ` (${g.p.n_block} block trades excluded)` : ''}.${g.plays.length ? '' : ' No play-by-play here: PPA/xPA and timeouts unavailable.'}</div>`;
renderTimelineMarks(); setView(); A.slowAt = 0;
  if (!store.get('rp-help')) { $('help').style.display = 'flex'; }
}
function defaultStrike() { const t = A.g.half ?? 0; let best = A.g.markets[A.market][0] ?? 0, bd = 1e9; for (const s of A.g.markets[A.market]) { const [nb, na] = A.g.l1(s, t); if (nb === null || na === null) continue; const d = Math.abs((nb + na) / 2 - 50); if (d < bd) { bd = d; best = s; } } return best; }
function renderTimelineMarks() { const g = A.g, span = g.final + 30 - g.t0; document.querySelectorAll('#timeline i').forEach((e) => e.remove()); for (const m of g.marks.filter((m) => m.kind !== 'score')) { const i = document.createElement('i'); i.className = m.kind; i.title = m.label; i.style.left = ((m.t - g.t0) / span * 100) + '%'; $('timeline').appendChild(i); } }

// ---------------------------------------------------------------- charts + interaction
const C1 = new TimeChart($('ch1')), C2 = new TimeChart($('ch2'), { padT: 6 }), C3 = new TimeChart($('ch3'), { padT: 6 });
function setView() {
  if (!A.g) return; const g = A.g, now = A.s.t;
  const v = A.vmode === 'full' ? [g.t0 + 120, g.final + 30] : [now - (A.vmode === '15' ? 900 : 300), now + (A.vmode === '15' ? 150 : 60)];
  for (const c of [C1, C2, C3]) c.setView(v[0], v[1]);
}
function seekTo(t) { A.s.seek(t); A.slowAt = 0; }
function chartPointer(ch, ev) { const r = ch.cv.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top }; }
for (const [ch, id] of [[C1, 'ch1'], [C2, 'ch2'], [C3, 'ch3']]) {
  const cv = $(id);
  cv.addEventListener('pointerdown', (ev) => {
    if (!A.g) return; const { x, y } = chartPointer(ch, ev); cv.setPointerCapture(ev.pointerId);
    if (ch === C1 && ch.orderHit) { const h = ch.orderHit.find((o) => Math.abs(o.y - y) < 7); if (h) { A.drag = { ...h, px: Math.round(ch.vAt(y)) }; return; } }
    A.drag = { scrub: true }; seekTo(ch.tAt(x)); A.s.clock.pause();
  });
  cv.addEventListener('pointermove', (ev) => { if (!A.drag) { if (ch === C1 && ch.orderHit) { const { y } = chartPointer(ch, ev); cv.style.cursor = ch.orderHit.some((o) => Math.abs(o.y - y) < 7) ? 'ns-resize' : 'crosshair'; } return; } const { x, y } = chartPointer(ch, ev); if (A.drag.scrub) seekTo(ch.tAt(x)); else A.drag.px = Math.max(1, Math.min(99, Math.round(ch.vAt(y)))); });
  cv.addEventListener('pointerup', () => { const d = A.drag; A.drag = null; if (d && !d.scrub) reprice(d); });
}
function reprice(d) {
  const s = A.s, o = s.orders().find((x) => x.oid === d.oid); if (!o || o.px === d.px) return;
  const r = s.act({ kind: 'cancel', oid: d.oid }); const r2 = s.act({ kind: 'place', s: o.s, side: o.side, px: d.px, qty: o.qty });
  toast(r2.ok ? `re-priced ${o.side} ${o.px} → ${d.px} (cancel + new order, ${s.lat}s latency)` : 'rejected: ' + r2.reason, r2.ok ? '' : 'bad'); A.slowAt = 0;
}
// timeline scrub
{ const tl = $('timeline'); let down = false; const at = (ev) => { const r = tl.getBoundingClientRect(); const f = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)); return A.g.t0 + f * (A.g.final + 30 - A.g.t0); };
  tl.addEventListener('pointerdown', (ev) => { if (!A.g) return; down = true; tl.setPointerCapture(ev.pointerId); A.s.clock.pause(); seekTo(at(ev)); }); tl.addEventListener('pointermove', (ev) => { if (down) seekTo(at(ev)); }); tl.addEventListener('pointerup', () => (down = false)); }
document.querySelectorAll('#vmode button').forEach((b) => (b.onclick = () => { A.vmode = b.dataset.v; document.querySelectorAll('#vmode button').forEach((x) => x.classList.toggle('on', x === b)); }));

function syncTabs() {
  document.querySelectorAll('#mtabs button').forEach((b) => { const has = A.g.markets[b.dataset.m].length > 0; b.style.display = has ? '' : 'none'; b.classList.toggle('on', b.dataset.m === A.market); });
  $('spreadbox').style.display = A.g.markets.spread.length ? '' : 'none'; $('machbox').style.display = A.g.machine ? '' : 'none';
  $('c2leg').innerHTML = A.c2 === 'total' ? '<span><i style="background:var(--t)"></i>Kalshi implied (50%)</span><span><i style="background:var(--bl)"></i>Pinnacle</span><span><i style="background:var(--y)"></i>observed pace ×40</span>' + (A.g.machine ? '<span><i style="background:var(--g)"></i>StrykeMachine</span>' : '') : '<span><i style="background:var(--t)"></i>Kalshi implied home margin</span><span><i style="background:var(--bl)"></i>Pinnacle</span>' + (A.g.machine ? '<span><i style="background:var(--g)"></i>StrykeMachine</span>' : '');
  document.querySelectorAll('#c2mode button').forEach((b) => b.classList.toggle('on', b.dataset.v === A.c2));
}
document.querySelectorAll('#mtabs button').forEach((b) => (b.onclick = () => { A.market = b.dataset.m; A.sel = defaultStrike(); A.lastDom = ''; syncTabs(); A.slowAt = 0; }));
document.querySelectorAll('#c2mode button').forEach((b) => (b.onclick = () => { A.c2 = b.dataset.v; syncTabs(); }));
document.querySelectorAll('#qa button').forEach((b) => (b.onclick = () => { A.qaUi = +b.dataset.v; if (A.s) A.s.qa = A.qaUi; document.querySelectorAll('#qa button').forEach((x) => x.classList.toggle('on', x === b)); }));
// ---------------------------------------------------------------- transport
$('speed').innerHTML = [1, 2, 5, 10, 30].map((s) => `<button data-s="${s}" class="${s === 1 ? 'on' : ''}">${s}x</button>`).join('');
document.querySelectorAll('#speed button').forEach((b) => (b.onclick = () => { A.s.clock.setSpeed(+b.dataset.s); A.slowAt = 0; }));
$('b-play').onclick = () => { if (!A.s) return; if (A.s.clock.playing) A.s.clock.pause(); else { if (A.s.over) A.s.seek(A.g.marks[0].t - 120); A.s.clock.play(); } A.slowAt = 0; };
$('b-start').onclick = () => { A.s?.reset(); A.slowAt = 0; };
document.querySelectorAll('[data-step]').forEach((b) => (b.onclick = () => { A.s.clock.pause(); seekTo(A.s.t + +b.dataset.step); }));
document.querySelectorAll('[data-j]').forEach((b) => (b.onclick = () => { const m = A.s.jump(b.dataset.j, 1); if (!m) toast('no later ' + b.dataset.j, 'warn'); A.slowAt = 0; }));
$('qchips').innerHTML = [50, 100, 250, 500, 1000].map((q) => `<button class="btn sm" data-q="${q}">${q}</button>`).join('') + '<input type="number" id="qty" min="1" step="1">';
$('qty').value = A.qty; $('qty').oninput = () => { A.qty = Math.max(1, +$('qty').value || 1); store.set('rp-qty', A.qty); };
document.querySelectorAll('[data-q]').forEach((b) => (b.onclick = () => { A.qty = +b.dataset.q; $('qty').value = A.qty; store.set('rp-qty', A.qty); }));

// ---------------------------------------------------------------- trading helpers
function l1() { return A.g.l1(A.sel, A.s.t); }
function doPlace(side, px) {
  const [nb, na] = l1(); let r;
  if (side === 'bid' && na !== null && px >= na) { r = A.s.act({ kind: 'take', s: A.sel, side: 'buy', qty: A.qty, limit: px }); if (r.ok) toast(`TAKE buy ${A.qty} NO up to ${px}¢ sent (taker fee)`, 'warn'); }
  else if (side === 'offer' && nb !== null && px <= nb) { r = A.s.act({ kind: 'take', s: A.sel, side: 'sell', qty: A.qty, limit: px }); if (r.ok) toast(`TAKE sell ${A.qty} NO down to ${px}¢ sent (taker fee)`, 'warn'); }
  else { r = A.s.act({ kind: 'place', s: A.sel, side, px, qty: A.qty }); if (r.ok) toast(`${side.toUpperCase()} ${A.qty} @ ${px}¢ sent (post-only)`); }
  if (!r.ok) toast('rejected: ' + r.reason, 'bad'); A.slowAt = 0; return r;
}
function cancelAt(side, px) { const open = A.s.openOrders(A.sel).filter((o) => o.side === side && o.px === px); for (const o of open) A.s.act({ kind: 'cancel', oid: o.oid }); if (open.length) toast(`cancel sent for ${open.length} order(s) @ ${px}¢`); A.slowAt = 0; }
$('a-bid').onclick = () => { const [nb] = l1(); if (nb !== null) doPlace('bid', Math.round(nb)); else toast('no NO bid to join', 'warn'); };
$('a-off').onclick = () => { const [, na] = l1(); if (na !== null) doPlace('offer', Math.round(na)); else toast('no NO ask to join', 'warn'); };
$('a-both').onclick = () => { $('a-bid').onclick(); $('a-off').onclick(); };
$('a-tb').onclick = () => { const [, na] = l1(); if (na !== null) doPlace('bid', Math.round(na)); };
$('a-ts').onclick = () => { const [nb] = l1(); if (nb !== null) doPlace('offer', Math.round(nb)); };
$('a-x').onclick = () => { const n = A.s.cancelAll(); toast(n ? `cancel sent for ${n} order(s)` : 'no open orders', n ? '' : 'warn'); A.slowAt = 0; };
$('a-flat').onclick = () => { const p = A.s.eng.opt.pos.get(A.sel); if (!p || Math.abs(p[0]) < 0.01) return toast('flat on this strike', 'warn'); const [nb, na] = l1(); const long = p[0] > 0; const r = A.s.act({ kind: 'take', s: A.sel, side: long ? 'sell' : 'buy', qty: Math.abs(p[0]), limit: long ? 1 : 99 }); toast(r.ok ? `flatten ${Math.abs(p[0])} sent (taker)` : r.reason, r.ok ? 'warn' : 'bad'); A.slowAt = 0; };
document.addEventListener('keydown', (e) => {
  if (!A.g || e.target.tagName === 'INPUT') return;
  if (e.code === 'Space') { e.preventDefault(); $('b-play').onclick(); } else if (e.key === 'ArrowRight') { A.s.clock.pause(); seekTo(A.s.t + (e.shiftKey ? 30 : 5)); } else if (e.key === 'ArrowLeft') { A.s.clock.pause(); seekTo(A.s.t - (e.shiftKey ? 30 : 5)); }
  else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); const vis = visibleStrikes(); const i = vis.indexOf(A.sel); const j = Math.min(vis.length - 1, Math.max(0, i + (e.key === 'ArrowDown' ? 1 : -1))); if (vis[j] !== undefined) { A.sel = vis[j]; SCROLLDOM = true; A.slowAt = 0; } }
  else if ('12345'.includes(e.key) && e.key.length === 1) { A.s.clock.setSpeed([1, 2, 5, 10, 30][+e.key - 1]); } else if (e.key === 'b' || e.key === 'B') $('a-bid').onclick(); else if (e.key === 'o' || e.key === 'O') $('a-off').onclick(); else if (e.key === 'x' || e.key === 'X') $('a-x').onclick();
});

// ---------------------------------------------------------------- slow render (DOM)
function visibleStrikes() {
  const t = A.s.t, all = $('all').checked, out = [];
  for (const s of A.g.markets[A.market]) { const [nb, na] = A.g.l1(s, t), age = A.g.l1Age(s, t); if (age === null) continue; const mid = nb !== null && na !== null ? (nb + na) / 2 : null; if (all || (mid !== null && mid > 3 && mid < 97 && age < 300) || s === A.sel) out.push(s); }
  return out;
}
let PINROW = null;
function fairNo(s) { if (!PINROW) return null; const [po] = A.g.pinFairYes(s, PINROW.i); return po === null ? null : 100 * (1 - po); }
function renderSlow() {
  PINROW = A.g.pinRow(A.s.t);
  const g = A.g, S = A.s, t = S.t, st = g.stateAt(t), pc = g.paceAt(t), I = pc.implied, ml = g.mlAt(t);
  const hm = ml.home, kalMl = hm && hm.yb !== null && hm.ya !== null ? (hm.yb + hm.ya) / 2 : null, pv = g.pinView(t, I, kalMl);
  S.settleIfOver(); const sc = S.scorecard();
  // clock readout + buttons
  $('b-play').textContent = S.clock.playing ? 'Pause' : S.over ? 'Replay' : 'Play'; $('b-play').className = 'btn ' + (S.clock.playing ? 'stop' : 'go'); $('b-play').style.minWidth = '78px';
  document.querySelectorAll('#speed button').forEach((x) => x.classList.toggle('on', +x.dataset.s === S.clock.speed));
  const wall = new Date((g.tip + t) * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  $('clockro').innerHTML = `${fmtT(t)} from tip<small>${wall} · receipt time${S.over ? ' · GAME OVER' : ''}${S.notice ? ' · ' + esc(S.notice) : ''}</small>`;
  // score
  const ps = st ? (st.period <= 2 ? (st.period === 1 ? '1H' : '2H') : 'OT' + (st.period - 2)) : 'PRE';
  $('score').innerHTML = st ? `<span class="tm">${esc(g.p.away || 'AWAY')}</span><span class="n">${st.away}</span><span class="tm">–</span><span class="n">${st.home}</span><span class="tm">${esc(g.p.home || 'HOME')}</span><span style="margin-left:auto;font-weight:800;font-size:14px">${ps} ${Math.floor(st.clockS / 60)}:${String(Math.floor(st.clockS % 60)).padStart(2, '0')}</span>` : '<span class="tm">pre-tip</span>';
  $('gstate').textContent = st ? `ESPN state first seen ${f1(st.age, 0)} s ago (receipt time; ESPN lags the court)` : '';
  $('pace').innerHTML = [['Market-implied total (50%)', I === null ? '–' : f1(I, 1), pc.nStrikes + ' fresh strikes'], ['Gap = implied ÷ observed pace − 1', pc.gap === undefined ? '–' : (pc.gap * 100).toFixed(1) + '%', '= I/S − 2 at the half'],
    ['Observed pace', f1(pc.obsPace40, 1), 'pts per 40'], ['Market-implied pace', f1(pc.implPace40, 1), 'pts per 40 (final = I)'], ['PPA / xPA', pc.ppa === undefined ? '–' : f1(pc.ppa, 2) + ' / ' + f1(pc.xpa, 2), pc.shots ? `${pc.shots.fga} FGA · ${pc.shots.tpa} 3PA · ${pc.shots.fta} FTA` : 'no play-by-play'],
    ['Shooting luck', pc.luck === undefined ? '–' : (pc.luck > 0 ? '+' : '') + f1(pc.luck, 1), 'pts vs league-avg finishing']].map(([l, v, s]) => `<div><div class="l">${l}</div><div class="v">${v}</div><div class="note">${s}</div></div>`).join('');
  $('pacenote').textContent = pc.note || '';
  // pinnacle
  if (!pv.covered) $('pin').innerHTML = `<div class="note neg">${esc(pv.note)}</div>`;
  else if (pv.live === false && pv.note) $('pin').innerHTML = `<div class="note">${esc(pv.note)}</div>`;
  else $('pin').innerHTML = `<div class="kv"><div><div class="l">Pinnacle total (50%)</div><div class="v">${f1(pv.totalLine, 1)}</div></div><div><div class="l">Kalshi implied − Pinnacle</div><div class="v ${pv.gapPts === undefined ? '' : pv.gapPts > 0 ? 'pos' : 'neg'}">${pv.gapPts === undefined ? '–' : (pv.gapPts > 0 ? '+' : '') + f1(pv.gapPts, 2)}<small>pts</small></div></div>
    <div><div class="l">Pinnacle home win</div><div class="v">${pv.mlHome === null ? '–' : f1(pv.mlHome, 1) + '%'}</div></div><div><div class="l">Kalshi home mid − Pinnacle</div><div class="v">${pv.mlGapPp === undefined ? '–' : (pv.mlGapPp > 0 ? '+' : '') + f1(pv.mlGapPp, 1)}<small>pp</small></div></div>
    <div><div class="l">Home margin (50%)</div><div class="v">${pv.homeMargin === null || pv.homeMargin === undefined ? '–' : f1(pv.homeMargin, 1)}</div></div><div><div class="l">Row age</div><div class="v ${pv.stale ? 'amber' : ''}">${f1(pv.age, 0)}<small>s${pv.suspended ? ' · SUSPENDED' : ''}</small></div></div></div>${pv.note ? `<div class="note amber" style="margin-top:6px">${esc(pv.note)}</div>` : ''}<div class="note" style="margin-top:6px">${esc((g.p.pin.meta.away || '') + ' at ' + (g.p.pin.meta.home || ''))}: matched on names + start time; receipt-time aligned to Kalshi.</div>`;
  // strikes table
  const vis = visibleStrikes(); let nearest = null, nd = 1e9;
  for (const s of vis) { const [nb, na] = g.l1(s, t); if (nb === null || na === null) continue; const d = Math.abs((nb + na) / 2 - 50); if (d < nd) { nd = d; nearest = s; } }
  const tot = pv.tot || {};
  $('strikes').innerHTML = '<tr><th>Strike</th><th>NO bid</th><th>NO ask</th><th>Pin</th><th>Gap</th><th>Pos</th></tr>' + vis.map((s) => {
    const [nb, na, nbs, nas] = g.l1(s, t), age = g.l1Age(s, t), mid = nb !== null && na !== null ? (nb + na) / 2 : null; const fair = fairNo(s);
    const pos = S.eng.opt.pos.get(s)?.[0] || 0, posC = S.eng.cons.pos.get(s)?.[0] || 0, oo = S.openOrders(s).length;
    return `<tr class="srow ${A.sel === s ? 'sel' : ''} ${nearest === s ? 'mkt' : ''} ${age > 60 ? 'stale' : ''}" data-s="${s}"><td>${g.short(s)}</td><td>${f1(nb, 0)}${nbs !== null ? ` <span class="mut">${nbs | 0}</span>` : ''}</td><td>${f1(na, 0)}${nas !== null ? ` <span class="mut">${nas | 0}</span>` : ''}</td><td class="mut">${fair === null ? '–' : f1(fair, 0)}</td><td class="${fair === null || mid === null ? '' : mid - fair > 0 ? 'pos' : 'neg'}">${fair === null || mid === null ? '–' : (mid - fair > 0 ? '+' : '') + f1(mid - fair, 1)}</td><td>${pos || posC || oo ? `${Math.round(posC)}/${Math.round(pos)}${oo ? ' ●' + oo : ''}` : '<span class="mut">·</span>'}</td></tr>`;
  }).join('');
  document.querySelectorAll('#strikes tr.srow').forEach((tr) => (tr.onclick = () => { A.sel = +tr.dataset.s; SCROLLDOM = true; A.slowAt = 0; }));
  renderDom(t, pv, tot); $('ch1t').textContent = g.label(A.sel) + ' · NO side';
  if (g.markets.spread.length) { const sc2 = g.spreadCalcs(t), d = (x, n = 1) => (x === null || x === undefined ? '–' : f1(x, n)), gp = (a, b) => (a === null || a === undefined || b === null || b === undefined ? '–' : (a - b > 0 ? '+' : '') + f1(a - b, 2));
    $('spnote').textContent = sc2.violations ? `${sc2.violations} ladder step(s) not monotone` : '';
    $('spreadcalc').innerHTML = `<div class="kv"><div><div class="l">Implied home margin (50%)</div><div class="v">${d(sc2.M)}</div><div class="note">${sc2.nSpread} fresh spread strikes</div></div><div><div class="l">Pinnacle home margin</div><div class="v">${d(sc2.pinM)}</div><div class="note">gap ${gp(sc2.M, sc2.pinM)} pts</div></div>
      <div><div class="l">Implied ${esc(g.p.home || 'home')} total</div><div class="v">${d(sc2.homeTT)}</div><div class="note">(T + M)/2 · Pinnacle ${d(sc2.pinHomeTT)}</div></div><div><div class="l">Implied ${esc(g.p.away || 'away')} total</div><div class="v">${d(sc2.awayTT)}</div><div class="note">(T − M)/2 · Pinnacle ${d(sc2.pinAwayTT)}</div></div>
      <div><div class="l">P(home) from spread ladder</div><div class="v">${sc2.pHomeFromSpread === null ? '–' : f1(sc2.pHomeFromSpread * 100, 1) + '%'}</div></div><div><div class="l">Moneyline mid − spread-implied</div><div class="v">${sc2.mlHomeMid === undefined || sc2.pHomeFromSpread === null ? '–' : f1((sc2.mlHomeMid - sc2.pHomeFromSpread) * 100, 1)}<small>pp</small></div></div></div><div class="note" style="margin-top:6px">Implied margin / team totals from Kalshi mids (L1). Cross-market gaps are NOT executable: books are top-of-book only and fills are simulated.</div>`; }
  if (g.machine) { const mc = g.machineAt(t); $('mach').innerHTML = mc ? `<div class="kv"><div><div class="l">Forecast total</div><div class="v">${f1(mc.total, 1)}<small>±${f1(mc.totalSd, 1)}</small></div><div class="note">vs Kalshi ${f1(I, 1)} · Pinnacle ${f1(pv.totalLine, 1)}</div></div><div><div class="l">Forecast margin</div><div class="v">${f1(mc.margin, 1)}</div></div><div><div class="l">P(home win)</div><div class="v">${mc.pHome === null ? '–' : f1(mc.pHome * 100, 1) + '%'}</div><div class="note">Kalshi ${f1(kalMl, 1)}¢</div></div><div><div class="l">Model / age</div><div class="v" style="font-size:13px">${esc(mc.version)}</div><div class="note">${f1(mc.age, 0)} s</div></div></div>` : '<div class="note">no forecast yet at this time</div>'; }
  // ml
  $('ml').innerHTML = Object.keys(ml).length ? ['away', 'home'].map((k) => (ml[k] ? `<div class="row2"><span>${k.toUpperCase()} YES bid / ask</span><b>${f1(ml[k].yb, 0)} / ${f1(ml[k].ya, 0)}¢</b></div>` : '')).join('') + `<div class="note">Kalshi home mid ${f1(kalMl, 1)}¢ vs Pinnacle ${pv.mlHome === null || pv.mlHome === undefined ? '–' : f1(pv.mlHome, 1) + '%'}.</div>` : '<div class="note">No moneyline in this source.</div>';
  // events
  const n = bisectRight(g.playT, t), evs = []; for (let i = n - 1; i >= 0 && evs.length < 30; i--) { const p = g.plays[i]; if (p.sc || p.to || /End Period|End Game|Technical/i.test(p.type)) evs.push(p); }
  $('events').innerHTML = evs.map((e) => `<div class="ev"><span class="c">${e.per}H ${esc(e.clock)}</span><span>${e.sc ? `<b>${e.a ?? ''}–${e.h ?? ''}</b> ` : ''}${esc(e.text || e.type)}</span></div>`).join('') || '<div class="note">' + (g.plays.length ? 'no events yet' : 'no play-by-play in this source') + '</div>';
  // ticket + orders
  $('tkn').textContent = `${g.short(A.sel)} · ${A.qty} contracts`;
  $('orders').innerHTML = S.orders().length ? '<table><tr><th>#</th><th>Strike</th><th>Side</th><th>Px</th><th>Qty</th><th>Cons</th><th>Opt</th><th></th></tr>' + S.orders().slice(-12).map((o) => { const open = ['pending', 'resting', 'cancelling'].some((x) => o.cons.status === x || o.opt.status === x); return `<tr><td>${o.oid}</td><td>${g.short(o.s)}</td><td>${o.side}</td><td>${o.px}</td><td>${o.qty}</td><td>${o.cons.status} ${o.cons.filled || ''}</td><td>${o.opt.status} ${o.opt.filled || ''}</td><td>${open ? `<button class="btn sm" data-c="${o.oid}">✕</button>` : ''}</td></tr>`; }).join('') + '</table>' : '<div class="note">no orders yet</div>';
  document.querySelectorAll('[data-c]').forEach((b) => (b.onclick = () => { S.act({ kind: 'cancel', oid: +b.dataset.c }); A.slowAt = 0; }));
  // pnl
  const box = (k, nm) => { const x = S.eng[k].summary(t), inv = Object.entries(x.inventory).map(([s, v]) => `${g.short(s)}: ${v.q > 0 ? '+' : ''}${v.q} @ ${v.avgC}¢`).join(' · ') || 'flat';
    return `<div class="box"><h5>${nm}</h5><div class="row2"><span>Inventory (NO)</span><b style="text-align:right">${inv}</b></div><div class="row2"><span>Realized (gross)</span><b class="${cls(x.realized)}">${money(x.realized)}</b></div><div class="row2"><span>Unrealized (mark-to-bid)</span><b class="${cls(x.unrealized)}">${money(x.unrealized)}</b></div><div class="row2"><span>Fees</span><b>${money(-x.fees)}</b></div><div class="row2"><span><b>Total</b></span><b class="${cls(x.total)}">${money(x.total)}</b></div><div class="row2"><span>Max drawdown</span><b>${money(-x.maxDd)}</b></div><div class="row2"><span>Underwater</span><b>${f1(x.underwaterS / 60, 1)} min</b></div><div class="row2"><span>Fills</span><b>${x.nFills}</b></div>${x.takerShort > 0 ? `<div class="note">taker size not supported: ${x.takerShort}</div>` : ''}</div>`; };
  $('pnl').innerHTML = box('cons', 'CONSERVATIVE') + box('opt', 'OPTIMISTIC'); $('pnlnote').textContent = 'Equity sampled every 2 s of replay time. The bounds bracket the assumption, not the truth: queue position and hidden depth are unknown.';
  const fl = [...S.eng.opt.fills.map((f) => ({ ...f, b: 'opt' })), ...S.eng.cons.fills.map((f) => ({ ...f, b: 'cons' }))].sort((a, b) => b.t - a.t).slice(0, 40);
  $('fills').innerHTML = fl.length ? '<table><tr><th>t</th><th>Bound</th><th>Strike</th><th>Kind</th><th>Px</th><th>Qty</th><th>Fee</th></tr>' + fl.map((f) => `<tr><td>${fmtT(f.t)}</td><td>${f.b}</td><td>${g.short(f.s)}</td><td>${f.kind}</td><td>${f.px}¢</td><td>${f.qty}</td><td>${money(f.fee)}</td></tr>`).join('') + `</table><div class="note">ASSUMED fills (${g.hasPrints ? 'print-based' : 'quote-cross'}), not real fills.</div>` : '<div class="note">no simulated fills yet</div>';
  if (sc) { $('scbox').style.display = ''; const r = (k) => sc[k]; $('sc').innerHTML = `<div class="scorecard"><div class="two"><div><div class="note">CONSERVATIVE total</div><div style="font-size:24px;font-weight:900" class="${cls(r('cons').total)}">${money(r('cons').total)}</div></div><div><div class="note">OPTIMISTIC total</div><div style="font-size:24px;font-weight:900" class="${cls(r('opt').total)}">${money(r('opt').total)}</div></div></div><div class="row2"><span>Hold-the-entries baseline (cons / opt)</span><b>${money(r('cons').hold)} / ${money(r('opt').hold)}</b></div><div class="row2"><span>Fees (cons / opt)</span><b>${money(-r('cons').fees)} / ${money(-r('opt').fees)}</b></div><div class="row2"><span>Max drawdown (cons / opt)</span><b>${money(-r('cons').maxDd)} / ${money(-r('opt').maxDd)}</b></div><div class="note" style="margin-top:6px">Settlement: ${[...new Set([...Object.keys(r('cons').byStrike), ...Object.keys(r('opt').byStrike)])].map((k) => `${g.short(k)}: NO ${g.noWins[k] ? 'won' : 'lost'}`).join(' · ') || 'no inventory at settlement'} (final total ${g.p.final_total}). Baseline = every NO you bought held to settlement, your sells ignored. The range between bounds is the best/worst passive outcome of the SAME actions under the stated assumptions.</div></div>`; } else $('scbox').style.display = 'none';
  renderStats(pc, t);
}
function renderDom(t, pv, tot) {
  const g = A.g, S = A.s, s = A.sel, [nb, na, nbs, nas] = g.l1(s, t); $('domh').textContent = `${g.label(s)} · NO ladder`;
  const mid = nb !== null && na !== null ? Math.round((nb + na) / 2) : nb ?? na ?? 50, hi = Math.min(99, mid + 14), lo = Math.max(1, mid - 14);
  const fv = fairNo(s), fair = fv === null ? null : Math.round(fv);
  let lp = null; { const p = g.pr[s]; if (p) { const i = bisectRight(p.t, t) - 1; if (i >= 0) lp = Math.round(p.px[i]); } }
  const open = S.openOrders(s), my = (side, px) => open.filter((o) => o.side === side && o.px === px).reduce((a, o) => a + o.qty, 0);
  const pos = S.eng.opt.pos.get(s)?.[0] || 0;
  let h = '<div class="hd"><div>MY BIDS</div><div>BID</div><div>NO ¢</div><div>ASK</div><div>MY OFFERS</div></div>';
  for (let p = hi; p >= lo; p--) {
    const bb = nb !== null && p === Math.round(nb), ba = na !== null && p === Math.round(na), sp = nb !== null && na !== null && p < na && p > nb, mb = my('bid', p), mo = my('offer', p);
    h += `<div class="r ${bb ? 'bb' : ''} ${ba ? 'ba' : ''} ${sp ? 'sp' : ''}" data-p="${p}"><div class="L" data-side="bid">${mb ? `<span class="me bid">${mb}</span>` : ''}</div><div class="B">${bb ? (nbs !== null ? nbs | 0 : '◂') : ''}</div><div class="P">${p}${fair === p ? '<span class="pin-m">P</span>' : ''}${lp === p ? '<span class="lp-m">●</span>' : ''}</div><div class="A">${ba ? (nas !== null ? nas | 0 : '▸') : ''}</div><div class="R" data-side="offer">${mo ? `<span class="me off">${mo}</span>` : ''}</div></div>`;
  }
  const key = h + '|' + s; if (key !== A.lastDom) { A.lastDom = key; $('dom').innerHTML = h; }
  $('domn').innerHTML = `<span class="blue">P</span> Pinnacle fair · <span class="amber">●</span> last print`;
  $('domnote').innerHTML = `Position (opt) <b class="${cls(pos)}">${pos ? (pos > 0 ? '+' : '') + pos : 'flat'}</b> NO · ${g.sizesKnown ? 'sizes = displayed size at the best level' : 'no displayed sizes in this source'}; <b>depth beyond L1 is not archived</b>. Left = post bid (at/above ask = take), right = post offer (at/below bid = take), click your own size to cancel.`;
}
$('dom').addEventListener('pointerdown', (e) => {
  if (!A.s) return; const el = e.target.closest('.L,.R'); if (!el) return; const row = el.closest('.r'), p = +row.dataset.p, side = el.dataset.side;
  if (el.querySelector('.me')) { cancelAt(side, p); return; } doPlace(side, p);
});
function renderStats(pc, t) {
  const g = A.g, T = A.stats, band = (function () { const x = pc.gap; if (x === undefined) return null; return x < 0 ? '<0' : x < 0.1 ? '0-10' : x < 0.2 ? '10-20' : x < 0.3 ? '20-30' : x < 0.4 ? '30-40' : x < 0.5 ? '40-50' : '50+'; })();
  let sh = `<div class="note">Gap now <b>${pc.gap === undefined ? '–' : (pc.gap * 100).toFixed(0) + '%'}</b> → band <b>${band || '–'}</b>. Base rates from ${T.span[2]} games, ${T.span[0]} to ${T.span[1]} (half-time table; research context, no repeatable edge was found).</div>`;
  sh += '<div style="overflow-x:auto"><table style="margin-top:6px;min-width:400px"><tr><th>Gap band</th><th>Games</th><th>Under I</th><th>Final−I (pts)</th><th>Luck</th><th>ITM NO 40–75¢ n·win·EV</th></tr>' + T.bands.map((b) => { const it = T.itm_by_band.find((x) => x.band === b.band); return `<tr ${b.band === band ? 'style="background:var(--hov)"' : ''}><td>${b.band}</td><td>${b.n}</td><td>${(b.under_I * 100).toFixed(0)}%</td><td>${b.miss > 0 ? '+' : ''}${b.miss} <span class="mut">[${b.miss_lo},${b.miss_hi}]</span></td><td>${b.luck_pts ?? '–'}</td><td>${it ? `${it.n_entries} · ${(it.win * 100).toFixed(0)}% · ${it.ev_c > 0 ? '+' : ''}${it.ev_c}¢` : '–'}</td></tr>`; }).join('') + '</table></div>';
  sh += `<div class="note" style="margin-top:6px">ITM NO at 40–75¢ held to settlement, all bands: ${T.itm_all.n_entries} entries in ${T.itm_all.n_games} games, win ${(T.itm_all.win * 100).toFixed(0)}%, <b>${T.itm_all.ev_c > 0 ? '+' : ''}${T.itm_all.ev_c}¢</b> per contract net of the maker fee, mean bid ${T.itm_all.mean_bid}¢. Entries assume the NO bid fills.</div>`;
  const hr = g.p.half_row; if (hr && g.half !== null && t >= g.half) sh += `<div class="box" style="margin-top:8px"><h5>This game at the half (frozen table)</h5><div class="row2"><span>Gap / band</span><b>${(hr.gap * 100).toFixed(1)}% · ${hr.band}</b></div><div class="row2"><span>H1 score / market I</span><b>${hr.S} / ${hr.I}</b></div><div class="row2"><span>PPA / xPA / luck</span><b>${hr.ppa ?? '–'} / ${hr.xpa ?? '–'} / ${hr.luck_pts ?? '–'}</b></div></div>`;
  const rf = g.p.real_fills.filter((f) => f.t <= t); sh += `<div class="box" style="margin-top:8px"><h5>Your real fills on this game</h5>${rf.length ? rf.map((f) => `<div class="row2"><span>${fmtT(f.t)} ${f.ticker.split('-').pop()}</span><b>${f.action} ${f.side} ${f.count} @ ${(f.no_px * 100).toFixed(0)}¢ NO ${f.taker ? 'taker' : 'maker'}</b></div>`).join('') : '<div class="note">none on record up to this moment (mytrades)</div>'}</div>`;
  sh += '<details style="margin-top:8px"><summary class="note">Study notes (verdicts, from the repo)</summary>' + T.notes.map((n) => `<div class="note" style="margin-top:6px"><b>${esc(n.title)}</b> <span class="mut">${esc(n.path)}</span><br>${esc(n.text)}</div>`).join('') + '</details>';
  if (A.lastStats !== sh) { const open = document.querySelector('#stats details')?.open; $('stats').innerHTML = sh; A.lastStats = sh; if (open) document.querySelector('#stats details').open = true; }
}

// ---------------------------------------------------------------- main loop
let last = performance.now(), drawAt = 0;
function frame(now) {
  const dt = Math.min(0.25, (now - last) / 1000); last = now;
  if (A.g && A.s) {
    const S = A.s; if (S.clock.playing) { S.tick(dt); if (S.over) { S.clock.pause(); A.slowAt = 0; } }
    const nf = S.eng.cons.fills.length + S.eng.opt.fills.length;
    if (nf > A.lastFills) { const f = [...S.eng.opt.fills, ...S.eng.cons.fills].sort((a, b) => b.t - a.t)[0]; toast(`FILL (simulated): ${f.kind} ${f.qty} @ ${f.px}¢ · ${A.g.short(f.s)}`, 'warn'); if ($('apause').checked && S.clock.playing) { S.clock.pause(); A.slowAt = 0; } }
    A.lastFills = nf;
    if (now - A.slowAt > 150) { A.slowAt = now; renderSlow(); }
    if (now - drawAt > 33) {
      drawAt = now; if (A.vmode !== 'full' || !C1.geom) setView(); else setView();
      drawStrike(C1, A.g, S, A.sel, S.t, {}); drawTotals(C2, A.g, S.t, A.c2); drawEquity(C3, S, S.t);
      const span = A.g.final + 30 - A.g.t0, f = (S.t - A.g.t0) / span; $('tfill').style.width = f * 100 + '%'; $('tknob').style.left = `calc(${f * 100}% - 2px)`;
      if (A.drag && !A.drag.scrub) { /* ghost line while dragging */ const c = C1.c, y = C1.y(A.drag.px); c.strokeStyle = A.drag.side === 'bid' ? '#2fd27a' : '#ff5c5c'; c.lineWidth = 2; c.beginPath(); c.moveTo(C1.pad.l, y); c.lineTo(C1.geom.w - C1.pad.r, y); c.stroke(); c.fillStyle = c.strokeStyle; c.font = '800 11px Inter'; c.fillText(`→ ${A.drag.px}¢`, C1.geom.w - 60, y - 4); }
    }
    if (SCROLLDOM && $('dom').children.length > 2) { SCROLLDOM = false; }
  }
  requestAnimationFrame(frame);
}

// ---------------------------------------------------------------- boot
(async function () {
  try { [A.idx, A.stats] = await Promise.all([getJSON('data/index.json'), getJSON('data/stats.json')]); } catch (e) { $('title').textContent = 'Could not load the game index: ' + e.message; return; }
  const hash = decodeURIComponent((location.hash.match(/game=([^&]+)/) || [])[1] || ''); const saved = store.get('rp-game');
  const pick = [hash, saved].find((id) => id && A.idx.games.some((g) => g.id === id)) || featured()[0]?.id || A.idx.games[0]?.id;
  if (pick) { await openGame(pick); A.s.jump('half', 1); A.s.seek(A.g.half + 5); A.sel = defaultStrike(); }
  requestAnimationFrame(frame);
})();
window.__A = A;
