"""Registry-friendly roster / minutes provider.

    prov = RosterMinutesProvider()                       # read-only on the STRYKE-NCAAB store (NCAAB_STRYKE_DATA)
    out  = prov.min_share_distribution(team_id, date_et, game_id="g1", method="prior_five", n_sims=400)
    feats = prov.team_features(team_id, date_et)         # flat floats for a feature registry (+ coverage flags)

PIT: games dated strictly before `date_et` only; the cutoff is the start of that date (ET). Every output carries `inputs`: latest box-score date used,
roster snapshot fetched_at, training-row count and model fingerprint. `save_snapshot` appends the full output to
$NCAAB_STRYKE_DATA/roster/snapshots/<date>.jsonl (append-only; never rewritten) so corrections cannot overwrite what was predicted.
Starter information used by method: team_only = none; prior_five = the previous game's starting five (from that game's box score, known at the cutoff);
start_history = prior five + start rate. There is NO verified pre-tip starter source: no method uses one.
"""
from __future__ import annotations

import datetime as dt, hashlib, json
import numpy as np
import pandas as pd

from . import history as H
from .model import MinutesModel, simulate_team, METHODS, Logit, design

DEFAULT_METHOD = "prior_five"


class RosterMinutesProvider:
    def __init__(self, db=None, season=None):
        self.db = db or H.DB
        self.pg, self.ro, self.tg = H.load(self.db)
        self.season = season or sorted(self.pg.season.unique())[-1]
        self._cache = {}

    # ---- fitting / feature rows (cached per (date, game list))
    def _fit(self, date_et, method):
        key = ("fit", date_et, method)
        if key not in self._cache:
            df, oop = H.build(self.pg, self.ro, self.season)
            tr = df[df.date < date_et]
            g = tr.groupby(["game_id", "team_id"]).agg(n=("n_tg", "first"), pool=("athlete_id", "size")).reset_index()
            ge = g[(g.n >= 3) & (g.pool >= 5)][["game_id", "team_id"]]
            oo = oop[oop.date < date_et].merge(ge, on=["game_id", "team_id"]) if len(oop) else oop
            pper = self.tg[(self.tg.season == self.season) & (self.tg.date < date_et)].periods.fillna(2).to_numpy()
            ot_p = np.array([(pper <= 2).mean(), (pper == 3).mean(), (pper >= 4).mean()]) if len(pper) else np.array([0.93, 0.06, 0.01])
            m = MinutesModel(method).fit(tr, float(oo.y_min.sum()) / max(len(ge), 1) if len(ge) else 0.0, ot_p)
            # P(starts) for L6 / substitution-aware sims: previous five + start history + minutes features, fit on rows before the cutoff only
            trp = tr[tr.n_tg >= 1]
            m.start_model = Logit(3.0).fit(design(trp, "start_history"), trp["y_start"].to_numpy(float))
            self._cache[key] = (m, int(len(tr)), str(tr.date.max()))
        return self._cache[key]

    def _upcoming(self, team_id, date_et, game_id):
        df, _ = H.build(self.pg, self.ro, self.season, extra=[(team_id, game_id, date_et)])
        return df[(df.game_id == game_id) & (df.team_id == team_id)]

    def min_share_distribution(self, team_id, date_et, game_id="upcoming", method=DEFAULT_METHOD, n_sims=400, seed=7, use_listing=False, tip_ns=None, keep_samples=False):
        if method == "oracle_realised_five": raise ValueError("oracle_realised_five uses outcome labels; not available to the provider")
        m, n_train, last_train = self._fit(date_et, method)
        g = self._upcoming(team_id, date_et, game_id)
        if len(g) == 0: return {"available": False, "reason": "NO_POOL", "team_id": team_id, "date": date_et}
        g = g.assign(y_start=0.0)                    # label column is unused by non-oracle designs
        p, mu = m.predict_rows(g)
        listing_n = 0
        if use_listing and tip_ns is not None:
            try:
                from ncaab.injuries.hook import p_plays_from_listing
                for i, a in enumerate(g.athlete_id):
                    q = p_plays_from_listing(str(a), tip_ns)
                    if q is not None: p[i] = q; listing_n += 1
            except Exception as e:                    # listing source optional; absence is not availability
                listing_n = -1
        sims, nots = simulate_team(p, mu, m.sigma, m.oop_per_game, m.ot_probs, n_sims, np.random.default_rng([seed, int(hashlib.sha256(str(game_id).encode()).hexdigest()[:8], 16)]))
        S = sims[:, :-1]; q = np.quantile(S, [0.1, 0.5, 0.9], axis=0); E = S.mean(0); tot = 200 + 25 * nots
        share = S / tot[:, None]
        pf_rate = g.pf40.to_numpy() / 40.0
        cond = np.where(p > 0.01, E / np.maximum(p, 0.01), 0.0)         # minutes given the player plays (approx.)
        foul4 = 1 - _pois_cdf(3, pf_rate * np.clip(cond, 0, 45))
        order = np.argsort(-E)
        ps = m.start_model.predict(design(g, "start_history")); ps = np.clip(ps * (5.0 / max(ps.sum(), 1e-9)), 0, 1)     # normalised to five starters
        players = [dict(athlete_id=str(g.athlete_id.iloc[i]), p_start=float(ps[i]), name=g.name.iloc[i], p_play=float(p[i]), e_minutes=float(E[i]), minutes_q10=float(q[0, i]), minutes_q50=float(q[1, i]),
                        minutes_q90=float(q[2, i]), e_share=float(share[:, i].mean()), share_q10=float(np.quantile(share[:, i], .1)), share_q90=float(np.quantile(share[:, i], .9)),
                        p_foul_trouble_4pf=float(foul4[i]), pf_per40=float(g.pf40.iloc[i]), on_roster=bool(g.on_roster.iloc[i]), n_prior_team_games=int(g.n_tg.iloc[i]),
                        role=("freshman" if g.fresh.iloc[i] else "transfer_in" if g.transfer_in.iloc[i] else "returner" if g.ps_mpg_same.iloc[i] > 0 else "no_prior_record"),
                        prior_season_mpg=float(g.ps_mpg.iloc[i])) for i in order]
        eff_n = float(np.mean(1.0 / np.sum(share ** 2, axis=1)))
        team = dict(sum_check_max_abs_err=float(np.abs(sims.sum(1) - tot).max()), p_ot=float((nots > 0).mean()), expected_other_minutes=float(sims[:, -1].mean()),
                    bench_depth_eff_players=eff_n, top5_share=float(np.sort(share.mean(0))[::-1][:5].sum()), bench_6_10_share=float(np.sort(share.mean(0))[::-1][5:10].sum()),
                    expected_minutes_missing=float(((1 - p) * np.clip(g.mpg_played.to_numpy(), 0, 40) * (g.played_share.to_numpy())).sum()),
                    foul_trouble_exposure_top8=float(np.sort(foul4)[::-1][:8].sum()))
        inputs = dict(cutoff_date_et=date_et, latest_box_date_used=last_train, roster_snapshot_fetched_at_ns=(int(self.ro.fetched_at_ns.max()) if "fetched_at_ns" in self.ro and self.ro.fetched_at_ns.notna().any() else None),
                      n_train_rows=n_train, sigma=m.sigma, oop_minutes_per_game=m.oop_per_game, listing_overrides=listing_n,
                      starter_source={"verified_pretip_five": False, "used": ("previous_game_box_starters" if method != "team_only" else "none")})
        out = dict(schema="ncaab-roster-minutes/1", available=True, team_id=str(team_id), game_id=str(game_id), method=method, n_sims=n_sims, seed=seed, inputs=inputs, team=team, players=players)
        out["fingerprint"] = hashlib.sha256(json.dumps({k: out[k] for k in ("team_id", "game_id", "method", "inputs", "players")}, sort_keys=True, default=float).encode()).hexdigest()[:16]
        if keep_samples: out["_samples"] = sims
        return out

    def team_features(self, team_id, date_et):
        """Flat roster features at the cutoff (floats; NaN = unavailable). Uses only box rows dated before date_et and the roster snapshot."""
        s = self.season; pgp = self.pg[(self.pg.season == _prev(s)) & (self.pg.team_id == team_id)]
        r = self.ro[(self.ro.season == s) & (self.ro.team_id == team_id)]
        out = {"roster_snapshot_available": float(len(r) > 0), "coaching_change": float("nan")}      # coaching: no machine-readable source in the store -> unavailable
        if len(pgp):
            mins = pgp.groupby("athlete_id").minutes.sum(); tot = mins.sum()
            on = set(r.athlete_id)
            out["ret_minutes_share"] = float(mins[mins.index.isin(on)].sum() / tot) if len(r) and tot else float("nan")
            out["departed_minutes_share"] = 1 - out["ret_minutes_share"] if len(r) and tot else float("nan")
        else:
            out["ret_minutes_share"] = out["departed_minutes_share"] = float("nan")
        prior = H.prior_table(self.pg)
        inc = [prior.get((_prev(s), a)) for a in r.athlete_id]
        inc = [x for x in inc if x and x[1] != team_id and x[0] > 0]
        out["transfer_in_n_identified"] = float(len(inc)); out["transfer_in_prior_mpg_sum"] = float(sum(x[0] for x in inc))
        out["freshmen_n"] = float(((r.class_year == "Freshman") & ~r.athlete_id.map(lambda a: (_prev(s), a) in prior)).sum()) if len(r) else float("nan")
        cur = self.pg[(self.pg.season == s) & (self.pg.team_id == team_id) & (self.pg.date < date_et)]
        if len(cur):
            ng = cur.game_id.nunique(); m = cur.groupby("athlete_id").minutes.sum().sort_values(ascending=False) / (ng * 200.0)
            out["n_team_games_prior"] = float(ng); out["bench_eff_players"] = float(1 / np.sum(m.to_numpy() ** 2)); out["top5_minute_share"] = float(m.iloc[:5].sum()); out["bench_6_10_share"] = float(m.iloc[5:10].sum())
        else:
            out["n_team_games_prior"] = 0.0; out["bench_eff_players"] = out["top5_minute_share"] = out["bench_6_10_share"] = float("nan")
        return out

    def save_snapshot(self, out, root=None):
        d = (root or H.ROOT) / "roster" / "snapshots"; d.mkdir(parents=True, exist_ok=True)
        rec = {k: v for k, v in out.items() if not k.startswith("_")}; rec["saved_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        with open(d / f"{out['inputs']['cutoff_date_et']}.jsonl", "a") as f: f.write(json.dumps(rec, default=float) + "\n")
        return rec["fingerprint"]


def _prev(season):
    return H._prev(season)


def _pois_cdf(k, lam):
    from math import exp
    lam = np.asarray(lam, float); term = np.exp(-lam); tot = term.copy()
    for i in range(1, k + 1):
        term = term * lam / i; tot = tot + term
    return tot


def returning_minutes(pg, ro, season):
    """Per-team carry inputs for strength.fit_ratings(ret=...). PIT: last season's box rows + the roster snapshot (2026-27: fetched 2026-11-04).
    ret_same_team   = sum over roster players with a record at THIS team last season of (last-season minutes/game) / 200   (carry of the team's own components)
    ret_incl_transfers = same, plus incoming transfers at their FORMER-team minutes per game (a role proxy, not this team's components)
    fresh_share = share of roster that are freshmen with no record (their role is unknown: contributes 0 to either number)."""
    prior = H.prior_table(pg); ps = _prev(season); out = {}
    for t, g in ro[ro.season == season].groupby("team_id"):
        same = inc = 0.0; nt = nf = 0
        for a, cls in zip(g.athlete_id, g.class_year):
            p = prior.get((ps, a))
            if p and p[0] > 0:
                if p[1] == t: same += p[0]
                else: inc += p[0]; nt += 1
            elif cls == "Freshman": nf += 1
        out[t] = dict(ret_same_team=min(same / 200.0, 1.0), ret_incl_transfers=min((same + inc) / 200.0, 1.0), n_transfers_with_record=nt, n_freshmen=nf, n_roster=len(g))
    return out
