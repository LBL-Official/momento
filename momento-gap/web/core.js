/* Momento GAP · public core. Uses ONLY ESPN box scores, the NCAA rules engine and MACHINE-NCAAB output.
   The private build adds market.js, which registers into GAP.hooks; this file contains no market fields. */
const GAP = (() => {
  const $ = id => document.getElementById(id);
  const A = { P: null, games: [], sel: null, tab: 'game', mark: 0, K: null, sort: ['d', -1], f: {}, ext: {} };
  const H = { filters: [], pass: [], cols: [], dist: [], cdf: [], traj: [], side: [], cohort: [], findings: [], state: [] };
  const MARKS = [null, 15, 10, 5, 2];                      // game-clock minutes left; null = the half
  const fx = (x, n = 1) => x == null || !isFinite(x) ? '–' : (+x).toFixed(n);
  const pc = (x, n = 1) => x == null || !isFinite(x) ? '–' : (100 * x).toFixed(n) + '%';
  const sg = (x, n = 1) => x == null || !isFinite(x) ? '–' : (x > 0 ? '+' : '') + (+x).toFixed(n);
  const cls = x => x > 0 ? 'pos' : x < 0 ? 'neg' : '';
  const LO = 20;

  // ---------- deterministic stats helpers (seeded bootstrap, game-clustered: one value per game)
  function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  const mean = a => a.reduce((s, x) => s + x, 0) / (a.length || 1);
  function ci(a, B = 600) { a = a.filter(isFinite); if (a.length < 8) return [NaN, NaN]; const R = rng(7), m = []; for (let b = 0; b < B; b++) { let s = 0; for (let i = 0; i < a.length; i++) s += a[(R() * a.length) | 0]; m.push(s / a.length); } m.sort((x, y) => x - y); return [m[(B * .025) | 0], m[(B * .975) | 0]]; }
  function pUnder(g, K) {                                  // P(final total < K) from MACHINE's exact 2H-points pmf (K is a half-point line)
    const k2 = Math.floor(K - g.S - 0.5) ; let c = 0; const p = g.m.pmf; const n = Math.min(Math.max(k2 - LO + 1, 0), p.length); for (let i = 0; i < n; i++) c += p[i]; return c; }
  function cdfPts(g) { const out = []; let c = 0; g.m.pmf.forEach((v, i) => { c += v; out.push([g.S + LO + i + 0.5, c]); }); return out; }

  // ---------- SVG chart
  function chart(o) {
    const W = o.w || 640, Hh = o.h || 260, m = { l: 44, r: 12, t: 12, b: 30, ...(o.m || {}) };
    const sx = x => m.l + (x - o.x[0]) / (o.x[1] - o.x[0]) * (W - m.l - m.r), sy = y => Hh - m.b - (y - o.y[0]) / (o.y[1] - o.y[0]) * (Hh - m.t - m.b);
    let s = `<svg viewBox="0 0 ${W} ${Hh}" role="img">`;
    const xt = o.xt || ticks(o.x[0], o.x[1], 6), yt = o.yt || ticks(o.y[0], o.y[1], 5);
    yt.forEach(v => s += `<line class="ax" x1="${m.l}" x2="${W - m.r}" y1="${sy(v)}" y2="${sy(v)}" opacity=".5"/><text x="${m.l - 5}" y="${sy(v) + 3}" text-anchor="end">${(o.yf || (v => v))(v)}</text>`);
    xt.forEach(v => s += `<text x="${sx(v)}" y="${Hh - m.b + 14}" text-anchor="middle">${(o.xf || (v => v))(v)}</text>`);
    s += `<line class="ax" x1="${m.l}" x2="${W - m.r}" y1="${Hh - m.b}" y2="${Hh - m.b}"/>`;
    (o.layers || []).forEach(L => s += L(sx, sy, { W, H: Hh, m }));
    if (o.xl) s += `<text x="${(m.l + W - m.r) / 2}" y="${Hh - 2}" text-anchor="middle">${o.xl}</text>`;
    if (o.yl) s += `<text transform="translate(10 ${(m.t + Hh - m.b) / 2}) rotate(-90)" text-anchor="middle">${o.yl}</text>`;
    return s + '</svg>';
  }
  function ticks(a, b, n) { const st = (b - a) / n, p = Math.pow(10, Math.floor(Math.log10(st))), f = st / p, k = f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10, d = k * p, out = []; for (let v = Math.ceil(a / d) * d; v <= b + 1e-9; v += d) out.push(+v.toFixed(8)); return out; }
  const vline = (x, c, lab, dash, dy = 0) => (sx, sy, g) => `<line x1="${sx(x)}" x2="${sx(x)}" y1="${g.m.t}" y2="${g.H - g.m.b}" stroke="${c}" stroke-width="1.6" ${dash ? 'stroke-dasharray="4 3"' : ''}/><text x="${sx(x) + 3}" y="${g.m.t + 9 + dy}" style="fill:${c}">${lab}</text>`;
  const path = (pts, c, w = 2, dash) => (sx, sy) => `<polyline fill="none" stroke="${c}" stroke-width="${w}" ${dash ? 'stroke-dasharray="5 3"' : ''} points="${pts.filter(p => p[1] != null && isFinite(p[1])).map(p => sx(p[0]).toFixed(1) + ',' + sy(p[1]).toFixed(1)).join(' ')}"/>`;
  const dots = (pts, c, r = 3, op = 1) => (sx, sy) => pts.map(p => `<circle cx="${sx(p[0]).toFixed(1)}" cy="${sy(p[1]).toFixed(1)}" r="${r}" fill="${c}" opacity="${op}"><title>${p[2] || ''}</title></circle>`).join('');
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const legend = a => `<div class="leg">${a.map(x => `<span><i style="background:${x[0]}"></i>${x[1]}</span>`).join('')}</div>`;

  // ---------- filtering
  function defaults() { return { sp: 'ALL', gmin: -50, gmax: 60, ppmin: 0.6, ppmax: 1.6, xpmin: 1.0, xpmax: 1.2, lkmin: -40, lkmax: 40, d0: 0, d1: 99 }; }
  const dates = () => [...new Set(A.P.games.map(g => g.d))].sort();
  function pass(g) {
    const f = A.f;
    if (f.sp !== 'ALL' && (f.sp === 'DEV' ? g.sp !== 'DEV' : g.sp === 'DEV')) return false;
    const mg = g.m.gap * 100; if (mg < f.gmin || mg > f.gmax) return false;
    if (g.ppa < f.ppmin || g.ppa > f.ppmax || g.xpa < f.xpmin || g.xpa > f.xpmax || g.lk < f.lkmin || g.lk > f.lkmax) return false;
    const di = A.dates.indexOf(g.d); if (di < f.d0 || di > f.d1) return false;
    return H.pass.every(h => h(g, f));
  }
  const cohort = () => A.games.filter(pass);

  function renderFilters() {
    const f = A.f, num = (k, lab, a, b, step) => `<div class="f"><label>${lab}</label><input type="number" step="${step}" data-k="${k[0]}" value="${f[k[0]]}"><input type="number" step="${step}" data-k="${k[1]}" value="${f[k[1]]}"></div>`;
    $('filters').innerHTML = `<div class="f"><label>Period split</label><select data-k="sp" style="grid-column:2/4;text-align:left"><option>ALL</option><option>DEV</option><option>EVAL</option></select></div>
      <div class="f"><label>Dates</label><input type="number" data-k="d0" min="0" value="${f.d0}"><input type="number" data-k="d1" value="${Math.min(f.d1, A.dates.length - 1)}"></div><div class="note" style="margin:-3px 0 6px">date index 0 = ${A.dates[0].slice(5)} … ${A.dates.length - 1} = ${A.dates[A.dates.length - 1].slice(5)}</div>
      ${num(['gmin', 'gmax'], 'Model gap %', 0, 0, 1)}${num(['ppmin', 'ppmax'], 'PPA', 0, 0, .05)}${num(['xpmin', 'xpmax'], 'xPA', 0, 0, .01)}${num(['lkmin', 'lkmax'], 'Luck pts', 0, 0, 1)}`;
    H.filters.forEach(h => $('filters').insertAdjacentHTML('beforeend', h(f)));
    $('filters').querySelectorAll('[data-k]').forEach(el => { if (el.tagName === 'SELECT' && el.dataset.k === 'sp') el.value = f.sp; el.onchange = () => { f[el.dataset.k] = el.tagName === 'SELECT' ? el.value : (el.type === 'number' ? +el.value : el.value); redraw(); }; });
  }

  // ---------- game list
  const COLS = () => [['d', 'Date', g => g.d.slice(5)], ['S', '1H', g => g.S], ['mg', 'Model gap', g => pc(g.m.gap, 0)], ['lk', 'Luck', g => sg(g.lk, 0)], ['F', 'Final', g => g.F]].concat(H.cols.map(c => [c.k, c.lab, c.fn]));
  const val = (g, k) => k === 'mg' ? g.m.gap : k === 'd' ? g.d + g.id : (H.cols.find(c => c.k === k) || { v: x => x[k] }).v ? (H.cols.find(c => c.k === k) || { v: x => x[k] }).v(g) : g[k];
  function renderList() {
    const rows = cohort().sort((a, b) => { const [k, d] = A.sort; const x = val(a, k), y = val(b, k); return (x > y ? 1 : x < y ? -1 : 0) * d; });
    $('gcount').textContent = rows.length + ' / ' + A.games.length;
    const cs = COLS();
    $('glist').innerHTML = `<table><tr>${cs.map(c => `<th class="s" data-k="${c[0]}">${c[1]}</th>`).join('')}</tr>${rows.slice(0, 400).map(g => `<tr class="g ${A.sel === g.id ? 'sel' : ''}" data-id="${g.id}">${cs.map(c => `<td>${c[2](g)}</td>`).join('')}</tr>`).join('')}</table>`;
    $('glist').querySelectorAll('tr.g').forEach(tr => tr.onclick = () => { A.sel = tr.dataset.id; A.tab = 'game'; setTab(); redraw(); });
    $('glist').querySelectorAll('th.s').forEach(th => th.onclick = () => { A.sort = [th.dataset.k, A.sort[0] === th.dataset.k ? -A.sort[1] : -1]; renderList(); });
    $('fcount').textContent = rows.length + ' games pass the filters (' + new Set(rows.map(g => g.d)).size + ' days)';
  }

  // ---------- game view
  const byId = id => A.games.find(g => g.id === id);
  function stateAt(g, mi) {                                // scoreboard state at the scrub mark
    if (mi === 0) return { S: g.S, left: 20, el: 20, E: g.m.mu, gap: g.m.gap, n: null };
    const c = g.m.cg[String(MARKS[mi])]; if (!c) return null;
    return { S: c[0], left: MARKS[mi], el: 40 - MARKS[mi], E: c[1], gap: c[2], n: c[3] };
  }
  function gameView(g) {
    const st = stateAt(g, A.mark) || stateAt(g, 0), m = g.m;
    if (A.K == null || A.kfor !== g.id) { A.K = Math.round(m.mu - 0.5) + 0.5; A.kfor = g.id; }
    const pace = st.S / st.el * 40;
    const ctx = { g, st, layers: [], legend: [[css('--bl'), 'MACHINE distribution of the final total (4,000 paths)'], [css('--y'), 'pace-only projection'], [css('--r'), 'realised final']], x: [m.q[0] - 18, m.q[4] + 18] };
    const bars = (sx, sy) => { const mx = Math.max(...m.pmf); return m.pmf.map((v, i) => { const x = g.S + LO + i; return x < ctx.x[0] || x > ctx.x[1] ? '' : `<rect x="${sx(x - .45)}" y="${sy(v)}" width="${Math.max(sx(x + .45) - sx(x - .45), 1)}" height="${sy(0) - sy(v)}" fill="${css('--bl')}" opacity="${x + .5 < A.K ? .85 : .4}"/>`; }).join(''); };
    const ymax = Math.max(...m.pmf) * 1.15;
    ctx.layers.push(bars, vline(m.mu, css('--g'), 'MACHINE mean ' + fx(m.mu), true), vline(pace, css('--y'), 'pace-only ' + fx(pace, 0), true, 12), vline(g.F + 0.0, css('--r'), 'final ' + g.F, false, 24), vline(A.K, css('--t'), 'K ' + A.K, true, 36));
    H.dist.forEach(h => h(ctx));
    const dist = chart({ x: ctx.x, y: [0, ymax], layers: ctx.layers, xl: 'final total (points)', yf: v => (100 * v).toFixed(0) + '%', h: 250 });
    // P(under K) curve
    const cd = cdfPts(g).filter(p => p[0] >= ctx.x[0] && p[0] <= ctx.x[1]);
    const c2 = { g, layers: [path(cd, css('--g'), 2.4)], legend: [[css('--g'), 'MACHINE P(final < K)'], [css('--r'), 'realised final (outcome 1 left of it)']] };
    c2.layers.push(vline(g.F, css('--r'), 'final', false), vline(A.K, css('--t'), 'K', true));
    H.cdf.forEach(h => h(c2, ctx));
    const cdf = chart({ x: ctx.x, y: [0, 1], layers: c2.layers, xl: 'total line K (total points)', yf: v => (100 * v).toFixed(0) + '%', h: 220 });
    // trajectory
    const tr = { g, series: [], legend: [[css('--g'), 'MACHINE E[final | score at that time]'], [css('--y'), 'pace-only (score ÷ elapsed × 40)'], [css('--r'), 'realised final']] };
    const mp = [], pp = []; MARKS.forEach((_, i) => { const s = stateAt(g, i); if (s) { const x = 40 - s.left; mp.push([x, s.E]); pp.push([x, s.S / s.el * 40]); } });
    tr.layers = [path(mp, css('--g'), 2.4), dots(mp, css('--g'), 3.5), path(pp, css('--y'), 1.8, true), dots(pp, css('--y'), 2.5), (sx, sy, G) => `<line x1="${G.m.l}" x2="${G.W - G.m.r}" y1="${sy(g.F)}" y2="${sy(g.F)}" stroke="${css('--r')}" stroke-dasharray="4 3"/>`];
    H.traj.forEach(h => h(tr));
    const all = tr.layers.length; const ys = mp.concat(pp).map(p => p[1]).concat([g.F]).concat(tr.extraY || []);
    const traj = chart({ x: [19, 39], y: [Math.floor(Math.min(...ys) - 4), Math.ceil(Math.max(...ys) + 4)], layers: tr.layers, xt: [20, 25, 30, 35, 38], xf: v => (40 - v) + ' left', xl: 'game clock', h: 230, yl: 'final total' });
    const scrub = `<div class="pad"><div class="note" style="margin:2px 0 4px">Scrub the state: ${MARKS.map((x, i) => `<b class="${i === A.mark ? '' : 'mut'}">${x == null ? 'half' : x + ' left'}</b>`).join(' · ')}</div><input type="range" id="scrub" min="0" max="4" value="${A.mark}"></div>`;
    const pk = `<div class="pad"><div class="note" style="margin:6px 0 2px">Total line K = <b id="kv">${A.K}</b> · MACHINE P(under K) <b>${pc(pUnder(g, A.K), 1)}</b>${H.cdf.length ? '' : ''} <span id="kext"></span></div><input type="range" id="kslide" min="${Math.round(ctx.x[0]) + .5}" max="${Math.round(ctx.x[1]) + .5}" step="1" value="${A.K}"></div>`;
    return `<div class="box"><h5><span>Final total: MACHINE from the halftime state</span><span class="mut">${g.id} · ${g.d}</span></h5><div class="chart">${dist}${legend(ctx.legend)}</div>${pk}</div>
      <div class="box"><h5><span>P(under K) by total line</span></h5><div class="chart">${cdf}${legend(c2.legend)}</div></div>
      <div class="box"><h5><span>Through the second half</span><span class="mut">state at ${st.left === 20 && A.mark === 0 ? 'the half' : st.left + ' min left'}: score ${st.S}${st.n ? ' · ' + st.n + ' MACHINE paths conditioned' : ''}</span></h5>${scrub}<div class="chart">${traj}${legend(tr.legend)}</div>
      <div class="note">MACHINE's expectation at a mark is conditioned on the realised total score at that time using the simulated paths whose total score was within a few points (±3 to ±12) — a kernel regression on the model's own paths, not a re-run from a recorded foul state.</div></div>`;
  }
  function rulesBox(g) {
    const t = g.m.tr, kind = a => { const s = a[0] + a[1] + a[2]; return s ? `${fx(a[0], 1)} / ${fx(a[1], 1)} / ${fx(a[2], 1)}` : '–'; };
    return `<div class="box"><h5><span>Rules-engine context (ncaab/rules 2026-27)</span></h5>
      <div class="row2"><span>Team fouls at the half</span><span>reset to 0 / 0 (two halves)</span></div>
      <div class="row2"><span>1H fouls committed (home / away)</span><span>${g.fh} / ${g.fa}</span></div>
      <div class="row2"><span>Bonus (per half)</span><span>1-and-1 at 7, double at 10</span></div>
      <div class="row2"><span>2H FT trips per offence: shoot / 1&1 / 2-shot</span><span>H ${kind(t.home)} · A ${kind(t.away)}</span></div>
      <div class="row2"><span>Common fouls drawn (H / A)</span><span>${g.m.cf[0]} / ${g.m.cf[1]}</span></div>
      <div class="note" style="margin-top:4px">The 1H foul count does not carry into the 2H bonus; it enters through the free-throw trip rate. Foul clock mechanics are the kernel's PROVISIONAL shapes.</div></div>`;
  }
  function sideGame(g) {
    const m = g.m, st = stateAt(g, A.mark) || stateAt(g, 0);
    const rows = [['Halftime score (home – away)', `${g.hs[0]} – ${g.hs[1]}`], ['1H points / possessions', `${g.S} / ${fx(g.poss, 0)}`], ['FGA / 3PA / FTA', `${g.fga} / ${g.tpa} / ${g.fta}`], ['3P% / FT%', `${pc(g.tpm / g.tpa, 0)} / ${pc(g.ftm / g.fta, 0)}`],
      ['PPA / xPA', `${fx(g.ppa, 3)} / ${fx(g.xpa, 3)}`], ['Shooting luck', `<b class="${cls(g.lk)}">${sg(g.lk)} pts</b>`]];
    const mrows = [['MACHINE mean final (sd)', `<b>${fx(m.mu)}</b> (${fx(m.sd)})`], ['5%–95% band', `${m.q[0]} – ${m.q[4]}`], ['Model pace gap (mean ÷ 1H − 2)', `<b>${pc(m.gap)}</b>`], ['Expected 2H possessions', fx(m.pos2)], ['P(overtime)', pc(m.pot)],
      ['Realised final', `<b>${g.F}</b>${g.ot ? ' (OT)' : ''}`], ['Final − MACHINE mean', `<b class="${cls(g.F - m.mu)}">${sg(g.F - m.mu)}</b>`], ['Model inputs p2 / p3 / ft / 3PA share', `${pc(m.inp.p2, 0)} / ${pc(m.inp.p3, 0)} / ${pc(m.inp.ftp, 0)} / ${pc(m.inp.q3, 0)}`], ['League prior', g.pri]];
    let h = `<div class="box"><h5><span>Halftime state (ESPN box)</span></h5>${rows.map(r => `<div class="row2"><span>${r[0]}</span><span>${r[1]}</span></div>`).join('')}</div>
      <div class="box"><h5><span>MACHINE-NCAAB v0 output</span></h5>${mrows.map(r => `<div class="row2"><span>${r[0]}</span><span>${r[1]}</span></div>`).join('')}</div>` + rulesBox(g);
    H.side.forEach(f => h += f(g, st));
    return h;
  }

  // ---------- cohort view
  function scatter(pts, o) { const c = { layers: [dots(pts, css('--bl'), 2.6, .55)] }; if (o.diag) c.layers.unshift((sx, sy) => `<line x1="${sx(o.x[0])}" y1="${sy(o.x[0])}" x2="${sx(o.x[1])}" y2="${sy(o.x[1])}" stroke="${css('--d')}" stroke-dasharray="4 3"/>`); (o.extra || []).forEach(e => c.layers.push(e)); return chart({ ...o, layers: c.layers, h: 250 }); }
  function table(head, rows) { return `<table><tr>${head.map(h => `<th>${h}</th>`).join('')}</tr>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</table>`; }
  function cohortView() {
    const cs = cohort(), R = A.P.results;
    const res = cs.map(g => g.F - g.m.mu), cr = ci(res);
    const real = cs.map(g => [g.m.gap * 100, (g.F / g.S - 2) * 100, g.id + ' ' + g.d]);
    const cov = mean(cs.map(g => +(g.F >= g.m.q[0] && g.F <= g.m.q[4])));
    const sc = (grp) => { const r = R[grp]; return r ? [grp, r.machine.n, fx(r.machine.crps.mean, 2) + ` [${fx(r.machine.crps.ci[0], 2)}, ${fx(r.machine.crps.ci[1], 2)}]`, r.baseline ? fx(r.baseline.crps.mean, 2) : '–', r.machine_minus_baseline_crps ? sg(r.machine_minus_baseline_crps.mean, 2) + ` [${fx(r.machine_minus_baseline_crps.ci[0], 2)}, ${fx(r.machine_minus_baseline_crps.ci[1], 2)}]` : '–', sg(r.bias_pts.mean, 1), pc(r.coverage_q05_q95, 0)] : null; };
    const calG = ['DEV', 'EVAL'].map(k => (R.calibration[k] || []).map(b => [b.p, b.freq, `${k} n=${b.n} games=${b.games} ci ${fx(b.ci[0], 2)}–${fx(b.ci[1], 2)}`]));
    const cal = chart({ x: [0, 1], y: [0, 1], xf: v => (100 * v) + '%', yf: v => (100 * v) + '%', xl: 'MACHINE P(under K)', yl: 'realised frequency', h: 260, layers: [(sx, sy) => `<line x1="${sx(0)}" y1="${sy(0)}" x2="${sx(1)}" y2="${sy(1)}" stroke="${css('--d')}" stroke-dasharray="4 3"/>`, path(calG[0].map(p => [p[0], p[1]]), css('--bl'), 1.6), dots(calG[0], css('--bl'), 4), path(calG[1].map(p => [p[0], p[1]]), css('--g'), 1.6), dots(calG[1], css('--g'), 4)] });
    let h = `<div class="pad"><div class="callout b"><b>${cs.length} games</b> in the current filter. MACHINE final − realised: mean <b class="${cls(-mean(res))}">${sg(-mean(res), 1)}</b> pts (model − final, game-clustered 95% [${sg(-cr[1], 1)}, ${sg(-cr[0], 1)}]); share of finals inside MACHINE's 5–95% band ${pc(cov, 0)} (nominal 90%).</div></div>
      <div class="box"><h5><span>Model pace gap vs what happened</span></h5><div class="chart">${scatter(real, { x: [-20, 40], y: [-20, 40], xf: v => v + '%', yf: v => v + '%', xl: 'MACHINE pace gap (mean final ÷ 1H − 2)', yl: 'realised (final ÷ 1H − 2)', diag: 1 })}</div><div class="note">Dots on the dashed line would mean MACHINE's gap matched the outcome. The model gap is a pace statement from the model, not a price.</div></div>
      <div class="box"><h5><span>MACHINE vs a public statistical baseline (chronological split)</span></h5>${table(['Split', 'Games', 'MACHINE CRPS [95%]', 'Baseline CRPS', 'Machine − base', 'Bias (pts)', '5–95 cover'], ['DEV', 'EVAL', 'ALL'].map(sc).filter(Boolean))}
      <div class="note">CRPS of the 2H-points distribution (lower is better). Baseline = Normal from an OLS of 2H points on 1H points over earlier dates only. DEV chose MACHINE's three knobs; EVAL was never used to choose. Intervals are game-clustered bootstrap. Scores are for the whole split, not the filter.</div></div>
      <div class="box"><h5><span>Calibration of P(final < K) at model-centred lines</span></h5><div class="chart">${cal}${legend([[css('--bl'), 'DEV'], [css('--g'), 'EVAL']])}</div><div class="note">Lines at MACHINE's mean ±{0,5,10,15,20}. Each point is one probability bin; hover for n and game-clustered interval.</div></div>
      <div class="box"><h5><span>What shooting luck and the model gap say about the second half</span></h5>${table(['1H shooting luck', 'Games', 'Final − MACHINE mean', '95%'], R.luck_resid.map(r => [r.bin, r.n, sg(r.resid, 1), `[${sg(r.ci[0], 1)}, ${sg(r.ci[1], 1)}]`]))}<div style="height:8px"></div>${table(['Model gap band', 'Games', 'Final − MACHINE mean', '95%'], R.mgap_resid.map(r => [r.bin, r.n, sg(r.resid, 1), `[${sg(r.ci[0], 1)}, ${sg(r.ci[1], 1)}]`]))}</div>`;
    H.cohort.forEach(f => h += f(cs));
    return h;
  }
  function findingsView() {
    const R = A.P.results, E = R.EVAL, D = R.DEV; let h = `<div class="find"><h3>What this page is</h3><ul><li>A halftime explorer for NCAA men's games, built on <b>STRYKE-NCAAB</b> (ESPN box scores, the NCAA 2026-27 rules engine) and <b>MACHINE-NCAAB</b>, a possession-level Monte Carlo that is run here from each archived halftime state.</li><li><b>Maturity:</b> MACHINE-NCAAB is a v0 scaffold. It has no fitted college coefficients, no home-court term, no players. Here its inputs are the game's own first-half shooting and pace (shrunk toward earlier-date league rates), and three knobs were chosen on the development dates only. It is a model, not a trading signal.</li></ul>`;
    h += `<h3>Does MACHINE forecast the second half?</h3><ul>`;
    h += `<li>On the later evaluation games (n=${E.machine.n}) MACHINE's 2H-points CRPS is ${fx(E.machine.crps.mean, 2)} versus ${E.baseline ? fx(E.baseline.crps.mean, 2) : '–'} for a simple public baseline: difference ${E.machine_minus_baseline_crps ? sg(E.machine_minus_baseline_crps.mean, 2) + ' [' + sg(E.machine_minus_baseline_crps.ci[0], 2) + ', ' + sg(E.machine_minus_baseline_crps.ci[1], 2) + ']' : '–'} (negative = MACHINE better; game-clustered). Bias ${sg(E.bias_pts.mean, 1)} pts (model − final).</li>`;
    h += `<li>The share of finals inside MACHINE's 5–95% band is ${pc(E.coverage_q05_q95, 0)} on EVAL (${pc(D.coverage_q05_q95, 0)} on DEV; nominal 90%). The pace shock that widens the distribution was measured on DEV.</li><li>First-half shooting luck: after the coldest first halves (luck ≤ −10 points, n=${R.luck_resid[0].n}) the final averaged ${sg(R.luck_resid[0].resid, 1)} points [${sg(R.luck_resid[0].ci[0], 1)}, ${sg(R.luck_resid[0].ci[1], 1)}] above MACHINE's mean, after the hottest (≥ +10, n=${R.luck_resid[R.luck_resid.length - 1].n}) ${sg(R.luck_resid[R.luck_resid.length - 1].resid, 1)} [${sg(R.luck_resid[R.luck_resid.length - 1].ci[0], 1)}, ${sg(R.luck_resid[R.luck_resid.length - 1].ci[1], 1)}]: the model is close to right on average but leans a little low across the board, and cold halves are the most under-predicted. Shooting luck is mostly noise, which is why the model regresses it.</li></ul>`;
    H.findings.forEach(f => h += f(R));
    h += `<h3>What was not done</h3><ul><li>No orders, no fills, no trading rule. A pace gap is a statement about points, not about a price.</li><li>The model has no team identities or home-court term; both offences use the same game-level rates.</li><li>Only November 2026 games (through ${A.P.meta.data_through}); a single season's early part. Nothing here is out-of-season evidence.</li></ul></div>`;
    return h;
  }
  const VIEW = { game: () => { const g = byId(A.sel); return g ? gameView(g) : '<div class="pad"><div class="callout">Pick a game on the left.</div></div>'; }, cohort: cohortView, findings: findingsView };
  function redraw(keepList) {
    renderList();
    $('view').innerHTML = VIEW[A.tab]();
    const g = byId(A.sel); $('side').innerHTML = g ? sideGame(g) : '';
    const s = $('scrub'); if (s) s.oninput = () => { A.mark = +s.value; redraw(); };
    const k = $('kslide'); if (k) k.oninput = () => { A.K = +k.value; $('view').innerHTML = VIEW.game(); const g = byId(A.sel); $('side').innerHTML = sideGame(g); bind(); };
  }
  function bind() { const s = $('scrub'); if (s) s.oninput = () => { A.mark = +s.value; redraw(); }; const k = $('kslide'); if (k) k.oninput = () => { A.K = +k.value; $('view').innerHTML = VIEW.game(); bind(); }; }
  function setTab() { document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.t === A.tab)); }

  async function boot() {
    const lay = window.GAP_LAYER || 'public';
    const get = async u => { const r = await fetch(u, { cache: 'no-cache' }); if (!r.ok) throw new Error(u + ' ' + r.status); return r.json(); };
    try { A.P = await get('data/pack_public.json'); if (lay === 'private') A.M = await get('data/pack_private.json'); }
    catch (e) { $('view').innerHTML = `<div class="pad"><div class="callout r">Could not load the data pack (${e.message}). Serve this folder with serve.py (file:// cannot fetch).</div></div>`; return; }
    A.layer = lay; A.games = A.P.games; A.dates = dates(); A.f = defaults();
    $('layertag').textContent = lay === 'private' ? 'PRIVATE · market layer on' : 'PUBLIC · model + ESPN only'; $('layertag').className = 'tag ' + (lay === 'private' ? 'red' : 'ok');
    if (lay === 'private' && GAP.ext.init) GAP.ext.init(A);
    A.sel = A.games.slice().sort((a, b) => Math.abs(b.m.gap) - Math.abs(a.m.gap))[0].id;
    $('tabs').querySelectorAll('button').forEach(b => b.onclick = () => { A.tab = b.dataset.t; setTab(); redraw(); });
    $('reset').onclick = () => { A.f = defaults(); renderFilters(); redraw(); };
    $('theme').onclick = () => { const r = document.documentElement; r.dataset.theme = r.dataset.theme === 'light' ? 'dark' : 'light'; try { localStorage.setItem('gap-theme', r.dataset.theme); } catch (e) { } redraw(); };
    try { const t = localStorage.getItem('gap-theme'); if (t) document.documentElement.dataset.theme = t; } catch (e) { }
    renderFilters(); redraw(); window.GAP_STATE = A;
  }
  return { boot, A, hooks: H, ext: {}, util: { $, fx, pc, sg, cls, ci, mean, chart, path, dots, vline, css, legend, table, scatter, pUnder, byId, MARKS, stateAt, cohort, redraw, renderFilters } };
})();
