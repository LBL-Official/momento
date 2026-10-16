"""Machine interface v1: typed, versioned conditional inference for the external Monte Carlo host.

POST /api/machine/v1/infer
  request  {"season", "stype", "as_of"?: ISO (informational: bundles are fitted through meta.train_through),
            "states": [{"id"?, "off": [5 pids], "def": [5 pids], "period", "clock_rem", "score_diff",
                        "possession_state"?: "live"|"after_made"|"after_miss"|"after_tov"|"after_ft" (informational),
                        "bonus"?: {"off": bool, "def": bool}}]}
  response {"schema": "stryke.machine.v1", "model_version", "train_through", "fitted_at", "lineage", "results": [StateResult]}
StateResult: usage distribution over the five (p, sd, ci95), outcome probabilities (fga / ft_trip / turnover), per player
zone distribution, make probability per zone (+ sd), expected points per attempt, FT% (shrunk), turnover and FT-trip
rates per usage event, OREB continuation per zone, duration quantiles per outcome, xPPP, defensive indices.
Everything is coherent (each distribution sums to one); uncertainty fields are EPISTEMIC (parameter) — the Bernoulli /
multinomial sampling in Machine is the aleatoric part. An LRU cache keyed by lineups and bucketed state serves repeats.
"""
from __future__ import annotations

from collections import OrderedDict

from ..metrics.scope import Scope
from ..store import db
from . import service as S

SCHEMA = "stryke.machine.v1"
_cache: OrderedDict = OrderedDict()
CACHE_MAX = 5000


def _bucket(period: int, clock_rem: float, score_diff: int) -> tuple:
    return (min(period, 5), int(clock_rem // 60), max(-20, min(20, score_diff)) // 5 * 5)


def _ft_pct(scope: Scope, pids: list[int]) -> dict[int, float]:
    gw, gp = scope.game_where("g")
    rows = db.q(f"SELECT p.pid, sum(p.ftm) m, sum(p.fta) a FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1", gp + [pids])
    return {r["pid"]: ((r["m"] or 0) + 40 * 0.78) / ((r["a"] or 0) + 40) for r in rows}


def infer(scope: Scope, states: list[dict], bundle_id: str | None = None) -> dict | None:
    """bundle_id pins an immutable bundle for the whole call; without it the published champion is used and its id is
    returned so the caller can pin it for the rest of a simulation run."""
    b = S.load(scope, bundle_id)
    if b is None:
        return None
    results = []
    all_pids = sorted({int(x) for st in states for x in st["off"]})
    ftp = _ft_pct(scope, all_pids) if all_pids else {}
    for st in states:
        off, defl = [int(x) for x in st["off"]], [int(x) for x in st["def"]]
        period, clock_rem, score_diff = int(st.get("period", 1)), float(st.get("clock_rem", 720.0)), int(st.get("score_diff", 0))
        key = (b["meta"]["key"], tuple(sorted(off)), tuple(sorted(defl)), _bucket(period, clock_rem, score_diff))
        hit = _cache.get(key)
        if hit is None:
            r = S.infer_state(b, off, defl, period, clock_rem, score_diff)
            for p in r["players"]:
                p["ft_pct"] = ftp.get(p["pid"], 0.78)
            hit = r
            _cache[key] = hit
            if len(_cache) > CACHE_MAX:
                _cache.popitem(last=False)
        else:
            _cache.move_to_end(key)
        out = dict(hit)
        out["id"] = st.get("id")
        out["possession_state"] = st.get("possession_state")
        results.append(out)
    m = b["meta"]
    from ..learning import registry
    status = "validated" if (m.get("bundle_id") and registry.published_for(m["key"]) == m.get("bundle_id")) else ("pinned" if bundle_id else "legacy")
    return {"schema": SCHEMA, "bundle_id": m.get("bundle_id"), "validation_status": status, "data_freshness": m.get("lineage", {}).get("games", {}).get("last_date"), "model_version": m["model_version"], "train_through": m["train_through"], "calibration_train_through": m.get("calibration_train_through"),
            "serving_note": "served models are fitted on every game through train_through; calibration numbers come from a fit through calibration_train_through scored on later games",
            "fitted_at": m["fitted_at"], "lineage": m.get("lineage"),
            "scope": {"season": scope.season, "stype": scope.stype}, "n": len(results), "results": results,
            "fields": {"players[].p_use": "P(this player ends the possession) — sums to 1 over the five", "players[].p_use_sd": "epistemic sd",
                       "outcome": "P(terminal action is fga / ft_trip / turnover)", "players[].zones[z].p_zone": "P(zone | player, context) — sums to 1",
                       "players[].zones[z].p_make": "P(make | player, zone, context) at the player's median distance in the zone", "players[].zones[z].p_oreb_if_miss": "P(offence rebounds a miss from this zone)",
                       "duration[outcome].q": "seconds per possession quantiles [10,25,50,75,90]", "xppp": "expected team points per possession (closed form incl. OREB continuation)"}}


def bundles(key: str | None = None) -> dict:
    from ..learning import registry
    return {"published": registry.published(), "bundles": registry.list_bundles(key), "registry": registry.registry()}


def schema() -> dict:
    return {"schema": SCHEMA, "request": {"season": "str", "stype": "str", "as_of": "ISO-8601 (optional, informational)",
                                           "bundle_id": "optional: pin an immutable bundle (from /api/machine/v1/bundles) for a simulation run", "states": [{"id": "str?", "off": "[5 player ids]", "def": "[5 player ids]", "period": "int", "clock_rem": "seconds", "score_diff": "int (offence - defence)",
                                                       "possession_state": "live|after_made|after_miss|after_tov|after_ft (optional)", "bonus": "{off: bool, def: bool} (optional)"}]},
            "response": "see docstring of stryke.models.machine", "cache": {"max_entries": CACHE_MAX, "key": "lineups + (period, minute, 5-point score bucket)"}}
