"""Live checkpoint forecasts, end to end: halftime and the first observed 2H official TV timeout.

When the runtime has observed (receipt-stamped, live_poller) HALFTIME (period-1 'End Period') or the first second-half OfficialTVTimeOut for a game it tracks,
`CheckpointHook` builds the state from the observations received so far, freezes it (lcommon.snapshot.freeze, sha256), runs
  * the direct remaining-score model (ldirect FULL = team-form prior + score / clock / possession log; PRIOR_SCORE when the possession log is missing or implausibly
    low; SCORE_ONLY when no team-form prior exists; NEVER FULL without a usable possession log: docs/live/DIRECT_VS_MARKET.md),
  * the possession simulator (sim.api only; calibrated to the paired model's pregame contract, started at the real state),
  * the settlement ladder from each source's joint paths (lcommon.ladder / site_export.ladder_block),
  * the half-by-half view (lcommon.halves), and
  * at halftime the forecast of the state at the first 2H TV timeout (ldirect.timeout_state v2); at the real timeout that forecast is SCORED against the observed
    state and the fresh settlement forecast is issued,
and stores ONE immutable row per (game, checkpoint) in a hash-chained, insert-only JSONL (`lcommon.chain.Chain`, `<data>/checkpoints/chain.jsonl`).
Each row carries: receipt labels (`recorded` from the live poller, `reconstructed` otherwise), the snapshot sha256, model / artifact versions, training-data
provenance, and the deadline status SERVED / MISSED_OPPORTUNITY (deadline = earlier of receipt + 90 s and the first receipt of a play after the stoppage; a row
computed after it is stored with published=false: audit only, never a served forecast).

Wiring (additive, no change to the supervisor / LiveRunner logic): `install(live_runner)` starts a daemon thread (NCAAB_CHECKPOINT_THREAD=1, default) or wraps the
runner's `cycle`; supervisor.main calls it behind NCAAB_CHECKPOINTS (default on). GET /api/live/<gid> reads the chain through `api_block`.
Research only: submits nothing, reads no market, touches no bot. Labels EXPERIMENTAL; no edge claim.
"""
from __future__ import annotations
import dataclasses
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import pathlib
import sqlite3
import sys
import threading
import time
import traceback
from types import SimpleNamespace

import numpy as np

from . import halves as HV, ladder as LD
from .chain import Chain, DEADLINE_S
from .events import Builder
from .interface import PregameContract, Unavailable, sha
from .site_export import _j, ladder_block, timeout_state_block
from .snapshot import PitViolation, freeze

ROOT = pathlib.Path(__file__).resolve().parents[1]                  # ncaab/machine
ARTIFACTS = pathlib.Path(__file__).with_name("artifacts")
SCHEMA = "ncaab-checkpoint/1.0"
API_SCHEMA = "ncaab-live-checkpoints/1.0"
CHECKPOINTS = ("halftime", "first_2h_media_timeout")
S_DIRECT, S_SIM, S_TS = 10_000, 10_000, 2_000
STRIKE_OFFSETS = (-12, -9, -6, -3, 0, 3, 6, 9, 12)
LINE_OFFSETS = (-6, -3, 0, 3, 6)
NS = 10 ** 9
RESUME_IGNORE = ("Substitution", "OfficialTVTimeOut", "ShortTimeOut", "RegularTimeOut", "PersonalFoul", "Technical Foul", "End Period")
PREF_MODELS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")
LOW_POSS_RATIO = 0.60          # docs/live/DIRECT_VS_MARKET.md: below 60 % of the expected possession count the log is treated as missing
MIN_ELAPSED_FOR_LOG = 240.0


# ------------------------------------------------------------------------------------------------------------------------------------ artifacts
def _sha_file(p: pathlib.Path) -> str:
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()


def _verified(p: pathlib.Path) -> bytes:
    b = pathlib.Path(p).read_bytes()
    side = pathlib.Path(str(p) + ".sha256")
    if side.exists() and side.read_text().split()[0] != hashlib.sha256(b).hexdigest():
        raise RuntimeError(f"{p.name}: sha256 mismatch")
    return b


def timeout_state_to_dict(m) -> dict:
    """Serialise an ldirect.timeout_state.TimeoutState (options, coefficients, residual pools)."""
    return {"schema": "ncaab-timeout-state-model/2", "opts": m.opts, "c": {k: [float(x) for x in np.atleast_1d(v)] for k, v in m.c.items()},
            "pool": {k: [round(float(x), 6) for x in v] for k, v in m.pool.items()}, "meta": m.meta}


def timeout_state_from_dict(d: dict):
    from ldirect.timeout_state import TimeoutState
    m = TimeoutState()
    m.opts = dict(d["opts"])
    m.c = {k: np.asarray(v, float) for k, v in d["c"].items()}
    m.pool = {k: np.asarray(v, float) for k, v in d["pool"].items()}
    m.meta = d["meta"]
    return m


def load_timeout_state(path=None):
    p = pathlib.Path(path or ARTIFACTS / "timeout_state_v2.json")
    d = json.loads(_verified(p))
    return timeout_state_from_dict(d), {"artifact": p.name, "sha256": _sha_file(p), "train_through": d["meta"]["train_through"], "n_pairs": d["meta"]["n_pairs"],
                                         "options": d.get("frozen_options") or d["opts"]}


def load_split(path=None):
    p = pathlib.Path(path or ARTIFACTS / "halves_split.json")
    sm = HV.SplitModel.from_dict(json.loads(_verified(p)))
    return sm, {"artifact": p.name, "sha256": _sha_file(p), **sm.meta}


def load_direct(npz=None, meta_json=None):
    """{variant: ldirect.model.Direct} from the frozen DEV artifact (ldirect/artifacts/direct_models.npz) + its meta (docs/live/direct_eval.json)."""
    from ldirect import model as DM
    p = pathlib.Path(npz or ROOT / "ldirect/artifacts/direct_models.npz")
    mj = pathlib.Path(meta_json or ROOT / "docs/live/direct_eval.json")
    meta = json.loads(mj.read_text()) if mj.exists() else {}
    z = np.load(p)
    out = {}
    for v in DM.FEATS:
        resid = {int(k.split("_resid_")[1]): z[k] for k in z.files if k.startswith(f"{v}_resid_")}
        mm = (meta.get("models") or {}).get(v) or {}
        l2 = float(mm.get("l2", (meta.get("selection") or {}).get(v, {}).get("chosen_l2", 0.0)))
        out[v] = DM.Direct(v, z[f"{v}_bh"], z[f"{v}_ba"], resid, z[f"{v}_ot"], l2, {k: mm[k] for k in ("n_rows", "n_games", "train_through", "n_ot_games") if k in mm})
    return out, {"artifact": str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name, "sha256": _sha_file(p), "meta": str(mj.name),
                 "train_through": max((m.meta.get("train_through", "") for m in out.values()), default=None)}


# ------------------------------------------------------------------------------------------------------------------------------------ team-form prior
def _prep_dir():
    from .fit_constants import ROOT as V1
    return pathlib.Path(os.environ.get("NCAAB_PREP") or V1 / "prep")


def form_prior(home: str, away: str, date_et: str, consts: dict, *, prep_dir=None, db=None, topup: bool = True) -> dict:
    """The point-in-time team-form prior the direct model was trained with (ldirect.data.prior_at: shrunk prior game totals / point differentials / possessions of both
    teams, K = 8, games strictly before `date_et`). Source: the V1 prep tables (team_game, games), topped up from the STRYKE-NCAAB store for completed games after the
    prep's last date (ncaab_machine.possessions.parse_game, the prep's own parser). Raises Unavailable when the prep is missing."""
    import pandas as pd
    from ldirect import data as D
    pd_ = pathlib.Path(prep_dir) if prep_dir else _prep_dir()
    if not (pd_ / "team_game.parquet").exists():
        raise Unavailable(f"team-form prep not found: {pd_}", "NO_TEAM_FORM")
    tg = pd.read_parquet(pd_ / "team_game.parquet", columns=["date", "game_id", "team", "pts", "poss"], filters=[("team", "in", [str(home), str(away)])])
    g = pd.read_parquet(pd_ / "games.parquet", columns=["game_id", "home_score", "away_score"])
    tg = tg.merge(g, on="game_id")
    tg["date"] = tg["date"].astype(str).str[:10]
    prep_last = str(pd.read_parquet(pd_ / "games.parquet", columns=["date"])["date"].astype(str).str[:10].max())
    rows = {str(t): [] for t in (home, away)}
    for r in tg.itertuples():
        tot = int(r.home_score + r.away_score)
        rows[str(r.team)].append((r.date, float(tot), float(2 * r.pts - tot), float(r.poss)))
    n_top, top_err = 0, None
    if topup and db is not None and pathlib.Path(db).exists() and prep_last < date_et:
        try:
            for t, extra in _topup(db, [str(home), str(away)], prep_last, date_et).items():
                rows[t].extend(extra)
                n_top += len(extra)
        except Exception as e:      # noqa: BLE001  (a failed top-up leaves the prep-only prior, labelled stale)
            top_err = f"{type(e).__name__}: {str(e)[:120]}"
    form = {}
    for t, rs in rows.items():
        rs.sort(key=lambda x: x[0])
        if rs:
            form[t] = ([x[0] for x in rs], np.arange(len(rs)), np.cumsum(np.array([[x[1], x[2], x[3]] for x in rs]), axis=0))
    L_tot, L_poss = consts["league_total_mean"], consts["pace_per_40"]
    n_h, dev_h, d_h, p_h = D.prior_at(form, home, date_et, L_tot, L_poss)
    n_a, dev_a, d_a, p_a = D.prior_at(form, away, date_et, L_tot, L_poss)
    return {"prior_total": L_tot + dev_h + dev_a, "prior_margin": d_h - d_a, "prior_pace": p_h + p_a - L_poss, "n_prior_h": int(n_h), "n_prior_a": int(n_a),
            "source": "prep+db_topup" if n_top else "prep", "prep_last_date": prep_last, "topup_games": n_top, "topup_error": top_err,
            "latest_game_date": {t: (rs[-1][0] if rs else None) for t, rs in rows.items()}}


def _topup(db, teams: list[str], after: str, before: str) -> dict:
    import duckdb
    bk = str(ROOT / "backend")
    if bk not in sys.path:
        sys.path.insert(0, bk)
    from ncaab_machine.possessions import parse_game
    con = duckdb.connect(str(db), read_only=True)
    try:
        con.execute("PRAGMA memory_limit='512MB'")
        gs = con.execute("SELECT game_id, CAST(date_et AS VARCHAR), home_team_id, away_team_id, home_score, away_score FROM games WHERE season = '2026-27' AND completed "
                         "AND home_score IS NOT NULL AND date_et > CAST(? AS DATE) AND date_et < CAST(? AS DATE) AND (home_team_id IN (SELECT UNNEST(?::VARCHAR[])) "
                         "OR away_team_id IN (SELECT UNNEST(?::VARCHAR[]))) ORDER BY date_et", [after, before, teams, teams]).fetchall()
        out = {t: [] for t in teams}
        for gid, d, h, a, hs, as_ in gs:
            pl = con.execute("SELECT period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
            if len(pl) < 100:
                continue
            r = parse_game(pl, str(h), str(a))
            tot = float(hs + as_)
            for t, pts in ((str(h), hs), (str(a), as_)):
                if t in out:
                    out[t].append((str(d)[:10], tot, float(2 * pts - tot), float(r["teams"][t]["poss"])))
        return out
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------------------------------------------ observations -> state
def obs_row(o, n: int) -> dict:
    p = o.payload or {}
    return {"seq": p.get("seq", n), "period": o.period, "clock_seconds": o.clock_s, "type_text": p.get("type") or "", "text": p.get("text"), "team_id": p.get("team_id"),
            "athlete_id_1": p.get("athlete_id_1"), "scoring": p.get("scoring"), "score_value": p.get("score_value"), "home_score": o.home_score, "away_score": o.away_score,
            "receipt_ns": o.received_ns}


def detect(obs: list) -> dict:
    """Indices (into the receipt-ordered observation list) of the two triggers; None when not (yet) observed. Never imputed."""
    out = {"halftime": None, "first_2h_media_timeout": None}
    for i, o in enumerate(obs):
        t = (o.payload or {}).get("type")
        if out["halftime"] is None and t == "End Period" and o.period == 1:
            out["halftime"] = i
        if out["first_2h_media_timeout"] is None and t == "OfficialTVTimeOut" and o.period == 2:
            out["first_2h_media_timeout"] = i
    return out


def build_state(obs: list, upto: int, gid: str, home: str, away: str):
    """LiveState from observations[0..upto] (receipt order). Returns (state, info). The trigger observation is the last one included: same-receipt plays listed after
    it are excluded (`same_receipt_after_excluded`), the convention of ncaab_machine.checkpoints."""
    b = Builder(gid, home, away)
    n = 0
    for o in obs[: upto + 1]:
        if o.kind == "market":
            continue
        row = obs_row(o, n)
        if row["scoring"] is None:
            prev = b.s
            row["scoring"] = (o.home_score + o.away_score) > (prev.home + prev.away)
            row["score_value"] = (o.home_score + o.away_score) - (prev.home + prev.away) if row["scoring"] else 0
        b.feed(row)
        n += 1
    st = b.snapshot()
    trig = obs[upto]
    srcs = sorted({str((o.payload or {}).get("source")) for o in obs[: upto + 1]})
    basis = "recorded" if srcs == ["live_poller"] else "reconstructed"
    info = {"n_obs": n, "obs_sources": srcs, "receipt_basis": basis, "same_receipt_after_excluded": sum(1 for o in obs[upto + 1:] if o.received_ns == trig.received_ns),
            "trigger": {"seq": (trig.payload or {}).get("seq"), "play_id": (trig.payload or {}).get("play_id"), "type": (trig.payload or {}).get("type"), "period": trig.period,
                        "clock_s": trig.clock_s, "first_receipt_ns": int(trig.received_ns), "prev_poll_ns": (trig.payload or {}).get("prev_poll_ns"),
                        "provider_event_ns": trig.source_event_ns}}
    return st, info


def first_half_score(obs: list, upto: int):
    """(home, away) at the period-1 'End Period' observation within obs[0..upto], or None."""
    for o in obs[: upto + 1]:
        if (o.payload or {}).get("type") == "End Period" and o.period == 1:
            return int(o.home_score), int(o.away_score)
    return None


def resume_receipt(obs: list, upto: int, now_ns: int, halftime: bool):
    """First receipt of a play after the stoppage that shows play resumed (not a substitution / timeout / foul row); halftime: a period-2 play."""
    T = obs[upto].received_ns
    for o in obs[upto + 1:]:
        if o.received_ns <= T or o.received_ns > now_ns:
            continue
        if (o.payload or {}).get("type") in RESUME_IGNORE or (halftime and (o.period or 0) < 2):
            continue
        return int(o.received_ns)
    return None


# ------------------------------------------------------------------------------------------------------------------------------------ direct-model serving
def possession_log_ok(state, consts: dict) -> tuple[bool, str | None]:
    """The serving rule of docs/live/DIRECT_VS_MARKET.md: FULL needs a possession log (elapsed >= 240 s, both teams logged, >= 60 % of the expected count)."""
    if state.elapsed_s < MIN_ELAPSED_FOR_LOG:
        return False, "elapsed < 240 s"
    ph, pa = state.poss_n
    if ph <= 0 or pa <= 0:
        return False, f"possession log missing or one-sided ({ph}, {pa})"
    exp = 2.0 * consts["pace_per_40"] * state.elapsed_s / 2400.0
    if (ph + pa) < LOW_POSS_RATIO * exp:
        return False, f"possession log implausibly low ({ph + pa} < {LOW_POSS_RATIO:.0%} of expected {exp:.0f})"
    return True, None


def direct_row(state, prior: dict | None):
    import pandas as pd
    pr = prior or {"prior_total": 0.0, "prior_margin": 0.0, "prior_pace": 0.0}      # SCORE_ONLY never reads the prior columns; zeros only fill the frame
    return pd.DataFrame([{"rem_s": float(state.rem_reg_s), "elapsed_s": float(state.elapsed_s), "home": float(state.home), "away": float(state.away), "margin": float(state.margin),
                          "total": float(state.home + state.away), "poss_h": float(state.poss_n[0]), "poss_a": float(state.poss_n[1]), "tf_h": float(state.team_fouls[0]),
                          "tf_a": float(state.team_fouls[1]), "prior_total": float(pr["prior_total"]), "prior_margin": float(pr["prior_margin"]), "prior_pace": float(pr["prior_pace"])}])


def choose_variant(state, prior, consts):
    ok, why = possession_log_ok(state, consts)
    if prior is None:
        return "SCORE_ONLY", "no team-form prior" + ("" if ok else f"; {why}")
    if ok:
        return "FULL", None
    return "PRIOR_SCORE", why


# ------------------------------------------------------------------------------------------------------------------------------------ small helpers
def _seed(gid: str, tag: str) -> int:
    return int(hashlib.sha256(f"{gid}|{tag}".encode()).hexdigest()[:8], 16) % 2 ** 31


def _strikes(final_total, offsets=STRIKE_OFFSETS) -> list[float]:
    c = math.floor(float(np.median(final_total))) + 0.5
    return [c + d for d in offsets]


def _lines(final_margin) -> list[float]:
    c = -math.floor(float(np.median(final_margin))) - 0.5
    return [c + d for d in LINE_OFFSETS]


def _state_summary(st) -> dict:
    return {"period": st.period, "clock_s": st.clock_s, "home": st.home, "away": st.away, "elapsed_s": st.elapsed_s, "rem_reg_s": st.rem_reg_s,
            "team_fouls": list(st.team_fouls), "poss_n": list(st.poss_n), "poss_pts": list(st.poss_pts), "media_timeouts": st.media_timeouts, "stoppage": st.stoppage,
            "event_seq": st.event_seq, "possession": st.possession, "arrow": st.arrow}


def _tilt_to_dict(t) -> dict:
    d = dataclasses.asdict(t)
    return _j({k: (list(v) if isinstance(v, tuple) else v) for k, v in d.items()})


def _tilt_from_dict(d: dict):
    from sim import kernel as SK
    return SK.Tilt(pm_mult=tuple(d["pm_mult"]), tov_mult=tuple(d.get("tov_mult") or (1.0, 1.0)), ftp=(tuple(d["ftp"]) if d.get("ftp") else None), dur_scale=d["dur_scale"],
                   pace_sigma=d["pace_sigma"], eff_sigma=d["eff_sigma"], eff_common=d["eff_common"])


# ------------------------------------------------------------------------------------------------------------------------------------ the engine (pure compute)
class Engine:
    """Loads the frozen artifacts once and computes one checkpoint body. No I/O besides artifacts (and the prior's prep / db reads); no wall clock."""

    def __init__(self, *, prior_fn=None, db=None, prep_dir=None, direct=None, ts=None, split=None, sim_model=None, consts=None,
                 n_direct=S_DIRECT, n_sim=S_SIM, n_ts=S_TS):
        self.db, self.prep_dir, self.prior_fn = db, prep_dir, prior_fn
        self._direct, self._ts, self._split, self._sim_model, self._consts = direct, ts, split, sim_model, consts
        self.n_direct, self.n_sim, self.n_ts = n_direct, n_sim, n_ts
        self._prior_cache: dict = {}
        self._tilt_cache: dict = {}
        self.meta: dict = {}

    # ---- lazy artifacts
    def consts(self):
        if self._consts is None:
            from . import core
            self._consts = core.constants()
        return self._consts

    def direct(self):
        if self._direct is None:
            self._direct, self.meta["direct"] = load_direct()
        return self._direct

    def ts(self):
        if self._ts is None:
            self._ts, self.meta["timeout_state"] = load_timeout_state()
        return self._ts

    def split(self):
        if self._split is None:
            self._split, self.meta["halves_split"] = load_split()
        return self._split

    def sim_model(self):
        if self._sim_model is None:
            from sim import api as SA
            self._sim_model = SA.load_model()
            pj = pathlib.Path(SA.DEFAULT_PARAMS + ".json")
            self.meta["sim"] = {"params": pj.name, "params_sha256": _sha_file(pathlib.Path(SA.DEFAULT_PARAMS + ".npz")) if pathlib.Path(SA.DEFAULT_PARAMS + ".npz").exists() else None,
                                "dev_end": (json.loads(pj.read_text()).get("league") or {}).get("dev_end") if pj.exists() else None, "version": getattr(sys.modules.get("sim"), "VERSION", None)}
        return self._sim_model

    def prior(self, gid, home, away, date_et):
        key = (gid, home, away, date_et)
        if key not in self._prior_cache:
            try:
                if self.prior_fn is not None:
                    self._prior_cache[key] = (self.prior_fn(home, away, date_et), None)
                else:
                    self._prior_cache[key] = (form_prior(home, away, date_et, self.consts(), prep_dir=self.prep_dir, db=self.db), None)
            except Exception as e:      # noqa: BLE001
                self._prior_cache[key] = (None, f"{type(e).__name__}: {str(e)[:160]}")
        return self._prior_cache[key]

    def forget(self, gid: str) -> None:
        """Drop the per-game caches of a finished game (bounded memory: they were never evicted before the 2026-12-07 stall)."""
        for k in [k for k in self._prior_cache if k[0] == gid]:
            del self._prior_cache[k]
        self._tilt_cache.pop(gid, None)

    # ---- components
    def run_direct(self, st, prior, gid, tag):
        variant, why = choose_variant(st, prior, self.consts())
        models = self.direct()
        row = direct_row(st, prior)
        hr, ar, oh, oa = models[variant].sample(row, self.n_direct, _seed(gid, "direct|" + tag))
        arr = {"rem_home": hr.astype(np.int64), "rem_away": ar.astype(np.int64), "ot_home": oh.astype(np.int64), "ot_away": oa.astype(np.int64)}
        meta = {"variant": variant, "requested": "FULL", "fallback_reason": why, "n_paths": self.n_direct, "train_through": models[variant].meta.get("train_through"),
                "l2": models[variant].l2, "input_row_sha256": sha({k: float(v.iloc[0]) for k, v in row.items()}), "possession_log": {"home": st.poss_n[0], "away": st.poss_n[1]}}
        return arr, meta

    def tilt(self, gid, contract, row_tilt=None):
        if gid in self._tilt_cache:
            return self._tilt_cache[gid]
        from sim import api as SA
        if row_tilt is not None:
            t = _tilt_from_dict(row_tilt)
            self._tilt_cache[gid] = (t, {"source": "halftime row"})
            return self._tilt_cache[gid]
        if contract is None or contract.total_mu is None or contract.margin_mu is None:
            raise Unavailable("pregame contract incomplete (needs total_mu and margin_mu)", "NO_CONTRACT")
        mu_h, mu_a = (contract.total_mu + contract.margin_mu) / 2.0, (contract.total_mu - contract.margin_mu) / 2.0
        t, diag = SA.calibrate(self.sim_model(), mu_h, mu_a, contract.pace, n=2000)
        self._tilt_cache[gid] = (t, {"source": "calibrated to the pregame contract", "target": [mu_h, mu_a, contract.pace]})
        return self._tilt_cache[gid]

    def run_sim(self, st, contract, gid, tag, row_tilt=None):
        from sim import api as SA, kernel as SK
        t, tmeta = self.tilt(gid, contract, row_tilt)
        model = self.sim_model()
        start = SA.start_from_state(st.canon())
        seed = _seed(gid, "sim|" + tag)
        P = SA.run(model, start, t, seed, n=self.n_sim)
        arr = SA.ladder_inputs(P)
        meta = {"n_paths": int(P.n), "seed": seed, "tilt": _tilt_to_dict(t), "tilt_basis": tmeta, "start": {"period": start.period, "clock": start.clock, "home": start.home, "away": start.away},
                "contract": {"m_id": contract.m_id, "m_version": contract.m_version, "margin_mu": contract.margin_mu, "total_mu": contract.total_mu, "pace": contract.pace}}
        tip = SA.run(model, SK.Start(), t, _seed(gid, "sim|tip"), n=self.n_sim)         # pregame reference paths (period 1, full clock) for the half-by-half tip view
        return arr, meta, tip

    # ---- ladder + halves for one source
    def ladder_for(self, arr, st, strikes, lines, label, cp, method_id, version, basis, T):
        P = LD.paths_from_arrays(st.home, st.away, arr["rem_home"], arr["rem_away"], arr["ot_home"], arr["ot_away"], poss_per_path=arr.get("poss_per_path"),
                                 ppp=arr.get("ppp"), ft_points_mean=arr.get("ft_points_mean"))
        c_tt = math.floor(float((np.median(P["H"]) + np.median(P["A"])) / 2.0)) + 0.5
        tt = [c_tt + d for d in LINE_OFFSETS]
        lad = LD.ladder(P, st.elapsed_s, st.rem_reg_s, strikes, spread_lines=lines, team_total_strikes=tt)
        return ladder_block(lad, label, cp, method_id=method_id, receipt=basis, receipt_ns=T, method_version=version), P

    def make(self, cp: str, *, gid: str, home: str, away: str, date_et: str, st, info: dict, h1: tuple | None, contract, ht_row: dict | None, T: int, strikes_fn=None) -> dict:
        """The checkpoint body (without deadline fields). Components are isolated: a failing one is recorded as UNAVAILABLE with its reason, the others still run."""
        basis = info["receipt_basis"]
        comp, blocks, meta = {}, {}, {"constants_id": None}
        try:
            meta["constants_id"] = self.consts()["constants_id"]
        except Exception as e:      # noqa: BLE001
            comp["constants"] = f"UNAVAILABLE: {e}"
        prior, perr = self.prior(gid, home, away, date_et)
        meta["team_form_prior"] = ({k: prior[k] for k in ("prior_total", "prior_margin", "prior_pace", "n_prior_h", "n_prior_a", "source", "prep_last_date", "topup_games", "topup_error",
                                                          "latest_game_date")} if prior else {"status": "UNAVAILABLE", "reason": perr})
        pc = contract or PregameContract(m_id="NONE", m_version="none")
        try:
            snap = freeze(st, pc, T, constants_id=meta["constants_id"] or "")
            snap_sha = snap.sha256
        except PitViolation as e:
            raise RuntimeError(f"PIT violation: {e}") from None
        src = {}
        # ---- direct
        try:
            arr, dmeta = self.run_direct(st, prior, gid, cp)
            src["direct"] = (arr, "DIRECT_" + dmeta["variant"])
            meta["direct"] = {**(self.meta.get("direct") or {}), **dmeta}
            comp["direct"] = "OK" if dmeta["variant"] == "FULL" else f"DEGRADED: {dmeta['variant']} ({dmeta['fallback_reason']})"
        except Exception as e:      # noqa: BLE001
            comp["direct"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:200]}"
        # ---- simulator (+ tip reference paths)
        tip_paths = None
        try:
            row_tilt = ((ht_row or {}).get("models") or {}).get("sim", {}).get("tilt") if cp != "halftime" else None
            arr, smeta, tip_paths = self.run_sim(st, contract, gid, cp, row_tilt)
            src["sim"] = (arr, "SIM")
            meta["sim"] = {**(self.meta.get("sim") or {}), **smeta}
            comp["sim"] = "OK"
        except Exception as e:      # noqa: BLE001
            comp["sim"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:200]}"
        # ---- ladders (same strikes for every source: model-centred half-integers, or the caller's)
        if src:
            first = src.get("direct") or src.get("sim")
            a0 = first[0]
            final_tot = st.home + st.away + a0["rem_home"] + a0["rem_away"] + a0["ot_home"] + a0["ot_away"]
            final_mar = st.home - st.away + a0["rem_home"] - a0["rem_away"] + a0["ot_home"] - a0["ot_away"]
            strikes = sorted(set(_strikes(final_tot)) | set(strikes_fn(gid, cp, float(np.median(final_tot))) if strikes_fn else []))
            lines = _lines(final_mar)
            versions = {"direct": "ncaab-direct/1 frozen DEV<=%s" % ((meta.get("direct") or {}).get("train_through") or "?"),
                        "sim": "ncaab-possim/0.1.0 default tilt (contract)"}
            labels = {"direct": f"ldirect {(meta.get('direct') or {}).get('variant')} @ {cp} score {st.home}-{st.away}", "sim": f"possession simulator @ {cp} score {st.home}-{st.away}"}
            paths = {}
            ladders = {}
            for name, (arr, mid) in src.items():
                try:
                    ladders[name], paths[name] = self.ladder_for(arr, st, strikes, lines, labels[name], cp, mid, versions[name], basis, T)
                except Exception as e:      # noqa: BLE001
                    comp[f"ladder_{name}"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:200]}"
            blocks["ladders"] = ladders
            if ladders:
                prim = "direct" if "direct" in ladders else next(iter(ladders))
                blocks["ladder"], blocks["primary_source"] = ladders[prim], prim
            # ---- halves
            views, tip_views = {}, {}
            if h1 is not None:
                for name, (arr, _) in src.items():
                    try:
                        views[name] = HV.at_checkpoint(st.home, st.away, arr["rem_home"], arr["rem_away"], h1_home=h1[0], h1_away=h1[1])
                    except Exception as e:      # noqa: BLE001
                        comp[f"halves_{name}"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:160]}"
            else:
                comp["halves"] = "UNAVAILABLE: first-half score not in the observed plays"
            if tip_paths is not None:
                try:
                    tip_views["sim"] = HV.at_tip(tip_paths.home_reg, tip_paths.away_reg, self.split(), _seed(gid, "halves|tip"))
                except Exception as e:      # noqa: BLE001
                    comp["halves_tip"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:160]}"
            if views or tip_views:
                blocks["halves"] = HV.halves_block(views, checkpoint=cp if cp == "halftime" else "first_2h_media_timeout", receipt=basis, receipt_ns=T,
                                                   split_meta=(self.meta.get("halves_split") if tip_views else None), tip_views=tip_views or None,
                                                   sources={k: v[1] for k, v in src.items()})
        else:
            comp["ladder"] = "UNAVAILABLE: no source produced paths"
        # ---- state at the first 2H TV timeout: forecast at halftime, scored at the real timeout
        ts_ctx = None
        try:
            if cp == "halftime":
                ts_ctx, blk = self.ts_forecast_at_halftime(st, prior, gid, basis, T)
                blocks["timeout_state"] = blk
            else:
                if ht_row is None:
                    comp["timeout_state"] = "UNAVAILABLE: no halftime row (the halftime forecast was never made)"
                else:
                    blocks["timeout_state"] = self.ts_score_at_timeout(st, ht_row, gid, basis)
            comp.setdefault("timeout_state", "OK")
        except Exception as e:      # noqa: BLE001
            comp["timeout_state"] = f"UNAVAILABLE: {type(e).__name__}: {str(e)[:200]}"
        if ts_ctx:
            meta["timeout_state"] = {**(self.meta.get("timeout_state") or {}), **ts_ctx}
        elif cp != "halftime" and ht_row is not None:
            meta["timeout_state"] = ((ht_row.get("models") or {}).get("timeout_state"))
        meta["pregame_contract"] = ({"m_id": pc.m_id, "m_version": pc.m_version, "margin_mu": pc.margin_mu, "total_mu": pc.total_mu, "pace": pc.pace, "p_home": pc.p_home,
                                     "derived": (pc.provenance or {}).get("derived"), "market_conditioned": pc.market_conditioned} if contract else {"status": "UNAVAILABLE"})
        body = {"schema": SCHEMA, "game_id": gid, "checkpoint": cp, "home_id": home, "away_id": away, "date_et": date_et, "label": "EXPERIMENTAL",
                "labels": {"status": "EXPERIMENTAL", "receipt_basis": basis, "receipt_ns": T, "pit_basis": basis, "obs_sources": info["obs_sources"], "n_obs": info["n_obs"],
                           "note": "Research output, not a recommendation; no fill, price or edge claim. State rebuilt from observations received up to the trigger's receipt time; "
                                   + ("receipt times recorded by the live poller." if basis == "recorded" else "receipt times RECONSTRUCTED from event wall clocks, not recorded.")},
                "trigger": info["trigger"], "same_receipt_after_excluded": info["same_receipt_after_excluded"], "state": _state_summary(st), "first_half_score": list(h1) if h1 else None,
                "snapshot_sha256": snap_sha, "models": meta, "components": comp,
                "training_data": {"league": "ncaab-m", "season": "2026-27", "foreign_league_data": False, "source": "STRYKE-NCAAB plays/games (ESPN men's college PBP)",
                                  "direct": (meta.get("direct") or {}).get("train_through"), "timeout_state": (meta.get("timeout_state") or {}).get("train_through"),
                                  "halves_split": (self.meta.get("halves_split") or {}).get("train_through"), "sim_dev_end": (meta.get("sim") or {}).get("dev_end"),
                                  "constants": {"id": meta["constants_id"]}},
                **blocks}
        return body

    # ---- timeout-state forecast (halftime) and its scoring (real timeout)
    def _ts_features(self, st, prior):
        if prior is None:
            raise Unavailable("the timeout-state model needs the team-form prior", "NO_TEAM_FORM")
        return {"prior_total": float(prior["prior_total"]), "prior_margin": float(prior["prior_margin"]), "prior_pace": float(prior["prior_pace"]), "poss_h": float(st.poss_n[0]),
                "poss_a": float(st.poss_n[1]), "pts_h": float(st.home), "pts_a": float(st.away), "tf_h": float(st.team_fouls[0]), "tf_a": float(st.team_fouls[1])}

    def ts_forecast_at_halftime(self, st, prior, gid, basis, T):
        feats = self._ts_features(st, prior)
        seed = _seed(gid, "timeout_state")
        draws = self.ts().sample(feats, self.n_ts, seed)
        blk = timeout_state_block(draws, None, f"ncaab-timeout-state/2 @ halftime {st.home}-{st.away}", receipt=basis, receipt_ns=T, method_version="ncaab-timeout-state/2 frozen DEV",
                                  n_draws=self.n_ts)
        return {"features": feats, "seed": seed, "n_draws": self.n_ts, "forecast_receipt_ns": T, "model_options": (self.meta.get("timeout_state") or {}).get("options")}, blk

    def ts_score_at_timeout(self, st, ht_row: dict, gid, basis):
        ctx = (ht_row.get("models") or {}).get("timeout_state") or {}
        if not ctx.get("features"):
            raise Unavailable("the halftime row carries no timeout-state forecast", "NO_HT_FORECAST")
        draws = self.ts().sample(ctx["features"], int(ctx["n_draws"]), int(ctx["seed"]))
        ht_blk = ht_row.get("timeout_state") or {}
        reproduced = None
        try:
            mean0 = ht_blk["fields"]["home_points_since_half"]["mean"]
            reproduced = bool(abs(float(np.mean(draws["y_h"])) - mean0) < 1e-6)
        except Exception:      # noqa: BLE001
            pass
        ht_score = (ht_row.get("state") or {})
        observed = {"t": st.elapsed_s - 1200.0, "y_h": st.home - ht_score.get("home", st.home), "y_a": st.away - ht_score.get("away", st.away),
                    "f_h": st.team_fouls[0], "f_a": st.team_fouls[1]}
        blk = timeout_state_block(draws, observed, f"ncaab-timeout-state/2 forecast made at halftime, scored at the real timeout {st.home}-{st.away}", receipt=basis,
                                  receipt_ns=(ht_row.get("labels") or {}).get("receipt_ns"), method_version="ncaab-timeout-state/2 frozen DEV", n_draws=int(ctx["n_draws"]))
        blk["labels"]["forecast_published"] = bool((ht_row.get("deadline") or {}).get("published"))
        blk["labels"]["forecast_deadline_status"] = (ht_row.get("deadline") or {}).get("status")
        blk["labels"]["halftime_forecast_reproduced"] = reproduced
        blk["labels"]["observed_receipt_ns"] = int(st.receipt_ns)
        return blk


# ------------------------------------------------------------------------------------------------------------------------------------ pregame contract from the supervisor store
def contract_from_store(db_path, gid: str, tip: dt.datetime, db_for_form=None):
    """PregameContract of the game's published pre-tip forecast (M1 first, then M2..M8) read from the supervisor sqlite (read-only), completed from team form like the
    live adapters do (lcommon.derive). Returns None when the game has no pre-tip forecast."""
    from .adapter import contract_from_forecast
    from . import derive as DV
    bk = str(ROOT / "backend")
    if bk not in sys.path:
        sys.path.insert(0, bk)
    from ncaab_machine.registry import Forecast
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        pub = None
        for m in PREF_MODELS:
            pub = con.execute("SELECT * FROM forecasts WHERE gid=? AND model_id=? AND received_at<=? ORDER BY seq DESC LIMIT 1", [gid, m, tip.isoformat(timespec="seconds")]).fetchone()
            if pub is not None:
                break
        if pub is None:
            return None
        trg = con.execute("SELECT home, away, game_date_et FROM triggers WHERE gid=? LIMIT 1", [gid]).fetchone()
    finally:
        con.close()
    d = json.loads(gzip.decompress(pathlib.Path(pub["path"]).read_bytes()))
    cutoff = dt.datetime.fromisoformat(pub["cutoff"])
    d.pop("received_at", None)
    d.pop("cutoff", None)
    fc = Forecast(**d)
    k = contract_from_forecast(fc, SimpleNamespace(cutoff=cutoff, gid=gid), None)
    home, away, date_et = (trg["home"], trg["away"], trg["game_date_et"]) if trg else (None, None, None)
    if (k.margin_mu is None or k.total_mu is None or k.pace is None) and home:
        form = {}
        if db_for_form is not None and pathlib.Path(db_for_form).exists() and date_et:
            try:
                form = DV.team_form(db_for_form, date_et, [home, away])
            except Exception:      # noqa: BLE001
                form = {}
        DV.complete(k, form, home, away)
    return k


# ------------------------------------------------------------------------------------------------------------------------------------ the hook
class CheckpointHook:
    """Polls the tracked games' observations and writes a checkpoint row the first time each trigger is observed."""

    LIVE_WINDOW_H = 4.5

    def __init__(self, data_dir, provider, clock, *, engine: Engine | None = None, games_fn=None, contract_fn=None, strikes_fn=None, chain_path=None):
        self.dir = pathlib.Path(data_dir)
        self.provider, self.clock = provider, clock
        self.chain = Chain(chain_path or self.dir / "checkpoints" / "chain.jsonl")
        self.engine = engine or Engine(db=getattr(provider, "db", None))
        self.games_fn = games_fn or self._games_from_store
        self.contract_fn = contract_fn or self._contract_from_store
        self.strikes_fn = strikes_fn
        self.errors: dict = {}
        self.attempts: dict = {}
        self.done: set = set()
        self.pending: set = set()
        self._sig: dict = {}
        self._feeds: dict = {}          # gid -> [byte offset, observations]: incremental reading (provider.tail) while the game is tracked; dropped when it is done
        self._lock = threading.Lock()
        self.last_cycle_ts = 0.0

    def _observations(self, gid: str) -> list:
        tail = getattr(self.provider, "tail", None)
        if tail is not None:
            f = self._feeds.setdefault(gid, [0, []])
            got = tail(gid, f[0])
            if got is not None:
                f[0] = got[1]
                f[1].extend(got[0])
                return f[1]
        return self.provider.observations(gid, 0)

    def _forget(self, gid: str) -> None:
        self._feeds.pop(gid, None)
        self._sig.pop(gid, None)
        self.pending.discard(gid)
        self.attempts = {k: v for k, v in self.attempts.items() if not k.startswith(f"{gid}|")}
        self.engine.forget(gid)

    @classmethod
    def from_runner(cls, live, **kw):
        sup = live.sup
        return cls(sup.dir, sup.provider, live.clock, **kw)

    # ---- sources
    def _games_from_store(self, now):
        con = sqlite3.connect(f"file:{self.dir / 'supervisor.sqlite'}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("SELECT DISTINCT f.gid, f.tip, t.home, t.away, t.game_date_et FROM forecasts f LEFT JOIN triggers t ON t.gid = f.gid GROUP BY f.gid").fetchall()
        finally:
            con.close()
        out = []
        for r in rows:
            tip = dt.datetime.fromisoformat(r["tip"])
            if tip <= now <= tip + dt.timedelta(hours=self.LIVE_WINDOW_H) and r["home"]:
                out.append({"gid": r["gid"], "tip": tip, "home": str(r["home"]), "away": str(r["away"]), "date_et": r["game_date_et"] or ""})
        return out

    def _contract_from_store(self, g):
        return contract_from_store(self.dir / "supervisor.sqlite", g["gid"], g["tip"], getattr(self.provider, "db", None))

    # ---- one pass
    def cycle(self) -> dict:
        with self._lock:
            now = self.clock()
            now_ns = int(now.timestamp() * NS)
            out = {"games": 0, "written": [], "errors": {}}
            try:
                games = self.games_fn(now)
            except Exception as e:      # noqa: BLE001
                return {**out, "errors": {"games": f"{type(e).__name__}: {str(e)[:160]}"}}
            self.last_cycle_ts = time.time()
            self.done &= {g["gid"] for g in games}          # bounded: a finished game that left the 4.5 h window is forgotten (its chain rows stay)
            fin = getattr(self.provider, "is_final", None)
            for g in games:
                gid = g["gid"]
                if gid in self.done:
                    continue
                if fin is not None and gid not in self._feeds and fin(gid) and all(f"{gid}|{cp}" in self.chain.keys for cp in CHECKPOINTS):
                    self.done.add(gid)                       # finished and both checkpoints stored: never read again
                    continue
                out["games"] += 1
                try:
                    sig_fn = getattr(self.provider, "signature", None)
                    sig = sig_fn(gid) if sig_fn else None
                    if sig is not None and self._sig.get(gid) == sig and gid not in self.pending:
                        continue                                         # nothing new was received since the last pass and nothing is waiting for a retry
                    obs = [o for o in self._observations(gid) if o.received_ns <= now_ns]
                    trig = detect(obs)
                    for cp in CHECKPOINTS:
                        i = trig[cp]
                        if i is None or f"{gid}|{cp}" in self.chain.keys:
                            continue
                        row = self._write(g, cp, obs, i, now_ns)
                        if row is not None:
                            out["written"].append({"key": row["key"], "seq": row["seq"], "status": row["body"]["deadline"]["status"]})
                    waiting = any(trig[cp] is not None and f"{gid}|{cp}" not in self.chain.keys for cp in CHECKPOINTS)
                    (self.pending.add if waiting else self.pending.discard)(gid)
                    if all(f"{gid}|{cp}" in self.chain.keys for cp in CHECKPOINTS) or any((o.payload or {}).get("type") == "End Game" for o in obs):
                        self.done.add(gid)
                        self._forget(gid)
                    if sig is not None and not waiting and gid not in self.done:
                        self._sig[gid] = sig
                except Exception as e:      # noqa: BLE001
                    out["errors"][gid] = self.errors[gid] = f"{type(e).__name__}: {str(e)[:200]}"
            return out

    def _write(self, g, cp, obs, i, now_ns):
        gid = g["gid"]
        key = f"{gid}|{cp}"
        home, away = g["home"], g["away"]
        st, info = build_state(obs, i, gid, home, away)
        if cp == "halftime":
            st.clock_s = 0.0                                      # the End-of-half row can carry no clock; the half is over
        T = int(obs[i].received_ns)
        ht_row = None
        if cp != "halftime":
            r = next((x for x in self.chain.rows if x["key"] == f"{gid}|halftime"), None)
            ht_row = r["body"] if r else None
        h1 = first_half_score(obs, i)
        t0 = time.perf_counter()
        try:
            contract = self.contract_fn(g)
        except Exception as e:      # noqa: BLE001
            contract = None
            info = {**info, "contract_error": f"{type(e).__name__}: {str(e)[:160]}"}
        try:
            body = self.engine.make(cp, gid=gid, home=home, away=away, date_et=g.get("date_et") or "", st=st, info=info, h1=h1, contract=contract, ht_row=ht_row, T=T,
                                    strikes_fn=self.strikes_fn)
        except Exception as e:      # noqa: BLE001
            self.attempts[key] = self.attempts.get(key, 0) + 1
            self.errors[key] = f"{type(e).__name__}: {str(e)[:200]}"
            if int(self.clock().timestamp() * NS) <= T + int(DEADLINE_S * NS):
                return None                                          # retry next pass while the deadline is open
            body = {"schema": SCHEMA, "game_id": gid, "checkpoint": cp, "label": "EXPERIMENTAL", "labels": {"status": "EXPERIMENTAL", "receipt_basis": info["receipt_basis"], "receipt_ns": T},
                    "trigger": info["trigger"], "state": _state_summary(st), "components": {"all": f"ERROR: {type(e).__name__}: {str(e)[:200]}", "traceback": traceback.format_exc()[-600:]}}
        compute_s = time.perf_counter() - t0
        ready_ns = int(self.clock().timestamp() * NS)
        resume = resume_receipt(obs, i, ready_ns, halftime=(cp == "halftime"))
        deadline_ns = T + int(DEADLINE_S * NS)
        if resume is not None:
            deadline_ns = min(deadline_ns, resume)
        late = ready_ns > deadline_ns
        errored = "all" in body.get("components", {})
        reason = None
        if errored:
            reason = "ERROR"
        elif late:
            reason = "PLAY_RESUMED" if resume is not None and ready_ns > resume and resume <= T + int(DEADLINE_S * NS) else "LATE_COMPUTE"
        body["deadline"] = {"deadline_s": DEADLINE_S, "deadline_ns": deadline_ns, "play_resume_receipt_ns": resume, "first_receipt_ns": T, "ready_ns": ready_ns,
                            "latency_s": round((ready_ns - T) / NS, 3), "compute_s": round(compute_s, 3), "published": not (late or errored),
                            "status": "MISSED_OPPORTUNITY" if (late or errored) else "SERVED", "miss_reason": reason, "clock_basis": "host wall clock at row write"}
        if "contract_error" in info:
            body.setdefault("components", {})["contract"] = "UNAVAILABLE: " + info["contract_error"]
        row = self.chain.append(key, _j(body))
        self.attempts.pop(key, None)
        return row

    # ---- background loop
    def start_thread(self, every_s: float | None = None):
        every = float(every_s or os.environ.get("NCAAB_CHECKPOINT_EVERY_S", "3"))
        self._stop = threading.Event()

        def loop():
            while not self._stop.is_set():
                try:
                    r = self.cycle()
                    if r["written"] or r["errors"]:
                        print(json.dumps({"checkpoints": r}, default=str), flush=True)
                except Exception as e:      # noqa: BLE001
                    print("checkpoint hook error", repr(e), file=sys.stderr, flush=True)
                self._stop.wait(max(1.0, every))
        self.thread = threading.Thread(target=loop, name="ncaab-checkpoints", daemon=True)
        self.thread.start()
        return self.thread


def install(live, *, thread: bool | None = None, **kw):
    """Attach a CheckpointHook to a multi.LiveRunner (additive). NCAAB_CHECKPOINTS=0 disables. thread (default env NCAAB_CHECKPOINT_THREAD != 0): its own loop, so a long
    LiveRunner cycle never delays a checkpoint past its 90 s deadline; otherwise `live.cycle` is wrapped and the hook runs first in each cycle."""
    if os.environ.get("NCAAB_CHECKPOINTS", "1") == "0":
        return None
    hook = CheckpointHook.from_runner(live, **kw)
    live.checkpoint_hook = hook
    use_thread = (os.environ.get("NCAAB_CHECKPOINT_THREAD", "1") != "0") if thread is None else thread
    if use_thread:
        hook.start_thread()
    else:
        orig = live.cycle

        def cycle():
            r = hook.cycle()
            out = orig()
            out["checkpoints"] = r
            return out
        live.cycle = cycle
    return hook


# ------------------------------------------------------------------------------------------------------------------------------------ API side (read only)
_CACHE: dict = {}


def _load_chain(path: pathlib.Path):
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if _CACHE.get("key") != key:
        try:
            ch = Chain(path)
        except ValueError:                       # a row was being appended while we read: one retry
            time.sleep(0.3)
            ch = Chain(path)
        _CACHE.update(key=key, chain=ch, verify=ch.verify())
    return _CACHE["chain"], _CACHE["verify"]


def api_block(data_dir, gid: str, *, final: bool | None = None) -> dict:
    """The `checkpoints` block of GET /api/live/<gid>: both checkpoints with their full stored bodies (labels, receipt times, deadline status, ladders, halves, timeout_state,
    snapshot sha256, models, training data) plus the chain position and a verification of the whole chain. A checkpoint that has no row is PENDING (game not final) or
    NOT_OBSERVED (game final / no trigger was ever observed); nothing is imputed."""
    path = pathlib.Path(data_dir) / "checkpoints" / "chain.jsonl"
    out = {"schema": API_SCHEMA, "game_id": gid, "label": "EXPERIMENTAL", "chain": {"path": "checkpoints/chain.jsonl", "exists": path.exists()}}
    rows = {}
    if path.exists():
        ch, v = _load_chain(path)
        out["chain"].update({"ok": v["ok"], "n_rows": v["n"], "head": v.get("head")})
        rows = {r["key"]: r for r in ch.rows if r["body"].get("game_id") == gid}
    for cp in CHECKPOINTS:
        r = rows.get(f"{gid}|{cp}")
        if r is None:
            out[cp] = {"status": "NOT_OBSERVED" if final else "PENDING", "checkpoint": cp, "note": "no checkpoint row stored for this trigger (nothing is imputed)"}
        else:
            out[cp] = {**r["body"], "status": r["body"].get("deadline", {}).get("status"), "chain_row": {"key": r["key"], "seq": r["seq"], "prev": r["prev"], "hash": r["hash"]}}
    return out


# ------------------------------------------------------------------------------------------------------------------------------------ CLI (owner / host checks; read-only)
def selftest() -> dict:
    """Load every artifact the hook needs and report. No game, no write."""
    out = {}
    e = Engine()
    for name, fn in (("constants", e.consts), ("direct", e.direct), ("timeout_state", e.ts), ("halves_split", e.split), ("sim_params", e.sim_model)):
        try:
            fn()
            out[name] = "OK"
        except Exception as ex:      # noqa: BLE001
            out[name] = f"FAIL: {type(ex).__name__}: {str(ex)[:160]}"
    try:
        import pandas as pd
        d = _prep_dir()
        g = pd.read_parquet(d / "games.parquet", columns=["date"])
        out["team_form_prep"] = {"dir": str(d), "last_game_date": str(g["date"].astype(str).str[:10].max()), "n_games": int(len(g))}
    except Exception as ex:      # noqa: BLE001
        out["team_form_prep"] = f"FAIL: {type(ex).__name__}: {str(ex)[:160]}"
    out["artifacts"] = {k: v for k, v in e.meta.items()}
    out["ok"] = all(v == "OK" for k, v in out.items() if k in ("constants", "direct", "timeout_state", "halves_split", "sim_params")) and isinstance(out["team_form_prep"], dict)
    return out


def show(data_dir, gid: str | None = None) -> dict:
    """Chain verification + one line per stored row (status, latency, direct variant, components)."""
    path = pathlib.Path(data_dir) / "checkpoints" / "chain.jsonl"
    if not path.exists():
        return {"chain": "absent", "path": str(path)}
    ch = Chain(path)
    rows = [{"key": r["key"], "seq": r["seq"], "status": r["body"].get("deadline", {}).get("status"), "receipt": r["body"].get("labels", {}).get("receipt_basis"),
             "latency_s": r["body"].get("deadline", {}).get("latency_s"), "miss_reason": r["body"].get("deadline", {}).get("miss_reason"),
             "direct": (r["body"].get("models", {}).get("direct") or {}).get("variant"), "components": r["body"].get("components")}
            for r in ch.rows if gid is None or r["body"].get("game_id") == gid]
    return {"chain": ch.verify(), "path": str(path), "rows": rows}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m lcommon.live_checkpoints", description="live checkpoint hook: artifact self-test and chain inspection (read-only)")
    ap.add_argument("cmd", choices=["selftest", "show"])
    ap.add_argument("--data", default=os.environ.get("NCAAB_MACHINE_DATA"), help="runtime data dir (show)")
    ap.add_argument("--gid")
    a = ap.parse_args(argv)
    if a.cmd == "selftest":
        r = selftest()
        print(json.dumps(r, indent=1, default=str))
        return 0 if r["ok"] else 1
    r = show(a.data, a.gid)
    print(json.dumps(r, indent=1, default=str))
    return 0 if (isinstance(r.get("chain"), dict) and r["chain"].get("ok")) or r.get("chain") == "absent" else 1


if __name__ == "__main__":
    raise SystemExit(main())
