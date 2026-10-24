"""Report figures (PNG) -> artifacts/figures/. Usage: python -m lgm.figures"""

from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from . import DATA, V1  # noqa: E402
from . import data as D  # noqa: E402
from . import study as S  # noqa: E402

OUT = V1 / "artifacts" / "figures"
SURF, INK, INK2, MUTED, GRID, BASE = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
C1, C2, C3, C4 = "#2a78d6", "#eb6834", "#1baf7a", "#6250d6"
CTL = "#898781"

plt.rcParams.update({
    "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF, "axes.edgecolor": BASE,
    "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": MUTED, "text.color": INK, "axes.grid": True,
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
    "font.family": ["Helvetica Neue", "Arial", "DejaVu Sans"], "font.size": 10, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "lines.linewidth": 2, "legend.frameon": False})


def _save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=160, bbox_inches="tight")
    plt.close(fig)


def _zero(ax):
    ax.axhline(0, color=BASE, lw=1, zorder=1)


def fig_repricing():
    df = pd.read_parquet(DATA / "aligned_dev.parquet")
    df = df[df.type.isin(["2pt", "3pt"])]
    reg = np.select([df.period <= 3, df.late_clock > 300, df.late_clock > 60], ["Q1-Q3", "Q4 >5 min left", "Q4 1-5 min left"], "last60")
    offs = np.round(np.arange(-10, 30.01, 0.5), 1)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for lab, col in (("Q1-Q3", C1), ("Q4 >5 min left", C2), ("Q4 1-5 min left", C3)):
        x = df[reg == lab]
        tot = x["o30.0"].mean()
        y = [100 * x[f"o{o}"].mean() / tot for o in offs]
        ax.plot(offs, y, color=col, label=f"{lab} (n={len(x)}, 30 s move {tot:.1f}c)")
    ax.axvline(0, color=MUTED, lw=1, ls="-")
    ax.axhline(100, color=BASE, lw=1)
    ax.set_xlim(-10, 30)
    ax.set_xlabel("seconds from the league's logged time of a made field goal")
    ax.set_ylabel("% of the [-10 s, +30 s] mid move completed")
    ax.set_title("Kalshi reprices a basket over ~1-5 s, faster (and with overshoot) late in games")
    ax.legend(loc="lower right")
    _save(fig, "fig1_repricing_profile.png")


def _trig(purpose):
    games = D.dev_games() if purpose == "dev" else D.split()["oos"]
    return S.triggers({"kind": "abs", "L": 1, "thr": 3, "regime": {"spread_max": 5}}, games, purpose, excursions=False)


REGS = {"Q1-Q3": lambda f: f.period <= 3, "last 5 min": lambda f: f.late_clock <= 300,
        "last 60 s": lambda f: f.late_clock <= 60}
HZ = (0.5, 1, 2, 3, 5, 10, 15, 30)


def fig_continuation(tdev, toos):
    fig, axs = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    for ax, (lab, ev, purpose) in zip(axs, (("Development (23 games)", tdev, "dev"), ("Out-of-sample (5 locked games)", toos, "oos"))):
        for (rn, fn), col in zip(REGS.items(), (C1, C2, C3)):
            x = ev[fn(ev)]
            if len(x) < 3:
                continue
            ax.plot(HZ, [x[f"fm{h}"].mean() for h in HZ], color=col, marker="o", ms=4,
                    label=f"{rn} (n={len(x)}, {x.game_key.nunique()} games)")
        ctl = S.matched_controls(ev[REGS["Q1-Q3"](ev)], REGS["Q1-Q3"], purpose=purpose)
        ax.plot(HZ, [ctl[f"fm{h}"].mean() for h in HZ], color=CTL, ls="--", label="no-shock controls (Q1-Q3)")
        _zero(ax)
        ax.set_xscale("log")
        ax.set_xticks(HZ)
        ax.set_xticklabels([str(h) for h in HZ])
        ax.set_xlabel("horizon after the signal (s)")
        ax.set_title(lab)
        ax.legend(loc="upper left", fontsize=8.5)
    axs[0].set_ylabel("mean composite-mid change (c), rising team")
    fig.suptitle("After a >= 3c / 1 s shock the mid keeps moving the same way", x=0.01, ha="left",
                 fontweight="bold", y=1.03)
    _save(fig, "fig2_shock_continuation.png")


def fig_contprob(tdev):
    fig, ax = plt.subplots(figsize=(8, 4))
    for (rn, fn), col in zip(REGS.items(), (C1, C2, C3)):
        x = tdev[fn(tdev)]
        ax.plot(HZ, [100 * (x[f"fm{h}"] > 0).mean() for h in HZ], color=col, marker="o", ms=4,
                label=f"{rn}: P(mid higher)")
        ax.plot(HZ, [100 * (x[f"fm{h}"] < 0).mean() for h in HZ], color=col, ls=":", lw=1.5)
    ax.set_xscale("log")
    ax.set_xticks(HZ)
    ax.set_xticklabels([str(h) for h in HZ])
    ax.set_ylim(0, 100)
    ax.set_xlabel("horizon after the signal (s)")
    ax.set_ylabel("% of shocks")
    ax.set_title("Probability the mid is higher (solid) / lower (dotted) after a >= 3c / 1 s shock (dev)")
    ax.legend(loc="upper left", fontsize=8.5)
    _save(fig, "fig9_continuation_probability.png")


def fig_mid_vs_exec(tdev, toos):
    regs = {"Q1-Q3": lambda f: f.period <= 3, "Q4 >5 min": lambda f: (f.period >= 4) & (f.late_clock > 300),
            "last 5 min": lambda f: f.late_clock <= 300, "last 2 min": lambda f: f.late_clock <= 120,
            "last 60 s": lambda f: f.late_clock <= 60}
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ys = np.arange(len(regs))
    for k, (col, lab, c) in enumerate((("fm5", "5 s mid continuation", C1), ("pnl_L0.25_h5", "5 s taker round trip after fees", C2))):
        for i, (rn, fn) in enumerate(regs.items()):
            x = tdev[fn(tdev)]
            est, lo, hi, p, n = S.cluster_boot(x, col, 2000)
            y = i + (k - 0.5) * 0.28
            ax.plot([lo, hi], [y, y], color=c, lw=2, solid_capstyle="round")
            ax.plot(est, y, "o", color=c, ms=8, mec=SURF, mew=2, label=lab if i == 0 else None)
            xo = toos[fn(toos)]
            if len(xo) >= 3:
                ax.plot(xo[col].mean(), y, marker="D", color=c, mfc=SURF, ms=6, mew=1.5)
    ax.plot([], [], marker="D", color=INK2, mfc=SURF, ms=6, mew=1.5, ls="none", label="out-of-sample mean")
    ax.axvline(0, color=BASE, lw=1)
    ax.set_yticks(ys)
    ax.set_yticklabels([f"{r}\n(dev n={len(tdev[f(tdev)])})" for r, f in regs.items()])
    ax.invert_yaxis()
    ax.set_xlabel("cents per contract (dev mean, 95% game-clustered CI)")
    ax.set_title("The continuation is real but smaller than the round-trip cost, except briefly in the last minute")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=3, fontsize=8.5)
    ax.grid(axis="y", visible=False)
    _save(fig, "fig3_mid_vs_executable.png")


def fig_latency():
    s2 = pd.read_csv(V1 / "artifacts" / "c3_sensitivity_dev.csv")
    dv = s2[s2["var"].str.startswith("latency")]
    lat = [0.0, 0.1, 0.25, 0.5, 1.0]
    oos = pd.read_csv(V1 / "artifacts" / "oos_summary.csv")
    dc = pd.read_csv(V1 / "artifacts" / "devcheck_summary.csv")

    def row(df, strat):
        r = df[(df.strategy == strat) & (df["size"] == 1)].iloc[0]
        return [r["pnl_lat0.0"], r["pnl_lat0.1"] if "pnl_lat0.1" in r else np.nan, r["mean_pnl_c"], r["pnl_lat0.5"],
                r["pnl_lat1.0"]]
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.plot(lat, dv.mean_pnl_c.to_numpy(), color=C1, marker="o", ms=5, label="late favorite extension (S2), dev, 13 trades")
    ax.plot(lat, row(oos, "S2_late_fav_extension"), color=C1, ls="--", marker="D", ms=5, mfc=SURF,
            label="S2, out-of-sample, 11 trades")
    ax.plot(lat, row(dc, "S3_breakout_all_game"), color=C2, marker="o", ms=5, label="all-game breakout (S3), dev, 760 trades")
    ax.plot(lat, row(oos, "S3_breakout_all_game"), color=C2, ls="--", marker="D", ms=5, mfc=SURF,
            label="S3, out-of-sample, 210 trades")
    _zero(ax)
    ax.set_xlabel("signal -> order-at-exchange latency (s)")
    ax.set_ylabel("mean net P&L, cents per contract")
    ax.set_title("Edge decays within ~0.5 s; out of sample nothing is positive at any latency")
    ax.legend(fontsize=8.5, loc="upper left", bbox_to_anchor=(1.01, 1.0))
    _save(fig, "fig4_latency_sensitivity.png")


def fig_imbalance():
    p = pd.read_parquet(DATA / "panel_dev.parquet")
    h = p[(p.side == "home") & p.mid.between(3, 97) & (p.spread <= 3)]
    fig, ax = plt.subplots(figsize=(8, 4))
    for lab, m, col in (("Q1-Q3", h.period <= 3, C1), ("last 2 min", h.late_clock <= 120, C3)):
        x = h[m].copy()
        x["dec"] = pd.qcut(x.imb0.rank(method="first"), 10, labels=False)
        g = x.groupby("dec").agg(imb=("imb0", "mean"), f=("fm2", "mean"))
        ax.plot(g.imb, g.f, color=col, marker="o", ms=5, label=f"{lab} (n={len(x):,})")
    _zero(ax)
    ax.set_xlabel("touch-queue imbalance (bid qty - ask qty) / (bid + ask), decile means")
    ax.set_ylabel("mean 2 s forward mid change (c)")
    ax.set_title("Book pressure predicts the next tick: about +/-0.3 c, against a ~1 c spread + fees")
    ax.legend(loc="upper left")
    _save(fig, "fig5_touch_imbalance.png")


def fig_distribution(tdev):
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.8), sharey=False)
    for ax, (lab, m) in zip(axs, (("whole game", tdev.period > 0), ("last 60 s", tdev.late_clock <= 60))):
        x = tdev[m]
        bins = np.arange(-16, 16.5, 1)
        ax.hist(x.fm5.clip(-15.5, 15.5), bins=bins, color=C1, alpha=0.85, label="5 s mid change",
                edgecolor=SURF, linewidth=1)
        ax.hist(x["pnl_L0.25_h5"].clip(-15.5, 15.5), bins=bins, histtype="step", color=C2, lw=2,
                label="5 s taker P&L after fees")
        ax.axvline(0, color=INK2, lw=1)
        ax.set_title(f"{lab}: n={len(x)}, mid {x.fm5.mean():+.2f} c, taker {x['pnl_L0.25_h5'].mean():+.2f} c")
        ax.set_xlabel("cents (clipped at +/-15)")
        ax.legend(fontsize=8.5, loc="upper left")
    axs[0].set_ylabel("shocks")
    fig.suptitle("Forward outcomes of >= 3c / 1 s shocks (development games)", x=0.01, ha="left",
                 fontweight="bold", y=1.04)
    _save(fig, "fig6_forward_distributions.png")


def fig_book_state():
    rows = []
    for gk in D.dev_games():
        g = pd.read_parquet(DATA / "grid" / f"{gk}.parquet")
        g = g[~g.after_end & g.period.notna()]
        b = np.select([g.period <= 3, (g.period >= 4) & (g.clock_s > 300), g.clock_s > 120, g.clock_s > 60, g.clock_s > 30],
                      ["Q1-Q3", "Q4 >5m", "2-5m", "1-2m", "30-60s"], "<=30s")
        g = g.assign(b=b)
        for k, x in g.groupby("b"):
            two = x.bid.notna() & x.ask.notna() & (x.mid.between(2, 98))
            rows.append({"b": k, "n": len(x), "live": two.sum(), "spread": x.spread[two].median(),
                         "touch": np.nanmedian(np.minimum(x.bid_q[two], x.ask_q[two])) if two.any() else np.nan})
    r = pd.DataFrame(rows)
    order = ["Q1-Q3", "Q4 >5m", "2-5m", "1-2m", "30-60s", "<=30s"]
    agg = r.groupby("b").agg(n=("n", "sum"), live=("live", "sum"), touch=("touch", "median")).reindex(order)
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.6))
    axs[0].bar(order, 100 * agg.live / agg.n, width=0.55, color=C1)
    axs[0].set_ylabel("% of time with a contested two-sided book")
    axs[0].set_title("Late-game books are mostly already decided")
    axs[1].bar(order, agg.touch, width=0.55, color=C3)
    axs[1].set_yscale("log")
    axs[1].set_ylabel("median smaller touch size (contracts)")
    axs[1].set_title("Touch depth while contested")
    for ax in axs:
        ax.grid(axis="x", visible=False)
        ax.set_xlabel("game clock segment (dev games)")
    _save(fig, "fig8_late_game_book_state.png")
    agg.to_csv(V1 / "artifacts" / "late_game_book_state.csv")


def fig_event_depth(tdev):
    x = tdev[tdev.late_clock <= 300]
    offs = np.arange(-100, 301)
    ad, bd, fl = [], [], []
    for (gk, side), e in x.groupby(["game_key", "side"]):
        s = [f for f in S.sides(gk) if f.side.iloc[0] == side][0]
        A, Bq, F = s.ad3.to_numpy(float), s.bd3.to_numpy(float), s.flow.to_numpy(float)
        for i in e.grid_i:
            j = i + offs
            if j.min() < 0 or j.max() >= len(s):
                continue
            a0, b0 = A[i - 100], Bq[i - 100]
            if not (a0 > 0 and b0 > 0):
                continue
            ad.append(np.log(A[j] / a0))
            bd.append(np.log(Bq[j] / b0))
            fl.append(np.cumsum(F[j]))
    t = offs / 10
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.8))
    axs[0].plot(t, 100 * (np.exp(np.nanmedian(ad, 0)) - 1), color=C2, label="ask depth within 3 c of the touch")
    axs[0].plot(t, 100 * (np.exp(np.nanmedian(bd, 0)) - 1), color=C1, label="bid depth within 3 c of the touch")
    axs[0].set_ylabel("median change vs 10 s before (%)")
    axs[0].set_title("Both sides of the book pull back into the shock, then refill")
    axs[1].plot(t, np.nanmedian(fl, 0), color=C3, label="median cumulative signed taker flow")
    axs[1].set_ylabel("contracts bought minus sold (rising team)")
    axs[1].set_title("Taker buying is concentrated in the shock; net selling follows")
    for ax in axs:
        ax.axvline(0, color=MUTED, lw=1)
        _zero(ax)
        ax.set_xlabel("seconds from the signal")
        ax.legend(fontsize=8.5, loc="best")
    fig.suptitle(f"Event-aligned book and flow, >= 3c / 1 s shocks in the last 5 minutes (dev, n={len(ad)})",
                 x=0.01, ha="left", fontweight="bold", y=1.04)
    _save(fig, "fig10_event_aligned_depth_flow.png")


def fig_examples():
    """One development winner and one out-of-sample loser of the S2 rule."""
    cases = [("dev", "KXNBAGAME-26OCT23CHIMIL", "away", 26.1, "Development winner: CHI @ MIL, 26 s left"),
             ("oos", "KXNBAGAME-26OCT23MEMGSW", "home", 60.0, "Out-of-sample loser: MEM @ GSW, 60 s left")]
    tr = pd.concat([pd.read_csv(V1 / "artifacts" / "devcheck_trades.csv"), pd.read_csv(V1 / "artifacts" / "oos_trades.csv")])
    tr = tr[(tr.strategy == "S2_late_fav_extension") & (tr["size"] == 1)]
    fig, axs = plt.subplots(2, 2, figsize=(11, 6), sharex="col", gridspec_kw={"height_ratios": [2.2, 1]})
    for c, (purpose, gk, side, lc, title) in enumerate(cases):
        t_row = tr[(tr.game_key == gk) & (tr.side == side)]
        t_row = t_row.iloc[(t_row.late_clock - lc).abs().argsort()[:1]].iloc[0]
        s = [f for f in S.sides(gk, purpose) if f.side.iloc[0] == side][0]
        r = s.attrs["raw"]
        t0 = int(t_row.t)
        m = (r["w"] >= t0 - 20e9) & (r["w"] <= t0 + 25e9)
        tt = (r["w"][m] - t0) / 1e9
        ax = axs[0, c]
        ax.step(tt, r["ask"][m], where="post", color=C2, lw=1.6, label="best ask (buy price)")
        ax.step(tt, r["bid"][m], where="post", color=C1, lw=1.6, label="best bid (sell price)")
        ax.axvline(0, color=MUTED, lw=1)
        ax.plot(0.25, t_row.entry_px, "o", color=INK, ms=7, mec=SURF, mew=2)
        ax.plot(0.25 + t_row.hold_s, t_row.exit_px, "s", color=INK, ms=7, mec=SURF, mew=2)
        ax.annotate(f"buy {t_row.entry_px:.0f}c", (0.25, t_row.entry_px), xytext=(6, 8), textcoords="offset points",
                    fontsize=9, color=INK)
        ax.annotate(f"sell {t_row.exit_px:.0f}c\nnet {t_row.pnl:+.1f}c", (0.25 + t_row.hold_s, t_row.exit_px),
                    xytext=(6, -26), textcoords="offset points", fontsize=9, color=INK)
        ax.set_title(title)
        ax.set_ylabel("price of the rising team (c)")
        ax.legend(fontsize=8, loc="upper left" if c == 0 else "lower left")
        ax2 = axs[1, c]
        ax2.step(tt, r["ad"][3][m], where="post", color=C2, lw=1.4, label="ask depth <= 3 c")
        ax2.step(tt, r["bd"][3][m], where="post", color=C1, lw=1.4, label="bid depth <= 3 c")
        ax2.set_yscale("log")
        ax2.axvline(0, color=MUTED, lw=1)
        ax2.set_xlabel("seconds from the signal")
        ax2.set_ylabel("contracts")
        ax2.legend(fontsize=8, loc="lower right" if c == 0 else "lower left", ncol=2)
    fig.suptitle("Representative trades of the late favorite-extension rule (S2)", x=0.01, ha="left",
                 fontweight="bold", y=1.02)
    _save(fig, "fig7_examples.png")


def main():
    tdev = _trig("dev")
    toos = _trig("oos")
    fig_repricing()
    fig_continuation(tdev, toos)
    fig_contprob(tdev)
    fig_mid_vs_exec(tdev, toos)
    fig_latency()
    fig_imbalance()
    fig_distribution(tdev)
    fig_book_state()
    fig_event_depth(tdev)
    fig_examples()
    print(sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
