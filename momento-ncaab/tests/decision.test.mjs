import test from 'node:test'; import assert from 'node:assert/strict'; import { createRequire } from 'node:module';
const D = createRequire(import.meta.url)('../web/decision.js');
const near = (a, b, e = 1e-6) => assert.ok(Math.abs(a - b) < e, `${a} vs ${b}`);
// Utah State - USC, 10:59 left, 58-53; under 154.5 (ticker -155); best No bid 37c x 29, then 832.98 at 36c, deeper book below tolerance
const BOOK = [[0.37, 29], [0.36, 832.98], [0.35, 400], [0.34, 500], [0.30, 800]];
const SCORE = { S: 111, m: 10 + 59 / 60, period: 2, state: 'in', ageS: 3, timeout: false };
const inp = (o = {}) => ({ mode: 'entry', ticker: 'KXNCAAMBTOTAL-26NOV26USUUSC-155', strike: 154.5, teams: 'UTAH STATE–USC', Q: 1050, book: { bids: BOOK, asks: [[0.40, 2000]], ageS: 0.8 }, score: SCORE, ...o });

test('fixture 1: 82% exitable within 1c, 861.98 sellable, 188.02 outside', () => {
  const c = D.exitCapacity(BOOK, 1050, 1);
  near(c.within_qty, 861.98); near(c.exit_qty, 861.98); near(c.pct, 82.0933, 1e-3); near(c.outside, 188.02); assert.equal(c.best_c, 37); near(c.best_qty, 29);
  near(c.avg_c, (37 * 29 + 36 * 832.98) / 861.98, 1e-9);                                        // size-weighted exit price of the executable slice
  const html = D.buildCard(inp());
  assert.match(html, /82% EXITABLE WITHIN 1¢ NOW/); assert.match(html, /862 of 1,050 contracts/); assert.match(html, /188 outside tolerance/); assert.match(html, /best bid 37¢/);
  assert.match(html, /UNDER 154\.5 · UTAH STATE–USC · 1,050 CONTRACTS/); assert.match(html, /dc amber/);                    // never a green "good trade" style
});
test('fixture 1: scoring sentence 44 points in 10:59, 4.01/min, 4.7% above 3.83/min', () => {
  const s = D.scoring(154.5, 111, 10 + 59 / 60, 2, 'in');
  assert.equal(s.H, 44); near(s.r_req, 4.006, 1e-3); near(s.r_obs, 3.825, 1e-3); near(s.acc, 4.7, 0.06);
  assert.equal(D.scoringSentence(s), 'Over needs 44 points in 10:59 — 4.01/min, only 4.7% above the 3.83/min observed.');
  assert.match(D.buildCard(inp()), /Over needs 44 points in 10:59 — 4\.01\/min, only 4\.7% above the 3\.83\/min observed\./);
});
test('fixture 2: quantity 100 on the same book is 100/100 within 1c though only 29 sell at the best bid', () => {
  const c = D.exitCapacity(BOOK, 100, 1); assert.equal(c.exit_qty, 100); assert.equal(c.pct, 100); near(c.best_qty, 29);
  const html = D.buildCard(inp({ Q: 100 })); assert.match(html, /100% EXITABLE WITHIN 1¢ NOW/); assert.match(html, /100 of 100 contracts/); assert.match(html, /best bid <b>37¢ × 29<\/b>/); assert.match(html, /dc neutral/);
});
test('fixture 3: all 1,050 at 37c updates to 100%', () => {
  const c = D.exitCapacity([[0.37, 1050]], 1050, 1); assert.equal(c.pct, 100); assert.equal(c.outside, 0); assert.equal(c.exit_qty, 1050);
});
test('fixture 4: a falling bid keeps 100% capacity but shows the worse price and dollars', () => {
  const hi = D.exitCapacity([[0.37, 1050]], 1050, 1), lo = D.exitCapacity([[0.30, 1200]], 1050, 1);
  assert.equal(hi.pct, 100); assert.equal(lo.pct, 100); near(lo.avg_c, 30); assert.ok(lo.net_usd < hi.net_usd - 70);          // 7c lower on 1,050 contracts is ~$73 worse
  const m = D.compute({ ...inp({ mode: 'manage', held: 1050, basisC: 41.5, book: { bids: [[0.30, 1200]], asks: [[0.33, 100]], ageS: 1 } }) });
  assert.ok(m.manage.pnl_usd < hi.net_usd - 1050 * 0.415 - 70); assert.ok(m.manage.pnl_usd < -100);
  assert.match(D.buildCard(inp({ mode: 'manage', held: 1050, basisC: 41.5, book: { bids: [[0.30, 1200]], asks: [[0.33, 100]], ageS: 1 } })), /100% EXITABLE[\s\S]*P&amp;L <b class="neg">-\$/);
});
test('partial depth: tolerance boundary level is included; deeper levels are not', () => {
  const c = D.exitCapacity([[0.37, 10], [0.36, 10], [0.35, 1000]], 100, 1); near(c.within_qty, 20); assert.equal(c.exit_qty, 20); near(c.pct, 20);
  const html = D.buildCard(inp({ Q: 100, book: { bids: [[0.37, 10], [0.36, 10], [0.35, 1000]], asks: [[0.40, 500]], ageS: 1 } })); assert.match(html, /dc red/);   // under 50% exitable
  const f = D.exitCapacity([[0.37, 10]], 100, 1); assert.equal(f.full.depth_ok, false); near(f.full.unpriced, 90);
});
test('stale book replaces the headline; missing book and ticker mismatch are explicit', () => {
  assert.match(D.buildCard(inp({ book: { bids: BOOK, asks: [], ageS: 7 } })), /EXIT DEPTH UNVERIFIED/);
  assert.doesNotMatch(D.buildCard(inp({ book: { bids: BOOK, asks: [], ageS: 7 } })), /EXITABLE WITHIN/);
  assert.match(D.buildCard(inp({ book: null, bookState: 'missing' })), /NO BOOK/);
  assert.match(D.buildCard(inp({ bookState: 'mismatch', mismatchReason: 'book is for another ticker' })), /TICKER MISMATCH/);
  assert.match(D.buildCard(inp({ bookState: 'loading', book: null })), /loading book/);
});
test('stale score suppresses only the acceleration sentence, and a timeout does not count as stale', () => {
  const html = D.buildCard(inp({ score: { ...SCORE, ageS: 60 } })); assert.match(html, /SCORE STALE/); assert.doesNotMatch(html, /Over needs/); assert.match(html, /82% EXITABLE/);
  assert.match(D.buildCard(inp({ score: { ...SCORE, ageS: 60, timeout: true } })), /Over needs 44 points/);
});
test('scoring states: halftime clock preserved, crossed strike, overtime, pregame, regulation end', () => {
  assert.equal(D.mmss(20), '20:00'); const h = D.scoring(150.5, 65, 20, 1, 'in'); assert.equal(h.H, 86); near(h.r_obs, 3.25); near(h.acc, 100 * (86 / 20 / 3.25 - 1), 1e-9);
  assert.equal(D.scoring(150.5, 151, 5, 2, 'in').state, 'CROSSED'); assert.equal(D.scoring(150.5, 140, 0, 3, 'in').state, 'OVERTIME');
  assert.equal(D.scoring(150.5, 0, 40, 1, 'pre').state, 'PREGAME'); assert.equal(D.scoring(150.5, 140, 0, 2, 'in').state, 'REG_END'); assert.equal(D.scoring(150.5, 150, 3, 2, 'post').state, 'FINAL');
});
test('entry mode: round trip cost = all-in ask minus immediate resale net, in cents and dollars', () => {
  const r = D.compute(inp({ Q: 100, book: { bids: [[0.37, 100]], asks: [[0.40, 100]], ageS: 1 } }));
  const ask = D.buyCost([[0.40, 100]], 100), sell = D.walk([[0.37, 100]], 100);
  near(r.entry.all_in_c, ask.all_in_c); near(r.entry.resale_c, 100 * sell.net / 100); near(r.entry.rt_c, ask.all_in_c - 100 * sell.net / 100); near(r.entry.rt_usd, ask.total_usd - sell.net);
  assert.ok(r.entry.rt_c > 3);                                                                                       // spread 3c plus both fees
});
test('manage mode: break-even under probability equals sell value per contract; no held quantity is explicit', () => {
  const r = D.compute(inp({ mode: 'manage', held: 500, basisC: 40, Q: 800, book: { bids: [[0.37, 600]], asks: [[0.40, 10]], ageS: 1 } }));
  assert.equal(r.manage.qty, 500); near(r.manage.p_breakeven, D.walk([[0.37, 600]], 500).net / 500);                // trim is capped at the held quantity
  assert.match(D.buildCard(inp({ mode: 'manage', held: 0, manualInventory: true })), /No held quantity entered[\s\S]*account feed offline/);
});
test('fractional quantities stay fractional until display', () => {
  const c = D.exitCapacity([[0.37, 29.5], [0.365, 70.25]], 99.75, 1); near(c.within_qty, 99.75); near(c.pct, 100);
});
