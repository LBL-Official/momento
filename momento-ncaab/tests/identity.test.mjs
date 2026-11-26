import test from 'node:test'; import assert from 'node:assert/strict'; import { createRequire } from 'node:module';
const { resolve } = createRequire(import.meta.url)('../web/identity.js');
const rung = (k, t) => ({ ticker: t || `KXNCAAMBTOTAL-26NOV26MDSDSU-${Math.round(k)}`, strike: k });
const mk = (strikes, id = '1') => ({ games: [{ espn: { id }, rungs: strikes.map(k => rung(k)) }, { espn: { id: '2' }, rungs: [rung(139.5, 'KXNCAAMBTOTAL-26NOV26OTHER-140')] }] });
const sel = { gid: '1', ticker: 'KXNCAAMBTOTAL-26NOV26MDSDSU-146', strike: 145.5, side: 'NO' };

test('selected 145.5 stays 145.5 after refresh with reordered rows', () => {
  const r = resolve({ games: [{ espn: { id: '1' }, rungs: [rung(150.5), rung(145.5), rung(140.5)] }] }, sel);
  assert.equal(r.ok, true); assert.equal(r.rung.strike, 145.5);
});
test('new strike created above/below does not move the selection', () => {
  const r = resolve(mk([140.5, 145.5, 146.5, 150.5, 139.5]), sel); assert.equal(r.ok, true); assert.equal(r.rung.strike, 145.5);
});
test('contract that vanished is suppressed, never replaced by another strike (the 139.5 header)', () => {
  const r = resolve(mk([139.5, 150.5]), sel); assert.equal(r.ok, false); assert.match(r.reason, /no longer listed/);
});
test('ticker re-pointed to a different strike is a mismatch', () => {
  const s = { games: [{ espn: { id: '1' }, rungs: [{ ticker: sel.ticker, strike: 139.5 }] }] };
  const r = resolve(s, sel); assert.equal(r.ok, false); assert.match(r.reason, /strike changed/);
});
test('same ticker under a different ESPN game is a mismatch', () => {
  const r = resolve(mk([145.5], '2'), sel); assert.equal(r.ok, false);
});
test('order book for another ticker or strike is rejected', () => {
  const s = mk([145.5, 139.5]);
  assert.equal(resolve(s, sel, { ticker: 'KXNCAAMBTOTAL-26NOV26MDSDSU-140', strike: 139.5 }).ok, false);
  assert.equal(resolve(s, sel, { ticker: sel.ticker, strike: 139.5 }).ok, false);
  assert.equal(resolve(s, sel, { ticker: sel.ticker, strike: 145.5 }).ok, true);
});
test('no selection is never actionable', () => { assert.equal(resolve(mk([145.5]), null).ok, false); });
