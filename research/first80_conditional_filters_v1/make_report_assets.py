"""Ledger summary tables, charts and FEATURE_DICTIONARY.md from the study outputs. Reads only study artifacts.

Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/make_report_assets.py
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import discovery as D

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"

DICT_EXTRA = {
    "F1_open_price": ("c", "Kalshi trade tape / 1-min candle", "last taker print before the ESPN tip within 30 min, else 1-min candle close", "at the tip (before any decision)", "missing -> own bucket"),
    "F2_move_from_open": ("c", "trigger print - F1", "tip to trigger", "trigger print", "missing if F1 missing"),
    "F3_margin": ("pts", "ESPN play-by-play (plays known at t)", "all plays with availability time <= t", "play availability = running max of wallclock", "missing if clock unreliable"),
    "F4_secs_left": ("s", "ESPN play-by-play", "regulation seconds left", "same", "missing if clock unreliable"),
    "F5_lead_vs_time": ("pts/sqrt(min)", "derived F3,F4", "F3 / sqrt(F4/60 + 1)", "same", "missing if F3 missing"),
    "F7_total_pts": ("pts", "ESPN PBP", "home + away score at t", "same", "missing if unreliable"),
    "F8_pace": ("poss/48", "ESPN PBP", "(FGA + 0.44 FTA - OREB + TOV) / 2 * 2880 / elapsed s; points/min fallback flagged by F8_method", "same", "never imputed"),
    "F9_spread_dev": ("pts", "ESPN summary pickcenter spread", "margin - (-pregame spread) * elapsed fraction; pregame line only", "pregame", "missing without a line (2 live trades)"),
    "F10_total_dev": ("pts", "ESPN summary pickcenter total", "total points - pregame total * elapsed fraction", "pregame", "missing without a line"),
    "F11a_3pm_diff": ("count", "ESPN PBP", "team 3PM - opponent 3PM", "same", "missing if unreliable"),
    "F12_reb_diff": ("count", "ESPN PBP", "team REB - opponent REB (team rebounds excluded)", "same", "missing if unreliable"),
    "F13_min_since_le70": ("min", "Kalshi tape", "minutes from the team's last print <= 70 to the trigger (speed of the move)", "trigger print", "missing if never <= 70"),
    "F14_vol_1m_std": ("c", "Kalshi tape", "std of 1-min price changes over the 10 min before t", "trigger print", "missing with < 2 minutes of prints"),
    "F15_swing_15m": ("c", "Kalshi tape", "max - min of the team's prints over 15 min before t", "trigger print", "missing with no prints"),
    "F16_lead_changes": ("count", "ESPN PBP", "sign flips of the lead between non-zero leads", "same", "missing if unreliable"),
    "G1_run5": ("pts", "ESPN PBP", "team margin change over the last 5 game-minutes (regulation); NaN if the game is younger than 5 min", "same", "NaN"),
    "G2_run10": ("pts", "ESPN PBP", "same over 10 game-minutes", "same", "NaN"),
    "G3_max_lead": ("pts", "ESPN PBP", "largest margin the team held at any play before t", "same", "NaN"),
    "G4_drawdown": ("pts", "ESPN PBP", "G3_max_lead - current margin", "same", "NaN"),
    "G5_min_margin": ("pts", "ESPN PBP", "worst margin before t", "same", "NaN"),
    "G6_tov_diff": ("count", "ESPN PBP", "opponent TOV - team TOV", "same", "NaN"),
    "G7_oreb_diff": ("count", "ESPN PBP", "team OREB - opponent OREB", "same", "NaN"),
    "G8_fta_diff": ("count", "ESPN PBP", "team FTA - opponent FTA", "same", "NaN"),
    "G9_ts_diff_shrunk": ("TS% pts", "ESPN PBP", "team TS% - opp TS%, each shrunk toward 57% with 20 TS attempts of prior weight (3/4 3PT != 12/16)", "same", "NaN"),
    "G10_poss_n": ("poss", "ESPN PBP", "possession count (denominator of every rate)", "same", "NaN"),
    "F6_home": ("bool", "ticker vs ESPN home team", "signalled team is home", "pregame", "-"),
}


def main():
    led = pd.read_parquet(HERE / "data/canonical_ledger.parquet")
    p = led[led.is_primary]
    g = p.groupby(["lg", "version", "exit_regime"]).agg(trades=("net", "size"), wins=("win", "sum"), stop_exits=("stop_exit", "sum"), net_usd=("net", "sum"),
                                                          fees_usd=("fees", "sum"), avg_contracts=("max_count", "mean"), ev_c_per_contract=("net_c_per_contract", "mean"),
                                                          net_per_dollar_at_risk=("net_per_dollar", "mean")).reset_index()
    g["win_rate"] = g.wins / g.trades
    g.to_csv(OUT / "ledger_summary_by_version.csv", index=False)
    tot = p.groupby("lg").agg(trades=("net", "size"), wins=("win", "sum"), stop_exits=("stop_exit", "sum"), net_usd=("net", "sum"), ev_c=("net_c_per_contract", "mean"),
                              avg_contracts=("max_count", "mean"), first=("opened_utc", "min"), last=("opened_utc", "max")).reset_index()
    tot.to_csv(OUT / "ledger_summary_by_league.csv", index=False)
    print(tot.to_string()); print(g.round(2).to_string())

    # feature dictionary
    lines = ["# Feature dictionary (decision-time = the strategy trigger instant, NOT the fill)", "",
             "| feature | meaning | units | source | lookback / definition | availability timestamp | missing treatment | fixed discovery bins |", "|---|---|---|---|---|---|---|---|"]
    for f, (u, src, dfn, av, ms) in DICT_EXTRA.items():
        lab = D.BINS.get(f, (D.CATEGORICAL.get(f, ("",))[0],))[0]
        edges = D.BINS[f][1] if f in D.BINS else "-"
        lines.append(f"| `{f}` | {lab} | {u} | {src} | {dfn} | {av} | {ms} | {edges} |")
    lines += ["", "## Not evaluable (no point-in-time source in this pipeline; reported as such, no proxy used)", "",
              "- Possession / who has the ball; team fouls, bonus state, player foul trouble; timeouts and intermission timestamps (ESPN plays carry them but the engine does not model them point-in-time).",
              "- Lineups / player availability, rest and schedule context (no pregame feed joined).",
              "- Quote age, spread and book depth at the decision (the replay uses trade prints; the live bot's own book is only in the bot WAL for part of the sample).",
              "- Pregame *closing moneyline probability*: F1 (last Kalshi print before tip) is the pregame close proxy; sportsbook no-vig closes were not joined (de-vig not applied).",
              "", "## Timestamps", "",
              "- decision_ts = replay trigger_ts (first taker BUY print >= 80 after a print < 80). Order submission and first fill are later: fill - decision median ~9.6 s, p95 ~226 s, 7 of 103 fills precede the replay trigger (the bot saw the book before the print). Features can therefore differ by seconds from the bot's true decision state.",
              "- ESPN play availability uses a running-max wallclock so no later play is used; ESPN sits seconds behind the arena.",
              "- Pregame lines: ESPN pickcenter, never a live line."]
    (HERE / "FEATURE_DICTIONARY.md").write_text("\n".join(lines))

    # charts
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:  # pragma: no cover
        print("no matplotlib", e)
        return
    res = pd.read_csv(OUT / "dev_eval.csv")
    fig, ax = plt.subplots(figsize=(9, 4.8))
    rules = list(res.rule.unique())
    cols = {"stop_through": "#0b3d91", "stop_touch": "#5b8def", "hold_through": "#c0392b", "hold_touch": "#e59866"}
    for j, var in enumerate(cols):
        r = res[res.variant == var].set_index("rule").reindex(rules)
        y = np.arange(len(rules)) + (j - 1.5) * 0.18
        ax.barh(y, r.delta_ev_c.values, height=0.16, color=cols[var], label=var)
        if var == "stop_through":
            ax.errorbar(r.delta_ev_c.values, y, xerr=[(r.delta_ev_c - r.boot95_lo).values, (r.boot95_hi - r.delta_ev_c).values], fmt="none", ecolor="black", lw=0.8, capsize=2)
    ax.axvline(0, color="black", lw=0.8)
    ax.set_yticks(np.arange(len(rules)))
    ax.set_yticklabels(rules, fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("delta EV vs unfiltered baseline (net cents per filled contract); bars: 95% date-cluster bootstrap (primary)")
    ax.set_title("Frozen filters on 2025-26 NBA (research-exposed): none is distinguishable from zero")
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "chart_dev_delta_by_rule.png", dpi=140)
    plt.close(fig)

    bk = pd.read_csv(OUT / "discovery_buckets.csv")
    feats = [f for f in ("F3_margin", "F4_secs_left", "F1_open_price", "F14_vol_1m_std", "G4_drawdown", "G2_run10", "F9_spread_dev", "F8_pace")]
    fig, axs = plt.subplots(2, 4, figsize=(14, 6), sharey=True)
    base = json.loads((OUT / "discovery_meta.json").read_text())["baseline"]["ev_c_per_contract"]
    for a, f in zip(axs.ravel(), feats):
        s = bk[(bk.feature == f)]
        a.bar(range(len(s)), s.ev_c_per_contract, color=["#bbbbbb" if n < 20 else "#0b3d91" for n in s.n_trades])
        a.errorbar(range(len(s)), s.ev_c_per_contract, yerr=[(s.ev_c_per_contract - s.ev_ci_lo).values, (s.ev_ci_hi - s.ev_c_per_contract).values], fmt="none", ecolor="black", lw=0.8, capsize=2)
        a.axhline(base, color="#c0392b", ls="--", lw=0.8)
        a.set_xticks(range(len(s)))
        a.set_xticklabels([f"{b}\nn={n}" for b, n in zip(s.bucket, s.n_trades)], fontsize=6, rotation=0)
        a.set_title(f, fontsize=8)
    axs[0, 0].set_ylabel("EV c/contract (live NBA)")
    fig.suptitle("Discovery buckets, live NBA bot trades (grey = n<20, exploratory; dashed = overall EV; bars = 95% date-cluster bootstrap)", fontsize=9)
    fig.tight_layout()
    fig.savefig(OUT / "chart_discovery_buckets.png", dpi=140)


if __name__ == "__main__":
    main()
