"""How good is the labelled PARTIAL_HISTORY fallback (teams with 1-2 earlier games) for M6/M7/M8? Same walk-forward; fit on >=3-game rows, predict the 1-2-game rows. Descriptive."""
import json, pickle, sys
import numpy as np
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
h, layer, store, dev, ev = C.setup()
m6, m7, m8 = (C.load_model_module(m) for m in ("m6", "m7", "m8"))
PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
ids = set(C.identity_gids()) & set(h.by_gid)
full6 = {g["gid"] for g in h.games if m6.features(store, g, True)[0] is not None}
cold = [g for g in h.games if g["gid"] in ids and g["gid"] not in full6]
sp = json.load(open(C.MACHINE / "m7/artifacts/spec.json")); s8 = json.load(open(C.MACHINE / "m8/artifacts/spec.json"))
specs = {"M6": (lambda g: m6.features(store, g, True, min_games=1)[0], lambda tr: m6.Stack(0).fit(tr), lambda g: m6.features(store, g, True)[0]),
         "M7": (lambda g: m7.features(store, g, sp["variant"], True, min_games=1)[0], lambda tr: m7.Forest(sp["params"], 0).fit(tr), lambda g: m7.features(store, g, sp["variant"], True)[0]),
         "M8": (lambda g: m8.features(store, g, s8["policy"], min_games=1)[0], lambda tr: m8.Refit(s8["intercept"]).fit(tr), lambda g: m8.features(store, g, s8["policy"])[0])}
out = {"n_cold_games": len(cold), "dates": len(ev)}
tr_rows = {"M6": m6.build_rows(store, h.games, True), "M7": m7.build_rows(store, h.games, sp["variant"], True), "M8": m8.build_rows(store, h.games, s8["policy"])}
for m, (feat1, fit, _) in specs.items():
    p, gs = [], []
    for d in ev:
        te = [g for g in cold if g["date"] == d]
        if not te: continue
        tr = [r for r in tr_rows[m] if r["date"] < d]
        if len(tr) < 150: continue
        try: mod = fit(tr)
        except ValueError: continue
        for g in te:
            x = feat1(g)
            if x is None: continue          # a team with 0 games: Unavailable
            p.append(float(mod.predict(x[None, :])["p"][0])); gs.append(g["gid"])
    y = np.array([float(h.by_gid[g]["hs"] > h.by_gid[g]["as"]) for g in gs]); p = np.array(p)
    ref = {k: np.array([PRED[k][g]["p"] for g in gs]) for k in ("M5", "ELO", "FLAT")}
    out[m] = {"n": len(gs), "log_loss": float(S.logloss_each(p, y).mean()), "brier": float(S.brier_each(p, y).mean()), "acc": float(np.mean((p > .5) == (y > .5))),
              **{f"{k}_log_loss": float(S.logloss_each(v, y).mean()) for k, v in ref.items()}, "vs_M5": S.paired_boot(S.logloss_each(p, y), S.logloss_each(ref["M5"], y)),
              "vs_FLAT": S.paired_boot(S.logloss_each(p, y), S.logloss_each(ref["FLAT"], y))}
    print(m, json.dumps(out[m], default=float)[:420], flush=True)
json.dump(out, open(C.OUT / "fallback_eval.json", "w"), indent=1, default=float)
