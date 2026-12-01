import test from 'node:test'; import assert from 'node:assert/strict';
import { Engine, feeUsd, Clock, Game, Session, cross50, fairOver, bisectRight } from '../../web/js/engine.js';
import { Fake, pack, STATS } from './helpers.mjs';
const T0 = 1000;
const eng = (f, b = 'cons', lat = 1) => { const e = new Engine(f, b, lat, 1); e.start(T0); return e; };
const near = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) <= e, `${a} vs ${b}`);
const qty = (e) => e.fills.reduce((a, x) => a + x.qty, 0);

test('fee rounds up to the cent per fill', () => {
  assert.equal(feeUsd(100, 50, true), 0.44); assert.equal(feeUsd(100, 50, false), 1.75); assert.equal(feeUsd(1, 50, true), 0.01); assert.equal(feeUsd(0, 50, true), 0);
  const e = eng(new Fake({ prints: { 0: [[1005, 39, 1], [1006, 39, 1]] } })); e.place(T0, 0, 'bid', 40, 10); e.advance(1010);
  assert.equal(e.fills.length, 2); assert.ok(e.fills.every((x) => x.fee === 0.01)); near(e.fees, 0.02);
});
test('conservative strictly through, optimistic at-or-through', () => {
  const pr = { 0: [[1005, 40, 50]] }, c = eng(new Fake({ prints: pr }), 'cons'), o = eng(new Fake({ prints: pr }), 'opt');
  for (const e of [c, o]) { e.place(T0, 0, 'bid', 40, 30); e.advance(1010); }
  assert.equal(qty(c), 0); assert.equal(qty(o), 30);
  const c2 = eng(new Fake({ prints: { 0: [[1005, 39, 50]] } }), 'cons'); c2.place(T0, 0, 'bid', 40, 30); c2.advance(1010); assert.equal(qty(c2), 30); assert.equal(c2.fills[0].px, 40);
});
test('offer side mirrors', () => {
  const f = new Fake({ prints: { 0: [[1005, 45, 10], [1006, 46, 10]] }, l1: { 0: [40, 50, null, null] } }), c = eng(f, 'cons'), o = eng(f, 'opt');
  for (const e of [c, o]) { e.place(T0, 0, 'offer', 45, 100); e.advance(1010); }
  assert.equal(qty(c), 10); assert.equal(qty(o), 20); assert.equal(c.pos.get(0)[0], -10);
});
test('prints consumed once across orders; partial fills', () => {
  const e = eng(new Fake({ prints: { 0: [[1005, 38, 60]] } })); e.place(T0, 0, 'bid', 40, 50); e.place(T0, 0, 'bid', 40, 50); e.advance(1010);
  assert.equal(qty(e), 60); assert.deepEqual([...e.orders.values()].map((o) => o.filled), [50, 10]);
});
test('latency: prints before arrival do not fill', () => {
  const e = eng(new Fake({ prints: { 0: [[1000.5, 30, 100], [1002, 30, 100]] } }), 'opt'); e.place(T0, 0, 'bid', 40, 100); e.advance(1010);
  assert.equal(e.fills.length, 1); assert.equal(e.fills[0].t, 1002);
});
test('post-only rejects at entry and at arrival', () => {
  const e = eng(new Fake({ l1: { 0: [40, 44, null, null] } }));
  assert.equal(e.place(T0, 0, 'bid', 44, 10).ok, false); assert.equal(e.place(T0, 0, 'offer', 40, 10).ok, false);
  const e2 = eng(new Fake({ l1: { 0: (t) => (t < 1000.5 ? [40, 44, null, null] : [40, 43, null, null]) } })); assert.ok(e2.place(T0, 0, 'bid', 43, 10).ok); e2.advance(1005);
  assert.equal(e2.orders.get(1).status, 'rejected'); assert.equal(e2.fills.length, 0);
});
test('cancel race: cons fills inside the ambiguity window, opt does not', () => {
  const f = new Fake({ prints: { 0: [[1004.5, 30, 100]] } }), c = eng(f, 'cons'), o = eng(f, 'opt');
  for (const e of [c, o]) { e.place(T0, 0, 'bid', 40, 100); e.advance(1003); e.cancel(1003, 1); e.advance(1010); }
  assert.equal(qty(c), 100); assert.equal(qty(o), 0); assert.equal(o.orders.get(1).status, 'cancelled'); assert.equal(c.orders.get(1).status, 'filled');
});
test('takers: sizes known cap; unknown cons print-supported, opt full; limit respected', () => {
  const e = eng(new Fake({ sizesKnown: true, hasPrints: false, l1: { 0: [40, 44, 500, 70] } }), 'cons'); e.take(T0, 0, 'buy', 100, 45); e.advance(1010);
  assert.equal(e.fills[0].qty, 70); assert.equal(e.fills[0].fee, feeUsd(70, 44, false)); assert.equal(e.takerShort, 30);
  const f = new Fake({ prints: { 0: [[1002, 44, 25], [1003, 50, 99]] } }), c = eng(f, 'cons'), o = eng(f, 'opt');
  for (const x of [c, o]) { x.take(T0, 0, 'buy', 100, 45); x.advance(1020); }
  assert.equal(qty(c), 25); assert.equal(qty(o), 100);
  const m = eng(new Fake(), 'opt'); m.take(T0, 0, 'buy', 10, 43); m.advance(1010); assert.equal(m.fills.length, 0);
});
test('accounting: avg cost, realized, short, mark zero when nothing bid, settlement', () => {
  const f = new Fake({ prints: { 0: [[1002, 38, 100], [1003, 50, 100]] }, l1: { 0: [47, 52, null, null] } }), e = eng(f, 'opt');
  e.place(T0, 0, 'bid', 40, 100); e.place(T0, 0, 'offer', 50, 60); e.advance(1010);
  assert.deepEqual(e.pos.get(0), [40, 0.4]); near(e.realized, 6, 1e-9);
  const s = e.summary(1010); near(s.total, s.realized + s.unrealized - s.fees, 0.011);
  const g = new Fake({ prints: { 0: [[1002, 30, 10]] }, l1: { 0: (t) => (t < 1500 ? [40, 44, null, null] : [null, 1, null, null]) } }), h = eng(g, 'opt'); h.place(T0, 0, 'bid', 40, 10); h.advance(1010);
  near(h.mark(1010), 4); assert.equal(h.mark(1600), 0);
  const k = eng(new Fake({ prints: { 0: [[1002, 30, 100]] }, l1: { 0: (t) => (t < 1020 ? [40, 44, null, null] : [10, 14, null, null]) } }), 'opt'); k.place(T0, 0, 'bid', 40, 100); k.advance(1100);
  assert.ok(k.maxdd > 25 && k.underwater > 0); near(k.settle({ 0: true }).total, 100 - 40 - k.fees);
});
test('result does not depend on tick size (deterministic)', () => {
  const run = (step) => {
    const f = new Fake({ prints: { 0: Array.from({ length: 60 }, (_, i) => [1002 + i * 1.7, 36 + (i % 5), 7]), 1: Array.from({ length: 50 }, (_, i) => [1003 + i * 2.1, 60 - (i % 4), 9]) }, l1: { 0: [40, 44, null, null], 1: [58, 62, null, null] } });
    const e = eng(f, 'cons'); e.place(T0, 0, 'bid', 40, 80); e.place(T0, 1, 'bid', 59, 40); e.place(T0, 0, 'offer', 43, 30);
    for (let t = T0; t < 1150;) { t += step; e.advance(t); } return JSON.stringify(e.fills);
  };
  assert.equal(run(0.25), run(7.5)); assert.equal(run(0.25), run(60)); assert.ok(JSON.parse(run(60)).length > 3);
});
test('quote-cross source uses displayed size, strict vs at', () => {
  const snaps = { 0: [[1005, 38, 41, 100, 40], [1006, 38, 40, 100, 25], [1007, 38, 39, 100, 60]] };
  const f = new Fake({ hasPrints: false, sizesKnown: true, snaps, l1: { 0: [38, 41, 100, 40] } }), c = eng(f, 'cons'), o = eng(f, 'opt');
  for (const e of [c, o]) { e.place(T0, 0, 'bid', 40, 100); e.advance(1010); }
  assert.equal(qty(o), 85); assert.equal(qty(c), 60);
});
test('clock: speed, cap, clamp, marks', () => {
  const marks = [{ t: 100, kind: 'tip' }, { t: 150, kind: 'timeout' }, { t: 200, kind: 'half' }];
  const c = new Clock(0, 300, marks, 10); c.tick(1); assert.equal(c.t, 10); c.play(); c.setSpeed(10); assert.equal(c.tick(0.5), 15);
  const d = new Clock(0, 3000, marks, 0); d.play(); d.setSpeed(30); d.tick(600); assert.equal(d.t, 60);
  const e = new Clock(0, 50, marks, 40); e.play(); e.setSpeed(30); e.tick(1); assert.equal(e.t, 50); assert.equal(e.playing, false);
  const m = new Clock(0, 300, marks, 160); assert.equal(m.next('timeout'), null); assert.equal(m.prev('timeout').t, 150); assert.equal(m.next('half').t, 200);
});
test('pin helpers', () => {
  const TOT = { 140.5: 0.7, 141.5: 0.62, 142.5: 0.52, 143.5: 0.43, 144.5: 0.33 };
  near(cross50(Object.entries(TOT).map(([k, v]) => [+k, v])), 142.5 + 0.02 / 0.09, 1e-9); assert.equal(cross50([[1, 0.4], [2, 0.3]]), null);
  assert.deepEqual(fairOver(TOT, 142.5), [0.52, 'exact']); const [p, how] = fairOver(TOT, 142.0); assert.equal(how, 'interp'); near(p, 0.57, 1e-9);
  assert.deepEqual(fairOver(TOT, 150.5), [null, null]); assert.deepEqual(fairOver({ 140.5: 0.7, 150.5: 0.3 }, 145.5), [null, null]);
});

// ---- real packs
const H = pack('h2_26NOV16CLMBNW.json.gz'), LD = pack('ld_2026-11-26_26NOV26GTWNTEX.json.gz');
test('no look-ahead: every datum used at t is <= t', () => {
  const g = new Game(H, STATS), half = g.half;
  for (const t of [-100, 600, half - 1, half + 5, half + 1200]) {
    const st = g.stateAt(t); if (st) assert.ok(st.age >= 0);
    for (let s = 0; s < g.n; s++) { const a = g.l1Age(s, t); if (a !== null) assert.ok(a >= 0); }
    const r = g.pinRow(t); if (r) assert.ok(r.age >= 0);
    for (const p of g.printsLast(t, 50)) assert.ok(p[0] <= t);
    for (let i = 0; i < bisectRight(g.playT, t); i++) assert.ok(g.plays[i].t <= t);
  }
  assert.ok(g.pinRow(g.pin.tt[0] - 1) === null);
});
test('gap at the half equals I/S - 2 and pinnacle view aligns', () => {
  const g = new Game(H, STATS), t = g.half + 5, pa = g.paceAt(t); near(pa.gap, ((pa.implied - pa.score) / (40 - pa.elapsed)) / (pa.score / pa.elapsed) - 1, 1e-9); assert.ok(pa.elapsed >= 20 && pa.elapsed < 21);
  const v = g.pinView(t, pa.implied, null); assert.ok(v.covered && v.live && v.totalLine > 100); assert.ok(Math.abs(v.gapPts) < 5);
  assert.equal(new Game({ ...H, pin: null }, STATS).pinView(0, null, null).covered, false);
});
test('session: rewind discards later actions and replays deterministically', () => {
  const g = new Game(H, STATS), s = new Session(g); s.seek(g.half);
  assert.ok(s.act({ kind: 'place', s: 3, side: 'bid', px: 44, qty: 200 }).ok); s.clock.setSpeed(30); s.clock.play();
  for (let i = 0; i < 400; i++) s.tick(0.25);
  const a = s.eng.opt.fills.length, tA = s.t, totA = s.eng.opt.summary(s.t).total; s.seek(g.half + 600); assert.equal(s.actions.length, 1);
  for (let i = 0; i < 200; i++) s.tick(0.5); s.seek(tA - 1e-6 > s.t ? tA : s.t);
  s.clock.seek(tA); s.sync(); near(s.eng.opt.summary(tA).total, totA, 1e-6); assert.equal(s.eng.opt.fills.length, a);
  s.seek(g.half - 1); assert.equal(s.actions.length, 0); assert.equal(s.eng.cons.fills.length, 0);
});
test('session: game over blocks actions and yields a scorecard', () => {
  const g = new Game(H, STATS), s = new Session(g); s.seek(g.half); s.act({ kind: 'place', s: 3, side: 'bid', px: 44, qty: 200 }); s.seek(g.final + 1);
  assert.equal(s.act({ kind: 'place', s: 0, side: 'bid', px: 10, qty: 1 }).ok, false); const sc = s.scorecard(); assert.ok(sc && sc.cons && sc.opt); near(sc.cons.total, sc.cons.hold, 0.5);
});

// ---- parity with the Python reference engine
import fs from 'node:fs'; import path from 'node:path'; import { HERE } from './helpers.mjs';
const FX = JSON.parse(fs.readFileSync(path.join(HERE, 'fixtures', 'parity.json')));
for (const [name, fx] of Object.entries(FX)) test(`parity with fills.py on ${name}`, () => {
  const g = new Game(pack(fx.pack), STATS);
  for (const b of ['cons', 'opt']) {
    const e = new Engine(g, b, 1.0, 1.0, fx.scen.qa || 0); e.start(fx.scen.start);
    for (const a of fx.scen.actions) { e.advance(a.t); if (a.kind === 'place') e.place(a.t, a.s, a.side, a.px, a.qty); else if (a.kind === 'cancel') e.cancel(a.t, a.oid); else e.take(a.t, a.s, a.side, a.qty, a.limit); }
    e.advance(fx.scen.end); const x = fx.expect[b], s = e.summary(fx.scen.end);
    assert.equal(e.fills.length, x.fills.length, `${b} fill count`);
    e.fills.forEach((f, i) => { const y = x.fills[i]; assert.deepEqual([f.s, f.side, f.px, f.qty, f.maker, f.how], [y[1], y[2], y[3], y[4], y[5], y[7]]); near(f.t, y[0], 1e-6); near(f.fee, y[6], 1e-9); });
    near(s.cash, x.cash, 1e-6); near(s.fees, x.fees, 1e-9); near(s.realized, x.realized, 1e-6); near(s.total, x.total, 1e-6); near(s.maxDd, x.maxdd, 1e-6); near(s.underwaterS, x.underwater, 1e-9); assert.equal(e.eq.length, x.neq);
    for (const [k, v] of Object.entries(x.statuses)) assert.equal(e.orders.get(+k).view().status, v);
  }
});

// ---- queue position (optimistic bound) and multi-market mapping
test('queue ahead: prints at our price first work through the queue; through-prints fill fully; cons ignores the queue', () => {
  const f = new Fake({ prints: { 0: [[1002, 40, 60], [1003, 40, 60]] }, l1: { 0: [40, 44, null, null] } });
  const o = new Engine(f, 'opt', 1, 1, 100); o.start(T0); o.place(T0, 0, 'bid', 40, 50); o.advance(1010);
  assert.equal(qty(o), 20);                                           // 100 ahead: first print eats 60, second eats 40 and leaves 20 for us
  const g = new Fake({ prints: { 0: [[1002, 39, 60]] }, l1: { 0: [40, 44, null, null] } }), p = new Engine(g, 'opt', 1, 1, 100); p.start(T0); p.place(T0, 0, 'bid', 40, 50); p.advance(1010); assert.equal(qty(p), 50);
  const c = new Engine(f, 'cons', 1, 1, 100); c.start(T0); c.place(T0, 0, 'bid', 40, 50); c.advance(1010); assert.equal(qty(c), 0);
  const h = new Engine(new Fake({ prints: { 0: [[1002, 41, 60]] }, l1: { 0: [40, 44, null, null] } }), 'opt', 1, 1, 100); h.start(T0); h.place(T0, 0, 'bid', 41, 50); h.advance(1010); assert.equal(qty(h), 50);   // improving the touch: nobody ahead
});
test('queue ahead uses the displayed size when the source has sizes', () => {
  const f = new Fake({ sizesKnown: true, prints: { 0: [[1002, 40, 150]] }, l1: { 0: [40, 44, 100, 80] } });
  const e = new Engine(f, 'opt', 1, 1, 0); e.start(T0); e.place(T0, 0, 'bid', 40, 80); e.advance(1010); assert.equal(qty(e), 50);   // 100 displayed ahead, 150 printed
});
const mkq = (nb, na) => ({ t: [-50], nb: [nb], na: [na] });
function packMulti() {
  return { id: 'x', title: 'Aa at Hh', home: 'Hh', away: 'Aa', tip: 0, t0: -100, t1: 5000, sizes_known: false, has_prints: true, strikes: [141.5, 5.5, 5.5, 0, 0],
    contracts: [{ m: 'total', k: 141.5 }, { m: 'spread', k: 5.5, side: 'home' }, { m: 'spread', k: 5.5, side: 'away' }, { m: 'ml', k: 0, side: 'home' }, { m: 'ml', k: 0, side: 'away' }], no_wins: [false, false, false, false, false],
    q: [mkq(48, 50), mkq(38, 40), mkq(78, 80), mkq(28, 30), mkq(68, 70)], pr: [null, null, null, null, null], st: { t: [0], per: [1], clk: [600], h: [10], a: [8] }, plays: [], ml: {},
    pin: { meta: { n_live: 5 }, t: [0], ml: [0.7], tot: [{ '141.5': 0.5 }], sp: [{ '-5.5': 0.6, '5.5': 0.2 }], live: [1], susp: [0] } };
}
test('Pinnacle fair for spread / moneyline contracts maps the home-covers ladder correctly', () => {
  const g = new Game(packMulti(), STATS);
  assert.deepEqual(g.pinFairYes(0, 0), [0.5, 'exact']);
  near(g.pinFairYes(1, 0)[0], 0.6, 1e-12);          // home wins by > 5.5  = home covers -5.5
  near(g.pinFairYes(2, 0)[0], 0.8, 1e-12);          // away wins by > 5.5  = 1 - home covers +5.5
  near(g.pinFairYes(3, 0)[0], 0.7, 1e-12); near(g.pinFairYes(4, 0)[0], 0.3, 1e-12);
  assert.equal(g.short(1), 'HH 5.5'); assert.equal(g.label(2), 'Aa by >5.5');
});
test('spread ladder: implied margin, team totals and monotonicity check', () => {
  const p = packMulti(); p.contracts = [{ m: 'total', k: 140.5 }, { m: 'total', k: 141.5 }, { m: 'spread', k: 4.5, side: 'home' }, { m: 'spread', k: 8.5, side: 'home' }, { m: 'spread', k: 4.5, side: 'away' }, { m: 'spread', k: 8.5, side: 'away' }];
  p.strikes = [140.5, 141.5, 4.5, 8.5, 4.5, 8.5]; p.no_wins = p.strikes.map(() => false);
  // YES mids: totals 0.54 / 0.46 -> 50% at 141.0 ; home by>4.5 = 0.55, by>8.5 = 0.35; away by>4.5 = 0.20 (-> home>-4.5 = 0.80), by>8.5 = 0.06
  p.q = [mkq(45, 47), mkq(53, 55), mkq(44, 46), mkq(64, 66), mkq(79, 81), mkq(93, 95)]; p.pr = p.q.map(() => null); p.pin = null;
  const g = new Game(p, STATS), sc = g.spreadCalcs(0);
  near(sc.I, 141.0, 1e-9); assert.ok(sc.M > 4.5 && sc.M < 8.5); near(sc.M, 4.5 + (0.55 - 0.5) / (0.55 - 0.35) * 4, 1e-9);
  near(sc.homeTT, (sc.I + sc.M) / 2, 1e-12); near(sc.awayTT, (sc.I - sc.M) / 2, 1e-12); assert.equal(sc.violations, 0);
});
test('Pinnacle home margin has the right sign (favourite = positive home margin)', () => {
  const p = packMulti(); p.pin = { meta: { n_live: 5 }, t: [0], ml: [0.6], tot: [{ '141.5': 0.5 }], sp: [{ '-5.5': 0.4, '5.5': 0.8 }], live: [1], susp: [0] };
  const g = new Game(p, STATS); near(g.pinView(10, null, null).homeMargin, -5.5 + 0.3 / 0.4 * 11, 1e-9); assert.ok(g.pinView(10, null, null).homeMargin > 0);
});
