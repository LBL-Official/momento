"""Slice FIRST78_67 trades by outcome, sample, point differential at entry, and 30s game-clock bucket."""
import math
import os

import numpy as np
import pandas as pd

OUT = os.path.dirname(os.path.abspath(__file__))
d = pd.read_csv(f"{OUT}/trades.csv")
d["win"] = d.net_assumed_c > 0
d["win_o"] = d.net_observed_c > 0
d["elapsed_s"] = 720 - d.clock_rem_s  # seconds since period start (12:00 -> 0)
d["bucket_i"] = np.minimum((d.elapsed_s // 30).astype(int), 23)


def lbl(i):
    hi, lo = 720 - 30 * i, 720 - 30 * (i + 1)
    return f"{hi // 60}:{hi % 60:02d}-{lo // 60}:{lo % 60:02d}"


d["clock_bucket"] = d.bucket_i.map(lbl)
d["qtr"] = "Q" + d.period.astype(str)


def wilson(k, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def stats(g: pd.DataFrame) -> dict:
    n = len(g)
    if n == 0:
        return dict(n=0)
    w = int(g.win.sum())
    lo, hi = wilson(w, n)
    sd = g.net_assumed_c.std(ddof=1) if n > 1 else np.nan
    t = g.net_assumed_c.mean() / (sd / math.sqrt(n)) if n > 2 and sd > 0 else np.nan
    return dict(
        n=n, wins=w, losses=n - w, win_pct=100 * w / n, ci_lo=100 * lo, ci_hi=100 * hi,
        avg_net_assumed_c=g.net_assumed_c.mean(), t_stat=t,
        total_net_assumed_c=g.net_assumed_c.sum(),
        roi_assumed_pct=100 * g.net_assumed_c.sum() / g.cost_assumed_c.sum(),
        avg_net_observed_c=g.net_observed_c.mean(),
        roi_observed_pct=100 * g.net_observed_c.sum() / g.cost_observed_c.sum(),
        avg_win_c=g.net_assumed_c[g.win].mean() if w else np.nan,
        avg_loss_c=g.net_assumed_c[~g.win].mean() if w < n else np.nan,
        stopped_pct=100 * (g.outcome == "STOP").mean(),
        stopped_but_team_won_pct=100 * ((g.outcome == "STOP") & g.team_won_game).sum() / max((g.outcome == "STOP").sum(), 1),
    )


def table(by, df=d, name=None):
    rows = []
    for key, g in df.groupby(by, sort=False):
        r = stats(g)
        r[by if isinstance(by, str) else "key"] = key
        rows.append(r)
    t = pd.DataFrame(rows)
    return t[[by] + [c for c in t.columns if c != by]]


def by_sample(by, order=None):
    """Side by side RESEARCH / OOS / ALL for one grouping."""
    parts = []
    for s, df in (("RESEARCH", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"]), ("ALL", d)):
        t = table(by, df)
        t.insert(0, "sample", s)
        parts.append(t)
    out = pd.concat(parts)
    return out


# --- point-differential buckets ---------------------------------------------------
d["diff_pts"] = d.diff_at_entry.clip(lower=5, upper=18)
d["diff_label"] = d.diff_pts.map(lambda v: "<=5" if v == 5 else (">=18" if v == 18 else str(int(v))))
d["diff_band"] = pd.cut(d.diff_at_entry, [-100, 5, 8, 11, 14, 17, 100],
                        labels=["<=5", "6-8", "9-11", "12-14", "15-17", ">=18"]).astype(str)
order_pts = ["<=5"] + [str(i) for i in range(6, 18)] + [">=18"]
order_band = ["<=5", "6-8", "9-11", "12-14", "15-17", ">=18"]


def sorted_by(t, col, order):
    t = t.copy()
    t[col] = pd.Categorical(t[col], order, ordered=True)
    return t.sort_values(["sample", col]).reset_index(drop=True)


tabs = {}
tabs["overall"] = by_sample("qtr").pipe(lambda t: t)
ov = []
for s, df in (("RESEARCH", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"]), ("ALL", d)):
    r = stats(df); r["sample"] = s; ov.append(r)
tabs["overall_by_sample"] = pd.DataFrame(ov).set_index("sample").reset_index()
tabs["by_quarter"] = by_sample("qtr")
tabs["by_diff_points"] = sorted_by(by_sample("diff_label"), "diff_label", order_pts)
tabs["by_diff_band"] = sorted_by(by_sample("diff_band"), "diff_band", order_band)

# clock buckets per quarter
for q in ("Q2", "Q3"):
    dq = d[d.qtr == q]
    parts = []
    for s, df in (("RESEARCH", dq[dq["sample"] == "RESEARCH"]), ("OOS", dq[dq["sample"] == "OOS"]), ("ALL", dq)):
        t = table("clock_bucket", df)
        t.insert(0, "sample", s)
        parts.append(t)
    t = pd.concat(parts)
    order = [lbl(i) for i in range(24)]
    tabs[f"by_clock_{q}"] = sorted_by(t, "clock_bucket", order)

# wins vs losses profile
prof = []
for (s, w), g in pd.concat([d.assign(sample=d["sample"]), d.assign(sample="ALL")]).groupby(["sample", "win"]):
    prof.append(dict(sample=s, result="WIN" if w else "LOSS", n=len(g),
                     avg_diff=g.diff_at_entry.mean(), med_diff=g.diff_at_entry.median(),
                     avg_clock_elapsed_s=g.elapsed_s.mean(), avg_entry_bid=g.entry_bid.mean(),
                     pct_Q3=100 * (g.qtr == "Q3").mean(), pct_home=100 * g.is_home.mean(),
                     avg_net_assumed_c=g.net_assumed_c.mean(), avg_net_observed_c=g.net_observed_c.mean(),
                     avg_stop_gap_c=(67 - g.stop_close).mean() if g.stop_close.notna().any() else np.nan,
                     avg_min_to_stop=g.stop_minutes_after.mean()))
tabs["win_loss_profile"] = pd.DataFrame(prof)

# diff x clock correlation / association


def spearman(x, y):
    n = len(x)
    r = np.corrcoef(pd.Series(x).rank(), pd.Series(y).rank())[0, 1]
    t = r * math.sqrt((n - 2) / max(1 - r * r, 1e-12))
    p = math.erfc(abs(t) / math.sqrt(2))  # normal approx to t (n large)
    return r, p


assoc = []
for s, df in (("RESEARCH", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"]), ("ALL", d)):
    for col in ("diff_at_entry", "elapsed_s"):
        rho, p = spearman(df[col], df.win.astype(int))
        rho2, p2 = spearman(df[col], df.net_assumed_c)
        assoc.append(dict(sample=s, var=col, spearman_vs_win=rho, p_win=p, spearman_vs_net=rho2, p_net=p2))
tabs["association"] = pd.DataFrame(assoc)

for k, t in tabs.items():
    t.to_csv(f"{OUT}/tbl_{k}.csv", index=False)


def md(t, cols=None, fmt=None):
    t = t.copy()
    if cols:
        t = t[cols]
    for c in t.columns:
        if t[c].dtype.kind == "f":
            t[c] = t[c].map(lambda v: "" if pd.isna(v) else f"{v:.1f}")
    h = "| " + " | ".join(map(str, t.columns)) + " |\n|" + "---|" * len(t.columns) + "\n"
    return h + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t.itertuples(index=False))


C = ["sample", "n", "wins", "losses", "win_pct", "ci_lo", "ci_hi", "avg_net_assumed_c", "total_net_assumed_c",
     "roi_assumed_pct", "avg_net_observed_c", "roi_observed_pct", "avg_win_c", "avg_loss_c"]
with open(f"{OUT}/report.md", "w") as f:
    f.write("# FIRST78_67 backtest (nba-001-v1 shadow rules) - 2025-26 warehouse\n\n")
    f.write("Candle path is not a fill. `assumed` = buy 78c, stop sold at 67c; `observed` = buy at signal bid close, "
            "stop at stop-bar bid close. Fee 0.0175*p*(1-p) per contract per matched order. Net/avg in cents per contract; "
            "ROI = net / (entry price + entry fee). Win = net > 0.\n\n")
    f.write("RESEARCH = game dates through 2026-01-31; OOS = 2026-02-01 onward (split fixed before returns were computed). "
            "The 78/67 policy was itself chosen on the 2025-26 tape, so OOS is a date holdout, not a fresh season. "
            "2024-25 is unusable (29 playoff games, no wall-clock PBP).\n\n")
    f.write("## Overall\n\n" + md(tabs["overall_by_sample"], C) + "\n\n")
    f.write("## Wins vs losses profile\n\n" + md(tabs["win_loss_profile"]) + "\n\n")
    f.write("## By quarter\n\n" + md(tabs["by_quarter"], ["sample", "qtr"] + C[1:]) + "\n\n")
    f.write("## By point differential at entry (entry team lead, points)\n\n" + md(tabs["by_diff_points"], ["sample", "diff_label"] + C[1:]) + "\n\n")
    f.write("## By point-differential band\n\n" + md(tabs["by_diff_band"], ["sample", "diff_band"] + C[1:]) + "\n\n")
    for q in ("Q2", "Q3"):
        f.write(f"## By game clock, {q} (30s buckets from 12:00)\n\n" + md(tabs[f"by_clock_{q}"], ["sample", "clock_bucket"] + C[1:]) + "\n\n")
    f.write("## Association (Spearman)\n\n" + md(tabs["association"]) + "\n")
print(open(f"{OUT}/report.md").read()[:6000])
