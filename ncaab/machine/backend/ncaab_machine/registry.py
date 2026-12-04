"""MACHINE-NCAAB model registry M1..M8 and live-update adapters L1..L8 — the COMMON INTERFACE (v1, 2026-12-03).

Mirrors the NBA V1 design (docs/v1/spec/MACHINE_V1_Reconciled.md §5-§11, branch machine-stryke-v1-impl): eight prediction
models and eight live capabilities are separate registries; "numbering does not establish a valid pairing" — a pairing
(M_i x L_j) exists only when the live adapter DECLARES it (`pairs_with`) and the registry's pairing table accepts it
(`DEFAULT_PAIRINGS`, extended by `registry.allow_pairing`). Every forecast carries the model id/version, the pairing, the
cutoff, the receipt time and the provenance, and is stored by the supervisor (`multi.py`) per (gid, model) or (gid, pairing).

How a model / adapter author plugs in (no edits to supervisor/shadow/evaluation/api needed):
  1. Put the code under  ncaab/machine/m<N>/  (or l<N>/)  with a file  register.py  defining
         def register(reg: Registry) -> None:  reg.add_model(MyModel())      # or reg.add_live(MyAdapter())
     `registry.discover()` loads every  ncaab/machine/{m1..m8,l1..l8}/register.py  by path (module name `ncaab_ext_<dir>`;
     a failing import is recorded in `registry.load_errors`, never fatal). `ncaab/machine/backend` is on sys.path, so
     `from ncaab_machine import estimation, registry, ...` works.
  2. Implement PregameModel (below). Rules the supervisor enforces, same for every model:
       - PIT: `predict` may use ONLY what is known at `inputs.cutoff` (cutoff = min(now, tip)); training data must satisfy
         train_through < min(game ET date, cutoff ET date). Raise `NotEligible(reason)` when it cannot (the trigger waits);
         raise `Unavailable(reason)` when required inputs are missing (e.g. no player data) — recorded, never imputed.
       - 2026-27 college data only for fitting (owner rule); earlier seasons validate infrastructure, never train.
       - Deterministic given (inputs, seed): the supervisor passes `inputs.seed` (hash of gid, model id, cutoff).
       - Heavy work one model at a time (the supervisor runs models sequentially); keep RAM modest (cap DuckDB/torch memory).
  3. Implement LiveAdapter: `start` once at tip with the model's last pre-tip Forecast, then `update` on each Observation,
     returning a LiveForecast stamped with the observation's RECEIPT time. A live adapter may only use observations with
     `received_ns <= obs.received_ns` (it receives them in order and must not look ahead).
Research only. Nothing here submits an order or touches a live service.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import importlib.util
import sys
import traceback
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

INTERFACE_VERSION = "1.0"
MODEL_IDS = tuple(f"M{i}" for i in range(1, 9))
LIVE_IDS = tuple(f"L{i}" for i in range(1, 9))
MACHINE_ROOT = Path(__file__).resolve().parents[2]          # ncaab/machine
CLASSIFICATIONS = ("experimental", "retrospective_research")   # no college readiness gate yet: never "original_forecast"
# Pairing table: all 64 M x L cells are candidates; numbering alone proves nothing (NBA V1 §11), so a cell is ACTIVE only when the adapter declares it,
# and the matrix harness (matrix_run.py) can run every cell, declared or not, to measure it. A pairing is stored/evaluated only when its adapter also lists the model in `pairs_with`.
DEFAULT_PAIRINGS = {(m, l) for m in MODEL_IDS for l in LIVE_IDS}   # all 64 cells are candidates (owner 2026-12-03); an adapter still declares `pairs_with`


class NotEligible(Exception):
    """The model cannot run PIT-safely yet (e.g. training data not through yesterday); the trigger waits and retries."""


class Unavailable(Exception):
    """Required inputs do not exist for this game (not modelled / no data). Recorded; nothing is imputed."""


# --------------------------------------------------------------------------- data carried across the interface
@dataclasses.dataclass(frozen=True)
class GameInputs:
    gid: str
    home: str                    # ESPN team_id string (STRYKE-NCAAB spine)
    away: str
    tip: dt.datetime             # UTC
    date_et: str
    neutral: bool
    cutoff: dt.datetime          # prediction cutoff = min(now, tip); the ONLY horizon for inputs
    now: dt.datetime
    seed: int
    availability_fp: str = ""    # fingerprint of availability known at cutoff (receipt-time filtered)
    availability: dict = dataclasses.field(default_factory=dict)    # {"players":[{team,player,status,confirmation}], "n_signals":int}
    market: dict | None = None   # latest market snapshots KNOWN at cutoff: {"sportsbook":{...}|None,"kalshi":{...}|None}; MODELS MUST NOT
                                 # use it as an input unless they declare uses_market=True (market-free models are the default)
    n_sims: int = 10_000
    provider: Any = None         # InputsProvider (read-only STRYKE-NCAAB access); use for history, rosters, box scores


@dataclasses.dataclass
class Forecast:
    """One pregame forecast. Distribution blocks use the ncaab-machine-results/0.1 shape where the model has them."""
    model_id: str                # "M1".."M8"
    model_version: str           # e.g. "ncaab-machine-mcs1/1.0.0"
    p_home: float
    margin: dict | None = None   # {"mean","sd","q05",...,"q95"}  home minus away; None if the model has no margin output
    total: dict | None = None    # same for total points
    p_ot: float | None = None
    extras: dict = dataclasses.field(default_factory=dict)   # model-specific (kept verbatim, JSON-serialisable)
    uncertainty: dict = dataclasses.field(default_factory=dict)  # separated sources, never folded into p_home silently
    provenance: dict = dataclasses.field(default_factory=dict)   # coefficient/train_through, config fingerprint, data versions
    not_modelled: list[str] = dataclasses.field(default_factory=list)
    document: dict | None = None  # optional full results document (e.g. M1's ncaab-machine-results/0.1) stored gzip as-is


@dataclasses.dataclass(frozen=True)
class Observation:
    """One live game-state observation, stamped with when WE received it (the only clock a live adapter may use)."""
    gid: str
    received_ns: int
    period: int | None           # 1, 2, 3 = OT1 ...
    clock_s: float | None        # seconds left in the period
    home_score: int
    away_score: int
    source_event_ns: int | None = None
    kind: str = "score_state"    # score_state | timeout | foul | sub | injury | market | final
    payload: dict = dataclasses.field(default_factory=dict)      # raw play fields, lineup, market mid (Kalshi), etc.


@dataclasses.dataclass
class LiveForecast:
    live_id: str                 # "L1".."L8"
    model_id: str                # the pairing's pregame model
    gid: str
    received_ns: int             # receipt time of the observation this forecast is computed from
    computed_ns: int
    p_home: float
    margin: dict | None = None
    total: dict | None = None
    uncertainty: dict = dataclasses.field(default_factory=dict)
    provenance: dict = dataclasses.field(default_factory=dict)
    extras: dict = dataclasses.field(default_factory=dict)


# --------------------------------------------------------------------------- the two protocols
@runtime_checkable
class PregameModel(Protocol):
    model_id: str                         # "M1".."M8"
    version: str                          # immutable label; a change is a new version
    reads_availability: bool              # True -> an availability change triggers a rerun of THIS model
    uses_market: bool                     # True -> may read inputs.market (then it is market-informed, evaluated as such)
    status: str                           # "operational" | "development" | "proposed"  (declared, shown on the public page)

    def predict(self, inputs: GameInputs) -> Forecast:
        """PIT-safe pregame forecast. May raise NotEligible / Unavailable."""


@runtime_checkable
class LiveAdapter(Protocol):
    live_id: str                          # "L1".."L8"
    version: str
    pairs_with: tuple[str, ...]           # model ids this adapter is DECLARED compatible with
    status: str
    needs_kinds: tuple[str, ...]          # observation kinds it consumes, e.g. ("score_state","timeout")

    def start(self, inputs: GameInputs, pregame: Forecast) -> Any:
        """Create the per-game state from the last pre-tip forecast of the paired model."""

    def update(self, state: Any, obs: Observation) -> tuple[Any, LiveForecast | None]:
        """Consume ONE observation (in receipt order); return (new_state, forecast or None when nothing to publish)."""


# --------------------------------------------------------------------------- registry
class Registry:
    def __init__(self):
        self.models: dict[str, PregameModel] = {}
        self.live: dict[str, LiveAdapter] = {}
        self.pairings: set[tuple[str, str]] = set(DEFAULT_PAIRINGS)
        self.load_errors: dict[str, str] = {}

    def add_model(self, m: PregameModel) -> None:
        if not isinstance(m, PregameModel):
            raise TypeError(f"{m!r} does not implement PregameModel")
        if m.model_id not in MODEL_IDS:
            raise ValueError(f"model_id must be one of {MODEL_IDS}, got {m.model_id!r}")
        self.models[m.model_id] = m

    def add_live(self, a: LiveAdapter) -> None:
        if not isinstance(a, LiveAdapter):
            raise TypeError(f"{a!r} does not implement LiveAdapter")
        if a.live_id not in LIVE_IDS:
            raise ValueError(f"live_id must be one of {LIVE_IDS}, got {a.live_id!r}")
        self.live[a.live_id] = a

    def allow_pairing(self, model_id: str, live_id: str) -> None:
        self.pairings.add((model_id, live_id))

    def active_pairings(self) -> list[tuple[str, str]]:
        """Pairings with both parts registered, in the pairing table, AND declared by the adapter."""
        return sorted((m, l) for (m, l) in self.pairings if m in self.models and l in self.live and m in self.live[l].pairs_with)

    def describe(self) -> dict:
        return {"interface": INTERFACE_VERSION,
                "models": {k: {"version": v.version, "status": v.status, "reads_availability": v.reads_availability, "uses_market": v.uses_market}
                           for k, v in sorted(self.models.items())},
                "live": {k: {"version": v.version, "status": v.status, "pairs_with": list(v.pairs_with)} for k, v in sorted(self.live.items())},
                "pairings": [f"{m}x{l}" for m, l in self.active_pairings()],
                "declared_not_active": sorted(f"{m}x{l}" for (m, l) in self.pairings if (m, l) not in set(self.active_pairings())),
                "missing_models": [m for m in MODEL_IDS if m not in self.models], "missing_live": [l for l in LIVE_IDS if l not in self.live],
                "load_errors": self.load_errors}

    def discover(self, root: Path | None = None) -> "Registry":
        """Load ncaab/machine/{m1..m8,l1..l8}/register.py (path import; failures are recorded, never fatal)."""
        root = Path(root or MACHINE_ROOT)
        bk = str(Path(__file__).resolve().parents[1])
        for q in (bk, str(root)):                                 # backend (ncaab_machine) and ncaab/machine (lcommon, availability, m*/, l*/)
            if q not in sys.path:
                sys.path.insert(0, q)
        for name in [f"m{i}" for i in range(1, 9)] + [f"l{i}" for i in range(1, 9)]:
            f = root / name / "register.py"
            if not f.exists():
                continue
            try:
                spec = importlib.util.spec_from_file_location(f"ncaab_ext_{name}.register", f, submodule_search_locations=None)
                mod = importlib.util.module_from_spec(spec)
                pkg = importlib.util.spec_from_file_location(f"ncaab_ext_{name}", root / name / "__init__.py", submodule_search_locations=[str(root / name)]) \
                    if (root / name / "__init__.py").exists() else None
                if pkg is not None and f"ncaab_ext_{name}" not in sys.modules:
                    pm = importlib.util.module_from_spec(pkg)
                    sys.modules[f"ncaab_ext_{name}"] = pm
                    pkg.loader.exec_module(pm)
                sys.modules[spec.name] = mod
                spec.loader.exec_module(mod)
                mod.register(self)
            except Exception:  # noqa: BLE001
                self.load_errors[name] = traceback.format_exc()[-600:]
        return self


_REG: Registry | None = None


def get(rediscover: bool = False) -> Registry:
    """Process-wide registry: built-in M1 (m1_adapter.py) + whatever discover() finds."""
    global _REG
    if _REG is None or rediscover:
        r = Registry()
        try:
            from .m1_adapter import M1Model
            r.add_model(M1Model())
        except Exception:  # noqa: BLE001
            r.load_errors["m1_builtin"] = traceback.format_exc()[-600:]
        _REG = r.discover()
    return _REG
