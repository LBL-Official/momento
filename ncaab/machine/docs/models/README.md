# NCAAB V1 pregame models M5-M8 (2026-12-03)

Research only. Submits nothing; touches no NBA system (`machine/`, `stryke/`, `momento-nba-001`, `momento-live`); no cloud resource. Data = a read-only
copy of the STRYKE-NCAAB store pulled from hz-1 (snapshot 2026-12-01), **2026-27 only for every fit, selection and calibration**. The same DEV/EVAL
split as the M1 model half: DEV <= 2026-11-17 chooses every constant, EVAL 2026-11-18..11-30 is scored once, walk-forward, refit every ET date on games
dated strictly before it (ET-date PIT rule shared with M1). Older seasons (2024-25, 2025-26 are in the store) were **never read** by this work.

| model | what it is | registry | availability | EVAL coverage | headline (log loss, 585 common games) | doc |
|---|---|---|---|---|---|---|
| M5 | EB (ridge) team + conference strength, scenario forecast with separated uncertainty; player stage NOT transferable (no lineups) | development, `ncaab-m5-eb-avail-1.1.0` | participation-history lost value (flat / recency), gamma ~ 0 | 676 / 676 | **0.523** (M1 0.537, Elo 0.593, flat 0.715) | [M5.md](M5.md) |
| M6 | 6 learners + MLP meta + Platt on 20 box-score differences | development, `ncaab-m6-stack-avail-1.0.0` | 2 lost-value columns | 585 / 676 (cold start) | 0.617 | [M6.md](M6.md) |
| M7 | RF on rolling team stats (Wang 2023 family) + Platt | development, `ncaab-m7-rf-avail-1.0.0` | 2 lost-value columns | 585 / 676 | 0.638 (raw 0.620) | [M7.md](M7.md) |
| M8 | Jones & Magel equation form, REFIT on 2026-27; published NBA coefficients = reference only | development, `ncaab-m8-refit-1.0.0` | not an input (as NBA M8) | 585 / 676 | 0.633 (published-as-is 2.275) | [M8.md](M8.md) |

All four are registered through `ncaab/machine/m{5,6,7,8}/register.py` (`registry.discover()` loads them; tested). They return the `Forecast` dataclass of
`ncaab_machine/registry.py` (`p_home`, `margin`/`total` where the model has them, separated `uncertainty`, `provenance`, `not_modelled`); a cold start
raises `Unavailable`, too little training data raises `NotEligible`; nothing is ever filled with a placeholder probability. Specs are frozen in
`m{5,6,7,8}/artifacts/spec.json` (sha256 in `ARTIFACT_MANIFEST.json`); coefficients are refit as of each ET date (same convention as the M1 release).

* **Identity-games comparison and the superiority rule:** [IDENTITY_COMPARISON.md](IDENTITY_COMPARISON.md).
* **Injury / availability, measured honestly:** [AVAILABILITY_COVERAGE.md](AVAILABILITY_COVERAGE.md).
* **Tickets (what cannot transfer yet, what to do next):** [TICKETS.md](TICKETS.md). Raw results: `evidence/results.json`, `evidence/availability_measure.json`.
* Code: `backend/ncaab_machine/mm/` (history, availability, features, baselines, stats, walk-forward), `m*/model.py`, `backend/tools/v1/mm_{eval,analyze,artifacts,avail_measure}.py`,
  tests `backend/tests/test_mm_models.py` (14, synthetic, no DB). Run: `ncaab/machine/bin/mm-python tools/v1/mm_eval.py <stage>`.

## Read first
1. Everything rests on **one month, ~1,630 games, 809 of which have both teams with >= 3 earlier games.** M6/M7/M8 train on 221 (first EVAL day) to 800 rows.
   They are the weakest models and are statistically **no better than an Elo baseline and clearly worse than the market**.
2. M5 is the only model with a result: it beats the Elo and flat baselines under the V1 rule (paired CI < 0 and Holm). It does **not** beat the market
   (CI includes 0; 281 games with a pre-tip line that can be hours old). No edge is claimed anywhere; none of this is a trading input.
3. Injuries are "built in" in form (p_plays, lost value, scenarios) but **there is no injury report data for college**; the layer is participation history,
   a regular is almost never flagged (0 of 676 EVAL games had a regular with p_play < 0.5), and the EVAL association between lost value and results is a
   star-quality proxy, not an injury effect. See the availability doc before quoting any injury number.

## Decline rules (what a model does when it should not forecast)
| situation | M5 | M6 / M7 / M8 |
|---|---|---|
| team with 0-2 earlier 2026-27 games | forecasts, `extras.cold_start=true`, unseen team gets the prior variance (wider parameter sd) | `Unavailable("cold start: n prior 2026-27 games < 3")` (M7 `std_ha` needs 5); nothing is filled. On the 2026-12-01 slate: 56 of 66 forecast, 10 declined |
| fewer than 150 completed 2026-27 games before the ET date | `NotEligible` | `NotEligible` (M6 needs >= 200 qualifying rows, M7/M8 >= 1 fit row set) |
| zero shot attempts in a window | n/a | cold start (undefined rate is not zero) |
| availability inputs | participation history only (basis string on the forecast); a missing player table degrades to no shift, labelled | M6/M7: availability columns from participation history; M8: not an input |
| market | never an input | never an input |
A decline is recorded by the supervisor as the model's status for that game; it is not an error and not a 0.5.
Calibration of all four on finished games: [CALIBRATION.md](CALIBRATION.md) (`tools/v1/mm_calibration.py`, re-runnable on walk-forward or stored supervisor forecasts).
