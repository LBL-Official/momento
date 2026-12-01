// Contract identity: a selection is {gid, ticker, strike, side:'NO'}. The ticker is the key; strike/row position/ESPN game are verified, never assumed.
(function (root) {
  function findByTicker(state, ticker) {
    for (const g of state.games || []) for (const r of g.rungs || []) if (r.ticker === ticker) return { g, r };
    return null;
  }
  // -> {ok, game, rung, reason}. ok=false means: show NOTHING actionable.
  function resolve(state, sel, book) {
    if (!sel || !sel.ticker) return { ok: false, none: true, reason: 'no contract selected' };
    const f = findByTicker(state, sel.ticker);
    if (!f) return { ok: false, reason: 'contract no longer listed' };
    if (!f.g.espn || f.g.espn.id !== sel.gid) return { ok: false, reason: 'ticker belongs to a different game' };
    if (sel.strike != null && Math.abs(f.r.strike - sel.strike) > 1e-9) return { ok: false, reason: 'strike changed: selected ' + sel.strike + ', exchange ' + f.r.strike };
    if (sel.side && sel.side !== 'NO') return { ok: false, reason: 'unsupported side' };
    if (book) {
      if (book.ticker !== sel.ticker) return { ok: false, reason: 'order book is for another ticker' };
      if (book.strike != null && Math.abs(book.strike - f.r.strike) > 1e-9) return { ok: false, reason: 'order book strike ' + book.strike + ' != ladder strike ' + f.r.strike };
    }
    return { ok: true, game: f.g, rung: f.r, reason: null };
  }
  const api = { resolve, findByTicker };
  if (typeof module !== 'undefined') module.exports = api; else root.ID = api;
})(typeof window !== 'undefined' ? window : globalThis);
