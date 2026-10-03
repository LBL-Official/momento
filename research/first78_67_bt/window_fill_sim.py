"""B9-B12, game dates 2025-11-15..2026-04-01 (inclusive), get into a fraction of trades; 6% stake resized every 10 completions, 7 slots, maker fees, start $20,000."""
import numpy as np, pandas as pd
src = open("sizing_epoch_maker.py").read().split("out = []")[0]
exec(src)
w = d[(d.f) & (pd.to_datetime(d.game_date) >= "2025-11-15") & (pd.to_datetime(d.game_date) <= "2026-04-01")].copy()
w["win"] = (w.outcome != "STOP") & (w.settle_cents > 78)
full = d[(pd.to_datetime(d.game_date) >= "2025-11-15") & (pd.to_datetime(d.game_date) <= "2026-04-01")]
out = []
def P(s=""): out.append(s); print(s)
P("# B9-B12, Nov 15 - Apr 1 window, getting into ~70% of trades\n")
sport = np.where(w.seg.str.startswith("NBA"), "NBA", "NCAAB")
P(f"Window trades available: {len(w)} B9-B12 (NBA {int((sport=='NBA').sum())}, NCAAB {int((sport=='NCAAB').sum())}); all buckets {len(full)}. Weeks in window: {((pd.Timestamp('2026-04-01')-pd.Timestamp('2025-11-15')).days+1)/7:.1f}. 70% fill => expected {0.7*len(w):.0f} trades taken (about {0.7*len(w)/((pd.Timestamp('2026-04-01')-pd.Timestamp('2025-11-15')).days+1)*7:.1f} per week).")
P(f"In-window B9-B12 results if every trade is taken: win {100*w.win.mean():.1f}%, gross EV {np.mean([(-11.0 if r.outcome=='STOP' else r.settle_cents-78.0) for r in w.itertuples()]):+.2f}c per contract.\n")
def mc(mode, pw, pl, n=2000):
    fin, dd, cnt = [], [], []
    wins = w.win.values
    for _ in range(n):
        p = np.where(wins, pw, pl); keep = rng.random(len(w)) < p
        sub = w[keep].sort_values("signal_ts").reset_index(drop=True)
        if len(sub) < 5: continue
        r = run(sub, mode=mode); fin.append(r["final"]); dd.append(r["dd"]); cnt.append(r["taken"])
    return np.array(fin), np.array(dd), np.array(cnt)
P("Fill-rate scenarios (probability of getting into a trade): random = 70% for all; adverse = 60% for trades that end up winners, 80% for trades that end up stopped; favorable = 80% / 60%. All average about 70%.\n")
P("| fills | scenario | trades taken (median) | median final $ | 5th - 95th pct | median return | median max DD | 95th pct max DD | P(finish < $20,000) |\n|---|---|---|---|---|---|---|---|---|")
for mode, mn in (("assumed", "78 in / 67 out"), ("obs", "observed candle")):
    for nm, pw, pl in (("random 70%", .7, .7), ("adverse 60/80", .6, .8), ("favorable 80/60", .8, .6)):
        f, dd, c = mc(mode, pw, pl)
        P(f"| {mn} | {nm} | {np.median(c):.0f} | {np.median(f):,.0f} | {np.quantile(f,.05):,.0f} - {np.quantile(f,.95):,.0f} | {100*(np.median(f)/START-1):+.0f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% | {100*np.mean(f<START):.1f}% |")
a = run(w); o = run(w, mode="obs")
P(f"\nReference, 100% of in-window trades taken ({a['taken']}): assumed {100*a['ret']:+.1f}% (DD {100*a['dd']:.1f}%), observed {100*o['ret']:+.1f}% (DD {100*o['dd']:.1f}%)")
nbaonly = w[sport == "NBA"]; a2 = run(nbaonly); o2 = run(nbaonly, mode="obs")
P(f"NBA-only, 100% taken ({a2['taken']} trades): assumed {100*a2['ret']:+.1f}% (DD {100*a2['dd']:.1f}%), observed {100*o2['ret']:+.1f}% (DD {100*o2['dd']:.1f}%); at 70% that is about {0.7*len(nbaonly):.0f} trades")
open("report_window_fill_sim.md", "w").write("\n".join(out))
