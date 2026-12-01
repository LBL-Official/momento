// Canvas charts for the replay (time axis = replay time relative to tip, seconds). Only points <= now are drawn: nothing from the future is revealed.
import { bisectRight, fairOver } from './engine.js';
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
export function fit(cv) {
  const r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1, w = Math.max(10, r.width), h = Math.max(10, r.height);
  if (cv.width !== Math.round(w * d) || cv.height !== Math.round(h * d)) { cv.width = Math.round(w * d); cv.height = Math.round(h * d); }
  const c = cv.getContext('2d'); c.setTransform(d, 0, 0, d, 0, 0); return { c, w, h };
}
export const fmtT = (t) => { const s = Math.abs(Math.round(t)), m = Math.floor(s / 60); return (t < 0 ? '−' : '') + m + ':' + String(s % 60).padStart(2, '0'); };

export class TimeChart {
  constructor(cv, { padL = 34, padR = 8, padT = 8, padB = 18 } = {}) { this.cv = cv; this.pad = { l: padL, r: padR, t: padT, b: padB }; this.view = [0, 1]; this.yr = [0, 100]; this.geom = null; }
  setView(a, b) { this.view = [a, b]; }
  x(t) { const { w } = this.geom; return this.pad.l + (t - this.view[0]) / (this.view[1] - this.view[0]) * (w - this.pad.l - this.pad.r); }
  y(v) { const { h } = this.geom; return h - this.pad.b - (v - this.yr[0]) / (this.yr[1] - this.yr[0]) * (h - this.pad.t - this.pad.b); }
  tAt(px) { const { w } = this.geom; return this.view[0] + (px - this.pad.l) / (w - this.pad.l - this.pad.r) * (this.view[1] - this.view[0]); }
  vAt(py) { const { h } = this.geom; return this.yr[0] + (h - this.pad.b - py) / (h - this.pad.t - this.pad.b) * (this.yr[1] - this.yr[0]); }
  begin() { const { c, w, h } = fit(this.cv); this.geom = { w, h }; c.clearRect(0, 0, w, h); this.c = c; return c; }
  axes(now, ticks = 5, unit = '', marks = []) {
    const c = this.c, { w, h } = this.geom, [y0, y1] = this.yr; c.font = '700 10px Inter, system-ui'; c.textBaseline = 'middle';
    const step = niceStep((y1 - y0) / ticks);
    for (let v = Math.ceil(y0 / step) * step; v <= y1 + 1e-9; v += step) { const y = this.y(v); c.strokeStyle = css('--row'); c.lineWidth = 1; c.beginPath(); c.moveTo(this.pad.l, y); c.lineTo(w - this.pad.r, y); c.stroke(); c.fillStyle = css('--m'); c.textAlign = 'right'; c.fillText(v.toFixed(step < 1 ? 1 : 0) + unit, this.pad.l - 4, y); }
    // time ticks
    const span = this.view[1] - this.view[0], ts = span > 3600 ? 600 : span > 1200 ? 300 : span > 400 ? 120 : 60;
    c.textAlign = 'center'; c.textBaseline = 'alphabetic'; c.fillStyle = css('--m');
    for (let t = Math.ceil(this.view[0] / ts) * ts; t <= this.view[1]; t += ts) { const x = this.x(t); c.fillText(fmtT(t), x, h - 4); c.strokeStyle = css('--row'); c.beginPath(); c.moveTo(x, this.pad.t); c.lineTo(x, h - this.pad.b); c.stroke(); }
    for (const m of marks) { if (m.t < this.view[0] || m.t > this.view[1] || m.t > now) continue; const x = this.x(m.t); c.strokeStyle = m.kind === 'half' ? css('--y') : m.kind === 'tip' ? css('--g') : css('--d'); c.globalAlpha = m.kind === 'timeout' ? 0.35 : 0.7; c.setLineDash(m.kind === 'timeout' ? [2, 3] : []); c.beginPath(); c.moveTo(x, this.pad.t); c.lineTo(x, h - this.pad.b); c.stroke(); c.setLineDash([]); c.globalAlpha = 1; if (m.kind === 'half') { c.fillStyle = css('--y'); c.textAlign = 'left'; c.fillText('HALF', x + 3, this.pad.t + 8); } }
  }
  future(now) { const c = this.c, { w, h } = this.geom, x = this.x(now); if (x < w - this.pad.r) { c.fillStyle = css('--bg'); c.globalAlpha = 0.55; c.fillRect(x, this.pad.t, w - this.pad.r - x, h - this.pad.t - this.pad.b); c.globalAlpha = 1; } c.strokeStyle = css('--t'); c.lineWidth = 1.2; c.beginPath(); c.moveTo(x, this.pad.t); c.lineTo(x, h - this.pad.b); c.stroke(); }
  line(ts, vs, color, { width = 1.6, step = true, until = Infinity, dash = null } = {}) {
    const c = this.c; c.strokeStyle = color; c.lineWidth = width; c.setLineDash(dash || []); c.beginPath(); let on = false, py = null;
    for (let i = 0; i < ts.length; i++) {
      const t = ts[i]; if (t > until) break; const v = vs[i];
      if (v === null || v === undefined || Number.isNaN(v)) { on = false; continue; }
      if (t < this.view[0] - 600) { py = v; continue; }
      const x = this.x(t), y = this.y(v);
      if (!on) { if (py !== null && step && i > 0 && ts[i - 1] <= until) { c.moveTo(this.x(Math.max(ts[i - 1], this.view[0] - 1)), this.y(py)); c.lineTo(x, this.y(py)); c.lineTo(x, y); } else c.moveTo(x, y); on = true; }
      else { if (step) c.lineTo(x, this.y(py)); c.lineTo(x, y); }
      py = v;
    }
    if (on && step) c.lineTo(this.x(Math.min(until, this.view[1])), this.y(py)); c.stroke(); c.setLineDash([]);
  }
}
function niceStep(raw) { const p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / p; return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p; }

// ---- strike chart: Kalshi NO bid/ask, prints, Pinnacle fair NO, my orders and fills
const pinFairCache = new WeakMap();
export function pinFairSeries(game, s) {
  let m = pinFairCache.get(game); if (!m) { m = new Map(); pinFairCache.set(game, m); }
  if (m.has(s)) return m.get(s);
  const p = game.pin, ts = [], vs = [];
  if (p) for (let i = 0; i < p.tt.length; i += 1) { const [po] = game.pinFairYes(s, i); ts.push(p.tt[i]); vs.push(po === null ? null : 100 * (1 - po)); }
  const r = { ts, vs }; m.set(s, r); return r;
}
export function drawStrike(ch, game, sess, s, now, opts) {
  const c = ch.begin(), q = game.q[s], marks = game.marks.filter((m) => m.kind !== 'score');
  // y range from visible revealed data
  let lo = 100, hi = 0; const i0 = Math.max(0, bisectRight(q.t, ch.view[0]) - 1), i1 = bisectRight(q.t, Math.min(now, ch.view[1]));
  for (let i = i0; i < i1; i++) for (const a of [q.nb[i], q.na[i]]) if (!Number.isNaN(a)) { lo = Math.min(lo, a); hi = Math.max(hi, a); }
  for (const o of sess.openOrders(s)) { lo = Math.min(lo, o.px); hi = Math.max(hi, o.px); }
  if (hi <= lo) { lo = 30; hi = 70; } ch.yr = [Math.max(0, Math.floor(lo - 4)), Math.min(100, Math.ceil(hi + 4))];
  ch.axes(now, 5, '', marks);
  // spread band
  c.fillStyle = css('--bl'); c.globalAlpha = 0.12; c.beginPath(); let started = false;
  for (let i = i0; i < i1; i++) { if (Number.isNaN(q.na[i]) || Number.isNaN(q.nb[i])) continue; const x = ch.x(q.t[i]), y = ch.y(q.na[i]); if (!started) { c.moveTo(x, y); started = true; } else c.lineTo(x, y); }
  for (let i = i1 - 1; i >= i0; i--) { if (Number.isNaN(q.na[i]) || Number.isNaN(q.nb[i])) continue; c.lineTo(ch.x(q.t[i]), ch.y(q.nb[i])); } c.fill(); c.globalAlpha = 1;
  ch.line(Array.from(q.t), Array.from(q.nb), css('--g'), { until: now }); ch.line(Array.from(q.t), Array.from(q.na), css('--r'), { until: now });
  if (opts.pin !== false) { const f = pinFairSeries(game, s); ch.line(f.ts, f.vs, css('--bl'), { width: 1.4, dash: [5, 3], until: now }); }
  const p = game.pr[s]; if (p) for (let i = bisectRight(p.t, ch.view[0]); i < bisectRight(p.t, Math.min(now, ch.view[1])); i++) { c.fillStyle = css('--y'); c.globalAlpha = 0.85; c.beginPath(); c.arc(ch.x(p.t[i]), ch.y(p.px[i]), Math.min(5, 1.5 + Math.sqrt(p.c[i]) / 5), 0, 6.3); c.fill(); } c.globalAlpha = 1;
  // my orders (open ones to now, drawn from placement)
  ch.orderHit = [];
  for (const o of sess.orders()) {
    if (o.s !== s) continue; const open = ['pending', 'resting', 'cancelling'].includes(o.cons.status) || ['pending', 'resting', 'cancelling'].includes(o.opt.status);
    const x0 = ch.x(Math.max(o.placed, ch.view[0])), x1 = open ? ch.x(now) : ch.x(Math.min(now, o.placed + 60)); const y = ch.y(o.px), col = o.side === 'bid' ? css('--g') : css('--r');
    c.strokeStyle = col; c.lineWidth = open ? 2 : 1; c.setLineDash(open ? [6, 3] : [2, 4]); c.globalAlpha = open ? 1 : 0.45; c.beginPath(); c.moveTo(x0, y); c.lineTo(x1, y); c.stroke(); c.setLineDash([]); c.globalAlpha = 1;
    if (open) { c.fillStyle = col; c.font = '800 10px Inter'; c.textAlign = 'left'; c.textBaseline = 'bottom'; c.fillText(`${o.side === 'bid' ? 'BID' : 'OFFER'} ${o.qty} @ ${o.px}`, Math.max(x0, ch.pad.l) + 4, y - 2); ch.orderHit.push({ oid: o.oid, y, side: o.side, qty: o.qty }); }
  }
  for (const [b, e] of Object.entries(sess.eng)) for (const f of e.fills) {
    if (f.s !== s || f.t > now || f.t < ch.view[0]) continue; const x = ch.x(f.t), y = ch.y(f.px), up = f.side === 'bid';
    c.fillStyle = b === 'opt' ? (up ? css('--g') : css('--r')) : 'transparent'; c.strokeStyle = up ? css('--g') : css('--r'); c.lineWidth = 1.6; c.beginPath();
    if (up) { c.moveTo(x, y - 7); c.lineTo(x - 5, y + 3); c.lineTo(x + 5, y + 3); } else { c.moveTo(x, y + 7); c.lineTo(x - 5, y - 3); c.lineTo(x + 5, y - 3); } c.closePath(); c.fill(); c.stroke();
  }
  ch.future(now);
}
// ---- total chart: Kalshi implied total vs Pinnacle total line vs pace-projected total
export function drawTotals(ch, game, now, mode = 'total') {
  const c = ch.begin(), S = game.series(), n = bisectRight(S.t, now); let lo = 1e9, hi = -1e9;
  const sets = mode === 'total' ? [[S.I, css('--t'), 2, false], [S.pin, css('--bl'), 1.6, true], [S.pace, css('--y'), 1.6, false, [4, 3]], [S.machT, css('--g'), 1.8, false, [2, 2]]] : [[S.M, css('--t'), 2, false], [S.pinM, css('--bl'), 1.6, true], [S.machM, css('--g'), 1.8, false, [2, 2]]];
  const [a0, a1] = mode === 'total' ? [60, 260] : [-60, 60];
  for (let i = 0; i < n; i++) { if (S.t[i] < ch.view[0]) continue; for (const [arr] of sets) { const a = arr[i]; if (a !== null && a !== undefined && a > a0 && a < a1) { lo = Math.min(lo, a); hi = Math.max(hi, a); } } }
  if (hi <= lo) { lo = mode === 'total' ? 120 : -10; hi = mode === 'total' ? 170 : 10; } ch.yr = [Math.floor(lo - 2), Math.ceil(hi + 2)]; ch.axes(now, 4, '', game.marks.filter((m) => m.kind === 'half' || m.kind === 'tip'));
  for (const [arr, col, w, step, dash] of sets) ch.line(S.t, arr, col, { step, until: now, width: w, dash });
  if (mode === 'margin') { const z = ch.y(0); if (z > ch.pad.t && z < ch.geom.h - ch.pad.b) { c.strokeStyle = css('--d'); c.setLineDash([3, 3]); c.beginPath(); c.moveTo(ch.pad.l, z); c.lineTo(ch.geom.w - ch.pad.r, z); c.stroke(); c.setLineDash([]); } }
  ch.future(now);
}
export function drawEquity(ch, sess, now) {
  const c = ch.begin(); let lo = 0, hi = 0.01;
  for (const e of Object.values(sess.eng)) for (const [t, v] of e.eq) { if (t > now) break; lo = Math.min(lo, v); hi = Math.max(hi, v); }
  const pad = (hi - lo) * 0.1 + 0.5; ch.yr = [lo - pad, hi + pad]; ch.axes(now, 3, '', game_marks(sess));
  const z = ch.y(0); c.strokeStyle = css('--d'); c.setLineDash([3, 3]); c.beginPath(); c.moveTo(ch.pad.l, z); c.lineTo(ch.geom.w - ch.pad.r, z); c.stroke(); c.setLineDash([]);
  const pl = (e, col) => ch.line(e.eq.map((x) => x[0]), e.eq.map((x) => x[1]), col, { step: false, until: now, width: 1.8 });
  pl(sess.eng.cons, css('--bl')); pl(sess.eng.opt, css('--g')); ch.future(now);
}
const game_marks = (sess) => sess.g.marks.filter((m) => m.kind === 'half' || m.kind === 'tip');
