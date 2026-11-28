"""Shared entry builder (same semantics as build_archive.run_date) for a grid-game object g with attributes
T0, n, tickers, strike, nb, na (NO bid/ask, dollars), age, el, final_total, ot, no_wins, event."""
import math, numpy as np
from build_archive import median_at, blocks, FRESH, SCAN_S, HORIZ

def entries_for_game(g, d, gid, anchors, desc, bid_sz=None, ask_sz=None):
    """anchors: list of (window, t_wall, S, T, next_t_wall_or_nan). desc: dict of per-game descriptors copied onto every row.
    bid_sz/ask_sz: optional (S, n) NO-bid / NO-ask L1 sizes."""
    rows, paths = [], []
    for w, tw, S_, T, nxt_t in anchors:
        if not (tw > g.T0): continue
        k0 = int(math.ceil(tw - g.T0))
        if k0 >= g.n - 10: continue
        kk = min(g.n, k0 + SCAN_S + 1)
        valid = (~np.isnan(g.nb[:, k0:kk])) & (~np.isnan(g.na[:, k0:kk])) & (g.na[:, k0:kk] > g.nb[:, k0:kk]) & (g.age[:, k0:kk] <= FRESH)
        ents = []
        for si in range(len(g.tickers)):
            if not valid[si].any(): continue
            ks = k0 + int(np.argmax(valid[si])); K = float(g.strike[si])
            if math.floor(K) + 1 - S_ < 1: continue
            ents.append((si, ks))
        if not ents: continue
        med0 = median_at(g, min(k for _, k in ents))
        mids = {si: 100 * (g.nb[si, ks] + g.na[si, ks]) / 2 for si, ks in ents}
        atm_si = min(mids, key=lambda i: abs(mids[i] - 50))
        order = sorted(mids, key=lambda i: g.strike[i]); rank = {si: j for j, si in enumerate(order)}
        for si, ks in ents:
            bid, ask = 100 * g.nb[si, ks], 100 * g.na[si, ks]
            rec = dict(date=d, espn_id=gid, event=g.event, ticker=g.tickers[si], window=w, t_entry=g.T0 + ks, t_anchor=tw, S=S_, H1=desc["H1"], T=T,
                       strike=float(g.strike[si]), no_bid=round(bid), no_ask=round(ask), age=float(g.age[si, ks]), median0=med0,
                       atm_offset=rank[si] - rank[atm_si], n_strikes=len(ents), final_total=g.final_total, ot=g.ot, no_wins=bool(g.no_wins[si]),
                       el_entry=float(g.el[ks]), nxt_to_s=(nxt_t - (g.T0 + ks)) if nxt_t == nxt_t else np.nan, game_end_s=g.n - ks)
            if bid_sz is not None: rec["no_bid_sz"] = float(bid_sz[si, ks]); rec["no_ask_sz"] = float(ask_sz[si, ks])
            for hs in HORIZ:
                kh = min(g.n - 1, ks + hs)
                rec[f"el_{hs}"] = float(g.el[kh]); rec[f"med_{hs}"] = median_at(g, kh)
                b = g.nb[si, kh]; rec[f"bid_{hs}"] = np.nan if np.isnan(b) else round(100 * b)
                m_ = 100 * (g.nb[si, kh] + g.na[si, kh]) / 2; rec[f"mid_{hs}"] = np.nan if np.isnan(m_) else m_
                both = (g.age[:, ks] <= FRESH) & (g.age[:, kh] <= FRESH) & ~np.isnan(g.nb[:, ks]) & ~np.isnan(g.na[:, ks]) & ~np.isnan(g.nb[:, kh]) & ~np.isnan(g.na[:, kh])
                both[si] = False
                rec[f"nbrmid_{hs}"] = float(np.mean(50 * (g.nb[both, kh] + g.na[both, kh] - g.nb[both, ks] - g.na[both, ks]))) if both.any() else np.nan
            if not np.isnan(nxt_t):
                kn = int(min(g.n - 1, max(ks, math.floor(nxt_t - g.T0)))); b = g.nb[si, kn]
                rec["bid_nto"] = np.nan if np.isnan(b) else round(100 * b); rec["el_nto"] = float(g.el[kn]); rec["med_nto"] = median_at(g, kn)
            rec.update(desc); rows.append(rec); paths.append(blocks(100 * g.nb[si, ks:]))
    return rows, paths
