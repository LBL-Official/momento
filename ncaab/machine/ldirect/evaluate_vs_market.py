"""Direct remaining-score model vs the Kalshi NCAAB winner / totals mids on matched checkpoints; fallback-path (possession counts missing / low) comparison.

FORECAST SCORING ONLY. A quote touch is not a fill; nothing here is a trade rule or an edge claim. Research, no orders.
Checkpoints = EVAL halftime + official TV timeouts (rows_eval.pkl). Market receipt rule: the latest Kalshi quote with wall_ns <= the checkpoint receipt_ns, at most 300 s old,
bid > 0, ask > bid, spread <= 20c. Independent basketball-only models: L3 (Kalman, contract = the same point-in-time team-form prior the direct model uses, no market),
L8 state-only (logistic on score / clock / possession / bonus), direct model (FULL and PRIOR_SCORE, frozen on DEV; P(home win) and P(total > strike) from Direct.sample joint paths
incl. overtime). SM-market blend: logit-average, weight fitted on DEV-eligible checkpoints only (DEV hold 2026-11-11..17 with the direct model refit on <= 2026-11-10, so those
predictions are out of sample for the model; the weight is then frozen and applied to EVAL).
    python -m ldirect.evaluate_vs_market build   [--limit N]
    python -m ldirect.evaluate_vs_market report
"""
from __future__ import annotations
import argparse, json, math, pathlib, pickle, sys, time
import numpy as np
import pandas as pd
from lcommon.fit_constants import ROOT
from lcommon.analyze import boot, ll
from lcommon.replay import PLAY_COLS
from . import model as M
from .run import OUT as DIR, TRAIN_LAST, crps

PANEL = pathlib.Path.home() / "MomentoArchive/ncaab/h2pace/panel"
ROWS_PKL = DIR / "market_rows.pkl"
MAX_AGE_S, MAX_SPREAD = 300.0, 0.20
S_WIN = 2000
EPS = 1e-4
MID_BAND = (0.05, 0.95)             # totals strikes with a mid outside this band are trivial and excluded from the strike comparison (declared before results)
DEV_HOLD_FIRST = "2026-11-11"


def logit(p):
    p = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    return np.log(p / (1 - p))


def sigm(z):
    return 1.0 / (1.0 + np.exp(-z))


# ------------------------------------------------------------------------------------------------------------------------------------------------ quotes
def read_quotes(event_prefix: str, date: str):
    out = []
    for d in {date, (pd.Timestamp(date) + pd.Timedelta(days=1)).date().isoformat()}:
        f = PANEL / "quotes" / f"{d}.parquet"
        if f.exists():
            out.append(pd.read_parquet(f, filters=[("ticker", ">=", event_prefix + "-"), ("ticker", "<", event_prefix + "-~")]))
    if not out:
        return None
    q = pd.concat(out).sort_values("wall_ns")
    return q if len(q) else None


def latest_quote(q, ns):
    """Latest quote at or before ns -> (mid, spread, age_s, status). status: OK | NO_QUOTE | STALE | WIDE | CROSSED."""
    if q is None or not len(q):
        return None, None, None, "NO_QUOTE"
    i = int(np.searchsorted(q.wall_ns.to_numpy(), ns, side="right")) - 1
    if i < 0:
        return None, None, None, "NO_QUOTE"
    r = q.iloc[i]
    bid, ask, age = r.yes_bid_e4 / 1e4, r.yes_ask_e4 / 1e4, (ns - int(r.wall_ns)) / 1e9
    if age > MAX_AGE_S:
        return None, ask - bid, age, "STALE"
    if not (0 < bid < ask <= 1.0):
        return None, ask - bid, age, "CROSSED"
    if ask - bid > MAX_SPREAD + 1e-9:
        return None, ask - bid, age, "WIDE"
    return (bid + ask) / 2.0, ask - bid, age, "OK"


# ------------------------------------------------------------------------------------------------------------------------------------------------ model outputs
def direct_outputs(m, row_df, i, strikes, S, seed):
    r = row_df.iloc[[i]].astype({"rem_s": float})
    hr, ar, oh, oa = m.sample(r, S, seed)
    mg = float(r["margin"].iloc[0]) + hr - ar + oh - oa
    p_win = float(np.mean(mg > 0) + 0.5 * np.mean(mg == 0))
    tot = float(r["total"].iloc[0]) + hr + ar + oh + oa
    return p_win, {float(k): float(np.mean(tot > k)) for k in strikes}


def build(limit=None):
    import duckdb
    from lcommon.events import triggers
    from lcommon.interface import PregameContract, METHODS
    from lcommon.snapshot import freeze
    from lcommon.deadline import Budget
    from lcommon import core
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import l3, l8      # noqa: F401
    ev = pickle.load(open(DIR / "rows_eval.pkl", "rb")).reset_index(drop=True)
    dev = pickle.load(open(DIR / "rows_dev.pkl", "rb")).reset_index(drop=True)
    dres = json.load(open(DIR / "direct_eval.json"))
    l2 = {v: dres["selection"][v]["chosen_l2"] for v in ("FULL", "PRIOR_SCORE", "SCORE_ONLY")}
    tr = dev[dev.date <= TRAIN_LAST]
    models = {"EVAL": {v: M.Direct.fit(dev, v, l2[v]) for v in ("FULL", "PRIOR_SCORE")},
              "DEVHOLD": {v: M.Direct.fit(tr, v, l2[v]) for v in ("FULL", "PRIOR_SCORE")}}
    gm = pd.read_parquet(PANEL / "games.parquet")
    gm["espn_id"] = gm.espn_id.astype(str)
    gm = gm.set_index("espn_id")
    c = core.constants()
    cid = c["constants_id"]
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    out, t0 = [], time.time()
    jobs = []
    for split, df in (("EVAL", ev), ("DEVHOLD", dev[dev.date >= DEV_HOLD_FIRST])):
        df = df.copy()
        df["game_id"] = df.game_id.astype(str)
        df = df.reset_index(drop=True)
        for gid, sub in df.groupby("game_id", sort=True):
            jobs.append((split, gid, df, sub.index.to_numpy()))
    if limit:
        jobs = jobs[:limit]
    for ji, (split, gid, df, idx) in enumerate(jobs):
        sub = df.loc[idx].reset_index(drop=True)
        meta = gm.loc[gid] if gid in gm.index else None
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        trg = {(t["kind"], t["seq"]): t for t in triggers(pl, gid, str(sub.home_id.iloc[0]), str(sub.away_id.iloc[0]))}
        r0 = sub.iloc[0]
        k = PregameContract("TEAMFORM", "prior-1", margin_mu=float(r0.prior_margin), total_mu=float(r0.prior_total), margin_sd=14.8, total_sd=c["league_total_sd"], pace=float(r0.prior_pace),
                            cutoff_ns=0, fingerprint="teamform-prior", provenance={"derived": ["TEAM_FORM_PRIOR"]})
        date = str(r0.date)[:10]
        qw = qt = None
        if meta is not None:
            qw = read_quotes(f"{meta.game_key}", date)
            qw = qw[qw.ticker == f"{meta.game_key}-{meta.home_code}"] if qw is not None else None
            qt = read_quotes(str(meta.event), date)
        qtg = {t: g.reset_index(drop=True) for t, g in qt.groupby("ticker")} if qt is not None else {}
        fin_total = float(r0.total + r0.home_rem + r0.away_rem + r0.ot_home + r0.ot_away)
        y_home = float(r0.final_margin > 0)
        for i, (_, row) in enumerate(sub.iterrows()):
            key = ("HALFTIME" if row.kind == "HALFTIME" else "MEDIA_TIMEOUT", int(row.seq))
            t = trg.get(key)
            if t is None:
                continue
            ns = int(row.receipt_ns)
            snap = freeze(t["state"], k, ns, constants_id=cid)
            f3 = METHODS["L3"]().forecast(snap, Budget(trigger=row.kind))
            try:
                p8 = METHODS["L8"](variant="L8_LEARNED_STATE_ONLY").forecast(snap, Budget(trigger=row.kind)).p_home
            except Exception:       # noqa: BLE001
                p8 = None
            if meta is None:
                mid, spr, age, qs = None, None, None, "NOT_IN_PANEL"
            else:
                mid, spr, age, qs = latest_quote(qw, ns)
            ladder = []
            if meta is not None:
                for tk, g in qtg.items():
                    lm, ls, la, lst = latest_quote(g, ns)
                    ladder.append((float(int(tk.rsplit("-", 1)[1])) - 0.5, lm, ls, la, lst))
            strikes = [s for s, lm, *_ in ladder if lm is not None and MID_BAND[0] <= lm <= MID_BAND[1]]
            rec = {"split": split, "game_id": gid, "date": date, "kind": row.kind, "seq": int(row.seq), "elapsed_s": float(row.elapsed_s), "y_home": y_home, "fin_total": fin_total,
                   "qstatus": qs, "p_mkt": mid, "spread": spr, "age_s": age, "p_l3": f3.p_home, "p_l8": p8, "l3_total_mean": f3.total_mean, "l3_total_sd": f3.total_sd}
            seed = (int(gid) * 1000 + int(row.seq)) % 2 ** 31
            for v, mod in models[split].items():
                pw, po = direct_outputs(mod, sub, i, strikes, S_WIN, seed)
                rec[f"p_dir_{v}"] = pw
                rec[f"over_{v}"] = po
            rec["ladder"] = ladder
            out.append(rec)
        if (ji + 1) % 20 == 0:
            print(ji + 1, "/", len(jobs), round(time.time() - t0), "s", len(out), "rows", flush=True)
    pickle.dump(out, open(ROWS_PKL, "wb"))
    print("saved", len(out), flush=True)


# ------------------------------------------------------------------------------------------------------------------------------------------------ analysis
def sc(p, y):
    p = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    return {"brier": float(np.mean((p - y) ** 2)), "logloss": float(np.mean(ll(p, y)))}


def paired(pa, pb, y, games, reps=1000):
    pa, pb = np.clip(np.asarray(pa, float), EPS, 1 - EPS), np.clip(np.asarray(pb, float), EPS, 1 - EPS)
    d1, d2 = (pa - y) ** 2 - (pb - y) ** 2, ll(pa, y) - ll(pb, y)
    return {"dbrier": float(d1.mean()), "dbrier_ci95": list(boot(d1, games, reps)), "dlogloss": float(d2.mean()), "dlogloss_ci95": list(boot(d2, games, reps))}


def fit_blend(pm, pk, y):
    best = None
    for w in np.linspace(0, 1, 21):
        v = float(np.mean(ll(sigm(w * logit(pm) + (1 - w) * logit(pk)), y)))
        if best is None or v < best[1]:
            best = (float(w), v)
    return best


COLS = {"market_mid": "p_mkt", "direct_FULL": "p_dir_FULL", "direct_PRIOR_SCORE": "p_dir_PRIOR_SCORE", "L3_teamform": "p_l3", "L8_state_only": "p_l8"}


def winner_report(E):
    out = {}
    ok = E[E.qstatus == "OK"]
    for scope, sub in (("ALL", ok), ("HALFTIME", ok[ok.kind == "HALFTIME"]), ("TV_TIMEOUT", ok[ok.kind == "MEDIA_TIMEOUT"])):
        sub = sub.dropna(subset=list(COLS.values()))
        if not len(sub):
            continue
        y, g = sub.y_home.to_numpy(float), sub.game_id.to_numpy()
        o = {"n": len(sub), "n_games": int(sub.game_id.nunique()), "scores": {k: sc(sub[c], y) for k, c in COLS.items()}, "paired_minus_market": {}}
        for k, c in COLS.items():
            if k != "market_mid":
                o["paired_minus_market"][k] = paired(sub[c].to_numpy(float), sub.p_mkt.to_numpy(float), y, g)
        o["paired_direct_FULL_minus_L3"] = paired(sub.p_dir_FULL.to_numpy(float), sub.p_l3.to_numpy(float), y, g)
        out[scope] = o
    ph = {}
    for name, lo, hi in (("elapsed<1200", 0, 1200), ("1200-1800", 1200, 1800), (">=1800", 1800, 3000)):
        sub = ok[(ok.elapsed_s >= lo) & (ok.elapsed_s < hi)].dropna(subset=list(COLS.values()))
        if len(sub) > 20:
            y, g = sub.y_home.to_numpy(float), sub.game_id.to_numpy()
            ph[name] = {"n": len(sub), "n_games": int(sub.game_id.nunique()), "scores": {k: sc(sub[c], y) for k, c in COLS.items()},
                        "direct_FULL_minus_market": paired(sub.p_dir_FULL.to_numpy(float), sub.p_mkt.to_numpy(float), y, g)}
    out["by_phase"] = ph
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["build", "report", "fallback"])
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if a.stage == "build":
        build(a.limit or None)
    elif a.stage == "report":
        report()
    else:
        res = json.load(open(DIR / "market_eval.json")) if (DIR / "market_eval.json").exists() else {}
        res["fallback"] = fallback()
        (DIR / "market_eval.json").write_text(json.dumps(res, indent=1, default=float))
        print(json.dumps(res["fallback"], indent=1, default=float))


def report():
    rows = pickle.load(open(ROWS_PKL, "rb"))
    D = pd.DataFrame([{k: v for k, v in r.items() if k not in ("over_FULL", "over_PRIOR_SCORE", "ladder")} for r in rows])
    prev = json.load(open(DIR / "market_eval.json")) if (DIR / "market_eval.json").exists() else {}
    res = {"schema": "ncaab-direct-vs-market/1", "note": "forecast scoring only; a price touch is not a fill; no edge claim",
           "rules": {"max_quote_age_s": MAX_AGE_S, "max_spread": MAX_SPREAD, "totals_mid_band": MID_BAND}}
    if "fallback" in prev:
        res["fallback"] = prev["fallback"]
    E, H = D[D.split == "EVAL"].copy(), D[D.split == "DEVHOLD"].copy()
    cov = {}
    for nm, d in (("EVAL", E), ("DEVHOLD", H)):
        o = {"checkpoints": len(d), "games": int(d.game_id.nunique()), "by_qstatus": d.qstatus.value_counts().to_dict(),
             "by_kind_ok_share": {k: float((g.qstatus == "OK").mean()) for k, g in d.groupby("kind")}}
        pan = d[d.qstatus != "NOT_IN_PANEL"]
        o["in_panel_checkpoints"], o["in_panel_games"] = len(pan), int(pan.game_id.nunique())
        o["in_panel_ok_share"] = float((pan.qstatus == "OK").mean()) if len(pan) else None
        okd = d[d.qstatus == "OK"]
        if len(okd):
            o["ok_age_s"] = {str(q): float(okd.age_s.quantile(q / 100)) for q in (50, 90, 99)}
            o["ok_spread_c"] = {str(q): float(okd.spread.quantile(q / 100) * 100) for q in (50, 90, 99)}
        o["ok_checkpoints"], o["ok_games"] = len(okd), int(okd.game_id.nunique())
        o["ok_by_date"] = {str(k): int(v) for k, v in okd.groupby("date").size().items()}
        cov[nm] = o
    res["coverage"] = cov
    res["winner_eval"] = winner_report(E)
    okh = H[H.qstatus == "OK"].dropna(subset=["p_dir_FULL", "p_l3", "p_mkt"])
    okE = E[E.qstatus == "OK"].dropna(subset=["p_dir_FULL", "p_l3", "p_mkt"])
    bl = {"dev_eligible_checkpoints": len(okh), "dev_eligible_games": int(okh.game_id.nunique()),
          "history": "Kalshi winner quotes 2026-11-02..17 exist before the EVAL split. DEV hold (11-11..17) direct-model predictions are out of sample (model fit <= 11-10). L3 constants are DEV-fitted league constants only."}
    if len(okh) >= 200:
        for nm, c in (("direct_FULL", "p_dir_FULL"), ("L3_teamform", "p_l3")):
            yh, ym = okh.y_home.to_numpy(float), okh.p_mkt.to_numpy(float)
            w, v = fit_blend(okh[c].to_numpy(float), ym, yh)
            pe = sigm(w * logit(okE[c]) + (1 - w) * logit(okE.p_mkt))
            y, g = okE.y_home.to_numpy(float), okE.game_id.to_numpy()
            bl[nm] = {"weight_on_model": w, "dev": {"logloss_blend": v, "logloss_market": sc(ym, yh)["logloss"], "logloss_model": sc(okh[c], yh)["logloss"]},
                      "eval_n": len(okE), "eval_n_games": int(okE.game_id.nunique()), "eval_scores": {"blend": sc(pe, y), "market": sc(okE.p_mkt, y), "model": sc(okE[c], y)},
                      "eval_paired_blend_minus_market": paired(pe, okE.p_mkt.to_numpy(float), y, g)}
    else:
        bl["status"] = "SKIPPED: fewer than 200 eligible DEV checkpoints"
    res["sm_market_blend"] = bl
    L = []
    for r in rows:
        if r["split"] != "EVAL":
            continue
        for s, lm, ls, la, lst in r["ladder"]:
            if lm is None or not (MID_BAND[0] <= lm <= MID_BAND[1]) or ls > MAX_SPREAD or s not in r["over_FULL"]:
                continue
            L.append({"game_id": r["game_id"], "seq": r["seq"], "kind": r["kind"], "strike": s, "mid": lm, "spread": ls, "y": float(r["fin_total"] > s),
                      "p_dir_FULL": r["over_FULL"][s], "p_dir_PRIOR_SCORE": r["over_PRIOR_SCORE"][s],
                      "p_l3": 1.0 - 0.5 * math.erfc(-(s - r["l3_total_mean"]) / (max(r["l3_total_sd"], 1e-6) * math.sqrt(2)))})
    LE = pd.DataFrame(L)
    tot = {"n_strike_rows": len(LE)}
    if len(LE):
        LE["cp"] = LE.game_id + "|" + LE.seq.astype(str)
        cc = {"market_mid": "mid", "direct_FULL": "p_dir_FULL", "direct_PRIOR_SCORE": "p_dir_PRIOR_SCORE", "L3": "p_l3"}
        for scope, sub in (("ALL", LE), ("HALFTIME", LE[LE.kind == "HALFTIME"]), ("TV_TIMEOUT", LE[LE.kind == "MEDIA_TIMEOUT"])):
            if not len(sub):
                continue
            y = sub.y.to_numpy(float)
            o = {"n_strike_rows": len(sub), "n_checkpoints": int(sub.cp.nunique()), "n_games": int(sub.game_id.nunique()),
                 "scores_row_level": {k: sc(sub[c], y) for k, c in cc.items()}, "paired_minus_market_checkpoint_balanced": {}}
            for k, c in cc.items():
                if k == "market_mid":
                    continue
                s_ = sub.assign(db=(sub[c] - sub.y) ** 2 - (sub.mid - sub.y) ** 2,
                                dl=ll(np.clip(sub[c], EPS, 1 - EPS), sub.y) - ll(np.clip(sub.mid, EPS, 1 - EPS), sub.y))
                g = s_.groupby("cp").agg(db=("db", "mean"), dl=("dl", "mean"), game=("game_id", "first"))
                o["paired_minus_market_checkpoint_balanced"][k] = {"dbrier": float(g.db.mean()), "dbrier_ci95": list(boot(g.db.to_numpy(), g.game.to_numpy(), 1000)),
                                                                   "dlogloss": float(g.dl.mean()), "dlogloss_ci95": list(boot(g.dl.to_numpy(), g.game.to_numpy(), 1000))}
            b = pd.cut(sub.mid, [0.05, 0.25, 0.5, 0.75, 0.95])
            o["by_mid_bucket"] = {str(k): {"n": int(len(g)), "mean_mid": float(g.mid.mean()), "mean_direct_FULL": float(g.p_dir_FULL.mean()), "freq_over": float(g.y.mean())}
                                  for k, g in sub.groupby(b, observed=True)}
            tot[scope] = o
    res["totals_strikes_eval"] = tot
    (DIR / "market_eval.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({k: v for k, v in res.items() if k != "fallback"}, indent=1, default=float)[:9000])


def fallback():
    dev = pickle.load(open(DIR / "rows_dev.pkl", "rb"))
    ev = pickle.load(open(DIR / "rows_eval.pkl", "rb")).reset_index(drop=True)
    dres = json.load(open(DIR / "direct_eval.json"))
    models = {v: M.Direct.fit(dev, v, dres["selection"][v]["chosen_l2"]) for v in ("FULL", "PRIOR_SCORE", "SCORE_ONLY")}
    models["PRIOR_ONLY"] = M.PriorOnly.fit(dev)
    exp = ev.prior_pace * 2.0 * ev.elapsed_s / 2400.0
    ev["poss_ratio"] = (ev.poss_h + ev.poss_a) / np.maximum(exp, 1.0)
    missing = ((ev.poss_h + ev.poss_a) == 0) & (ev.elapsed_s >= 240)
    low = (ev.poss_ratio < 0.6) & ~missing & (ev.elapsed_s >= 240)
    out = {"definition": {"missing": "no possession logged (both teams) at elapsed >= 240 s", "low": "logged possessions < 60% of the count expected from elapsed time at the prior pace (not missing), elapsed >= 240 s",
                          "caveat": "the EVAL possession log is complete in nearly every row; any natural low / missing subset is small and not random. The blanked-log stress test below sets the possession log to zero on every row."},
           "counts": {"rows": len(ev), "missing": int(missing.sum()), "low": int(low.sum()), "missing_games": int(ev[missing].game_id.nunique()), "low_games": int(ev[low].game_id.nunique()),
                      "poss_ratio_quantiles": {str(q): float(ev.poss_ratio.quantile(q)) for q in (0.01, 0.05, 0.25, 0.5, 0.95)}}}
    blank = ev.copy()
    for c in ("poss_h", "poss_a", "pts_h_poss", "pts_a_poss"):
        blank[c] = 0
    y_tot, y_mar = (ev.home_rem + ev.away_rem).to_numpy(float), (ev.home_rem - ev.away_rem).to_numpy(float)

    def eval_set(idx, df):
        if len(idx) == 0:
            return None
        sub = df.loc[idx]
        res, pr = {"n": len(sub), "n_games": int(sub.game_id.nunique())}, {}
        for nm, m in models.items():
            mh, ma = m.mean(sub)
            cr = np.array([crps((lambda h: h[0] + h[1])(m.sample(sub.loc[[ix]].astype({"rem_s": float}), 400, 21 + int(ix))), y_tot[ix]) for ix in idx])
            pr[nm] = {"ae_t": np.abs(mh + ma - y_tot[idx]), "ae_m": np.abs((mh - ma) - y_mar[idx]), "crps": cr}
            res[nm] = {"total_mae": float(pr[nm]["ae_t"].mean()), "margin_mae": float(pr[nm]["ae_m"].mean()), "total_crps": float(cr.mean())}
        g = sub.game_id.to_numpy()
        res["paired_minus_PRIOR_SCORE"] = {nm: {k: {"diff": float((pr[nm][k] - pr["PRIOR_SCORE"][k]).mean()), "ci95": list(boot(pr[nm][k] - pr["PRIOR_SCORE"][k], g, 1000))}
                                                for k in ("ae_t", "ae_m", "crps")} for nm in pr if nm != "PRIOR_SCORE"}
        return res
    out["missing"] = eval_set(ev.index[missing].to_numpy(), ev)
    out["low"] = eval_set(ev.index[low].to_numpy(), ev)
    out["missing_or_low"] = eval_set(ev.index[missing | low].to_numpy(), ev)
    sub_idx = ev.index[ev.elapsed_s >= 240].to_numpy()
    out["stress_all_rows_intact"] = eval_set(sub_idx, ev)
    out["stress_all_rows_possession_blanked"] = eval_set(sub_idx, blank)
    return out


if __name__ == "__main__":
    main()
