import json
r = json.load(open("out/eval_results.json")); c = json.load(open("out/candidate_frozen.json"))
def row(name, key, label):
    v = r[key]
    if not v["games"]: return f"| {label} | – | | | | 0 | | | | | | |"
    cd = c[name]; sur = "any (no cut)" if cd.get("surprise_max") is None else f"<= {cd['surprise_max']:.1f} pts vs expected"
    t = v.get("median_time_to_10_s"); t = "n/a" if t is None else f"{t/60:.1f} min"
    pol = "nto" if cd["policy"] != "settle" else "nto"
    sc = v["scalp_10_nto"]; st = v["settle"]
    return (f"| {label} | HALF | {sur} | +{cd['accel_lo']}% to +{cd['accel_hi']}% | {cd['bid_lo']}-{cd['bid_hi']}c bid (mean {v['mean_entry_bid']:.1f}; spread {v['mean_spread']:.1f}c) | ITM | {v['games']} ({v['entries']} entries) | "
            f"{100*v['hit_10_nto']:.0f}% / {100*v['hit_20_nto']:.0f}% by next TO; {100*v['hit_10_ever']:.0f}% / {100*v['hit_20_ever']:.0f}% ever | {t} median | {v['dd_10_mean']:.1f}c mean, {v['dd_10_p10']:.1f}c p10 | "
            f"{sc['mean']:.2f}c (95% {sc['lo']:.1f}..{sc['hi']:.1f}) | {st['mean']:.2f}c (95% {st['lo']:.1f}..{st['hi']:.1f}) | win {100*v['win_rate']:.0f}%; best game {100*(st['best_share'] if st['best_share']==st['best_share'] else 0):.0f}% of positive total |")
hdr = "| Candidate / sample | Window | 1H scoring surprise | Required acceleration | NO entry price | ITM/ATM/OTM | Unique games | +10c / +20c hit rates (share of ALL entries) | Time to +10c recovery | Drawdown before +10c (NO bid vs entry) | Mean net scalp EV (sell +10c net, else next timeout) | Mean net settlement EV | Uncertainty |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|"
out = [hdr]
for name, lab in (("primary", "P"), ("secondary_scalp", "S1"), ("secondary_low_scoring", "S2")):
    for sp, sl in (("DEV", "DEV (selected)"), ("EVAL1", "EVAL1 archive 11-18..23"), ("EVAL2", "EVAL2 recorder 11-26..27"), ("EVAL", "EVAL pooled")):
        out.append(row(name, f"{name}:{sp}", f"**{lab}** {sl}"))
open("out/tables/headline.md", "w").write("\n".join(out)); print("\n".join(out))
for k in ("primary:EVAL", "primary:DEV"):
    v = r[k]; print(k, {a: round(b, 2) if isinstance(b, float) else b for a, b in v.items() if a in ("hit_5_nto", "hit_15_nto", "scalp_15_nto", "scalp_20_nto", "settle_mid", "settle_ask", "unreachable_10", "unreachable_20", "mfe_nto", "mae_nto", "underwater_nto", "fallback_share_10_nto") and not isinstance(b, dict)})
    print({a: (round(b["mean"], 2), round(b["lo"], 1), round(b["hi"], 1)) for a, b in v.items() if isinstance(b, dict) and a.startswith("scalp")})
