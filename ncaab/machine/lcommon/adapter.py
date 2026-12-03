"""Registry LiveAdapter wrapper (ncaab_machine.registry): drives a LiveMethod from supervisor Observations.

`start(inputs, pregame)` builds the contract from the paired model's last pre-tip Forecast; `update(state, obs)` feeds the observation to the
PBP state builder and, at a decision trigger (tip, official TV timeout, halftime) -- or on a final observation -- freezes a snapshot at the
observation's receipt time, runs the method under the media-timeout deadline, and returns a LiveForecast stamped with obs.received_ns.
A forecast that misses the compute deadline is dropped (state.late += 1) rather than published after play resumed.
Observation payload keys used (extra keys optional): type, text, team_id, athlete_id_1, seq, scoring, score_value. Without athlete ids per-player
foul / on-court state is unavailable and flagged; team fouls, score, clock, timeouts and the possession log still work.
"""
from __future__ import annotations
import datetime as dt
import sys, pathlib
from dataclasses import dataclass, field

_ROOT = str(pathlib.Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from .events import Builder, receipt_of
from .interface import PregameContract, METHODS, sha, Unavailable
from .snapshot import freeze, PitViolation
from .deadline import Budget, COMPUTE_DEADLINE_S
from . import core, playertable as PT


@dataclass
class AState:
    builder: Builder
    contract: PregameContract
    avail: tuple = ()
    market: list = field(default_factory=list)
    n_seen: int = 0
    late: int = 0
    pit_refused: int = 0
    published: int = 0
    last_media: int = 0
    halftime_done: bool = False
    tip_done: bool = False
    player_table: dict = field(default_factory=dict)


def contract_from_forecast(pre, inputs, engine=None) -> PregameContract:
    mg, tt = pre.margin or {}, pre.total or {}
    pace = None
    doc = pre.document or {}
    try:
        pace = doc["provenance"]["pace_estimate"]["target_team_possessions_per_regulation"]
    except Exception:       # noqa: BLE001
        pass
    return PregameContract(m_id=pre.model_id, m_version=pre.model_version, margin_mu=mg.get("mean"), total_mu=tt.get("mean"), margin_sd=mg.get("sd"),
                           total_sd=tt.get("sd"), p_home=pre.p_home, pace=pace, cutoff_ns=int(inputs.cutoff.timestamp() * 1e9),
                           fingerprint=sha({"v": pre.model_version, "p": pre.provenance.get("config_fingerprint") if pre.provenance else None, "g": inputs.gid}),
                           market_conditioned=False, engine=engine, provenance={"pace_basis": "pregame document" if pace else "league default"})


class WrappedAdapter:
    """Generic registry adapter around one LiveMethod class."""
    needs_kinds = ("score_state", "timeout", "foul", "sub", "market", "final")
    status = "experimental"

    def __init__(self, live_id: str, pairs_with: tuple, method_factory, needs_engine: bool = False, version: str = "0.1.0"):
        self.live_id, self.pairs_with, self.factory, self.needs_engine, self.version = live_id, tuple(pairs_with), method_factory, needs_engine, version

    # ---- registry protocol
    def start(self, inputs, pregame) -> AState:
        engine = None
        if self.needs_engine:
            engine = _m1_engine(inputs, pregame)
        k = contract_from_forecast(pregame, inputs, engine)
        table = {}
        db = getattr(inputs.provider, "db", None)
        if db is not None and pathlib.Path(db).exists() and inputs.date_et:
            try:
                table = PT.build(db, inputs.date_et, [inputs.home, inputs.away])
            except Exception:           # noqa: BLE001
                table = {}
        k.provenance["player_g40"] = table
        items = tuple(PT.items_from_signals((inputs.availability or {}).get("players", []), table, int(inputs.cutoff.timestamp() * 1e9)))
        return AState(Builder(inputs.gid, inputs.home, inputs.away), k, items, player_table=table)

    def update(self, state: AState, obs):
        from .registry_shim import LiveForecastOut
        p = obs.payload or {}
        row = {"seq": p.get("seq", state.n_seen), "period": obs.period, "clock_seconds": obs.clock_s, "type_text": p.get("type") or "",
               "text": p.get("text"), "team_id": p.get("team_id"), "athlete_id_1": p.get("athlete_id_1"), "scoring": p.get("scoring"),
               "score_value": p.get("score_value"), "home_score": obs.home_score, "away_score": obs.away_score, "receipt_ns": obs.received_ns}
        if row["scoring"] is None:
            prev = state.builder.s
            row["scoring"] = (obs.home_score + obs.away_score) > (prev.home + prev.away)
            row["score_value"] = (obs.home_score + obs.away_score) - (prev.home + prev.away) if row["scoring"] else 0
        state.builder.feed(row)
        state.n_seen += 1
        st = state.builder.snapshot()
        trig = None
        if not state.tip_done:
            state.tip_done, trig = True, "TIP"
        if row["type_text"] == "OfficialTVTimeOut":
            trig = "MEDIA_TIMEOUT"
        elif row["type_text"] == "End Period" and obs.period == 1 and not state.halftime_done:
            state.halftime_done, trig = True, "HALFTIME"
        elif obs.kind == "final":
            trig = "FINAL"
        if trig is None:
            return state, None
        try:
            snap = freeze(st, state.contract, obs.received_ns, avail=state.avail, market=tuple(state.market), constants_id=_cid())
        except PitViolation:                  # an input from the future relative to this observation: refuse, never publish
            state.pit_refused += 1
            return state, None
        bud = Budget(trigger=trig if trig != "FINAL" else "TIP")
        out = self.factory().forecast(snap, bud)
        if out.status == "UNAVAILABLE" or out.p_home is None:
            return state, None
        if not out.deadline.get("on_time", True):
            state.late += 1
            return state, None
        state.published += 1
        return state, LiveForecastOut(self.live_id, state.contract.m_id, st.game_id, obs.received_ns, out, snap.sha256, trig)


def _cid() -> str:
    try:
        return core.constants()["constants_id"]
    except Unavailable:
        return ""


def _m1_engine(inputs, pregame):
    """Rebuild the M1 kernel inputs (table, clock calibration) exactly as the supervisor's M1 run did: release refit from the store as of the cutoff."""
    from .providers import _backend, M1Engine
    _backend()
    from ncaab_machine import releases as RL, supervisor as SUP, estimation as EST, pace as PACE, rules as RU
    rid = pregame.model_version
    if not str(rid).startswith("ncaab-machine-mcs1/"):
        raise Unavailable(f"L1 needs the M1 kernel inputs; model version {rid!r} names no release", "NO_M1_ENGINE")
    spec = RL.load(rid)
    db = getattr(inputs.provider, "db", None)
    before = min(inputs.date_et, inputs.cutoff.astimezone(dt.timezone.utc).date().isoformat()) if inputs.date_et else inputs.cutoff.date().isoformat()
    key = (rid, str(db), before)
    if key not in SUP._FIT_CACHE:
        SUP._FIT_CACHE.clear()
        SUP._FIT_CACHE[key] = RL.fit_from_store(spec, db, before, cache=None)
    cs = SUP._FIT_CACHE[key][0]
    rules = RU.active_rules()
    table = EST.game_table(cs, inputs.home, inputs.away, rules.max_possession_s(), neutral=inputs.neutral)
    pe = EST.expected_pace(cs, inputs.home, inputs.away)
    s = spec["settings"]
    cal = PACE.calibrate(table, rules, pe["target_team_possessions_per_regulation"], PACE.pilot_seed(inputs.gid, inputs.cutoff.isoformat()), s["block_size"])
    return M1Engine(table, rules, float(cal["dur_scale"]), float(cal["pace_sigma"]), int(s["block_size"]), cs.fingerprint, float(rules.max_possession_s()))
