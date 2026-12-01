/* PRIVATE market layer: ladder, market-implied total, market gap, NO prices, spreads, fills. Present ONLY in the private build. */
(() => {
  const U = GAP.util, $ = U.$, fx = U.fx, pc = U.pc, sg = U.sg, cls = U.cls, css = U.css, H = GAP.hooks;
  let A, MK;
  const fee = (p, taker) => { p /= 100; return p > 0 && p < 1 ? Math.ceil(Math.round((taker ? .07 : .0175) * 100 * p * (1 - p) * 100, 6)) / 100 : 0; };
  const norm = (x, mu, sd) => Math.exp(-.5 * ((x - mu) / sd) ** 2) / (sd * Math.sqrt(2 * Math.PI));
  const ncdf = z => { const t = 1 / (1 + .2316419 * Math.abs(z)), d = .3989423 * Math.exp(-z * z / 2), p = d * t * (.3193815 + t * (-.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274)))); return z > 0 ? 1 - p : p; };
  // entry P&L at settlement (cents per contract, fee included) for a fill at the bid / mid / ask. Bid and mid are resting (maker fee); ask crosses (taker fee).
  const entry = (r, basis) => basis === 'ask' ? r[2] : basis === 'mid' ? (r[1] + r[2]) / 2 : r[1];
  const pnl = (r, basis) => { const e = entry(r, basis); return 100 * r[3] - e - fee(e, basis === 'ask'); };
  GAP.ext.init = a => { A = a; MK = a.M.market; A.games.forEach(g => { g.k = MK[g.id]; if (g.k && g.k.sd == null) { g.k.sd = 11.5; g.k.sdAssumed = 1; } }); A.f.basis = 'bid'; const mg = A.games.filter(g => g.k).map(g => g.k.g * 100); A.mdef = { kmin: -99, kmax: 99, nmin: 1, nmax: 99, mgmin: Math.floor(Math.min(...mg)) - 1, mgmax: Math.ceil(Math.max(...mg)) + 1, spmax: 99 }; Object.assign(A.f, A.mdef); };
  H.filters.push(f => `<div class="note" style="margin:8px 0 4px;color:var(--r)">Order-book filters</div>
    <div class="f"><label>Market gap %</label><input type="number" data-k="mgmin" value="${f.mgmin}"><input type="number" data-k="mgmax" value="${f.mgmax}"></div>
    <div class="f"><label>NO bid ¢</label><input type="number" data-k="nmin" value="${f.nmin}"><input type="number" data-k="nmax" value="${f.nmax}"></div>
    <div class="f"><label>Strike − line</label><input type="number" data-k="kmin" value="${f.kmin}"><input type="number" data-k="kmax" value="${f.kmax}"></div>
    <div class="f"><label>Max spread ¢</label><input type="number" data-k="spmax" value="${f.spmax}"><span></span></div>
    <div class="f"><label>Fill basis</label><select data-k="basis" style="grid-column:2/4;text-align:left"><option value="bid">resting at the NO bid</option><option value="mid">at the mid</option><option value="ask">crossing the ask</option></select></div>`);
  H.pass.push((g, f) => { const k = g.k; if (!k) return Object.keys(A.mdef).every(x => f[x] === A.mdef[x]);          // games with no market data show only while the market filters are at their defaults
     const mg = k.g * 100; return mg >= f.mgmin && mg <= f.mgmax && (k.spr == null || k.spr <= f.spmax); });
  H.cols.push({ k: 'mk', lab: 'Mkt gap', fn: g => g.k ? pc(g.k.g, 0) : '–', v: g => g.k ? g.k.g : -9 }, { k: 'dm', lab: 'Mdl−Mkt', fn: g => g.k ? sg(g.m.mu - g.k.I, 1) : '–', v: g => g.k ? g.m.mu - g.k.I : -999 });
  const rows = (g, f) => !g.k ? [] : g.k.lad.filter(r => r[1] >= f.nmin && r[1] <= f.nmax && r[0] - g.k.I >= f.kmin && r[0] - g.k.I <= f.kmax);
  // ----- game charts
  H.dist.push(c => { const g = c.g, k = g.k; if (!k) return; c.layers.push((sx, sy) => { const pts = []; for (let x = c.x[0]; x <= c.x[1]; x += .5) { const y = sy(norm(x, k.I, k.sd)); if (isFinite(y)) pts.push(sx(x).toFixed(1) + ',' + y.toFixed(1)); } return `<polyline fill="none" stroke="${css('--bl')}" stroke-width="1.6" stroke-dasharray="3 3" points="${pts.join(' ')}"/>`; }, U.vline(k.I, css('--bl'), 'market median ' + fx(k.I), true, 48)); c.legend.push([css('--bl'), 'dashed: market normal (median, ladder sd)']); });
  H.cdf.push((c, ctx) => { const g = c.g, k = g.k; if (!k) return; const ps = k.lad.map(r => [r[0], (r[1] + r[2]) / 200, `K ${r[0]} NO bid ${r[1]} ask ${r[2]}`]);
    c.layers.push((sx, sy) => k.lad.map(r => `<line x1="${sx(r[0])}" x2="${sx(r[0])}" y1="${sy(r[1] / 100)}" y2="${sy(r[2] / 100)}" stroke="${css('--y')}" stroke-width="2.4" opacity=".7"/>`).join(''), U.dots(ps, css('--y'), 3.4), (sx, sy) => { const pts = []; for (let x = ctx.x[0]; x <= ctx.x[1]; x += .5) { const y = sy(ncdf((x - k.I) / k.sd)); if (isFinite(y)) pts.push(sx(x).toFixed(1) + ',' + y.toFixed(1)); } return `<polyline fill="none" stroke="${css('--bl')}" stroke-dasharray="3 3" points="${pts.join(' ')}"/>`; });
    c.legend.push([css('--y'), 'market NO bid–ask by strike (dot = mid)'], [css('--bl'), 'market normal']); });
  H.traj.push((t, st) => { const g = t.g, k = g.k; if (!k || !k.tl) return; const D = U.dims(); const pts = []; for (let e = D.HALF; e < D.TOT; e++) if (k.tl.I[e] != null) pts.push([e, k.tl.I[e]]); if (!pts.length) return; t.layers.push(U.path(pts, css('--bl'), 2.2)); t.extraY = pts.map(p => p[1]); t.legend.push([css('--bl'), 'market-implied final (order-book median)']); });
  H.side.push((g, st) => { const k = g.k; if (!k) return `<div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Order book</span></h5><div class="note">No market ladder for this game (the order-book data only covers part of the sample).</div></div>`; const m = g.m, d = m.mu - k.I, mark = A_mark(); const Ie = k.tl && st ? k.tl.I[st.e] : null, gpm = (Ie != null && A.mark !== 0) ? [st.S, Ie, ((Ie - st.S) / st.left) / (st.S / st.e) - 1] : null;
    const near = k.lad.reduce((b, r) => Math.abs(r[0] - A.K) < Math.abs(b[0] - A.K) ? r : b, k.lad[0]);
    const fills = ['bid', 'mid', 'ask'].map(b => `<div class="row2"><span>NO @ ${b} (${fx(entry(near, b), 1)}¢) → settle P&L</span><span class="${cls(pnl(near, b))}">${sg(pnl(near, b), 1)}¢</span></div>`).join('');
    return `<div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Order book</span><span class="mut">${k.ev}</span></h5>
      <div class="row2"><span>Market-implied total (median) / ladder sd</span><span><b>${fx(k.I)}</b> / ${fx(k.sd)}${k.sdAssumed ? ' (assumed: ladder too thin to fit)' : ''}</span></div>
      <div class="row2"><span>Market pace gap (I ÷ 1H − 2)</span><span><b>${pc(k.g)}</b></span></div>
      <div class="row2"><span>MACHINE − market (points)</span><span><b class="${cls(d)}">${sg(d, 1)}</b></span></div>
      <div class="row2"><span>MACHINE − market (σ of MACHINE / of ladder)</span><span>${sg(d / m.sd, 2)}σ / ${sg(d / k.sd, 2)}σ</span></div>
      <div class="row2"><span>Final − market median</span><span class="${cls(g.F - k.I)}">${sg(g.F - k.I, 1)}</span></div>
      ${gpm ? `<div class="row2"><span>At ${st.left} min left: market I ${fx(gpm[1])} · gap vs MACHINE</span><span>${pc(gpm[2], 0)} vs ${pc(st.gap, 0)}</span></div>` : ''}
      <div class="row2"><span>Median ladder spread</span><span>${fx(k.spr, 1)}¢</span></div>
      <div class="note" style="margin:6px 0 2px">Nearest ladder strike to K=${A.K}: <b>${near[0]}</b> · NO bid ${near[1]} / ask ${near[2]} · ${near[3] ? 'NO won' : 'NO lost'}</div>${fills}
      <div class="note">Assumed fills are not fills: each line assumes an order at that price filled at the half. Fee: 1.75% maker (bid, mid), 7% taker (ask), per 100 contracts.</div></div>`; });
  const A_mark = () => A.mark;
  // ----- order book through the game : ladder heat-strip, implied total, spread, ladder at the scrubbed minute
  H.extra.push((g, mark, D) => {
    const k = g.k; if (!k || !k.tl) return '';
    const tl = k.tl, N = D.TOT + 1, e = D.HALF + mark, W = 640, Hh = 20 + tl.K.length * 11 + 28, m = { l: 44, r: 12, t: 8, b: 26 };
    const cw = (W - m.l - m.r) / N, ch = (Hh - m.t - m.b) / tl.K.length;
    const col = p => `hsl(${Math.round(215 - 215 * p)} 70% ${document.documentElement.dataset.theme === 'light' ? 58 : 45}%)`;
    let svg = `<svg viewBox="0 0 ${W} ${Hh}" role="img">`;
    const order = tl.K.map((K, i) => i).sort((a, b) => tl.K[b] - tl.K[a]);                       // high strikes on top
    order.forEach((i, row) => { for (let x = 0; x < N; x++) { const b = tl.nb[i][x], a = tl.na[i][x]; const y = m.t + row * ch;
      svg += b == null || a == null ? `<rect x="${m.l + x * cw}" y="${y}" width="${cw + .3}" height="${ch}" fill="var(--line)" opacity=".25"/>` : `<rect x="${m.l + x * cw}" y="${y}" width="${cw + .3}" height="${ch}" fill="${col((a + b) / 200)}"><title>K ${tl.K[i]} · min ${x} · NO ${b}/${a}</title></rect>`; }
      if (row % 2 === 0) svg += `<text x="${m.l - 4}" y="${m.t + row * ch + ch * .8}" text-anchor="end">${tl.K[i]}</text>`; });
    [0, D.HALF, D.TOT].forEach(x => { svg += `<text x="${m.l + (x + .5) * cw}" y="${Hh - 12}" text-anchor="middle">${x === D.HALF ? 'half' : x}</text>`; });
    svg += `<line x1="${m.l + (D.HALF + .5) * cw}" x2="${m.l + (D.HALF + .5) * cw}" y1="${m.t}" y2="${Hh - m.b}" stroke="${css('--y')}" stroke-width="1.4" stroke-dasharray="3 3"/><line x1="${m.l + (e + .5) * cw}" x2="${m.l + (e + .5) * cw}" y1="${m.t}" y2="${Hh - m.b}" stroke="${css('--t')}" stroke-width="2"/>`;
    const rk = order.findIndex(i => Math.abs(tl.K[i] - D.K) === Math.min(...tl.K.map(x => Math.abs(x - D.K)))); if (rk >= 0) svg += `<rect x="${m.l}" y="${m.t + rk * ch}" width="${W - m.l - m.r}" height="${ch}" fill="none" stroke="${css('--t')}" stroke-width="1"/>`;
    svg += '</svg>';
    // implied total + band + MACHINE through the game
    const Ipts = [], hi = [], lo = [], sc = g.sc || [];
    for (let x = 0; x < N; x++) if (tl.I[x] != null) { Ipts.push([x, tl.I[x]]); if (tl.sd[x] != null) { hi.push([x, tl.I[x] + tl.sd[x]]); lo.push([x, tl.I[x] - tl.sd[x]]); } }
    const pace = []; for (let x = 4; x < N; x++) if (sc[x] != null) pace.push([x, sc[x] / x * D.TOT]);
    const mach = []; for (let i = 0; i < D.NSTEP; i++) { const s = U.stateAt(g, i); if (s) mach.push([s.e, s.E]); }
    const all = Ipts.map(p => p[1]).concat(hi.map(p => p[1]), lo.map(p => p[1]), mach.map(p => p[1]), [g.F]).filter(isFinite);
    const y0 = Math.floor(Math.min(...all) - 4), y1 = Math.ceil(Math.max(...all) + 4);
    const band = (sx, sy) => hi.length ? `<polygon fill="${css('--bl')}" opacity=".13" points="${hi.map(p => sx(p[0]).toFixed(1) + ',' + sy(p[1]).toFixed(1)).concat(lo.slice().reverse().map(p => sx(p[0]).toFixed(1) + ',' + sy(p[1]).toFixed(1))).join(' ')}"/>` : '';
    const ich = U.chart({ x: [0, D.TOT], y: [y0, y1], h: 230, xl: 'game minute', yl: 'final total', layers: [band, U.path(Ipts, css('--bl'), 2.2), U.path(mach, css('--g'), 2.2), (sx, sy, G) => `<line x1="${G.m.l}" x2="${G.W - G.m.r}" y1="${sy(g.F)}" y2="${sy(g.F)}" stroke="${css('--r')}" stroke-dasharray="4 3"/>`, U.vline(D.HALF, css('--y'), 'half', true), U.vline(e, css('--t'), '', false)] });
    const spp = []; for (let x = 0; x < N; x++) if (tl.spr[x] != null) spp.push([x, tl.spr[x]]);
    const sch = U.chart({ x: [0, D.TOT], y: [0, Math.max(6, Math.ceil(Math.max(...spp.map(p => p[1])) + 1))], h: 150, xl: 'game minute', yl: 'median NO spread ¢', layers: [U.path(spp, css('--y'), 2), U.vline(e, css('--t'), '', false)] });
    // ladder at the scrubbed minute
    const rows = tl.K.map((K, i) => [K, tl.nb[i][e], tl.na[i][e]]).filter(r => r[1] != null && r[2] != null).sort((a, b) => b[0] - a[0]);
    const near = rows.length ? rows.reduce((b, r) => Math.abs(r[0] - D.K) < Math.abs(b[0] - D.K) ? r : b, rows[0]) : null;
    const lad = U.table(['Strike K', 'NO bid', 'NO ask', 'Mid P(under)', 'Spread'], rows.map(r => { const t = `${r === near ? 'style="background:var(--p2)"' : ''}`; return [`<span ${t}>${r[0]}</span>`, r[1], r[2], pc((r[1] + r[2]) / 200, 0), r[2] - r[1]]; }));
    const left = D.TOT - e, S = sc[e];
    const gapNow = tl.I[e] != null && S != null && e > 0 ? ((tl.I[e] - S) / Math.max(left, .5)) / (S / e) - 1 : null;
    return `<div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Order book through the game</span><span class="mut">top-of-book NO bid / ask by strike, one column per game minute</span></h5><div class="chart">${svg}${U.legend([[css('--bl'), 'low P(under)'], [css('--r'), 'high P(under)'], [css('--d'), 'no two-sided quote']])}</div>
      <div class="note">Source: the archive's Kalshi top-of-book ladder (about 1 Hz, receipt-stamped), sampled at the first two-sided quote within 60 s of each game minute. Depth beyond the best level is not in this source. The yellow line is the half; the white column is the scrub minute; the outlined row is the strike nearest K.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Market-implied total vs MACHINE through the game</span><span class="mut">minute ${e}${gapNow != null ? ' · market gap now ' + pc(gapNow, 0) : ''}</span></h5><div class="chart">${ich}${U.legend([[css('--bl'), 'market median (±1 sd band)'], [css('--g'), 'MACHINE E[final | score]'], [css('--r'), 'realised final']])}</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Spread through the game</span></h5><div class="chart">${sch}</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span style="color:var(--r)">Ladder at game minute ${e}</span><span class="mut">${rows.length} strikes quoted · median I ${fx(tl.I[e])}</span></h5>${lad}<div class="note">Highlighted: strike nearest K. Assumed fills are not fills: a bid is not a fill and the ask costs the spread.</div></div>`; });

  // ----- cohort
  const gclust = (cs, f, fn) => cs.map(g => { const r = rows(g, f); return r.length ? { id: g.id, v: U.mean(r.map(x => fn(x, g))), n: r.length, w: r.length } : null; }).filter(Boolean);
  H.cohort.push(cs0 => {
    const f = A.f, R = A.M.results, cs = cs0.filter(g => g.k), MK = GAP.marks, LM = MK[2];
    // model vs market gap scatter
    const sc = cs.map(g => [g.k.g * 100, g.m.gap * 100, g.id + ' ' + g.d]);
    const gr = (() => { const v = sc.flatMap(p => [p[0], p[1]]); return [Math.floor(Math.min(...v) / 5) * 5, Math.ceil(Math.max(...v) / 5) * 5]; })();
    const s1 = U.scatter(sc, { x: gr, y: gr, xf: v => v + '%', yf: v => v + '%', xl: 'market gap (I ÷ 1H − 2)', yl: 'MACHINE gap', diag: 1 });
    // final - I by market gap band
    const bands = [[-100, 0], [0, 10], [10, 20], [20, 30], [30, 40], [40, 50], [50, 999]];
    const bt = bands.map(b => { const q = cs.filter(g => g.k.g * 100 >= b[0] && g.k.g * 100 < b[1]); const v = q.map(g => g.F - g.k.I); const c = U.ci(v); return [`${b[0] < 0 ? '<0' : b[0]}${b[1] > 900 ? '+' : b[0] < 0 ? '' : '–' + b[1]}%`, q.length, sg(U.mean(v), 1), `[${sg(c[0], 1)}, ${sg(c[1], 1)}]`, sg(U.mean(q.map(g => g.F - g.m.mu)), 1)]; });
    // NO price bins with fill basis
    const pb = [[1, 20], [20, 40], [40, 60], [60, 66], [66, 80], [80, 90], [90, 100]].map(b => { const sub = { ...f, nmin: b[0], nmax: b[1] - 1 }; const cl = gclust(cs, sub, r => pnl(r, f.basis)); const v = cl.map(x => x.v); const c = U.ci(v); const n = cl.reduce((s, x) => s + x.n, 0); return { b, n, games: cl.length, m: U.mean(v), c, win: U.mean(gclust(cs, sub, r => r[3]).map(x => x.v)) }; });
    const mx = Math.max(...pb.map(p => Math.abs(p.m)), 5) * 1.3;
    const bars = (sx, sy, G) => pb.map((p, i) => { const x0 = sx(i + .1), x1 = sx(i + .9); return `<rect x="${x0}" y="${Math.min(sy(p.m), sy(0))}" width="${x1 - x0}" height="${Math.abs(sy(p.m) - sy(0))}" fill="${p.m >= 0 ? css('--g') : css('--r')}" opacity=".8"/><line x1="${(x0 + x1) / 2}" x2="${(x0 + x1) / 2}" y1="${sy(p.c[0])}" y2="${sy(p.c[1])}" stroke="${css('--t')}"/><text x="${(x0 + x1) / 2}" y="${G.H - G.m.b + 12}" text-anchor="middle">${p.b[0]}–${p.b[1] - 1}</text><text x="${(x0 + x1) / 2}" y="${G.H - G.m.b + 23}" text-anchor="middle">n=${p.n}</text>`; }).join('');
    const pchart = U.chart({ x: [0, 7], y: [-mx, mx], xt: [], m: { b: 40 }, h: 250, layers: [bars], yf: v => v.toFixed(0) + '¢', yl: 'avg settle P&L per contract' });
    // NO price vs gap change (entries in the filtered cohort that have both)
    const pts = []; cs.forEach(g => { if (!g.k.gp) return; rows(g, f).forEach(r => { if (r[8] != null && g.k.gp[LM]) pts.push([(g.k.gp[LM][2] - g.k.g) * 100, r[8] - r[1]]); }); });
    const bin = []; for (let x = -40; x < 40; x += 10) { const q = pts.filter(p => p[0] >= x && p[0] < x + 10); if (q.length >= 15) bin.push([x + 5, U.mean(q.map(p => p[1])), `gap change ${x}..${x + 10}pp: mean NO-bid change ${fx(U.mean(q.map(p => p[1])), 1)}¢ (n=${q.length})`]); }
    const s2 = U.chart({ x: [-40, 40], y: [-30, 30], xf: v => v + 'pp', yf: v => v + '¢', xl: `change in market gap, half → ${LM} min left`, yl: 'change in NO bid', h: 250, layers: [U.dots(pts.slice(0, 3000).map(p => [p[0], Math.max(-30, Math.min(30, p[1]))]), css('--d'), 1.7, .35), U.path(bin, css('--y'), 2.4), U.dots(bin, css('--y'), 4)] });
    // headline cohort P&L
    const all = gclust(cs, f, r => pnl(r, f.basis)), av = all.map(x => x.v), ac = U.ci(av), nn = all.reduce((s, x) => s + x.n, 0);
    const sk = ['DEV', 'EVAL'].map(k => (R.strikes[k] || []).map(r => [k, r.dist, r.games, r.n, fx(r.brier_m, 3), fx(r.brier_k, 3), sg(r.dbrier, 4) + ` [${sg(r.dbrier_ci[0], 4)}, ${sg(r.dbrier_ci[1], 4)}]`, sg(r.dlog, 3) + ` [${sg(r.dlog_ci[0], 3)}, ${sg(r.dlog_ci[1], 3)}]`])).flat();
    const sc2 = ['DEV', 'EVAL', 'ALL'].filter(k => R[k]).map(k => { const r = R[k]; return [k, r.crps_market.n, fx(r.crps_market.crps.mean, 2), fx(r.machine_minus_market_crps.mean, 2) + ` [${fx(r.machine_minus_market_crps.ci[0], 2)}, ${fx(r.machine_minus_market_crps.ci[1], 2)}]`, `${fx(r.mae_machine, 1)} / ${fx(r.mae_market, 1)}`, `${sg(r.bias_machine, 1)} / ${sg(r.bias_market, 1)}`]; });
    // executable edge: MACHINE's P(under K) minus what the book charges for NO (at the chosen fill basis, fee included)
    const EB = [[-1, -.10], [-.10, -.05], [-.05, 0], [0, .05], [.05, .10], [.10, 1.01]];
    const ent = []; cs.forEach(g => rows(g, f).forEach(r => { const e0 = entry(r, f.basis), fe = fee(e0, f.basis === 'ask'), pM = U.pUnder(g, r[0]); ent.push({ id: g.id, edge: pM - (e0 + fe) / 100, win: r[3], pnl: pnl(r, f.basis) }); }));
    const edgeRows = EB.map(b => { const q = ent.filter(x => x.edge >= b[0] && x.edge < b[1]); const byG = {}; q.forEach(x => (byG[x.id] = byG[x.id] || []).push(x)); const gm = Object.values(byG).map(a => U.mean(a.map(x => x.pnl))); const c = U.ci(gm);
      return [`${b[0] <= -1 ? '< -10' : (b[0] * 100).toFixed(0)}${b[1] > 1 ? '+' : ' to ' + (b[1] * 100).toFixed(0)} pts`, q.length, gm.length, q.length ? sg(100 * U.mean(q.map(x => x.edge)), 1) + ' pts' : '–', q.length ? pc(U.mean(q.map(x => x.win)), 0) : '–', q.length ? sg(U.mean(gm), 1) + '¢' : '–', q.length > 8 ? `[${sg(c[0], 1)}, ${sg(c[1], 1)}]` : '–']; });
    return `<div class="pad"><div class="callout r"><b>Order book.</b> Cohort of ${cs.length} games, ${nn} ladder entries passing the entry filters, basis <b>${f.basis}</b>: average settle P&L <b class="${cls(U.mean(av))}">${sg(U.mean(av), 1)}¢</b> per contract, game-clustered 95% [${sg(ac[0], 1)}, ${sg(ac[1], 1)}]. One value per game, fees included, <b>assumed fill — not a fill</b>.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>Does MACHINE beat the market at the half?</span></h5>${U.table(['Split', 'Games', 'Market CRPS', 'MACHINE − market CRPS [95%]', 'MAE mach / mkt', 'Bias mach / mkt'], sc2)}<div class="note">CRPS of the 2H-points distribution (market = Normal(median, ladder sd), discretised). Negative difference = MACHINE better. Game-clustered bootstrap.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>P(under K) by strike distance: MACHINE vs market mid</span></h5>${U.table(['Split', '|K − line|', 'Games', 'Strikes', 'Brier mach', 'Brier mkt', 'Δ Brier [95%]', 'Δ log loss [95%]'], sk)}<div class="note">Negative Δ = MACHINE closer to the realised outcome than the market mid. Per-game averages, game-clustered.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>Executable edge: MACHINE P(under) minus the book's price</span><span class="mut">${f.basis} fill, fee included</span></h5>${U.table(['Edge bucket', 'Entries', 'Games', 'Mean edge', 'NO won', 'Settle P&L / contract', '95% (games)'], edgeRows)}<div class="note">Edge = MACHINE's P(final &lt; K) at the half minus the NO price paid plus the fee. If MACHINE added information beyond the book, the high-edge buckets would win more and pay more. Read the top buckets on the EVAL split and at the ask: a bid fill is the optimistic bound (a resting bid is not a fill), and the ask pays the spread. One value per game, game-clustered.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>MACHINE gap vs market gap</span></h5><div class="chart">${s1}</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>Final minus market median, by market gap band</span></h5>${U.table(['Gap band', 'Games', 'Final − line', '95%', 'Final − MACHINE'], bt)}</div>
      <div class="box" style="border-color:var(--r)"><h5><span>NO price: average settle P&L by bid bin (${f.basis})</span></h5><div class="chart">${pchart}</div><div class="note">Bars = mean across games of the per-game mean; whiskers = game-clustered 95%. Switch the fill basis in the filters to see how much of a bin's edge is spread.</div></div>
      <div class="box" style="border-color:var(--r)"><h5><span>NO bid change vs market-gap change</span></h5><div class="chart">${s2}${U.legend([[css('--d'), 'entries'], [css('--y'), '10pp bin means']])}</div><div class="note">A closing gap (negative change) comes with the NO bid falling: a gap that closes is the market repricing toward the pace, not a free move.</div></div>`;
  });
  H.findings.push(R0 => { const R = A.M.results, E = R.EVAL || R.ALL, D = R.DEV, s = R.gap_slopes, g5 = R.gap50, st = (R.strikes.EVAL || R.strikes.DEV || []), MK = GAP.marks, nm = A.meta.league_label;
    const near = st[0], far = st[st.length - 1];
    return `<h3 style="color:var(--r)">Order book</h3><ul>
      <li><b>Does MACHINE beat the market at the half?</b> CRPS difference (MACHINE − market) on EVAL: ${sg(E.machine_minus_market_crps.mean, 2)} [${sg(E.machine_minus_market_crps.ci[0], 2)}, ${sg(E.machine_minus_market_crps.ci[1], 2)}] (n=${E.crps_market.n} games with a ladder)${D ? `; DEV ${sg(D.machine_minus_market_crps.mean, 2)}` : ''}. Positive means the market median forecast is better. MAE ${fx(E.mae_machine, 1)} (MACHINE) vs ${fx(E.mae_market, 1)} (market).</li>
      <li>The biggest gaps (market gap ≥ ${fx(g5.thr * 100, 0)}%, n=${g5.n}) averaged ${sg(g5.luck, 1)} points of first-half shooting luck (n=${g5.luck_n} with a box score); final minus the market line was ${sg(g5.miss, 1)}${g5.ci[0] != null ? ` [${sg(g5.ci[0], 1)}, ${sg(g5.ci[1], 1)}]` : ''} versus ${sg(g5.all_miss, 1)} over all ${g5.all_n} games.</li>
      <li>How the gap evolves: regressing the gap at ${MK.join('/')} minutes left on the gap at the half gives slopes ${MK.map(k => s[k] && s[k].slope != null ? fx(s[k].slope, 2) : '–').join(' / ')}.</li>
      <li>MACHINE vs the market mid by strike distance${R.strikes.EVAL ? ' (EVAL)' : ''}: ${near ? `|K−line| ${near.dist}: Δ Brier ${sg(near.dbrier, 4)} [${sg(near.dbrier_ci[0], 4)}, ${sg(near.dbrier_ci[1], 4)}]` : '–'}${far ? `; ${far.dist}: ${sg(far.dbrier, 4)} [${sg(far.dbrier_ci[0], 4)}, ${sg(far.dbrier_ci[1], 4)}]` : ''}.</li>
      <li><b>Read any apparent price edge against the fill basis.</b> Flip the fill basis in the filters (bid → mid → ask): spread eats most of what a bid-fill assumption shows, and a gap threshold chosen after seeing the data inflates it. These are assumed fills, not fills; no stable edge is established for ${nm}.</li></ul>`; });
})();
