"""Score the FROZEN candidates (out/frozen_candidates.json, sha256 in FREEZE.sha256) on fresh recorder games dated >= 2026-11-28 (DELSTON-NCAT excluded). Records every entry and its modelled exit in out/shadow/. No orders.
Usage: python score_oos.py [--rebuild]   (rebuild = rerun build.py rec oos first; run once per evaluation)"""
import sys, json, hashlib, subprocess
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_ga_oos_v1/code")
from ga_core import *
OUTD = ROOT / "out"; PY = "/Users/user/Desktop/Momento/graphento/backend/.venv/bin/python"
fz = (OUTD / "frozen_candidates.json").read_bytes(); want = [l.split()[0] for l in (ROOT / "FREEZE.sha256").read_text().splitlines() if l.endswith("out/frozen_candidates.json")]
assert hashlib.sha256(fz).hexdigest() in want, "frozen candidates changed after the freeze"
if "--rebuild" in sys.argv: subprocess.run([PY, str(ROOT / "code/build.py"), "rec", "oos"], check=True)
df, arr = load_panel(["oos"]); df = add_history(df); df["fold"] = 0; D = Data(df, arr); (OUTD / "shadow").mkdir(exist_ok=True)
cands = json.loads(fz)["candidates"]; res = []
for i, c in enumerate(cands):
    g = tuple(c["genome_idx"]); fit, d = evaluate(D, g, mingames=1, minfolds=1, minfold=1, detail=True)
    if not d: res.append(dict(cand=i, games=0)); continue
    ge = d["game_ev"]; r = np.random.default_rng(0); b = ge[r.integers(0, len(ge), (2000, len(ge)))].mean(axis=1)
    res.append(dict(cand=i, games=d["games"], entries=d["entries"], ev=d["ev"], lo=float(np.percentile(b, 2.5)), hi=float(np.percentile(b, 97.5)), settle_ev=d["settle_ev"], adverse=d["adverse"], late=d["late"], hit10=d["hit10"], hit20=d["hit20"], win=d["win"], bid=d["bid"], dev_ev=c["dev"]["ev"], dev_games=c["dev"]["games"]))
    p = decode(g); W = D.win[p["window"]]; ii = d["loc_entries"]; net = exit_values(D, ii, p)[0]
    pd.DataFrame(dict(cand=i, date=D.df.date.values[ii], game=D.df.espn_id.values[ii], window=WINS[p["window"]], strike=D.df.strike.values[ii], entry_bid=D.E[ii], net_c=net, settle_net_c=D.SET[ii])).to_csv(OUTD / f"shadow/cand{i}.csv", index=False)
json.dump(dict(oos_games_total=int(D.df.espn_id.nunique()), oos_dates=sorted(D.df.date.unique().tolist()), results=res), open(OUTD / "oos_results.json", "w"), indent=1, default=float)
print(json.dumps(res, indent=1, default=float)); print("oos games", D.df.espn_id.nunique())
