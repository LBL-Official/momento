"""Writes releases/ncaab-machine-mcs1/1.0.0.json from the DEV tuning (dev_tuning.json) and locks it in REGISTRY.json.
Refuses to overwrite a locked release (immutability): a different spec must be a new version."""
import json, hashlib, sys, pathlib, datetime
HERE = pathlib.Path(__file__).resolve()
REL = HERE.parents[3] / "releases" / "ncaab-machine-mcs1"
sys.path.insert(0, str(HERE.parents[2]))
from ncaab_machine import estimation as E, pace as P
dev = json.loads((pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/dev_tuning.json").read_text())
ver = sys.argv[1] if len(sys.argv) > 1 else "1.0.0"
tau = dev["tau"]
stt = (json.loads((pathlib.Path.home() / ("MomentoArchive/ncaab/machine/v1/state_fit_v2.json" if ver >= "1.3.0" else "MomentoArchive/ncaab/machine/v1/state_fit.json")).read_text())
       if ("1.2.0" <= ver < "1.4.0") else None)
lvl = json.loads((pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/level_dev.json").read_text()) if ver >= "1.4.0" else None
ctxt = json.loads((pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/dev_tuning_ctx.json").read_text()) if ver != "1.0.0" else None
spec = {
 "id": f"ncaab-machine-mcs1/{ver}", "family": "ncaab-machine-mcs1", "version": ver,
 "title": f"MACHINE-NCAAB MCS 1, release {ver} (NCAAB SM V1 " + ("model)" if ver == "1.0.0" else ("home/away model)" if ver == "1.1.0" else ("home/away model + NCAAB state classes)" if ver == "1.2.0" else "home/away model + late-by-lead state classes, FT% by state, PPP calibration)" if ver == "1.3.0" else "home/away model + trailing league scoring level)"))),
 "status": "research-candidate", "released": "2026-12-02",
 "description": ("Team-level possession Monte Carlo (ncaab-machine-kernel-0.1.0) on hierarchical college team + conference effects fitted on 2026-27 "
                 "data only, with a fitted 2026-27 home-court term, college possession-duration quantiles measured from 2026-27 "
                 "play-by-play, a regulation-equivalent log-pace model with carry-forward level drift, and a measured game-pace residual. "
                 "Every hyperparameter and constant was chosen on the DEV block (games dated <= " + dev["dev_last"] + ") BEFORE the "
                 "chronological evaluation block was scored; see ncaab/machine/docs/V1_MODEL_REPORT.md."),
 "kernel": {"behaviour": "ncaab-machine-kernel-0.1.0"},
 "settings": {
  "estimator": {"version": ("ncaab-estimation-1.0.0" if ver == "1.0.0" else ("ncaab-estimation-1.1.0" if ver == "1.1.0" else ("ncaab-estimation-1.2.0" if ver == "1.2.0" else ("ncaab-estimation-1.1.0" if ver == "1.4.0" else E.VERSION)))), "method": "hierarchical-logit-ridge (binomial GLM, Gaussian priors, joint home term, Laplace posterior sds)"},
  "hyper": {"tau_off": tau, "tau_def": tau, "tau_pace": dev["tau_pace"], "tau_home": 0.5, "tau_drift": dev["tau_drift"], "block_days": dev["block_days"], "tau_conf": dev["tau_conf"],
            **({"tau_hteam": ctxt["tau_hteam"], "tau_cov": ctxt["tau_cov"]} if ctxt else {})},
  **({"state_classes": {k: stt[k] for k in ("scheme", "classes", "delta_ft", "delta_tov", "ftp_adj", "duration_q", "shift_ft", "shift_tov", "shift_make", "n_per_class", "rate_all") if k in stt}} if stt else {}),
  **({"level": {"method": "trailing league points-per-possession (exponentially weighted, team-games strictly before the cutoff) -> global make2/make3 logit shift via a league-only neutral simulation",
                "half_life_days": lvl["best_half_life_days"], "min_effective_team_games": 150, "calibration_sims": 12000, "chosen_on": "DEV block (<= " + lvl["dev_last"] + "), level_dev.json"}} if lvl else {}),
  "league_constants": "measured per refit from the training rows: league rates (latest-block level), q3, and1, p_three_shot, p_common_foul (upper bound: includes offensive fouls), pace level",
  "duration_q": dev["duration_q"],
  "pace": {"version": P.PACE_VERSION, "K_TEAM": P.K_TEAM, "K_LEAGUE": P.K_LEAGUE, "F_MOD": P.F_MOD, "F_REG": P.F_REG, "SD_LOG_RESIDUAL": P.SD_LOG_RESIDUAL,
           "note": "pace level is regulation-equivalent; SD_LOG_RESIDUAL = rolling-origin held-out DEV sd of log(actual/expected) game possessions"},
  "pace_pilot_paths": 1000, "pace_pilot_seed": "game+cutoff (kernel 0.4.0 MCS-010 pattern)", "block_size": 250, "max_actions": 6,
  "epistemic": True,
  "home_court": "fitted from 2026-27 non-neutral games jointly with team effects (logit shift +h home offence / -h away offence per rate); none on a neutral court",
  "train_season": "2026-27",
  "pit_rule": "train_through < min(game ET date, cutoff ET date) (estimation.check_eligible)",
  "rules": "ncaab/rules canonical adapter (bit-identical to ProvisionalRules2026_27 under the kernel)",
  "kernel": "ncaab-machine-kernel-0.1.0",
  **({"requires_context": True,
      "context_model": "home/away only: team-specific home strength (hierarchical deviation from the league home term, per rate) and schedule covariates "
                       "(rest, back-to-back, games in last 7 d, away travel, time-zone shift) for both teams, point-in-time from the schedule; "
                       "neutral-site games pass neutral=True and still carry context; no neutral-court forecast for an ordinary game"} if ctxt else {})},
 "defaults": {"n_sims": 10000},
 **({"supersedes": ("ncaab-machine-mcs1/1.0.0" if ver == "1.1.0" else "ncaab-machine-mcs1/1.1.0")} if ver != "1.0.0" else {}),
 "evidence": {"dev_tuning": "~/MomentoArchive/ncaab/machine/v1/dev_tuning.json", "n_dev_games": dev["n_dev_games"], "dev_last": dev["dev_last"],
              "report": "ncaab/machine/docs/V1_MODEL_REPORT.md"},
}
raw = (json.dumps(spec, indent=1, sort_keys=True) + "\n").encode()
sha = hashlib.sha256(raw).hexdigest()
REL.mkdir(parents=True, exist_ok=True)
regp = REL / "REGISTRY.json"
reg = json.loads(regp.read_text()) if regp.exists() else {"family": "ncaab-machine-mcs1", "name": "MACHINE-NCAAB MCS 1",
    "rule": "A released spec is immutable: its file bytes are locked by spec_sha256 and releases.load() refuses a mismatch. A change is a new version.",
    "releases": {}, "coefficient_snapshots": {}}
if ver in reg["releases"]:
    if reg["releases"][ver]["spec_sha256"] != sha:
        sys.exit(f"release {ver} already locked with a different spec: publish a new version instead")
else:
    reg["releases"][ver] = {"spec_sha256": sha, "status": spec["status"], "kernel_behaviour": spec["kernel"]["behaviour"], "released": spec["released"]}
    (REL / f"{ver}.json").write_bytes(raw)
    regp.write_text(json.dumps(reg, indent=1, sort_keys=True) + "\n")
print(ver, sha)
