# NCAAB injury / availability: what exists (measured 2026-12-03)

Mirror target: the NBA injury program (`INJURY_PPLAYS_*`, `INJURY_RECENCY_PROTOCOL`, `INJURY_VALIDATION_PROTOCOL`: a status table or model of P(plays), a lost-player-value shift
with a recency weight, scenarios, validation vs a team-ratings baseline). Measurement code: `backend/tools/v1/mm_avail_measure.py`, output `evidence/availability_measure.json`.

## Source coverage: there is no pre-game college injury report in our data
* **ESPN men's college injuries endpoint:** 0 listings today (fetched once, 200 OK, `injuries: []`) and 0 `espn_injuries` signals in every season of the store; the
  model half found the same in all 25 captured snapshots. Listing-based p_plays (the NBA status table) therefore has **no data to calibrate on** (`availability.signals`
  hook returns None for every status, by design).
* **Box-score DNP rows:** 14,510 DNP player-rows in 2026-27 (1,634 games); **0 carry a reason** (`dnp_reason` empty), so injury cannot be separated from coach decisions,
  suspensions, eligibility or transfers; they are also retrospective (known after the game), so they cannot be a pregame report.
* No team/conference announcement feed, no injury-report PDF (the NBA has one), no news feed for college. **Absence of a report is not availability** and is never read as such.

## What is built (honest, in form only)
`ncaab_machine/mm/avail.py` + `ncaab/machine/availability/` (model half): p_plays from **participation history** (missed streak, minutes tiers, start rate; penalised logistic, fitted on
2026-27 rows before the date), lost value (Game Score proxy), recency weight (NBA ADDENDUM_136 rule), scenario draws. Basis string on every forecast: `PARTICIPATION_HISTORY_NO_REPORTS`.

## How good is the participation-based p_plays? (EVAL, 17,922 candidate rows, daily refit)
Log loss 0.344 vs 0.372 for the streak/minutes table (M0) and 0.555 for a constant (paired CIs far below 0, so it is a real predictor of *participation*). But it is
overwhelmingly **depth-chart information**, not injury news: regulars (avg >= 15 min) play 95.7% of the time and only 374 of 8,690 regular rows (4.3%) were absences,
most of them unpredictable from history. **0 of 676 EVAL games had a regular with p_play < 0.5**: the layer never says a regular is probably out, so lost value is
almost always the small baseline `(1-p) * value`.

## Consequences (do not quote an injury effect from these numbers)
* M5 gamma fitted on DEV: ~0 (se 0.49); recency/flat vs none: no effect on EVAL log loss.
* On EVAL the lost-value difference correlates with the no-injury residual (corr 0.125, slope ~5.5 points per unit, n 676, stable when the 20 largest values are dropped).
  This is **not** evidence of an injury effect: the feature is proportional to star quality (`(1-p_play)` never small), so it behaves as a strength proxy that the
  early-season ratings lack. It was seen only after EVAL and was not used to refit anything. M7's availability gain (-0.021) has the same explanation; M6's availability
  columns made it worse (+0.015).
* Ticket TK-AVAIL-2: an *excess-absence* feature (value counted only for players flagged by a recent miss streak, so it cannot track star quality), evaluated under a
  protocol fixed on DEV before EVAL is touched again. TK-AVAIL-3: start a listing collector (team/conference announcement pages, ESPN team pages, beat-reporter feeds) so a
  status table can be calibrated; only 2026-27 listing-vs-participation outcomes may calibrate it (point in time, receive time < tip).
