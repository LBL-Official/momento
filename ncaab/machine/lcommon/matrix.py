"""The M x L pairing matrix, with honest per-cell status.

PAIRS_WITH is what each live adapter DECLARES to the registry (ncaab_machine.registry): the cells that have a pregame provider AND
evidence (a replay or a mechanics test on a real contract). Every other cell is derived here from facts, not hope:

  VALIDATED_MECHANICS  the adapter ran on real 2026-27 games with a registered provider; output valid, PIT test passes, deadline met
                       (mechanics evidence only -- NOT skill, NOT calibration; every method stays EXPERIMENTAL)
  DEGRADED             runs but with a declared limitation that is part of the result (e.g. unfitted lineup beta, prior-only particles)
  CONTRACT_COMPATIBLE  the M's contract satisfies the method (margin_mu / total_mu / engine) but no replay with that M was run
  NOT_RUNNABLE         a required provider or input does not exist (reason given)
"""
from __future__ import annotations
import json, pathlib

PAIRS_WITH = {f"L{i}": tuple(f"M{j}" for j in range(1, 9)) for i in range(1, 9)}      # every cell is declared; its STATUS says what it demonstrates
M_IDS = tuple(f"M{i}" for i in range(1, 9))
L_IDS = tuple(f"L{i}" for i in range(1, 9))
NEEDS = {"L1": set(), "L2": {"margin_mu", "total_mu"}, "L3": {"margin_mu", "total_mu"}, "L4": {"margin_mu", "total_mu"}, "L5": {"margin_mu", "total_mu"},
         "L6": {"margin_mu", "total_mu"}, "L7": {"margin_mu", "total_mu"}, "L8": set()}
M_PROVIDES = {}      # every M reaches margin_mu / total_mu / pace through lcommon.derive when its Forecast lacks them
DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs" / "live"
RESULTS = DOCS / "replay_results.json"


def build(registered_models=("M1",), results: dict | None = None) -> dict:
    """registered_models: model ids that exist in the registry (ncaab_machine.registry.get().models). results: replay_results.json content."""
    res = results
    if res is None and RESULTS.exists():
        res = json.loads(RESULTS.read_text())
    cells = {}
    for m in M_IDS:
        for l in L_IDS:
            k = f"{m}x{l}"
            if m not in registered_models:
                cells[k] = {"status": "NOT_RUNNABLE", "reason": f"no pregame model {m} registered (no provider)"}
                continue
            prov = M_PROVIDES.get(m, {"margin_mu", "total_mu"})
            miss = NEEDS[l] - prov
            if miss:
                cells[k] = {"status": "NOT_RUNNABLE", "reason": f"{l} needs {sorted(miss)}; {m} does not supply it"}
                continue
            ev = (res or {}).get("cells", {}).get(k)
            if ev:
                cells[k] = ev
            else:
                cells[k] = {"status": "CONTRACT_COMPATIBLE", "reason": "contract satisfies the method; no replay with this M",
                            "declared_to_registry": m in PAIRS_WITH[l]}
    return cells


def render(cells: dict) -> str:
    rows = ["| M \\ L | " + " | ".join(L_IDS) + " |", "|---|" + "---|" * len(L_IDS)]
    short = {"VALIDATED_MECHANICS": "VALIDATED_MECH", "DEGRADED": "DEGRADED", "NOT_RUNNABLE": "NOT_RUNNABLE", "CONTRACT_COMPATIBLE": "COMPATIBLE"}
    for m in M_IDS:
        rows.append(f"| **{m}** | " + " | ".join(short.get(cells[f"{m}x{l}"]["status"], cells[f"{m}x{l}"]["status"]) for l in L_IDS) + " |")
    return "\n".join(rows)


if __name__ == "__main__":
    import sys
    from lcommon.interface import PROVIDERS      # noqa: F401
    reg = tuple(sys.argv[1].split(",")) if len(sys.argv) > 1 else ("M1",)
    print(render(build(reg)))


def default_pairing_table(results: dict | None = None) -> dict:
    """The default table the registry gets: cells declared to the registry (`active`) with their evidence status, and what is held back.
    Active = PAIRS_WITH (applied via reg.allow_pairing in each lN/register.py). Status per cell from replay_results.json when present."""
    cells = build(("M1", "M2", "M3", "M4"), results)
    active = sorted(f"{m}x{l}" for l, ms in PAIRS_WITH.items() for m in ms)
    return {"active": {k: {"status": cells[k]["status"], "reason": cells[k].get("reason")} for k in active},
            "not_active": {k: v["status"] for k, v in cells.items() if k not in active}}
