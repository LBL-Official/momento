import fs from 'node:fs'; import zlib from 'node:zlib'; import path from 'node:path'; import { fileURLToPath } from 'node:url';
export const HERE = path.dirname(fileURLToPath(import.meta.url));
export const pack = (f) => JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(HERE, 'fixtures', f))));
export const STATS = { priors: { p2: 0.5117, p3: 0.332, pf: 0.7053 } };
// synthetic feed (same interface as Game)
export class Fake {
  constructor({ prints = {}, l1 = {}, hasPrints = true, sizesKnown = false, snaps = {} } = {}) { Object.assign(this, { prints, _l1: l1, hasPrints, sizesKnown, snaps }); }
  l1(s, t) { const v = this._l1[s] ?? [40, 44, null, null]; return typeof v === 'function' ? v(t) : v; }
  printsBetween(s, a, b) { return (this.prints[s] || []).map(([t, px, c], i) => [i, t, px, c]).filter(([, t]) => t > a && t <= b); }
  snapshotsBetween(s, a, b) { return (this.snaps[s] || []).filter((x) => x[0] > a && x[0] <= b); }
}
