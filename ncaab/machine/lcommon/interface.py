"""Common interface of the NCAAB live methods (L1-L8), the pregame contract they consume, and the registries.

ncaab_machine/registry.py (smv1-ncaab-supervisor) did not exist when this was written; this is the minimal definition: METHODS maps
'L1'..'L8' -> a LiveMethod class; PROVIDERS maps 'M1'.. -> a provider callable (see providers.py). A method never reaches outside
its FrozenSnapshot: that is what makes a decision replayable and point-in-time.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib, json, math, time
from . import LABEL, VERSION

STATUS_OK, STATUS_DEGRADED, STATUS_UNAVAILABLE = "OK", "DEGRADED", "UNAVAILABLE"


class Unavailable(Exception):
    """A method cannot serve this snapshot. Never replaced by a placeholder probability."""
    def __init__(self, reason: str, kind: str = "MISSING_INPUT"):
        super().__init__(reason)
        self.reason, self.kind = reason, kind


@dataclass
class PregameContract:
    """What an M model supplies (regulation home margin / total in points, both INCLUDING nothing beyond the M's own definition).

    margin_mu / total_mu are required by every method except L1 (which can run from `engine` alone) and L8-state-only.
    `engine` carries the opaque M1 kernel inputs (ParamTable, rules, calibration) for L1; it is never hashed, `fingerprint` is."""
    m_id: str
    m_version: str
    margin_mu: float | None = None
    total_mu: float | None = None
    margin_sd: float | None = None
    total_sd: float | None = None
    p_home: float | None = None
    pace: float | None = None                 # possessions per team per 40 minutes
    cutoff_ns: int = 0                         # information cutoff of the pregame forecast
    fingerprint: str = ""
    market_conditioned: bool = False
    engine: object = None
    provenance: dict = field(default_factory=dict)

    @property
    def provides(self) -> set:
        return {k for k in ("margin_mu", "total_mu", "margin_sd", "total_sd", "p_home", "pace") if getattr(self, k) is not None} | ({"engine"} if self.engine is not None else set())

    def canon(self) -> dict:
        return {k: getattr(self, k) for k in ("m_id", "m_version", "margin_mu", "total_mu", "margin_sd", "total_sd", "p_home", "pace",
                                              "cutoff_ns", "fingerprint", "market_conditioned")}


@dataclass
class MarketObs:
    """One timestamped market quote: P(home win) implied by the contract mid (or the executable side), receipt-stamped."""
    receipt_ns: int
    p_home: float
    venue: str = "kalshi"
    contract: str = ""
    spread: float | None = None               # bid-ask width in probability units (0.01 = 1c)


@dataclass
class AvailItem:
    team_id: str
    athlete_id: str
    status: str                                # OUT | DOUBTFUL | QUESTIONABLE | PROBABLE | AVAILABLE
    p_out: float                               # probability the player does not play (1.0 for OUT)
    value_pts40: float = 0.0                   # points per 40 min above replacement (PROVISIONAL, see avail.py)
    min_share: float = 0.0                     # share of team minutes (0..1)
    receipt_ns: int = 0
    source: str = ""


@dataclass
class FrozenSnapshot:
    """Every input a decision uses, frozen at decision time and hashed. Methods read nothing else."""
    state: object                              # LiveState
    contract: PregameContract
    decision_ns: int
    avail: tuple = ()                          # AvailItem...
    market: tuple = ()                         # MarketObs...
    constants_id: str = ""
    sha256: str = ""

    def body(self) -> dict:
        return {"state": self.state.canon(), "contract": self.contract.canon(), "decision_ns": self.decision_ns,
                "avail": [vars(a) for a in sorted(self.avail, key=lambda a: (a.team_id, a.athlete_id))],
                "market": [vars(m) for m in sorted(self.market, key=lambda m: m.receipt_ns)], "constants_id": self.constants_id}


@dataclass
class LiveForecast:
    method: str
    version: str
    status: str
    label: str = LABEL
    p_home: float | None = None
    margin_mean: float | None = None           # final regulation-or-OT home margin (points), expected
    margin_sd: float | None = None
    total_mean: float | None = None
    total_sd: float | None = None
    p_ot: float | None = None
    mc_se: float | None = None                 # Monte Carlo standard error of p_home (None for analytic / DP)
    flags: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    error: dict | None = None
    snapshot_sha256: str = ""
    runtime_s: float = 0.0
    deadline: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(vars(self))


class LiveMethod:
    id = "L?"
    version = "0.1.0"
    name = ""
    requires: tuple = ()                       # contract keys that must be provided
    needs_engine = False
    uses_market = False

    def check(self, snap: FrozenSnapshot):
        missing = [k for k in self.requires if k not in snap.contract.provides]
        if self.needs_engine and snap.contract.engine is None:
            missing.append("engine")
        if missing:
            raise Unavailable(f"{self.id} needs {missing}; the {snap.contract.m_id} contract provides {sorted(snap.contract.provides)}", "UNSUPPORTED_PAIRING")

    def _forecast(self, snap: FrozenSnapshot, budget) -> LiveForecast:      # pragma: no cover - abstract
        raise NotImplementedError

    def forecast(self, snap: FrozenSnapshot, budget=None) -> LiveForecast:
        from .deadline import Budget
        budget = budget or Budget()
        t0 = time.perf_counter()
        try:
            self.check(snap)
            st = snap.state
            if st.is_final:
                out = LiveForecast(self.id, self.version, STATUS_OK, p_home=1.0 if st.margin > 0 else 0.0, flags=["TERMINAL"],
                                   margin_mean=float(st.margin), total_mean=float(st.home + st.away))
            else:
                out = self._forecast(snap, budget)
        except Unavailable as e:
            out = LiveForecast(self.id, self.version, STATUS_UNAVAILABLE, error={"kind": e.kind, "reason": e.reason})
        out.snapshot_sha256 = snap.sha256
        out.extra.setdefault("training_data", training_data(self.id, getattr(self, "variant", None)))
        out.runtime_s = time.perf_counter() - t0
        out.deadline = budget.report(out.runtime_s)
        if out.status != STATUS_UNAVAILABLE and out.p_home is not None and not (math.isfinite(out.p_home) and 0.0 <= out.p_home <= 1.0):
            out.status, out.error = STATUS_UNAVAILABLE, {"kind": "INVALID_OUTPUT", "reason": f"p_home={out.p_home}"}
        return out


METHODS: dict = {}
PROVIDERS: dict = {}


def register_method(cls):
    METHODS[cls.id] = cls
    return cls


def register_provider(m_id: str, fn, *, label: str = ""):
    """fn(game: dict, as_of: str) -> PregameContract. `game` = {game_id, home, away, date_et, tip_utc, neutral}."""
    PROVIDERS[m_id] = {"fn": fn, "label": label}


def sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def training_data(method_id: str, variant: str | None = None) -> dict:
    """Provenance of what the method's parameters were trained on: NCAAB (ESPN men's college) 2026-27 play-by-play only. See docs/NCAAB_VS_NBA.md."""
    import json, pathlib
    base = {"league": "ncaab-m", "season": "2026-27", "source": "STRYKE-NCAAB plays/games/player_game (ESPN men's college PBP)", "foreign_league_data": False}
    try:
        from .core import constants
        c = constants()
        base["constants"] = {"train_through": c["fit_games_through"], "id": c["constants_id"], "n_games": c["n_games"], "n_possessions": c["n_possessions_pbp"]}
    except Exception:          # noqa: BLE001
        base["constants"] = None
    root = pathlib.Path(__file__).resolve().parents[1]
    extra = {"L6": ("l6/artifacts/l6_beta.json", "fit_games_through"), "L8": ("l8/artifacts/l8_models.json", "fit_games_through")}.get(method_id)
    if extra and (root / extra[0]).exists():
        j = json.loads((root / extra[0]).read_text())
        base["method_fit"] = {"artifact": extra[0], "train_through": j.get(extra[1])}
        if method_id == "L8" and j.get("overlay"):
            base["method_fit"]["overlay_through"] = j["overlay_games"][1]
    elif method_id in ("L6", "L8"):
        base["method_fit"] = None
    return base
