# First-2H-media-timeout under test: frozen protocol (written 2026-11-25 before dev results were read)

**Decision state.** Our receipt (`first_seen_ns`) of the first 2H "Official TV Timeout" play, which is the first
record that identifies the stoppage. Score comes from our scoreboard receipt at or before that instant. Plays count
only if received by then. Strikes are every `KXNCAAMBTOTAL` strike with a two-sided quote, spread ≤ 10¢ and
age ≤ 60 s, snapshotted at the same instant.

**Target.** For strike K with H = ⌊K⌋ + 1 − S: P(remaining points including OT ≤ H − 1) = P(under).

**Models.** OLS for remaining points (OT included). The probability is the empirical CDF of training residuals at
H − 1 − prediction.
- Baseline: pregame closing total, |pregame spread|, score, minutes left, |margin|.
- Challenger: baseline + 1H possessions per team (scaled to 40), early-2H possessions per team per minute, 1H points
  per possession, 2H points per possession so far, 3-point luck (3·(3PM − 3PA·0.332)), FTA rate.
- Development: Nov 2–23, expanding chronological folds, fit only on earlier dates.
- Frozen fit: all Nov 2–23 games, written to `frozen_models.json` by `mto_models.py --freeze`.

**Selection (one strike per game).**
- Among strikes with NO bid in [0.25, 0.60], take the largest edge = P_challenger(under) − NO bid − maker fee
  (0.0175·P·(1−P) per contract, ceil to the cent per 100-contract order).
- Trade it only if edge ≥ 0.03.
- Ties: the lower strike.

**Fill rule.** A resting NO buy at the snapshot NO bid, 100 contracts, live 300 s. It fills by the YES-taker prints
that reach the level within 300 s.
- Strict (primary): only prints that trade through the level.
- Optimistic: prints at or through it.
- Unfilled orders earn 0.
- A filled contract is held to settlement.

**Holdout.** Games scheduled 2026-11-25 onward. Nov 24 is the motivating replay only. Nothing in this file, the
model columns or the selection changes after the first holdout game is scored.

**Primary holdout tests.**
1. Brier: challenger vs market mid on all strikes with 5–95% market P(under), game-clustered bootstrap.
2. Net ¢ per eligible game under the strict fill rule for the selected strikes, game-clustered 95% CI.

Pass condition: the CI of (1) excludes 0 in the challenger's favour, and (2) is > 0 with its lower bound > 0. Both
are reported regardless of outcome.

**Secondary.** Mid-major stratum (neither team ACC, Big East, Big Ten, Big 12, SEC); the baseline model's
selection; optimistic fills; 800-contract fills.
