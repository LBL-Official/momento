"""Named, sha256-locked MACHINE-NCAAB model releases (mirror of machine/backend/machine/releases.py, Engineering Directive 002).

A release (`<family>/<version>`, first: `ncaab-machine-mcs1/1.0.0`) names ONE complete statistical configuration of the
college simulator: estimator version and hyperparameters, league constants, duration quantiles, clock-calibration
constants, RNG/pilot scheme, kernel and rules versions, the training rule. The spec file is immutable: `REGISTRY.json`
locks its bytes by sha256 and `load()` refuses a mismatch; a change, however small, is a new version.

What a release does NOT pin: the coefficients. They are refit as-of each game's cutoff under the point-in-time rule
(train_through < min(game ET date, cutoff ET date), estimation.check_eligible) from 2026-27 rows only, so the model
learns as the season goes on; every run records the coefficient fingerprint. Frozen coefficient SNAPSHOTS produced by a
release are listed append-only in the registry (`coefficient_snapshots`, sha256 of the file) so a shipped state is reproducible.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "releases"
NONE = "none"
_FAMILY = re.compile(r"[a-z][a-z0-9-]{0,62}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
FAMILY = "ncaab-machine-mcs1"

# settings a release pins (a run naming the release may repeat them with the same value, never another)
PINNED = ("estimator", "hyper", "league_constants", "duration_q", "pace", "pace_pilot_paths", "pace_pilot_seed", "block_size",
          "max_actions", "epistemic", "home_court", "train_season", "pit_rule", "rules", "kernel")
FREE = ("gid", "home", "away", "cutoff", "game_date_et", "n_sims", "seed", "neutral", "spread_lines", "total_lines", "release")
LABEL_KEYS = ("release", "release_spec_sha256", "n_sims")


class ReleaseError(ValueError):
    pass


def registry(family: str = FAMILY) -> dict:
    p = ROOT / family / "REGISTRY.json"
    if not p.exists():
        raise ReleaseError(f"unknown model family {family!r}")
    return json.loads(p.read_text())


def parse(release_id: str) -> tuple[str, str]:
    if not isinstance(release_id, str) or release_id.count("/") != 1:
        raise ReleaseError(f"release must be '<family>/<version>' (e.g. '{FAMILY}/1.0.0') or 'none', not {release_id!r}")
    fam, ver = release_id.split("/")
    if not _FAMILY.fullmatch(fam) or not _VERSION.fullmatch(ver):
        raise ReleaseError(f"release {release_id!r}: bad family or version")
    return fam, ver


def load(release_id: str) -> dict:
    """The spec of a release with its sha256; refuses a spec whose bytes no longer match the registry lock."""
    fam, ver = parse(release_id)
    entry = (registry(fam).get("releases") or {}).get(ver)
    if entry is None:
        raise ReleaseError(f"unknown release {release_id!r}")
    raw = (ROOT / fam / f"{ver}.json").read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if sha != entry["spec_sha256"]:
        raise ReleaseError(f"release {release_id} spec has sha256 {sha}, the registry locks {entry['spec_sha256']}: "
                           "released specs are immutable; publish a new version instead")
    spec = json.loads(raw)
    if spec.get("id") != release_id:
        raise ReleaseError(f"spec declares id {spec.get('id')!r}, expected {release_id!r}")
    missing = [k for k in PINNED if k not in spec["settings"]]
    if missing:
        raise ReleaseError(f"release {release_id} does not pin {missing}")
    return {**spec, "spec_sha256": sha}


def record(spec: dict | None) -> dict | None:
    if spec is None:
        return None
    return {"id": spec["id"], "family": spec["family"], "version": spec["version"], "spec_sha256": spec["spec_sha256"], "status": spec.get("status")}


def fingerprint(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def conflicts(spec: dict, given: dict) -> list[str]:
    return [f"{k} = {given[k]!r} (the release pins {spec['settings'][k]!r})" for k in PINNED
            if k in given and given[k] is not None and given[k] != spec["settings"][k]]


def check_constants_consistent(spec: dict) -> list[str]:
    """The module constants the kernel path reads (pace.py, estimation.py) must equal what the spec pins."""
    from . import estimation as EST, pace as PACE
    s, bad = spec["settings"], []
    pc = s["pace"]
    for k, mod in (("K_TEAM", PACE.K_TEAM), ("K_LEAGUE", PACE.K_LEAGUE), ("F_MOD", PACE.F_MOD), ("F_REG", PACE.F_REG),
                   ("SD_LOG_RESIDUAL", PACE.SD_LOG_RESIDUAL)):
        if abs(float(pc[k]) - float(mod)) > 1e-12:
            bad.append(f"pace.{k} = {mod} but the release pins {pc[k]}")
    if pc["version"] != PACE.PACE_VERSION:
        bad.append(f"pace version {PACE.PACE_VERSION} != {pc['version']}")
    if s["estimator"]["version"] not in EST.SUPPORTED_VERSIONS:
        bad.append(f"estimator {s['estimator']['version']} is not supported by this code ({EST.SUPPORTED_VERSIONS})")
    return bad


def fit_for_release(spec: dict, rows: list[dict], train_through: str | None = None):
    """The release's estimator on 2026-27 rows (PIT: rows after train_through refused)."""
    from . import estimation as EST
    s = spec["settings"]
    cs = EST.fit(rows, season=s["train_season"], train_through=train_through, hyper=s["hyper"], duration_q=s["duration_q"],
                 state=s.get("state_classes"))
    lv = s.get("level")
    if lv:                                      # V1.4: trailing league scoring level, calibrated through the kernel at fit time (point-in-time: rows < cutoff)
        from . import level as LV, rules as RU
        as_of = (max(str(r["date"])[:10] for r in rows) if train_through is None else train_through)
        as_of = (__import__("datetime").date.fromisoformat(as_of) + __import__("datetime").timedelta(days=1)).isoformat()   # include train_through day itself
        info = LV.calibrate_level(cs, RU.active_rules(), rows, as_of, lv["half_life_days"], n_sims=int(lv.get("calibration_sims", 12000)), min_weight=float(lv.get("min_effective_team_games", 150)))
        cs.league["level_shift_make"] = float(info["shift"]); cs.league["level_info"] = {k: (float(v) if isinstance(v, (int, float)) else v) for k, v in info.items()}
        cs.version = "ncaab-estimation-1.4.0"
        cs.fingerprint = cs.def_hash()
    return cs


def run_game(spec: dict, cs, rules, home: str, away: str, *, neutral: bool, cutoff: str, game_date_et: str, gid: str | None = None,
             n_sims: int = 10_000, seed: int | None = None, spread_lines=None, total_lines=None, now=None,
             return_samples: bool = False, context: dict | None = None) -> dict:
    """One pregame run under the release's pinned configuration (refuses a stale or ineligible coefficient set via the runner)."""
    from . import runner
    s = spec["settings"]
    if s.get("requires_context"):          # home/away model: no neutral-court forecast for an ordinary game
        if context is None:
            raise ReleaseError(f"release {spec['id']} needs the schedule context (context.game_context) for every game, neutral or not")
        if bool(context.get("neutral")) != bool(neutral):
            raise ReleaseError(f"context.neutral={context.get('neutral')} disagrees with neutral={neutral}")
    out = runner.simulate_game(cs, rules, home, away, gid=gid, n_sims=n_sims, seed=seed, block_size=s["block_size"], cutoff=cutoff,
                               game_date_et=game_date_et, epistemic=bool(s["epistemic"]), spread_lines=spread_lines,
                               total_lines=total_lines, calibrate_clock=True, now=now, neutral=neutral, return_samples=return_samples, context=context)
    out["provenance"]["release"] = record(spec)
    if cs is not None and cs.league.get("level_info"):                 # 1.4.0: the trailing scoring level this run used (target ppp, shift, weight)
        out["provenance"]["scoring_level"] = {**cs.league["level_info"], "shift_make": cs.league.get("level_shift_make", 0.0)}
    out["provenance"]["effective_config"]["release"] = spec["id"]
    out["provenance"]["effective_config"]["release_spec_sha256"] = spec["spec_sha256"]
    return out


def fit_from_store(spec: dict, db_path, before_date: str, cache=None):
    """Coefficients for a game on ET date `before_date`: rows of completed games dated strictly before it (rowbuilder), the release's estimator
    (with schedule context for releases that require it), train_through = the last date seen. Returns (cs, rows, stats)."""
    from . import context as CX, rowbuilder as RB
    st: dict = {}
    rows = RB.build_rows(db_path, spec["settings"]["train_season"], before_date=before_date, cache=cache, stats=st)
    if not rows:
        raise ReleaseError(f"no completed {spec['settings']['train_season']} games before {before_date} in {db_path}")
    if spec["settings"].get("requires_context"):
        rows = CX.add_context(rows)
    return fit_for_release(spec, rows, train_through=st["last_date"]), rows, st
