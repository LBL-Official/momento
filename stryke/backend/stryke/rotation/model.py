"""Rotation models (numpy only):
  EntryModel    P(player enters Q2 | X)              L2 logistic (IRLS)
  OpenerModel   P(player opens Q2 | X)               L2 logistic; the Q2-opening five is a joint distribution obtained by
                                                       conditional-Bernoulli sampling of exactly five from the eligible pool
  MinutesModel  E[Q2 minutes | enters, X]            ridge regression with residual sd; team-reconciled to 60 player-minutes
  Hazard        exit / entry hazards per 30-s Q2 bin by stint-age and foul state (empirical, shrunk) → Monte-Carlo
                rotation trajectories giving lineup occupancy, P(on court at halftime), substitution timing
Baselines: Last10 (prior-game Q2 rates/minutes), Q1Rule (openers = on court at Q1 end; minutes ∝ Q1 minutes).
Everything trains on rows whose cutoff precedes the training date; realized labels come from rotation.labels only."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

import numpy as np

from .features import NUMERIC

MODEL_VERSION = "rotation-1.0.0"


def _X(rows: list[dict]) -> np.ndarray:
    return np.array([[r.get(k, 0.0) or 0.0 for k in NUMERIC] for r in rows], float)


class Logit:
    def __init__(self, lam: float = 2.0):
        self.lam, self.w, self.mu, self.sd = lam, None, None, None

    def fit(self, X: np.ndarray, y: np.ndarray, weights: np.ndarray | None = None):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.column_stack([np.ones(len(X)), (X - self.mu) / self.sd])
        w = np.zeros(Z.shape[1]); sw = np.ones(len(y)) if weights is None else weights
        pen = np.full(Z.shape[1], self.lam); pen[0] = 0.0
        for _ in range(25):
            p = 1 / (1 + np.exp(-(Z @ w)))
            W = sw * p * (1 - p) + 1e-9
            H = Z.T @ (Z * W[:, None]) + np.diag(pen)
            g = Z.T @ (sw * (y - p)) - pen * w
            step = np.linalg.solve(H, g); w += step
            if np.abs(step).max() < 1e-7:
                break
        self.w = w
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        Z = np.column_stack([np.ones(len(X)), (X - self.mu) / self.sd])
        return 1 / (1 + np.exp(-(Z @ self.w)))

    def to_dict(self):
        return {"lam": self.lam, "w": self.w.tolist(), "mu": self.mu.tolist(), "sd": self.sd.tolist()}

    @classmethod
    def from_dict(cls, d):
        m = cls(d["lam"]); m.w, m.mu, m.sd = np.array(d["w"]), np.array(d["mu"]), np.array(d["sd"]); return m


class Ridge:
    def __init__(self, lam: float = 5.0):
        self.lam, self.w, self.mu, self.sd, self.resid_sd = lam, None, None, None, 3.0

    def fit(self, X, y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.column_stack([np.ones(len(X)), (X - self.mu) / self.sd])
        pen = np.full(Z.shape[1], self.lam); pen[0] = 0.0
        self.w = np.linalg.solve(Z.T @ Z + np.diag(pen), Z.T @ y)
        r = y - Z @ self.w
        self.resid_sd = float(np.std(r)) if len(r) > 2 else 3.0
        return self

    def predict(self, X):
        Z = np.column_stack([np.ones(len(X)), (X - self.mu) / self.sd])
        return Z @ self.w

    def to_dict(self):
        return {"lam": self.lam, "w": self.w.tolist(), "mu": self.mu.tolist(), "sd": self.sd.tolist(), "resid_sd": self.resid_sd}

    @classmethod
    def from_dict(cls, d):
        m = cls(d["lam"]); m.w, m.mu, m.sd, m.resid_sd = np.array(d["w"]), np.array(d["mu"]), np.array(d["sd"]), d["resid_sd"]; return m


# ------------------------------------------------------------------ substitution hazards
AGE_BINS = ((0, 2), (2, 4), (4, 6), (6, 8), (8, 10), (10, 99))
REST_BINS = ((0, 1), (1, 3), (3, 6), (6, 99))


def _bin(v, bins):
    for i, (a, b) in enumerate(bins):
        if a <= v < b:
            return i
    return len(bins) - 1


class Hazard:
    """Discrete-time (30 s) exit hazard by (stint-age bin, fouls≥3, |margin|≥16) and entry hazard by (rest bin, role
    rank ≤ 8) estimated on Q2 segments of training games with beta-binomial shrinkage toward the pooled hazard."""

    def __init__(self):
        self.exit = {}; self.entry = {}; self.pool_exit = 0.06; self.pool_entry = 0.05; self.n = 0

    def fit(self, q2_segments: list[dict]) -> "Hazard":
        ex = defaultdict(lambda: [0.0, 0.0]); en = defaultdict(lambda: [0.0, 0.0])
        for g in q2_segments:                       # g: {"starters": set, "segs": [(start, end, set(on))], "fouls": {pid: n at q1 end}, "margin": int, "rank": {pid: r}}
            segs = g["segs"]
            if not segs:
                continue
            entry_t = {p: 720.0 for p in segs[0][2]}; exit_t = {}
            all_p = set().union(*[s[2] for s in segs]) | set(g.get("rank", {}))
            for i, (a, b, on) in enumerate(segs):
                nxt = segs[i + 1][2] if i + 1 < len(segs) else None
                bins = max(1, int(round((b - a) / 30)))
                for p in on:
                    age = (b - entry_t.get(p, a)) / 60
                    key = (_bin(age, AGE_BINS), 1 if g["fouls"].get(p, 0) >= 3 else 0, 1 if abs(g["margin"]) >= 16 else 0)
                    ex[key][1] += bins
                    if nxt is not None and p not in nxt:
                        ex[key][0] += 1; exit_t[p] = b
                for p in all_p - on:
                    rest = (b - exit_t[p]) / 60 if p in exit_t else 12.0
                    key = (_bin(rest, REST_BINS), 1 if g.get("rank", {}).get(p, 9) <= 8 else 0)
                    en[key][1] += bins
                    if nxt is not None and p in nxt:
                        en[key][0] += 1; entry_t[p] = b
            self.n += 1
        te = sum(v[1] for v in ex.values()); self.pool_exit = (sum(v[0] for v in ex.values()) + 1) / (te + 20) if te else 0.06
        tn = sum(v[1] for v in en.values()); self.pool_entry = (sum(v[0] for v in en.values()) + 1) / (tn + 20) if tn else 0.05
        self.exit = {str(k): (v[0] + 30 * self.pool_exit) / (v[1] + 30) for k, v in ex.items()}
        self.entry = {str(k): (v[0] + 30 * self.pool_entry) / (v[1] + 30) for k, v in en.items()}
        return self

    def h_exit(self, age_min, fouls, margin):
        return self.exit.get(str((_bin(age_min, AGE_BINS), 1 if fouls >= 3 else 0, 1 if abs(margin) >= 16 else 0)), self.pool_exit)

    def h_entry(self, rest_min, rank):
        return self.entry.get(str((_bin(rest_min, REST_BINS), 1 if rank <= 8 else 0)), self.pool_entry)

    def to_dict(self):
        return {"exit": self.exit, "entry": self.entry, "pool_exit": self.pool_exit, "pool_entry": self.pool_entry, "n": self.n}

    @classmethod
    def from_dict(cls, d):
        h = cls(); h.exit, h.entry, h.pool_exit, h.pool_entry, h.n = d["exit"], d["entry"], d["pool_exit"], d["pool_entry"], d["n"]; return h


# ------------------------------------------------------------------ the bundle
class RotationModel:
    def __init__(self):
        self.entry = Logit(2.0); self.opener = Logit(2.0); self.minutes = Ridge(5.0); self.hazard = Hazard()
        self.meta = {"model_version": MODEL_VERSION}

    def fit(self, rows: list[dict], q2_segments: list[dict], train_through: str | None = None) -> dict:
        X = _X(rows)
        y_e = np.array([r["y_enter"] for r in rows]); y_o = np.array([r["y_opener"] for r in rows]); y_m = np.array([r["y_q2_min"] for r in rows])
        self.entry.fit(X, y_e)
        self.opener.fit(X, y_o)
        m = y_e > 0
        self.minutes.fit(X[m], y_m[m]) if m.sum() > 20 else self.minutes.fit(X, y_m)
        self.hazard.fit(q2_segments)
        self.meta.update(n_rows=len(rows), n_games=len({r["gid"] for r in rows}), train_through=train_through, cutoff_rule="rows whose game final_at < training date; realized outcomes from the labels module only")
        return self.meta

    # --- per-team forecast
    def forecast(self, rows: list[dict], n_samples: int = 2000, seed: int = 0, n_paths: int | None = None, opener_mix: dict | None = None) -> dict:
        """rows = the team's candidate rows from one snapshot. Returns participation, openers (joint), minutes
        (reconciled to 60), hazard-simulated occupancy and halftime probabilities."""
        rng = np.random.default_rng(seed)
        X = _X(rows)
        p_enter = self.entry.predict(X) * np.array([r.get("elig_prior", 1.0) if r["group"] in "CE" else 1.0 for r in rows])
        p_open_raw = self.opener.predict(X) * p_enter
        # openers: exactly five — conditional Bernoulli via sequential sampling without replacement ∝ odds
        openers = Counter(); open_marg = np.zeros(len(rows))
        odds = np.clip(p_open_raw, 1e-4, 1 - 1e-4) / (1 - np.clip(p_open_raw, 1e-4, 1 - 1e-4))
        n_eff = min(5, len(rows))
        for _ in range(n_samples):
            w = odds.copy(); pick = []
            for _k in range(n_eff):
                pr = w / w.sum(); j = rng.choice(len(w), p=pr); pick.append(j); w[j] = 0.0
            key = tuple(sorted(rows[j]["pid"] for j in pick)); openers[key] += 1
            for j in pick:
                open_marg[j] += 1
        open_marg /= n_samples
        # optional validated mixture with the Q1-rule (the five on court at the Q1 buzzer), weight fitted on the previous season
        q1_idx = [i for i, r in enumerate(rows) if r.get("on_court_q1_end")]
        mix_w = float(opener_mix["w"]) if (opener_mix and opener_mix.get("w") is not None and len(q1_idx) == 5) else 1.0
        q1five = tuple(sorted(rows[i]["pid"] for i in q1_idx)) if len(q1_idx) == 5 else None
        if mix_w < 1.0:
            for i in range(len(rows)):
                open_marg[i] = mix_w * open_marg[i] + (1 - mix_w) * (1.0 if i in q1_idx else 0.0)
        # minutes: expected given entry, scaled so Σ E[min] = 60
        mu = np.clip(self.minutes.predict(X), 0.0, 12.0)
        e_min = p_enter * mu
        tot = e_min.sum()
        scale = 60.0 / tot if tot > 0 else 1.0
        e_min_rec = np.clip(e_min * scale, 0, 12)
        sd = np.sqrt(np.maximum(1e-6, p_enter * (mu ** 2 + self.minutes.resid_sd ** 2) - e_min ** 2)) * scale
        sim = self.simulate(rows, open_marg, p_enter, rng, n_paths=n_paths if n_paths is not None else min(400, n_samples), q1_idx=q1_idx if mix_w < 1.0 else None, mix_w=mix_w)
        players = []
        for i, r in enumerate(rows):
            lo, hi = max(0.0, e_min_rec[i] - 1.2816 * sd[i]), min(12.0, e_min_rec[i] + 1.2816 * sd[i])
            players.append({"pid": r["pid"], "name": r.get("name"), "group": r["group"], "p_enter_q2": round(float(p_enter[i]), 4), "p_open_q2": round(float(open_marg[i]), 4), "expected_q2_minutes": round(float(e_min_rec[i]), 2),
                            "q2_minutes_80pct": [round(lo, 2), round(hi, 2)], "p_on_court_at_halftime": round(float(sim["p_half"][i]), 4), "expected_exits": round(float(sim["exits"][i]), 2), "sim_expected_minutes": round(float(sim["sim_min"][i]), 2),
                            "report_status": r.get("report_status"), "q1_minutes": r["q1_min"], "fouls": int(r["fouls"]), "on_court_q1_end": bool(r["on_court_q1_end"]), "elig_prior": r.get("elig_prior")})
        probs = {k: mix_w * v / n_samples for k, v in openers.items()}
        if mix_w < 1.0 and q1five is not None:
            probs[q1five] = probs.get(q1five, 0.0) + (1 - mix_w)
        top = [{"lineup": "-".join(str(p) for p in k), "pids": list(k), "p": v} for k, v in sorted(probs.items(), key=lambda kv: -kv[1])[:12]]
        ent = -sum(v * math.log(v) for v in probs.values() if v > 0)
        rem = max(0.0, 1.0 - sum(L["p"] for L in top))
        return {"model_version": MODEL_VERSION, "players": players, "q2_opening_lineups": top, "remaining_probability_mass": round(rem, 4), "opener_mix": {"w_model": mix_w, "q1_end_five": list(q1five) if q1five else None, "source": (opener_mix or {}).get("source")},
                "remaining_mass_sampling": "the listed fives are the most frequent draws of the conditional-Bernoulli sampler; the remaining mass belongs to other fives. To sample it, draw five without replacement with weights = the per-player opener odds (players[].p_open_q2 / (1 - p_open_q2)) and reject listed fives — never renormalise the listed subset",
                "opening_entropy_nats": round(ent, 3), "n_distinct_openers_sampled": len(openers),
                "sum_expected_minutes": round(float(e_min_rec.sum()), 2), "minutes_reconciled_to": 60.0, "occupancy": sim["occupancy"], "transition_summary": sim["transitions"], "n_samples": n_samples}

    def simulate(self, rows, open_marg, p_enter, rng, n_paths: int = 400, q1_idx: list[int] | None = None, mix_w: float = 1.0) -> dict:
        """Monte-Carlo rotation trajectories over Q2 in 30-s bins with the fitted exit/entry hazards; openers drawn
        from the joint sampler; the on-court set always has exactly five; unavailable players never enter."""
        n = len(rows); bins = 24
        p_half = np.zeros(n); exits = np.zeros(n); sim_min = np.zeros(n)
        occ = defaultdict(float); trans = Counter()
        odds = np.clip(open_marg, 1e-4, 1 - 1e-4) / (1 - np.clip(open_marg, 1e-4, 1 - 1e-4))
        ranks = np.array([r["role_rank"] for r in rows]); fouls = np.array([r["fouls"] for r in rows]); margin = rows[0]["margin_signed"] if rows else 0
        for _ in range(n_paths):
            if q1_idx and rng.random() < (1 - mix_w):
                on = set(q1_idx)
            else:
                w = odds.copy(); on = []
                for _k in range(min(5, n)):
                    pr = w / w.sum(); j = rng.choice(n, p=pr); on.append(j); w[j] = 0.0
                on = set(on)
            entry_t = {j: 0.0 for j in on}; exit_t = {}
            avail = np.array([rng.random() < max(p_enter[i], 0.02) or i in on for i in range(n)])
            for b in range(bins):
                t = b * 0.5
                leaving = [j for j in on if rng.random() < self.hazard.h_exit(t - entry_t[j], fouls[j], margin)]
                for j in leaving:
                    on.discard(j); exit_t[j] = t; exits[j] += 1
                bench = [i for i in range(n) if i not in on and avail[i]]
                while len(on) < 5 and bench:
                    hz = np.array([self.hazard.h_entry(t - exit_t.get(i, -12.0), ranks[i]) * (1.0 if i not in exit_t or (t - exit_t[i]) >= 1.0 else 0.2) for i in bench]) + 1e-6
                    j = bench[rng.choice(len(bench), p=hz / hz.sum())]
                    on.add(j); entry_t[j] = t; bench.remove(j)
                    trans[("entry", rows[j]["group"])] += 1
                for j in on:
                    sim_min[j] += 0.5
                occ[tuple(sorted(rows[j]["pid"] for j in on))] += 0.5
            for j in on:
                p_half[j] += 1
        for k in list(occ):
            occ[k] /= n_paths
        top_occ = sorted(occ.items(), key=lambda kv: -kv[1])[:10]
        return {"p_half": p_half / n_paths, "exits": exits / n_paths, "sim_min": sim_min / n_paths,
                "occupancy": [{"lineup": "-".join(str(p) for p in k), "expected_minutes": round(v, 2)} for k, v in top_occ],
                "transitions": {f"{k[0]}_{k[1]}": v / n_paths for k, v in trans.items()}}

    def to_dict(self):
        return {"entry": self.entry.to_dict(), "opener": self.opener.to_dict(), "minutes": self.minutes.to_dict(), "hazard": self.hazard.to_dict(), "meta": self.meta}

    @classmethod
    def from_dict(cls, d):
        m = cls(); m.entry = Logit.from_dict(d["entry"]); m.opener = Logit.from_dict(d["opener"]); m.minutes = Ridge.from_dict(d["minutes"]); m.hazard = Hazard.from_dict(d["hazard"]); m.meta = d["meta"]; return m


# ------------------------------------------------------------------ baselines
def baseline_last10(rows: list[dict]) -> dict:
    """Prior-game Q2 rates: P(enter) = prior Q2 entry rate, openers = prior Q2 open rate, minutes = prior Q2 minutes
    (team-reconciled)."""
    p_e = np.array([max(0.02, r["prior_q2_entry_rate"]) if r["group"] != "D" else 0.0 for r in rows])
    p_o = np.array([r["prior_q2_open_rate"] for r in rows])
    mins = np.array([r["prior_q2_min"] for r in rows]); tot = mins.sum(); mins = mins * (60 / tot if tot > 0 else 1)
    return {"players": [{"pid": r["pid"], "p_enter_q2": float(p_e[i]), "p_open_q2": float(p_o[i]), "expected_q2_minutes": float(mins[i])} for i, r in enumerate(rows)], "q2_opening_lineups": _top_from_marginals(rows, p_o)}


def baseline_q1rule(rows: list[dict]) -> dict:
    """Q1-observed rule: openers = the five on court at the Q1 buzzer; P(enter) = 1 for Q1 participants else prior
    entry rate × eligibility; minutes ∝ Q1 minutes (team-reconciled)."""
    on = np.array([r["on_court_q1_end"] for r in rows])
    p_o = np.where(on > 0, 0.95, 0.01)
    p_e = np.array([1.0 if r["group"] == "A" else max(0.02, r["prior_q2_entry_rate"] * r.get("elig_prior", 1.0)) for r in rows])
    q1 = np.array([r["q1_min"] for r in rows]); tot = q1.sum(); mins = q1 * (60 / tot if tot > 0 else 1)
    return {"players": [{"pid": r["pid"], "p_enter_q2": float(p_e[i]), "p_open_q2": float(p_o[i]), "expected_q2_minutes": float(min(12.0, mins[i]))} for i, r in enumerate(rows)], "q2_opening_lineups": _top_from_marginals(rows, p_o)}


def _top_from_marginals(rows, p_o, n_samples=1000, seed=1):
    rng = np.random.default_rng(seed); odds = np.clip(p_o, 1e-4, 1 - 1e-4) / (1 - np.clip(p_o, 1e-4, 1 - 1e-4)); c = Counter()
    for _ in range(n_samples):
        w = odds.copy(); pick = []
        for _k in range(min(5, len(rows))):
            pr = w / w.sum(); j = rng.choice(len(w), p=pr); pick.append(j); w[j] = 0.0
        c[tuple(sorted(rows[j]["pid"] for j in pick))] += 1
    return [{"lineup": "-".join(str(p) for p in k), "pids": list(k), "p": v / n_samples} for k, v in c.most_common(12)]
