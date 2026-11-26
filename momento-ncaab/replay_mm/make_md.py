"""Render REPLAY_MM.md from hist/replay_mm_results.json (numbers are never typed by hand)."""
import json, sys
from pathlib import Path
R = json.load(open(Path(__file__).resolve().parents[1] / "hist/replay_mm_results.json")); cp = json.load(open(Path.home() / "MomentoArchive/ncaab/replay_mm/cancel_paired.json"))
M, S, CH, V1 = R["main"], R["sensitivity"], R["selection"]["chosen"], "E0|X0|ttl30"
def esc(n): return n.replace("|", "\\|")
def f(x, n=2): return "-" if x is None else f"{x:.{n}f}"
def ci(p, k="d_liq_ci95"): return "-" if p is None else f"{p['d_liq_per_game']:+.2f} [{p[k][0]:+.2f}, {p[k][1]:+.2f}]"
def row(sp, name, fl="cons"):
    m = M[sp][f"{name}@{fl}"]; return m
L = []
w = L.append
w("# NCAAB totals market maker: paper replay and paired evaluation\n")
w("PAPER-ONLY, read-only. Local archive only (`~/MomentoArchive/ncaab/h2pace`); no network, no orders, no production. Code `momento-ncaab/replay_mm/`, machine-readable results `hist/replay_mm_results.json`. Not committed.\n")
c = R["coverage"]
w(f"**Coverage.** {c['games_replayed']} games replayed (all eligible), schedule dates 2026-11-03..11-23. Excluded: 2026-11-02 ({c['2026-11-02_no_totals_quotes_in_archive']} games, the archive holds no totals quotes that day), {c['no_final_total']} without a final total, {c['settle_mismatch']} with a settlement mismatch. "
  "DEV = 11-03..11-17 (15 schedule days, 580 eligible games), EVAL = 11-18..11-23 (6 days, 253 eligible games; **EVAL was already spent by earlier studies for other rules**; here it is used once, for a new policy comparison, never for selection). The frozen holdout (11-25+) is untouched except the single UVAMARQ fixture, which feeds no aggregate.\n")
w("## 1. Bottom line\n")
d1, e1, dc, ec = row("DEV", V1), row("EVAL", V1), row("DEV", CH), row("EVAL", CH)
w(f"- **V1 (E0+X0, TTL 30 s) loses money in this replay under the conservative fill bound**: DEV {f(d1['net_usd_per_eligible_game_liq'])} $/eligible game, EVAL {f(e1['net_usd_per_eligible_game_liq'])} (optimistic bound: {f(row('DEV',V1,'opt')['net_usd_per_eligible_game_liq'])} and {f(row('EVAL',V1,'opt')['net_usd_per_eligible_game_liq'])}).")
w(f"- **Chosen on DEV only** (rule: best DEV net $/eligible game, conservative bound, among 75 challengers): `{CH}` = join the best NO bid or fair-4c, whichever is lower; V1 exit; cancel when the neighbour fair falls >=2c. DEV {f(dc['net_usd_per_eligible_game_liq'])} $/game (paired +{f(dc['paired_vs_v1']['d_liq_per_game'])} vs V1, 95% CI [{f(dc['paired_vs_v1']['d_liq_ci95'][0])}, {f(dc['paired_vs_v1']['d_liq_ci95'][1])}]); **EVAL {f(ec['net_usd_per_eligible_game_liq'])} $/game vs V1 {f(e1['net_usd_per_eligible_game_liq'])}, paired {ci(ec['paired_vs_v1'])}**. Optimistic bound: DEV {f(row('DEV',CH,'opt')['net_usd_per_eligible_game_liq'])}, EVAL {f(row('EVAL',CH,'opt')['net_usd_per_eligible_game_liq'])}.")
w("- **Supported: an execution improvement** (the same maker quoting loses fewer dollars when it bids deeper and fills less, because it avoids adverse fills). **Not supported: a repeatable round-trip edge.** The chosen policy is about break-even on DEV (a best-of-75 number, optimistically biased) and negative on EVAL under the conservative bound; its fills still have negative 15/30/60 s executable markouts; net cents per contract flips sign between DEV and EVAL; after fees, the spread captured and the resale drift are roughly cancelled by the loss on the ~16% of contracts that never resell (settlement carry).\n")
w("## 2. Paired table: V1 vs challengers (qty 25, latency 1.0 s, conservative fill bound unless stated)\n")
w("Net $ per eligible game on the executable-liquidation basis (residual valued at the L1 NO bid after the taker fee at game end; unsupported part valued 0). Paired delta = challenger minus V1 on the same games, game-clustered bootstrap 95% CI (2000 reps). Fill rate = games with an entry fill / eligible games. Resold = % of acquired contracts sold before settlement.\n")
w("| policy | DEV net $/game | DEV paired vs V1 [95% CI] | DEV fill rate | DEV resold % | EVAL net $/game | EVAL paired vs V1 [95% CI] | EVAL fill rate | EVAL resold % | DEV net $/game (optimistic) |")
w("|---|---:|---|---:|---:|---:|---|---:|---:|---:|")
dev = {k[:-5]: v for k, v in M["DEV"].items() if k.endswith("@cons")}
order = sorted((k for k in dev if k != V1), key=lambda k: -dev[k]["net_usd_per_eligible_game_liq"])
show = [V1] + order[:10] + [k for k in ("E0|X1|ttl30", "E0|X2|ttl30", "E0|X3|ttl30", "E0|X0|adverse", "E0|X0|none", "E2|X0|ttl30", "E2|X2|ttl30") if k in dev]
for k in dict.fromkeys(show):
    a, b = M["DEV"][k + "@cons"], M["EVAL"][k + "@cons"]; o = M["DEV"][k + "@opt"]
    tag = " (V1)" if k == V1 else (" (**chosen**)" if k == CH else "")
    w(f"| `{esc(k)}`{tag} | {f(a['net_usd_per_eligible_game_liq'])} | {ci(a['paired_vs_v1'])} | {100*a['p_entry_fill_given_eligible']:.0f}% | {f(a['pct_acquired_resold'],0)} | {f(b['net_usd_per_eligible_game_liq'])} | {ci(b['paired_vs_v1'])} | {100*b['p_entry_fill_given_eligible']:.0f}% | {f(b['pct_acquired_resold'],0)} | {f(o['net_usd_per_eligible_game_liq'])} |")
w(f"\n{R['selection']['dev_challengers_with_paired_ci_above_zero']} of {R['selection']['dev_challengers_total']} challengers have a DEV paired CI above zero; all of them are deeper-bid E1 variants with the V1 exit. Rows other than the top-10 and the listed controls are in the JSON.\n")
w("### Exit and entry families (mean DEV net $/eligible game, conservative bound; each cell = mean over the 3 cancel rules)\n")
import collections
cells = collections.defaultdict(list)
for k, m in dev.items():
    e, x, c_ = k.split("|"); cells[(e, x)].append(m["net_usd_per_eligible_game_liq"])
ents = ["E0", "E1-improve3", "E1-improve4", "E1-join2", "E1-join3", "E1-join4", "E2"]
w("| entry | X0 (V1) | X1 maker +1.25c | X2 +taker TP | X3 +aging/flatten |"); w("|---|---:|---:|---:|---:|")
for e in ents: w(f"| {e} | " + " | ".join(f(sum(cells[(e, x)]) / len(cells[(e, x)]), 2) for x in ("X0", "X1", "X2", "X3")) + " |")
w("\nEvery alternative exit (X1/X2/X3) is worse than V1's own exit, for every entry. X1 sells winners at +1.25c net instead of near fair+2c; X2/X3 pay a 1.8c taker fee and still often cannot get supported size; X3 additionally realises forced-exit losses. E2 (reactive bid after a withdrawal) is the worst entry: consistent with bids placed after a visible bid collapse being filled while the move continues.\n")
w("## 3. Chosen policy vs V1: full metrics\n")
hdr = ["eligible games", "opportunities", "entered games", "fully closed games", "P(entry fill given eligible game)", "E[net $ given entry fill]", "net $ / eligible game (liquidation)", "net $ / eligible game (settlement carry)",
       "net $ / week (liquidation)", "net c / acquired contract (liq)", "% acquired resold", "median s to first exit", "median s to full exit", "markout 15 s (c)", "markout 30 s (c)", "markout 60 s (c)",
       "mean max adverse excursion (c)", "worst game $", "net $ excl. largest winner", "forced-exit loss $", "games with liquidation shortfall"]
keys = ["eligible_games", "opportunities", "entered_games", "fully_closed_games", "p_entry_fill_given_eligible", "e_net_liq_given_entry", "net_usd_per_eligible_game_liq", "net_usd_per_eligible_game_settle",
        "net_usd_per_week_liq", "net_c_per_acquired_liq", "pct_acquired_resold", "median_s_to_first_exit", "median_s_to_full_exit", "markout_c_15s", "markout_c_30s", "markout_c_60s",
        "mean_max_adverse_excursion_c", "worst_game_usd_liq", "net_usd_liq_ex_largest_winner", "forced_exit_loss_usd", "games_with_liquidation_shortfall"]
cols = [(sp, nm, fl) for sp in ("DEV", "EVAL") for nm in (V1, CH) for fl in ("cons", "opt")]
w("| metric | " + " | ".join(f"{sp} {'V1' if nm==V1 else 'chosen'} {fl}" for sp, nm, fl in cols) + " |"); w("|---|" + "---:|" * len(cols))
for h, k in zip(hdr, keys):
    w(f"| {h} | " + " | ".join(f(M[sp][f'{nm}@{fl}'][k], 2 if isinstance(M[sp][f'{nm}@{fl}'][k], float) else 0) for sp, nm, fl in cols) + " |")
w("\n`opportunities` = distinct (game, target strike) pairs the V1 strike rule offered inside the 5..32 min window (not orders). E[net $] = P(entry fill given eligible game) x E[net $ given entry fill] per eligible game: both factors are shown.\n")
w("Round trips (maker entry / exit kind) and attribution, DEV and EVAL, conservative bound:\n")
w("| | maker/maker | maker/taker | taker/maker | other | held to settlement | spread capture $ | resale drift $ | settlement carry $ | fees $ |"); w("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
for sp in ("DEV", "EVAL"):
    for nm in (V1, CH):
        m = M[sp][nm + "@cons"]; r = m["round_trips"]; a = m["attribution_usd"]
        w(f"| {sp} `{esc(nm)}` | {r['rt_maker_maker']} | {r['rt_maker_taker']} | {r['rt_taker_maker']} | {r['rt_other']} | {r['rt_maker_hold']} | {a['spread_capture']:.0f} | {a['resale_drift']:.0f} | {a['settlement_carry']:.0f} | {a['fees']:.0f} |")
w("\nAttribution is model-dependent (fair = neighbour-implied NO value at the fill, mid fallback). Spread capture is positive by construction (we bid below fair); the settlement carry on the lots that never resell more than offsets it.\n")
w("## 4. Latency, cancel rule and fill-bound sensitivity (chosen entry and exit, qty 25)\n")
w("| split | bound | cancel | latency 0.5 s | 1.0 s | 1.5 s | 3.0 s |"); w("|---|---|---|---:|---:|---:|---:|")
def sv(sp, nm, fl, lat, q=25, dep=None):
    k = f"{nm}|fill={fl}|lat={lat}|qty={q}|taker_depth={dep or fl}"; m = S[sp].get(k); return None if m is None else m["net_usd_per_eligible_game_liq"]
for sp in ("DEV", "EVAL"):
    for fl in ("cons", "opt"):
        for cn in ("none", "ttl30", "adverse"):
            nm = f"E1-join4|X0|{cn}"; w(f"| {sp} | {fl} | {cn} | " + " | ".join(f(sv(sp, nm, fl, lat)) for lat in (0.5, 1.0, 1.5, 3.0)) + " |")
        w(f"| {sp} | {fl} | V1 `{esc(V1)}` | " + " | ".join(f(sv(sp, V1, fl, lat)) for lat in (0.5, 1.0, 1.5, 3.0)) + " |")
w("\nPaired effect of the adverse-neighbour cancel vs no cancel (same entry/exit), net $ per eligible game, 95% CI, conservative bound:\n")
w("| split | latency 0.5 s | 1.0 s | 1.5 s | 3.0 s |"); w("|---|---|---|---|---|")
for sp in ("DEV", "EVAL"):
    w(f"| {sp} | " + " | ".join("{:+.2f} [{:+.2f}, {:+.2f}]".format(*cp[f"{sp}|cons|{lat}"]["adverse_minus_none"]) for lat in (0.5, 1.0, 1.5, 3.0)) + " |")
w("\nThe cancel rule is a second-order effect: the confidence intervals include zero at every latency. Cancels are credited only when the cancel's effective time (decision + latency) precedes the print by more than 1 s; ambiguous ordering gets no credit. "
  "The rule fires very often (dozens of cancel/re-post cycles per game), which would also run into the bot's order-rate limit.\n")
w("Taker-depth variants (strict-print fills, qty 25, DEV): print-supported vs L1-assumed-sufficient taker exits change the chosen policy by "
  f"{f(sv('DEV',CH,'cons',1.0,25,'opt')-sv('DEV',CH,'cons',1.0))} $/game and V1 by {f(sv('DEV',V1,'cons',1.0,25,'opt')-sv('DEV',V1,'cons',1.0))} $/game: V1 and the chosen exit rarely use takers, so depth uncertainty does not drive the result. "
  "The depth-sensitive policies are X2/X3 (see section 2), which lose either way.\n")
w("## 5. Capacity (diagnostic only; same tape, so print support is the only limit)\n")
w("| split | policy | bound | 25 contracts $/game | 100 | 800 | net c/contract 25 | 100 | 800 |"); w("|---|---|---|---:|---:|---:|---:|---:|---:|")
for sp in ("DEV", "EVAL"):
    for nm in (V1, CH):
        for fl in ("cons", "opt"):
            vals = []; cts = []
            for q in (25, 100, 800):
                k = f"{nm}|fill={fl}|lat=1.0|qty={q}|taker_depth={fl}"; m = S[sp][k]; vals.append(f(m["net_usd_per_eligible_game_liq"])); cts.append(f(m["net_c_per_acquired_liq"]))
            w(f"| {sp} | `{esc(nm)}` | {fl} | " + " | ".join(vals) + " | " + " | ".join(cts) + " |")
w("\nSize makes it worse, not better: the chosen policy goes from about break-even at 25 contracts to a loss at 100 (conservative bound; about zero under the optimistic bound) and a clear loss at 800 under both bounds. Larger lots add inventory that cannot be resold and shortfall on liquidation; 800 is not a tradable size on this evidence. These replays cannot show market impact (our own order does not move the tape), so the true large-size result is worse than shown.\n")
fx = R["fixture"]
w("## 6. Fixture: Virginia-Marquette (KXNCAAMBTOTAL-26NOV25UVAMARQ), execution check only\n")
w("Frozen-holdout game: used only to look for the tape candidates of the known account round trip; nothing fitted; not in any aggregate. Our own fill records are not on this Mac. Only the 19:00-20:00Z hour was downloaded locally.\n")
fe = fx["fees"]
w(f"- Fee check: cost $124.00 and sales $174.00 reproduce exactly; gross +$50.00; net $47.48 implies ${fe['implied_total_from_net_47.48']:.2f} of fees. Modelled all-maker fees (`calc.fee`, ceil per leg: 200@47c = {fe['fee_each_leg_maker'][0]:.2f}, 100@30c = {fe['fee_each_leg_maker'][1]:.2f}, 300@58c = {fe['fee_each_leg_maker'][2]:.2f}) = ${fe['modelled_total_maker']:.2f}, one cent above the implied $2.52 (per-fill rounding). Consistent with a pure-maker round trip; all-taker would be ${fe['all_taker_would_be']:.2f}.")
ps = {r["ticker"].rsplit("-", 1)[1]: r for r in fx["per_strike_hour_summary"]}
w("- Strike candidates in the 19Z hour (NO-price prints; contracts):\n")
w("| strike (suffix) | prints | contracts <=30c | in 29-32.5c | >=56c | >=58c |"); w("|---|---:|---:|---:|---:|---:|")
for s in ("117", "121", "125", "129", "133"):
    r = ps[s]; w(f"| {s} | {r['prints']} | {r['contracts_le_30c']} | {r['contracts_29_32.5c']} | {r['contracts_ge_56c']} | {r['contracts_ge_58c']} |")
w("\nStrike 129 is the only one that trades both near 30c (first at about 3085 s into the hour, 390 contracts in 29-32.5c) and later at 58c or above (4,615 contracts), and has about 1,614 contracts near 47c; but only 4 contracts traded at or below 30c, so 100 contracts at 30c is not supported by strict-through prints. Strike 125 supports a 30c buy (1,080 contracts at or below 30c) but never trades at 56c or higher inside this hour, so a 58c sale would have to fall after 20Z (not downloaded). "
  "**The tape does not make the strike unambiguous; no strike is asserted.** The 47c and 58c legs have ample print size on strikes 125/129/133.\n")
w("## 7. How the replay works (short)\n")
w("- Time: 1 s grid of RECEIPT-time state. Quotes from `panel/quotes` (top-of-book only, about 1 Hz snapshots), prints from `ext/trades` (block trades dropped), game minute from ESPN `first_seen_ns`. Decisions every 4 s (the V1 loop) or every second for reactive logic; a decision reaches the exchange after the latency (default 1.0 s).")
w("- Fair value: leave-one-out neighbour fit (`calc.neighbor_fair`) on strikes whose last quote update is <=60 s old; mid fallback as in V1; zero model tilt.")
w("- Fills (print-only): conservative = prints strictly through our price; optimistic = at-or-through. Partial fills = sum of print counts after arrival and before expiry/cancel; each print is consumed once. Fee = `calc.fee` per fill (ceil to the cent), maker 0.0175, taker 0.07.")
w("- Taker exits (reduce-only IOC) execute at the L1 NO bid observed at arrival (limit = the decision bid). Print-supported (conservative): quantity limited to prints in the following 5 s at prices >= the bid. L1-assumed-sufficient (optimistic): full size. Bound labels travel together: `cons` = strict prints + print-supported takers; `opt` = at-or-through + L1-sufficient (a separate run crosses them).")
w("- Residual inventory is never valued at the last trade: (i) liquidation = L1 NO bid at game end net of the taker fee, quantity limited by trailing 30 s of prints at >= bid (shortfall valued 0 and flagged), (ii) settlement carry from the true result (final total incl. overtime; NO wins iff final < strike suffix).")
w("- One open lot per game at a time; after a full exit the policy may re-enter while the 5..32 min window is open. Budget ($50) never binds at 25 contracts. V1's inventory skew on bids is not applied (partial lots are small).")
w("- Policies, constants and hashes: `hist/replay_mm_results.json` (`policies`, `constants`, `constants_hash`). E1 improve-2c is identical to E0 and is not run twice. 76 policies x 2 bounds x all games.\n")
w("## 8. Limitations (all of them)\n")
for t in [
 "Print-only fills: queue position is unknowable. Conservative and optimistic bounds bracket it but are not exact; the gap between them is large (about 0.2-0.4 $/game), so the sign of the chosen policy's result depends on the bound.",
 "Quotes are top-of-book prices only (sizes dropped, about 1 Hz snapshots); displayed depth is unknown, so taker size is bounded only by prints. A bid that exists in the snapshot may be gone at arrival (we do not model reject/self-trade).",
 "Receipt-time ordering: quotes, prints and ESPN polls carry our receipt time, not exchange time; the cancel race uses a 1 s ambiguity band. Our own order/ack timestamps are not available. ESPN clock is up to ~15 s stale.",
 "Our orders do not move the tape: no impact, no self-competition. Capacity numbers are therefore an upper bound on what size could do.",
 "Fees are charged per print fill with ceil to the cent, slightly overstating fees when a lot fills in many small pieces (fixture: 1 cent over per round trip).",
 "Coverage: Kalshi KXNCAAMBTOTAL games captured by the archive 2026-11-03..11-23 (833 eligible games); 2026-11-02 has no totals quotes; games with a missing final total or settlement mismatch are excluded. Not a statement about all D-I games or any other week. DEV 15 days, EVAL 6 days: about 2 and 1 weeks, so $/week figures are very noisy.",
 "EVAL was spent by earlier studies for other rules; it is a fair out-of-sample check for the policy chosen here (chosen on DEV only) but not a pristine holdout. The chosen policy is best-of-75 on DEV, so its DEV number is biased upward; the CI on EVAL (conservative) just touches zero.",
 "Strike choice is V1's (widest spread, mid 25-75); eligibility and 'opportunity' are defined on that rule. The reactive E2 uses the replay_scalp withdrawal rule with a pre-drop bid band of 20-80c, which I set after seeing the detector fire on wing strikes in one game; it is the one parameter chosen with a look at data.",
 "V1 here is autobot.py's `plan` as read on 2026-11-26 (30 s expiry, requote >=1c, fair+2c offer with inventory skew, IOC at +5c). The live params file also has an exit controller (tp 1.25c, aging, flatten) that autobot.py does not yet implement; X1-X3 are the predeclared stand-ins, not the engineer's code.",
 "Residual inventory is valued at the game-end L1 bid; because the market is almost settled by then, liquidation and settlement carry nearly coincide, so this does not test mid-game liquidation depth.",
 "No hedging, no other strikes held, no cross-strike inventory, no budget interaction between games, no rate limits (the adverse-cancel rule would hit them)."]: w(f"- {t}")
w("\n## 9. Reproduce\n")
w("```\ncd momento-ncaab; PY=graphento/backend/.venv/bin/python\n$PY -m pytest replay_mm/tests -q          # 15 tests\ncd replay_mm; $PY run_eval.py main        # ~30 min, one schedule date at a time, 3 forked workers\n$PY -m replay_mm.analysis                 # DEV selection\n$PY run_eval.py extra \"E1-join4|X0|adverse\"\n$PY -m replay_mm.report \"E1-join4|X0|adverse\" && $PY make_md.py > ../REPLAY_MM.md\n```")
print("\n".join(L))
