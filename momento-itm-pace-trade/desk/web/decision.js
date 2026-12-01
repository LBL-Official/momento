/* Manual trade decision card: exit capacity first, scoring acceleration second. Pure functions (testable in Node) + one HTML builder.
   Prices are dollars (0-1) as returned by the order book; bids/asks are [[price, qty], ...] best first. Quantities stay fractional in every calculation;
   rounding happens only when text is produced. This file only computes; nothing here acts on the exchange. */
(function (root) {
  const c100 = p => Math.round(p * 100);
  const fee = (q, p, maker) => q <= 0 ? 0 : Math.ceil((maker ? 0.0175 : 0.07) * q * p * (1 - p) * 100 - 1e-9) / 100;     // per fill, rounded up to the cent
  const f0 = x => Math.round(x).toLocaleString('en-US');

  // Quantity that can be sold within `delta` cents of the best bid, plus size-weighted price and net proceeds after taker fees.
  function exitCapacity(bids, Q, delta) {
    delta = delta == null ? 1 : delta;
    const out = { Q, delta, best_c: null, best_qty: 0, within_qty: 0, exit_qty: 0, pct: 0, outside: Q, avg_c: null, net_usd: null, full: null };
    if (!bids || !bids.length || !(Q > 0)) return out;
    const best = c100(bids[0][0]); out.best_c = best; out.best_qty = bids[0][1];
    for (const [p, q] of bids) if (c100(p) >= best - delta) out.within_qty += q;                                   // boundary level included
    out.exit_qty = Math.min(Q, out.within_qty); out.pct = 100 * out.exit_qty / Q; out.outside = Q - out.exit_qty;
    const w = walk(bids, out.exit_qty); out.avg_c = w.avg_c; out.net_usd = w.net; out.gross_usd = w.gross; out.fees_usd = w.fees;
    const full = walk(bids, Q); out.full = { qty: full.qty, unpriced: Q - full.qty, avg_c: full.avg_c, net_usd: full.net, worst_c: full.worst_c, depth_ok: Q - full.qty < 1e-9 };
    return out;
  }
  // Sell (walk bids) or buy (walk asks) `qty`; taker fee per level.
  function walk(levels, qty) {
    let left = qty, gross = 0, fees = 0, got = 0, worst = null;
    for (const [p, q] of levels) { if (left <= 1e-12) break; const t = Math.min(left, q); if (t <= 0) continue; gross += p * t; fees += fee(t, p, false); left -= t; got += t; worst = c100(p); }
    return { qty: got, gross, fees, net: gross - fees, avg_c: got ? 100 * gross / got : null, worst_c: worst };
  }
  function buyCost(asks, qty) { const w = walk(asks || [], qty); return { qty: w.qty, unpriced: qty - w.qty, avg_c: w.avg_c, all_in_c: w.qty ? 100 * (w.gross + w.fees) / w.qty : null, total_usd: w.gross + w.fees, worst_c: w.worst_c }; }

  // Over needs H points in m regulation minutes; H uses the integer points required to win the over.
  function scoring(K, S, m, period, state, cfg) {
    cfg = cfg || {}; const L = cfg.len || 40, per = cfg.per || 2, half = !!cfg.half;
    const fl = Math.floor(K), H = fl + 1 - S, o = { K, S, m, H, state: 'LIVE' };
    if (state === 'post') return Object.assign(o, { state: 'FINAL' });
    if (H <= 0) return Object.assign(o, { state: 'CROSSED' });                                // the over has already won: nothing left to accelerate
    if (period > per) return Object.assign(o, { state: half ? 'HALF_END' : 'OVERTIME' });
    o.L = L; if (state === 'pre' || m >= L) return Object.assign(o, { state: 'PREGAME', r_req: H / L });
    if (m <= 0) return Object.assign(o, { state: half ? 'HALF_END' : 'REG_END' });
    o.r_req = H / m; o.r_obs = S / (L - m); o.acc = (L - m) > 0 && S > 0 ? 100 * (o.r_req / o.r_obs - 1) : null; return o;
  }
  const mmss = m => { let mm = Math.floor(m), ss = Math.round((m - mm) * 60); if (ss === 60) { mm += 1; ss = 0; } return mm + ':' + String(ss).padStart(2, '0'); };
  function scoringSentence(sc) {
    if (sc.state === 'CROSSED') return 'The over has already won (' + sc.S + ' points scored).';
    if (sc.state === 'FINAL') return 'Game is final.';
    if (sc.state === 'OVERTIME') return 'Overtime: regulation scoring rate does not apply (over needs ' + sc.H + ' more points).';
    if (sc.state === 'PREGAME') return 'Pregame: over needs ' + sc.H + ' points in ' + mmss(sc.L) + ' (' + sc.r_req.toFixed(2) + '/min).';
    if (sc.state === 'HALF_END') return 'The half is over: this market is settling.';
    if (sc.state === 'REG_END') return 'Regulation is over: the over needs ' + sc.H + ' more points in overtime.';
    const base = 'Over needs ' + sc.H + ' points in ' + mmss(sc.m) + ' — ' + sc.r_req.toFixed(2) + '/min';
    if (sc.acc == null) return base + '; no observed rate yet.';
    const a = sc.acc, ob = sc.r_obs.toFixed(2) + '/min observed';
    if (a >= 0) return base + ', ' + (a < 10 ? 'only ' : a >= 25 ? 'a steep ' : '') + a.toFixed(1) + '% above the ' + ob + '.';
    return base + ', ' + (-a).toFixed(1) + '% below the ' + ob + '.';
  }

  // Everything the card shows, as data. inp: see buildCard.
  function compute(inp) {
    const r = { mode: inp.mode, ticker: inp.ticker, strike: inp.strike, Q: inp.Q, delta: inp.delta == null ? 1 : inp.delta };
    const bs = inp.bookState || (inp.book ? 'ok' : 'missing');
    r.book_state = bs; const stale = inp.book && inp.book.ageS != null && inp.book.ageS > (inp.bookStaleS || 3);
    if (stale && bs === 'ok') r.book_state = 'stale';
    r.cap = (r.book_state === 'ok') ? exitCapacity(inp.book.bids, inp.Q, r.delta) : null;
    r.sc = inp.score ? scoring(inp.strike, inp.score.S, inp.score.m, inp.score.period, inp.score.state, inp.score.cfg) : null;
    r.score_stale = !!(inp.score && inp.score.ageS != null && inp.score.ageS > (inp.scoreStaleS || 25) && !inp.score.timeout);
    if (r.cap && inp.mode === 'entry' && inp.book.asks) {
      const b = buyCost(inp.book.asks, inp.Q), s = walk(inp.book.bids, inp.Q);
      r.entry = { all_in_c: b.all_in_c, ask_unpriced: b.unpriced, resale_net_usd: s.qty >= inp.Q - 1e-9 ? s.net : null, resale_unpriced: inp.Q - s.qty, resale_c: s.qty >= inp.Q - 1e-9 ? 100 * s.net / inp.Q : null };
      if (r.entry.all_in_c != null && r.entry.resale_c != null) { r.entry.rt_c = r.entry.all_in_c - r.entry.resale_c; r.entry.rt_usd = b.total_usd - s.net; }
    }
    if (r.cap && inp.mode === 'manage' && inp.held > 0 && inp.basisC != null) {
      const q = Math.min(inp.Q, inp.held), s = walk(inp.book.bids, q), cost = q * inp.basisC / 100;
      r.manage = { qty: q, held: inp.held, basis_c: inp.basisC, sell_net_usd: s.net, depth_ok: q - s.qty < 1e-9, unpriced: q - s.qty, pnl_usd: s.qty ? s.net - s.qty * inp.basisC / 100 : null, p_breakeven: s.qty >= q - 1e-9 ? s.net / q : null, house_p: inp.housePUnder == null ? null : inp.housePUnder };
    }
    return r;
  }

  function buildCard(inp) {
    const r = compute(inp), team = inp.teams || '', Q = inp.Q, fmtQ = f0(Q);
    const mode = inp.mode === 'manage' ? 'MANAGING POSITION' : 'CONSIDERING ENTRY';
    let cls = 'neutral', head, sub = '';
    if (inp.bookState === 'mismatch') { cls = 'red'; head = 'TICKER MISMATCH — values suppressed'; sub = inp.mismatchReason || ''; }
    else if (inp.bookState === 'loading') { cls = 'grey'; head = 'loading book…'; }
    else if (r.book_state === 'missing' || !inp.book || !inp.book.bids || !inp.book.bids.length) { cls = 'red'; head = r.book_state === 'missing' ? 'NO BOOK — EXIT DEPTH UNVERIFIED' : 'NO BIDS — NOTHING TO SELL INTO'; sub = 'no executable No bids are displayed'; }
    else if (r.book_state === 'stale') { cls = 'red'; head = 'EXIT DEPTH UNVERIFIED'; sub = 'book is ' + inp.book.ageS.toFixed(1) + 's old (limit ' + (inp.bookStaleS || 3) + 's)'; }
    else {
      const c = r.cap, pct = c.pct >= 100 ? '100' : String(Math.floor(c.pct));
      cls = c.pct >= 100 - 1e-9 ? 'neutral' : c.pct < 50 ? 'red' : 'amber';
      head = pct + '% EXITABLE WITHIN ' + c.delta + '¢ NOW';
      sub = f0(c.exit_qty) + ' of ' + fmtQ + ' contracts · ' + f0(c.outside) + ' outside tolerance · best bid ' + c.best_c + '¢';
    }
    let det = '';
    if (r.cap) {
      const c = r.cap;
      det += '<div class=dl>best bid <b>' + c.best_c + '¢ × ' + f0(c.best_qty) + '</b> · within ' + c.delta + '¢: <b>' + c.within_qty.toFixed(2) + '</b> · size-weighted exit <b>' + (c.avg_c == null ? '—' : c.avg_c.toFixed(1) + '¢') + '</b> · net <b>$' + (c.net_usd == null ? '—' : c.net_usd.toFixed(2)) + '</b> after fees (' + f0(c.exit_qty) + ' contracts)</div>';
      det += '<div class=dl>full size: ' + (c.full.depth_ok ? 'avg <b>' + c.full.avg_c.toFixed(1) + '¢</b> (worst ' + c.full.worst_c + '¢) · net <b>$' + c.full.net_usd.toFixed(2) + '</b>' : '<span class=amber>only ' + f0(c.full.qty) + ' visible; <b>' + f0(c.full.unpriced) + '</b> unpriced</span>' + (c.full.qty ? ' · visible net $' + c.full.net_usd.toFixed(2) : '')) + '</div>';
    }
    if (r.entry) {
      const e = r.entry;
      det += '<div class=dl>entry all-in <b>' + (e.all_in_c == null ? '—' : e.all_in_c.toFixed(1) + '¢') + '</b>' + (e.ask_unpriced > 1e-9 ? ' <span class=amber>(' + f0(e.ask_unpriced) + ' beyond visible asks)</span>' : '') + ' · sell the same ' + fmtQ + ' now: ' + (e.resale_c == null ? '<span class=amber>' + f0(e.resale_unpriced) + ' unpriced</span>' : '<b>' + e.resale_c.toFixed(1) + '¢</b> net') + (e.rt_c != null ? ' · <b>round trip costs ' + e.rt_c.toFixed(1) + '¢/contract = $' + e.rt_usd.toFixed(2) + '</b>: the rebound you need just to break even' : '') + '</div>';
    }
    if (r.manage) {
      const m = r.manage;
      det += '<div class=dl>' + (inp.manualInventory ? '<span class=amber>MANUAL inventory</span> ' : '') + 'held <b>' + f0(m.held) + '</b> @ ' + m.basis_c.toFixed(1) + '¢ all-in · trim ' + f0(m.qty) + ' · sell-now net <b>$' + m.sell_net_usd.toFixed(2) + '</b> · P&amp;L <b class="' + (m.pnl_usd < 0 ? 'neg' : 'pos') + '">' + (m.pnl_usd == null ? '—' : (m.pnl_usd < 0 ? '-$' : '+$') + Math.abs(m.pnl_usd).toFixed(2)) + '</b>' + (m.p_breakeven != null ? ' · hold only if under probability &gt; <b>' + (100 * m.p_breakeven).toFixed(1) + '%</b>' + (m.house_p != null ? ' (house ' + (100 * m.house_p).toFixed(0) + '%, exploratory)' : '') : ' · <span class=amber>' + f0(m.unpriced) + ' unpriced</span>') + '</div>';
    } else if (inp.mode === 'manage') det += '<div class=dl><span class=amber>No held quantity entered' + (inp.manualInventory ? ' (account feed offline: manual entry only)' : '') + '</span></div>';
    // scoring sentence, suppressed on its own when the score source is stale
    let scoreLine;
    if (!r.sc) scoreLine = '<span class=amber>score unavailable</span>';
    else if (r.score_stale) scoreLine = '<span class=red>SCORE STALE (' + Math.round(inp.score.ageS) + 's old): acceleration suppressed</span>';
    else scoreLine = '<b>' + scoringSentence(r.sc) + '</b>';
    let scoreDet = '';
    if (r.sc && !r.score_stale && r.sc.r_req != null && r.sc.r_obs != null && r.sc.state === 'LIVE')
      scoreDet = 'points needed <b>' + r.sc.H + '</b> · game time left <b>' + mmss(r.sc.m) + '</b> · required <b>' + r.sc.r_req.toFixed(2) + '</b>/min · observed <b>' + r.sc.r_obs.toFixed(2) + '</b>/min · acceleration <b>' + (r.sc.acc == null ? '—' : (r.sc.acc >= 0 ? '+' : '') + r.sc.acc.toFixed(1) + '%') + '</b>';
    let houseLine = '';
    if (r.sc && !r.score_stale && r.sc.r_req != null && inp.houseRate != null) houseLine = 'house expects <b>' + inp.houseRate.toFixed(2) + '</b>/min → required is <b>' + (r.sc.r_req - inp.houseRate >= 0 ? '+' : '') + (r.sc.r_req - inp.houseRate).toFixed(2) + '</b>/min vs house <span class=mut>(exploratory)</span>';
    const extra = [];
    if (inp.margin != null) extra.push('margin ' + (inp.margin > 0 ? '+' : '') + inp.margin);
    if (inp.bonus) extra.push(inp.bonus);
    const ages = [inp.book && inp.book.ageS != null ? 'book ' + inp.book.ageS.toFixed(1) + 's old' : 'no book', inp.score && inp.score.ageS != null ? 'score ' + Math.round(inp.score.ageS) + 's old' : null, 'calc ' + (inp.nowLabel || '')].filter(Boolean).join(' · ');
    return '<div class="dc ' + cls + '"><div class=dt><span>UNDER ' + inp.strike + ' · ' + team + ' · ' + fmtQ + ' CONTRACTS</span><span class=dm>' + mode + '</span><span class=dtk>' + (inp.ticker || '') + ' · No</span></div>'
      + '<div class=dh>' + head + '</div>' + (sub ? '<div class=ds>' + sub + '</div>' : '') + '<div class=dscore>' + scoreLine + '</div>'
      + '<div class=dmore>' + (scoreDet ? '<div class=dl>' + scoreDet + '</div>' : '') + (houseLine || extra.length ? '<div class=dl>' + [houseLine, extra.join(' · ')].filter(Boolean).join(' · ') + '</div>' : '') + det + '<div class="dl mut" title="Displayed exit depth: bids available in the snapshot; future liquidity can change before you sell.">' + ages + ' · displayed exit depth, not a guarantee</div></div></div>';
  }
  const api = { exitCapacity, walk, buyCost, scoring, scoringSentence, compute, buildCard, mmss, fee };
  if (typeof module !== 'undefined') module.exports = api; else root.DECISION = api;
})(typeof window !== 'undefined' ? window : globalThis);
