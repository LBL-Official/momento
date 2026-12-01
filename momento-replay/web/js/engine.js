// MOMENTO REPLAY core: game pack wrapper, replay clock, fill engine, pace-gap, Pinnacle alignment, session. UI-free (runs in node for tests).
// SIMULATION ONLY. Every fill is ASSUMED from archived prints / quotes; an assumed fill is not a fill. No network, no order endpoint.
// Mirrors momento-replay/fills.py (Python reference); tests/js/parity.test.mjs checks both engines give identical fills on the same data.
export const EPS = 1e-9, GRID = 1.0, SAMPLE = 2.0, TAKER_WINDOW = 5.0, FRESH_S = 60, STALE_PIN_S = 120;

export function feeUsd(qty, pxC, maker) {            // Kalshi quadratic fee, rounded UP to the cent per fill (calc.fee)
  if (qty <= 0) return 0;
  const p = pxC / 100, rate = maker ? 0.0175 : 0.07;
  return Math.ceil(rate * qty * p * (1 - p) * 100 - 1e-9) / 100;
}
const nn = (x) => (x === undefined || x === null || Number.isNaN(x) ? null : x);
export function bisectRight(a, x) { let lo = 0, hi = a.length; while (lo < hi) { const m = (lo + hi) >> 1; if (a[m] <= x) lo = m + 1; else hi = m; } return lo; }
const F = (a) => Float64Array.from(a, (v) => (v === null || v === undefined ? NaN : v));

// ------------------------------------------------------------------ pace / Pinnacle helpers
export function cross50(points) {                    // [(x,p)] -> x where p crosses 0.5 (linear), p decreasing in x
  const pts = [...points].sort((a, b) => a[0] - b[0]);
  for (let i = 0; i + 1 < pts.length; i++) {
    const [x0, p0] = pts[i], [x1, p1] = pts[i + 1];
    if (p0 >= 0.5 && 0.5 >= p1 && p0 !== p1) return x0 + (p0 - 0.5) / (p0 - p1) * (x1 - x0);
  }
  return null;
}
export function fairOver(tot, K) {                   // Pinnacle P(total > K): exact half-point, else interpolated between the nearest posted lines
  const ks = Object.keys(tot).map(Number).sort((a, b) => a - b);
  if (!ks.length) return [null, null];
  if (tot[K] !== undefined) return [tot[K], 'exact'];
  const lo = ks.filter((k) => k < K), hi = ks.filter((k) => k > K);
  if (!lo.length || !hi.length) return [null, null];
  const a = lo[lo.length - 1], b = hi[0];
  if (b - a > 3.0) return [null, null];
  return [tot[a] + (tot[b] - tot[a]) * (K - a) / (b - a), 'interp'];
}
export function elapsedMin(period, clockS) {
  if (!(period >= 1)) return -1;
  const c = (clockS || 0) / 60;
  if (period === 1) return 20 - c;
  if (period === 2) return 40 - c;
  return 40 + (5 - c) + 5 * (period - 3);
}

// ------------------------------------------------------------------ the game (a decoded pack)
export class Game {
  constructor(p, stats) {
    this.p = p; this.id = p.id; this.title = p.title; this.strikes = p.strikes; this.n = p.strikes.length;
    this.contracts = p.contracts || p.strikes.map((k) => ({ m: 'total', k, side: null }));
    this.markets = { total: [], spread: [], ml: [] }; this.contracts.forEach((c, i) => this.markets[c.m].push(i)); this.machine = p.machine || null; this._pn = new Map(); this.tip = p.tip;
    this.t0 = p.t0; this.t1 = p.t1; this.sizesKnown = p.sizes_known; this.hasPrints = p.has_prints; this.noWins = p.no_wins; this.stats = stats;
    this.q = p.q.map((d) => ({ t: F(d.t), nb: F(d.nb), na: F(d.na), nbs: d.nbs ? F(d.nbs) : null, nas: d.nas ? F(d.nas) : null }));
    this.pr = p.pr.map((d) => (d ? { t: F(d.t), px: F(d.px), c: F(d.c) } : null));
    this.st = { t: F(p.st.t), per: p.st.per, clk: p.st.clk, h: p.st.h, a: p.st.a };
    this.plays = p.plays; this.playT = F(p.plays.map((x) => x.t));
    this.ml = {}; for (const k of Object.keys(p.ml || {})) this.ml[k] = { t: F(p.ml[k].t), yb: F(p.ml[k].yb), ya: F(p.ml[k].ya) };
    this.pin = p.pin ? { ...p.pin, tt: F(p.pin.t) } : null;
    this.half = (() => { const i = p.st.per.findIndex((x) => x >= 2); return i < 0 ? null : p.st.t[i]; })();
    this.final = this.t1 - 120;
    this.marks = this._marks();
  }
  _marks() {
    const m = [{ t: 0, kind: 'tip', label: 'Tip-off' }];
    if (this.half !== null) m.push({ t: this.half, kind: 'half', label: 'Halftime' });
    m.push({ t: this.final, kind: 'final', label: 'Final' });
    for (const x of this.plays) { if (x.to) m.push({ t: x.t, kind: 'timeout', label: `Timeout ${x.per}H ${x.clock}` }); if (x.sc) m.push({ t: x.t, kind: 'score', label: `${x.h}-${x.a}` }); }
    return m.sort((a, b) => a.t - b.t);
  }
  // order book (NO side, cents)
  l1(s, t) { const q = this.q[s], i = bisectRight(q.t, t) - 1; if (i < 0) return [null, null, null, null]; return [nn(q.nb[i]), nn(q.na[i]), q.nbs ? nn(q.nbs[i]) : null, q.nas ? nn(q.nas[i]) : null]; }
  l1Age(s, t) { const q = this.q[s], i = bisectRight(q.t, t) - 1; return i < 0 ? null : t - q.t[i]; }
  printsBetween(s, a, b) {
    const p = this.pr[s]; if (!p) return [];
    const out = []; for (let i = bisectRight(p.t, a), e = bisectRight(p.t, b); i < e; i++) out.push([i, p.t[i], p.px[i], p.c[i]]);
    return out;
  }
  snapshotsBetween(s, a, b) {
    const q = this.q[s], out = [];
    for (let i = bisectRight(q.t, a), e = bisectRight(q.t, b); i < e; i++) out.push([q.t[i], nn(q.nb[i]), nn(q.na[i]), q.nbs ? nn(q.nbs[i]) : null, q.nas ? nn(q.nas[i]) : null]);
    return out;
  }
  stateAt(t) {
    const st = this.st, i = bisectRight(st.t, t) - 1; if (i < 0) return null;
    const per = st.per[i], clk = st.clk[i];
    return { period: per, clockS: clk, home: st.h[i], away: st.a[i], elapsed: elapsedMin(per, clk), age: t - st.t[i] };
  }
  mlAt(t) {
    const out = {};
    for (const k of Object.keys(this.ml)) { const m = this.ml[k], i = bisectRight(m.t, t) - 1; out[k] = i < 0 ? null : { yb: nn(m.yb[i]), ya: nn(m.ya[i]), age: t - m.t[i] }; }
    return out;
  }
  hist(s, t, span = 900, step = 5) {
    const q = this.q[s], ts = [], nb = [], na = [];
    for (let x = t - span; x <= t + 1e-9; x += step) { const i = bisectRight(q.t, x) - 1; ts.push(x); nb.push(i < 0 ? null : nn(q.nb[i])); na.push(i < 0 ? null : nn(q.na[i])); }
    return { t: ts, nb, na };
  }
  printsLast(t, n = 40, sel = null) {
    const out = [];
    for (let s = 0; s < this.n; s++) {
      if (sel !== null && s !== sel) continue;
      const p = this.pr[s]; if (!p) continue;
      const i1 = bisectRight(p.t, t); for (let i = Math.max(0, i1 - n); i < i1; i++) out.push([p.t[i], s, p.px[i], p.c[i]]);
    }
    out.sort((a, b) => a[0] - b[0]); return out.slice(-n);
  }
  // ---- pace gap (definitions of research/ncaab_1h_pace_gap_notebook)
  impliedTotal(t) {
    const pts = [];
    for (const s of this.markets.total) {
      const [nb, na] = this.l1(s, t), age = this.l1Age(s, t);
      if (nb === null || na === null || age === null || age > FRESH_S || na <= nb || na - nb > 20) continue;
      pts.push([this.strikes[s], 1 - (nb + na) / 200]);
    }
    return [cross50(pts), pts.length];
  }
  label(s) {
    const c = this.contracts[s], team = c.side === 'home' ? (this.p.home || 'Home') : (this.p.away || 'Away');
    return c.m === 'total' ? `Over ${c.k}` : c.m === 'spread' ? `${team} by >${c.k}` : `${team} win`;
  }
  short(s) { const c = this.contracts[s]; if (c.m === 'total') return String(c.k); const nm = (c.side === 'home' ? this.p.home : this.p.away) || c.side, ab = nm.replace(/[^A-Za-z ]/g, '').split(' ')[0].slice(0, 5).toUpperCase(); return c.m === 'spread' ? `${ab} ${c.k}` : `${ab} ML`; }
  yesMid(s, t) { const [nb, na] = this.l1(s, t), age = this.l1Age(s, t); if (nb === null || na === null || age === null || age > FRESH_S || na <= nb || na - nb > 20) return null; return 1 - (nb + na) / 200; }
  // spread ladders: P(home wins by more than x) curve from the home contracts (x = K) and the away contracts (x = -K, p = 1 - yes)
  marginCurve(t) {
    const pts = [];
    for (const s of this.markets.spread) { const c = this.contracts[s], y = this.yesMid(s, t); if (y === null) continue; if (c.side === 'home') pts.push([c.k, y]); else pts.push([-c.k, 1 - y]); }
    return pts.sort((a, b) => a[0] - b[0]);
  }
  impliedMargin(t) { const m = cross50(this.marginCurve(t)); return m; }
  curveAt(pts, x) { if (pts.length < 2 || x < pts[0][0] || x > pts[pts.length - 1][0]) return null; for (let i = 0; i + 1 < pts.length; i++) if (pts[i][0] <= x && x <= pts[i + 1][0]) { const [x0, p0] = pts[i], [x1, p1] = pts[i + 1]; return x1 === x0 ? p0 : p0 + (p1 - p0) * (x - x0) / (x1 - x0); } return null; }
  pinNum(i) { let r = this._pn.get(i); if (!r) { const p = this.pin; const cv = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [Number(k), v])); r = { tot: cv(p.tot[i]), sp: cv(p.sp[i]) }; this._pn.set(i, r); } return r; }
  // Pinnacle fair P(YES) of contract s from pin row i: total over K; spread: home covers -K / away = 1 - home covers +K; moneyline from the ML fair
  pinFairYes(s, i) {
    if (!this.pin) return [null, null]; const c = this.contracts[s], row = this.pinNum(i);
    if (c.m === 'total') return fairOver(row.tot, c.k);
    if (c.m === 'spread') { if (c.side === 'home') return fairOver(row.sp, -c.k); const [p, how] = fairOver(row.sp, c.k); return [p === null ? null : 1 - p, how]; }
    const ml = this.pin.ml[i]; if (ml === null || ml === undefined) return [null, null]; return [c.side === 'home' ? ml : 1 - ml, 'exact'];
  }
  spreadCalcs(t) {
    const I = this.impliedTotal(t)[0], curve = this.marginCurve(t), M = cross50(curve), out = { I, M, nSpread: curve.length };
    if (I !== null && M !== null) { out.homeTT = (I + M) / 2; out.awayTT = (I - M) / 2; }
    const p0 = this.curveAt(curve, 0); out.pHomeFromSpread = p0 === null ? null : p0;      // P(home margin > 0) read off the spread ladder
    const ml = this.mlAt(t).home; if (ml && ml.yb !== null && ml.ya !== null) out.mlHomeMid = (ml.yb + ml.ya) / 2 / 100;
    let viol = 0; for (let i = 0; i + 1 < curve.length; i++) if (curve[i + 1][1] > curve[i][1] + 0.02) viol++; out.violations = viol;   // ladder not monotone (> 2c)
    const r = this.pin ? this.pinRow(t) : null;
    if (r) { const row = this.pinNum(r.i), pm = cross50(Object.entries(row.sp).map(([h, v]) => [-Number(h), v])), pt = cross50(Object.entries(row.tot).map(([k, v]) => [Number(k), v])); out.pinM = pm; out.pinT = pt;
      if (out.pinM !== null && out.pinT !== null) { out.pinHomeTT = (out.pinT + out.pinM) / 2; out.pinAwayTT = (out.pinT - out.pinM) / 2; } }
    return out;
  }
  machineAt(t) { const m = this.machine; if (!m) return null; const i = bisectRight(m.t, t) - 1; return i < 0 ? null : { age: t - m.t[i], total: m.total?.[i] ?? null, totalSd: m.total_sd?.[i] ?? null, margin: m.margin?.[i] ?? null, pHome: m.p_home?.[i] ?? null, version: m.version || '' }; }
  shots(t) {
    let fga = 0, fgm = 0, tpa = 0, tpm = 0, fta = 0, ftm = 0;
    for (let i = 0, n = bisectRight(this.playT, t); i < n; i++) {
      const p = this.plays[i]; if (!p.shoot) continue;
      if (p.ft) { fta++; ftm += p.sc; } else { fga++; fgm += p.sc; if (p.three) { tpa++; tpm += p.sc; } }
    }
    return { fga, fgm, tpa, tpm, fta, ftm };
  }
  paceAt(t) {
    const st = this.stateAt(t), [I, n] = this.impliedTotal(t);
    const out = { implied: I, nStrikes: n };
    if (!st || st.elapsed <= 0) { out.note = 'pre-tip'; return out; }
    const S = st.home + st.away, e = st.elapsed, left = Math.max(40 - e, 0);
    out.score = S; out.elapsed = e; out.obsPace40 = e < 1 ? null : S / e * 40;
    if (e >= 3 && left > 0 && I !== null && S > 0 && I > S) {
      const ir = (I - S) / left, or = S / e; out.implRate = ir; out.obsRate = or; out.gap = ir / or - 1; out.implPace40 = S + ir * left;
    } else if (e < 3) out.note = 'gap needs >= 3 elapsed minutes';
    if (this.plays.length) {
      const sh = this.shots(t), att = sh.fga + 0.44 * sh.fta, fga2 = sh.fga - sh.tpa, pts = 2 * (sh.fgm - sh.tpm) + 3 * sh.tpm + sh.ftm, P = this.stats.priors;
      out.shots = { ...sh, att };
      if (att >= 20) { out.ppa = pts / att; out.xpa = (fga2 * P.p2 * 2 + sh.tpa * P.p3 * 3 + sh.fta * P.pf) / att; out.luck = (out.ppa - out.xpa) * att; }
    }
    return out;
  }
  // ---- Pinnacle at receipt time t
  pinRow(t) { const p = this.pin; if (!p) return null; const i = bisectRight(p.tt, t) - 1; return i < 0 ? null : { i, age: t - p.tt[i], ml: p.ml[i], tot: p.tot[i], sp: p.sp[i], live: !!p.live[i], susp: !!p.susp[i] }; }
  pinView(t, kalI, kalMlHome) {
    if (!this.pin) return { covered: false, note: 'No Pinnacle coverage for this game (no matching event in the pinnodds recordings).' };
    const r = this.pinRow(t);
    if (!r) return { covered: true, live: false, note: 'Pinnacle not yet recorded at this time.' };
    const tot = Object.fromEntries(Object.entries(r.tot).map(([k, v]) => [Number(k), v]));
    const out = { covered: true, age: r.age, live: r.live, stale: r.age > STALE_PIN_S, suspended: r.susp, mlHome: r.ml === null ? null : 100 * r.ml };
    const line = cross50(Object.entries(tot).map(([k, v]) => [Number(k), v]));
    out.totalLine = line;
    if (line === null) out.note = Object.keys(tot).length ? 'Pinnacle totals board has no 50% crossing at this moment' : 'Pinnacle has no totals posted at this moment';
    if (line !== null && kalI !== null && kalI !== undefined) out.gapPts = kalI - line;
    if (r.ml !== null && kalMlHome !== null && kalMlHome !== undefined) out.mlGapPp = kalMlHome - 100 * r.ml;
    const sp = Object.entries(r.sp).map(([h, v]) => [-Number(h), v]); const ms = sp.length ? cross50(sp) : null; out.homeMargin = ms;
    if (!this.p.pin.meta.n_live) { out.note = 'PREGAME line only: the pinnodds live in-play board was not recorded for this game (recordings carry live rows from ~2026-11-24, partly earlier).'; out.pregameOnly = true; }
    else if (out.stale) out.note = `Pinnacle row is ${Math.round(r.age)} s old (stale)`;
    out.tot = tot; return out;
  }
  // ---- series for the charts (computed once; the UI only draws points <= the replay time)
  series(step = 10) {
    if (this._series) return this._series;
    const T = [], I = [], pace = [], gap = [], pin = [], S = [], E = [], PM = [], MG = [], MT = [], MM = [];
    for (let t = this.t0; t <= this.final + 1e-9; t += step) {
      const [i] = this.impliedTotal(t), st = this.stateAt(t), r = this.pinRow(t);
      T.push(t); I.push(i); const sc = st && st.elapsed > 0 ? st.home + st.away : null; S.push(sc); E.push(st ? st.elapsed : null);
      pace.push(st && st.elapsed >= 3 ? (st.home + st.away) / st.elapsed * 40 : null);
      let line = null, pmm = null; if (r) { line = cross50(Object.entries(r.tot).map(([k, v]) => [Number(k), v])); const sp = Object.entries(r.sp).map(([h, v]) => [-Number(h), v]); const z = sp.length ? cross50(sp) : null; pmm = z; }
      pin.push(line); PM.push(pmm); MG.push(this.markets.spread.length ? this.impliedMargin(t) : null); const mc = this.machineAt(t); MT.push(mc ? mc.total : null); MM.push(mc ? mc.margin : null);
      const pa = this.paceAt(t); gap.push(pa.gap ?? null);
    }
    return (this._series = { t: T, I, pace, pin, gap, S, E, pinM: PM, M: MG, machT: MT, machM: MM });
  }
}

// ------------------------------------------------------------------ replay clock
export class Clock {
  constructor(t0, t1, marks, start) { this.t0 = t0; this.t1 = t1; this.t = start ?? t0; this.playing = false; this.speed = 1; this.marks = marks; }
  clamp(t) { return Math.min(Math.max(t, this.t0), this.t1); }
  tick(wallDt) { if (this.playing && wallDt > 0) { this.t = this.clamp(this.t + Math.min(wallDt, 2.0) * this.speed); if (this.t >= this.t1) this.playing = false; } return this.t; }
  play() { this.playing = this.t < this.t1; } pause() { this.playing = false; }
  setSpeed(s) { this.speed = Math.max(1, Math.min(30, +s)); }
  seek(t) { this.t = this.clamp(t); return this.t; }
  next(kind, after) { const a = after ?? this.t; return this.marks.find((m) => m.t > a + 1e-9 && (!kind || m.kind === kind)) || null; }
  prev(kind, before) { const b = before ?? this.t; for (let i = this.marks.length - 1; i >= 0; i--) { const m = this.marks[i]; if (m.t < b - 1e-9 && (!kind || m.kind === kind)) return m; } return null; }
}

// ------------------------------------------------------------------ fill engine (one fill-assumption bound)
export class Order {
  constructor(oid, s, side, px, qty, placed, arrive) { Object.assign(this, { oid, s, side, px, qty, placed, arrive, filled: 0, status: 'pending', endFill: Infinity, scan: arrive, cancelEff: null, reason: '', qu: 0, qa: 0 }); }
  view() { return { oid: this.oid, s: this.s, side: this.side, px: this.px, qty: this.qty, filled: Math.round(this.filled * 100) / 100, status: this.status === 'resting' && this.endFill < Infinity ? 'cancelling' : this.status, placed: this.placed, reason: this.reason }; }
}
const r2 = (x) => Math.round(x * 100) / 100;
export class Engine {
  constructor(feed, bound, lat = 1.0, ambig = 1.0, qaDefault = 0) {
    this.feed = feed; this.bound = bound; this.cons = bound === 'cons'; this.lat = +lat; this.ambig = this.cons ? +ambig : 0; this.qaDefault = +qaDefault;
    this.t = null; this.orders = new Map(); this.seq = 0; this.pend = []; this.used = new Map();
    this.cash = 0; this.fees = 0; this.realized = 0; this.pos = new Map(); this.fills = []; this.log = []; this.eq = [];
    this.peak = 0; this.maxdd = 0; this.underwater = 0; this.started = false; this.takerShort = 0; this.settled = null; this.nextSample = null;
  }
  start(t) { if (this.t === null) { this.t = Math.floor(t / GRID) * GRID; this.nextSample = Math.ceil(this.t / SAMPLE) * SAMPLE; } }
  advance(t) {
    const tq = Math.floor(t / GRID) * GRID; if (this.t === null) this.start(t);
    while (this.t + GRID <= tq + 1e-9) {
      this._runTo(this.t + GRID); this.t += GRID;
      while (this.nextSample <= this.t + 1e-9) { this._sample(this.nextSample); this.nextSample += SAMPLE; }
    }
  }
  _runTo(x) {
    while (this.pend.length && this.pend[0][0] <= x + 1e-9) { const [eff, , kind, d] = this.pend.shift(); this._fills(eff); this._apply(kind, d, eff); }
    this._fills(x);
  }
  _push(eff, kind, d) { this.seq++; const it = [eff, this.seq, kind, d]; let i = this.pend.length; while (i > 0 && this.pend[i - 1][0] > eff) i--; this.pend.splice(i, 0, it); }
  _rej(t, why) { this.log.push({ t, ev: 'rejected', reason: why }); return { ok: false, reason: why }; }
  static cross(side, px, nb, na) {
    if (side === 'bid' && na !== null && px >= na) return `post-only: bid ${px}c is at/above the NO ask ${na}c (would take)`;
    if (side === 'offer' && nb !== null && px <= nb) return `post-only: offer ${px}c is at/below the NO bid ${nb}c (would take)`;
    return null;
  }
  place(t, s, side, px, qty, qa = null) {
    this.start(t); px = Math.trunc(px); qty = r2(+qty);
    if (side !== 'bid' && side !== 'offer') return this._rej(t, 'bad side');
    if (!(px >= 1 && px <= 99)) return this._rej(t, 'price must be 1..99 cents');
    if (!(qty > 0)) return this._rej(t, 'size must be > 0');
    const [nb, na] = this.feed.l1(s, t), bad = Engine.cross(side, px, nb, na); if (bad) return this._rej(t, bad);
    const o = new Order(++this.seq, s, side, px, qty, t, t + this.lat); o.qu = qa === null || qa === undefined ? this.qaDefault : +qa; this.orders.set(o.oid, o); this._push(o.arrive, 'arrive', o);
    this.log.push({ t, ev: 'order', ...o.view() }); return { ok: true, oid: o.oid };
  }
  cancel(t, oid) {
    const o = this.orders.get(oid); if (!o || (o.status !== 'pending' && o.status !== 'resting')) return { ok: false, reason: 'not open' };
    if (o.cancelEff === null) { o.cancelEff = t + this.lat; this._push(o.cancelEff, 'cancel', o); }
    this.log.push({ t, ev: 'cancel_sent', oid }); return { ok: true };
  }
  take(t, s, side, qty, limit) {
    this.start(t); qty = r2(+qty);
    if ((side !== 'buy' && side !== 'sell') || !(qty > 0) || !(Math.trunc(limit) >= 1 && Math.trunc(limit) <= 99)) return this._rej(t, 'bad taker request');
    this._push(t + this.lat, 'taker', { s, side, qty, limit: Math.trunc(limit), sent: t });
    this.log.push({ t, ev: 'take_sent', s, side, qty, limit: Math.trunc(limit) }); return { ok: true };
  }
  _apply(kind, d, eff) {
    if (kind === 'arrive') {
      const o = d; if (o.status !== 'pending') return;
      if (o.cancelEff !== null && o.cancelEff <= eff) { o.status = 'cancelled'; return; }
      const [nb, na] = this.feed.l1(o.s, eff), bad = Engine.cross(o.side, o.px, nb, na);
      if (bad) { o.status = 'rejected'; o.reason = bad + ' at arrival'; this.log.push({ t: eff, ev: 'rejected', oid: o.oid, reason: o.reason }); return; }
      o.status = 'resting'; o.scan = eff; o.qa = this._queueAhead(o, eff, nb, na);
    } else if (kind === 'cancel') {
      const o = d; if (o.status === 'resting') o.endFill = eff + this.ambig; else if (o.status === 'pending') o.status = 'cancelled';
    } else if (kind === 'taker') this._execTaker(d, eff);
    else if (kind === 'taker_done') this._book(...d);
  }
  _queueAhead(o, eff, nb, na) {   // contracts assumed ahead of us at our price (optimistic bound, prints AT our price): displayed size when joining the best level and the source has sizes, else the user's assumption; 0 when improving the touch
    const l = this.feed.l1(o.s, eff), best = o.side === 'bid' ? nb : na, sz = o.side === 'bid' ? l[2] : l[3];
    if (best === null) return 0;
    if (o.side === 'bid' ? o.px > best : o.px < best) return 0;
    if (o.px === Math.round(best) && this.feed.sizesKnown && sz !== null) return sz;
    return o.qu;
  }
  _fills(x) {
    for (const o of [...this.orders.values()]) {
      if (o.status !== 'resting') continue;
      const hi = Math.min(x, o.endFill), lo = o.scan;
      if (hi > lo) { this._scanOrder(o, lo, hi); o.scan = hi; }
      if (o.filled >= o.qty - EPS) o.status = 'filled'; else if (o.endFill <= x + 1e-9) o.status = 'cancelled';
    }
  }
  _scanOrder(o, lo, hi) {
    let want = o.qty - o.filled; if (want <= EPS) return;
    if (this.feed.hasPrints) {
      for (const [idx, pt, ppx, cnt] of this.feed.printsBetween(o.s, lo, hi)) {
        const ok = o.side === 'bid' ? (this.cons ? ppx < o.px - EPS : ppx <= o.px + EPS) : (this.cons ? ppx > o.px + EPS : ppx >= o.px - EPS);
        if (!ok) continue;
        const key = `${o.s}:${idx}`; let avail = cnt - (this.used.get(key) || 0); if (avail <= EPS) continue;
        if (!this.cons && o.qa > EPS && Math.abs(ppx - o.px) <= EPS) { const c = r2(Math.min(o.qa, avail)); o.qa = r2(o.qa - c); this.used.set(key, (this.used.get(key) || 0) + c); avail = r2(avail - c); if (avail <= EPS) continue; }
        const q = r2(Math.min(want, avail)); if (q <= EPS) continue;
        this.used.set(key, (this.used.get(key) || 0) + q); this._book(pt, o, o.side, o.px, q, true, 'print'); want -= q; if (want <= EPS) return;
      }
    } else {
      for (const [qt, nb, na, nbs, nas] of this.feed.snapshotsBetween(o.s, lo, hi)) {
        let ok, sz, key;
        if (o.side === 'bid') { ok = na !== null && (this.cons ? na < o.px - EPS : na <= o.px + EPS); sz = nas; key = `${o.s}:a:${na}:${nas}`; }
        else { ok = nb !== null && (this.cons ? nb > o.px + EPS : nb >= o.px - EPS); sz = nbs; key = `${o.s}:b:${nb}:${nbs}`; }
        if (!ok) continue;
        const avail = (sz !== null ? sz : want) - (this.used.get(key) || 0); if (avail <= EPS) continue;
        const q = r2(Math.min(want, avail)); if (q <= EPS) continue;
        this.used.set(key, (this.used.get(key) || 0) + q); this._book(qt, o, o.side, o.px, q, true, 'quote-cross'); want -= q; if (want <= EPS) return;
      }
    }
  }
  _execTaker(d, eff) {
    const { s, side, qty, limit } = d, [nb, na, nbs, nas] = this.feed.l1(s, eff);
    const [px, sz] = side === 'buy' ? [na, nas] : [nb, nbs];
    if (px === null || (side === 'buy' && px > limit + EPS) || (side === 'sell' && px < limit - EPS)) { this.log.push({ t: eff, ev: 'taker_miss', s, side, reason: 'no visible price within the limit at arrival' }); return; }
    const oside = side === 'buy' ? 'bid' : 'offer';
    if (this.feed.sizesKnown) {
      const q = r2(Math.min(qty, sz || 0)); if (q > EPS) this._book(eff, null, oside, px, q, false, 'taker L1-size', s); if (q < qty - EPS) this.takerShort += qty - q; return;
    }
    if (!this.cons) { this._book(eff, null, oside, px, qty, false, 'taker L1-assumed', s); return; }
    let q = 0;
    for (const [idx, , ppx, cnt] of this.feed.printsBetween(s, eff - 1e-9, eff + TAKER_WINDOW)) {
      if ((side === 'buy' && ppx <= px + EPS) || (side === 'sell' && ppx >= px - EPS)) {
        const key = `${s}:${idx}`, a = cnt - (this.used.get(key) || 0);
        if (a > EPS) { const t_ = r2(Math.min(qty - q, a)); this.used.set(key, (this.used.get(key) || 0) + t_); q += t_; if (q >= qty - EPS) break; }
      }
    }
    if (q < qty - EPS) this.takerShort += qty - q;
    if (q > EPS) this._push(eff + TAKER_WINDOW, 'taker_done', [eff, null, oside, px, r2(q), false, 'taker print-supported', s]);
  }
  _book(t, o, side, px, q, maker, how, s = null) {
    s = o ? o.s : s; const fee = feeUsd(q, px, maker), sgn = side === 'bid' ? 1 : -1;
    this.cash += -sgn * px / 100 * q - fee; this.fees += fee; if (o) o.filled += q;
    let p = this.pos.get(s); if (!p) { p = [0, 0]; this.pos.set(s, p); }
    const qq = p[0], a = p[1];
    if (qq === 0 || (qq > 0) === (sgn > 0)) { const nq = qq + sgn * q; p[1] = nq ? (Math.abs(qq) * a + q * px / 100) / Math.abs(nq) : 0; p[0] = nq; }
    else {
      const closed = Math.min(Math.abs(qq), q); this.realized += (qq > 0 ? 1 : -1) * (px / 100 - a) * closed;
      const nq = qq + sgn * q;
      if (Math.abs(nq) < EPS) { p[0] = 0; p[1] = 0; } else if ((nq > 0) === (qq > 0)) p[0] = nq; else { p[0] = nq; p[1] = px / 100; }
    }
    p[0] = r2(p[0]);
    const kind = maker ? (side === 'bid' ? 'NO bid' : 'NO offer') : (side === 'bid' ? 'NO take (buy)' : 'NO take (sell)');
    this.fills.push({ t, oid: o ? o.oid : null, s, side, px, qty: r2(q), maker, fee, how, kind });
  }
  mkpx(s, q, t) { const [nb, na] = this.feed.l1(s, t); return q > 0 ? (nb === null ? 0 : nb / 100) : (na === null ? 1 : na / 100); }
  mark(t) { let m = 0; for (const [s, [q]] of this.pos) { if (Math.abs(q) < EPS) continue; m += q * this.mkpx(s, q, t); } return m; }
  _sample(g) {
    if (!this.fills.length && !this.pos.size) return;
    const e = this.cash + this.mark(g); this.eq.push([g, e]);
    if (!this.started) { this.started = true; this.peak = Math.max(0, e); }
    if (e > this.peak + 1e-9) this.peak = e; else if (e < this.peak - 1e-9) this.underwater += SAMPLE;
    this.maxdd = Math.max(this.maxdd, this.peak - e);
  }
  settle(noWins) {
    let pay = 0; const by = {};
    for (const [s, [q]] of this.pos) { const v = q * (noWins[s] ? 1 : 0); pay += v; if (Math.abs(q) > EPS) by[s] = { q, noWins: !!noWins[s], value: v }; }
    return (this.settled = { payoff: pay, total: this.cash + pay, byStrike: by });
  }
  summary(t) {
    const mk = this.mark(t); let unreal = 0; const inv = {};
    for (const [s, [q, a]] of this.pos) { if (Math.abs(q) < EPS) continue; unreal += q * (this.mkpx(s, q, t) - a); inv[s] = { q, avgC: Math.round(a * 10000) / 100 }; }
    return { bound: this.bound, inventory: inv, cash: this.cash, mark: mk, realized: this.realized, unrealized: unreal, fees: this.fees, total: this.cash + mk, maxDd: this.maxdd, underwaterS: this.underwater, nFills: this.fills.length, takerShort: this.takerShort, settled: this.settled };
  }
}

// ------------------------------------------------------------------ session: clock + actions + both engines (rewind = discard later actions and re-simulate)
export class Session {
  constructor(game, { lat = 1.0 } = {}) {
    this.g = game; this.lat = lat; this.qa = 0; this.clock = new Clock(game.t0, game.t1, game.marks, Math.max(game.t0, -120)); this.tStart = this.clock.t;
    this.actions = []; this.notice = ''; this.resetEngines();
  }
  resetEngines() { this.eng = { cons: new Engine(this.g, 'cons', this.lat, 1.0), opt: new Engine(this.g, 'opt', this.lat) }; for (const e of Object.values(this.eng)) e.start(this.tStart); }
  get t() { return this.clock.t; }
  sync() { for (const e of Object.values(this.eng)) e.advance(this.clock.t); }
  tick(dt) { this.clock.tick(dt); this.sync(); }
  seek(t) {
    t = this.clock.clamp(t);
    if (t < this.clock.t - 1e-9) {
      const keep = this.actions.filter((a) => a.t <= t + 1e-9), dropped = this.actions.length - keep.length;
      this.actions = []; this.resetEngines(); for (const a of keep) this._apply(a);
      if (dropped) this.notice = `Rewound: ${dropped} action(s) after this time were discarded and the session re-simulated.`;
    }
    this.clock.seek(t); this.sync();
  }
  jump(kind, dir = 1) { const m = dir >= 0 ? this.clock.next(kind) : this.clock.prev(kind); if (!m) return null; this.clock.pause(); this.seek(m.t); return m; }
  reset() { this.actions = []; this.resetEngines(); this.clock.pause(); this.clock.seek(this.tStart); this.sync(); }
  _apply(a) {
    let res = null;
    for (const e of Object.values(this.eng)) {
      e.advance(a.t);
      const r = a.kind === 'place' ? e.place(a.t, a.s, a.side, a.px, a.qty, a.qa ?? 0) : a.kind === 'cancel' ? e.cancel(a.t, a.oid) : e.take(a.t, a.s, a.side, a.qty, a.limit);
      res = res || r;
    }
    this.actions.push(a); return res;
  }
  act(a) {
    this.sync(); const t = this.clock.t;
    if (t >= this.g.final) return { ok: false, reason: 'the game is over' };
    return this._apply({ ...a, t, ...(a.kind === 'place' ? { qa: this.qa } : {}) }) || { ok: false };
  }
  cancelAll() { const open = [...this.eng.cons.orders.values()].filter((o) => (o.status === 'pending' || o.status === 'resting') && o.cancelEff === null); for (const o of open) this.act({ kind: 'cancel', oid: o.oid }); return open.length; }
  get over() { return this.clock.t >= this.g.final; }
  orders() {
    const m = new Map();
    for (const [b, e] of Object.entries(this.eng)) for (const o of e.orders.values()) { const r = m.get(o.oid) || { oid: o.oid, s: o.s, side: o.side, px: o.px, qty: o.qty, placed: o.placed }; r[b] = { status: o.view().status, filled: r2(o.filled), reason: o.reason }; m.set(o.oid, r); }
    return [...m.values()];
  }
  openOrders(s = null) { return this.orders().filter((o) => (s === null || o.s === s) && ['pending', 'resting', 'cancelling'].some((x) => o.cons.status === x || o.opt.status === x)); }
  settleIfOver() { if (this.over && this.g.noWins.every((v) => v !== null)) for (const e of Object.values(this.eng)) if (!e.settled) e.settle(this.g.noWins); }
  scorecard() {
    this.settleIfOver(); const out = {};
    for (const [b, e] of Object.entries(this.eng)) {
      if (!e.settled) continue; const buys = new Map();
      for (const f of e.fills) { if (f.side !== 'bid') continue; const x = buys.get(f.s) || [0, 0, 0]; x[0] += f.qty; x[1] += f.qty * f.px / 100; x[2] += f.fee; buys.set(f.s, x); }
      let hold = 0; for (const [s, [q, c, fe]] of buys) hold += q * (this.g.noWins[s] ? 1 : 0) - c - fe;
      out[b] = { total: e.settled.total, hold, fees: e.fees, maxDd: e.maxdd, underwaterS: e.underwater, byStrike: e.settled.byStrike, nFills: e.fills.length };
    }
    return Object.keys(out).length ? out : null;
  }
}
