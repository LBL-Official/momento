"""Is the to-resolution edge selection skill, or a static mispricing anyone could harvest?

For every target-league buy (SwissTony taker, SwissTony maker, crowd taker
sample), r = payout - price per share. The crowd is re-weighted to SwissTony's
mix of (league, market type, phase, 5-cent price bucket), giving the return a
"same-looking" buyer would have earned in the same markets. Skill = SwissTony's
r minus that matched crowd r, in cents per share and as $ on his volume.

Outcomes within a game are correlated, so uncertainty is a game-cluster
bootstrap (2,000 resamples of games, matched baseline recomputed each time).

Output data/normalized/selection_skill.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402


def cells(con, path, who):
    return con.execute(f"""
      select '{who}' who, role, league, market_type, phase, game_key, least(floor(price*20),19)::int pb,
             sum(size) sh, sum(size*(payout-price)) r, sum(notional) usd
      from read_parquet('{path}') where league is not null and payout is not null and phase is not null
      group by all""").df()


def skill(sw, cr):
    """$ and c/share of SwissTony minus the crowd re-weighted to his cell mix (per share)."""
    key = ["league", "market_type", "phase", "pb"]
    c = cr.groupby(key)[["sh", "r"]].sum()
    c["rps"] = c.r / c.sh
    s = sw.groupby(key)[["sh", "r", "usd"]].sum().join(c["rps"], how="left")
    s = s[s.rps.notna()]
    exp = (s.sh * s.rps).sum()
    return {"swiss_r": float(s.r.sum()), "matched_crowd_r": float(exp), "skill_usd": float(s.r.sum() - exp),
            "skill_cents_per_share": float(100 * (s.r.sum() - exp) / s.sh.sum()), "shares": float(s.sh.sum()),
            "coverage_share": float(s.sh.sum() / sw.sh.sum())}


def boot_skill(s, c, rng, n=2000):
    """Vectorized game-cluster bootstrap: cells x games matrices, games resampled with replacement."""
    key = ["league", "market_type", "phase", "pb"]
    games = np.array(sorted(s.game_key.unique()))
    gi = {g: i for i, g in enumerate(games)}
    cell_ids = {k: i for i, k in enumerate(sorted(set(map(tuple, s[key].values)) | set(map(tuple, c[key].values))))}

    def mat(df, col):
        m = np.zeros((len(cell_ids), len(games)))
        d = df[df.game_key.isin(gi)]
        np.add.at(m, ([cell_ids[tuple(k)] for k in d[key].values], [gi[g] for g in d.game_key]), d[col].to_numpy())
        return m

    Ss, Rs, Sc, Rc = mat(s, "sh"), mat(s, "r"), mat(c, "sh"), mat(c, "r")
    W = np.stack([np.bincount(rng.integers(0, len(games), len(games)), minlength=len(games)) for _ in range(n)], 1)
    ss, rs, sc, rc = Ss @ W, Rs @ W, Sc @ W, Rc @ W
    with np.errstate(invalid="ignore", divide="ignore"):
        rps = np.where(sc > 0, rc / sc, np.nan)
    ok = ~np.isnan(rps)
    skill_usd = np.where(ok, rs - ss * np.nan_to_num(rps), 0).sum(0)
    shares = np.where(ok, ss, 0).sum(0)
    return 100 * skill_usd / np.maximum(shares, 1e-9)


def main() -> None:
    con = duckdb.connect()
    sw = cells(con, NORM / "fill_markouts.parquet", "swiss")
    cr = cells(con, NORM / "crowd_markouts.parquet", "crowd")
    rng = np.random.default_rng(1)
    out = {}
    for lg in sorted(sw.league.unique()):
        for role in ("TAKER", "MAKER", "ALL"):
            s = sw[(sw.league == lg) & ((sw.role == role) | (role == "ALL"))]
            c = cr[cr.league == lg]
            if s.empty or c.empty:
                continue
            point = skill(s, c)
            boots = boot_skill(s, c, rng)
            point["ci95_cents_per_share"] = [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))]
            point["p_skill_le_0"] = float(np.mean(boots <= 0))
            point["games"] = int(s.game_key.nunique())
            out[f"{lg}:{role}"] = point
            print(lg, role, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in point.items()})
    (NORM / "selection_skill.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
