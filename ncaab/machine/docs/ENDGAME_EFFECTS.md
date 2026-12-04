# SM V1 spec 3D: context and endgame effects (2026-27 PBP), 2026-12-03

Run `tools/v1/endgame_effects.py` (state per possession from `possessions.parse_game.poss_ext`), raw tables `~/MomentoArchive/ncaab/machine/v1/endgame/endgame_tables.json`. Tables use 2026-27 games dated <= 2026-11-17 (DEV); the tail check uses the 677 EVAL games and is stratified by FINAL margin (hindsight, a diagnostic not a forecast). Context features already in release 1.1.0: venue/neutral, rest, back-to-back, games in 7 days, travel, time zone (`context.py`); 1.2.0 adds foul-bucket x late state classes.

## Findings (possession start state; "lead" = offence margin)
- **Clock consumption** (mean possession seconds, capped 30): 16.7 pre-bonus vs 14.2 in the double bonus. Leaders late run the clock (lead 3-8, 30-60 s left: 12.2 s) but only above 3 points; teams trailing 15+ in the last 30 s take 11.1 s. Blowout leaders (15+) play 14.0 s all half vs 17.2 for trailing teams.
- **Intentional fouling is a margin effect the kernel lacks**: FT-trip rate per possession in the last 30 s is 0.63 when the offence leads by 3-8 (defence trailing and fouling), 0.39 within 3, 0.17 when trailing 3-8; with 30-60 s left 0.44 when leading 3-8. Defence trailing vs leading, last 30 s: 0.42 vs 0.15.
- **FT scoring varies with role**: shooter leading 0.74 / trailing 0.70 in the last 30 s (0.75 vs 0.66 at 30-60 s); overall 0.70. Trailing shooters shoot worse when fouled late.
- Turnovers fall late for leaders (0.08 at lead 3-8 in the last 30 s).

## Tail check (EVAL, strata by final margin; nominal tail shares 0.10 above q90 and 0.025 above q97.5)
| release | final margin class (n) | total above sim q90 | total above q97.5 | mean total error (pred - actual) |
|---|---|---|---|---|
| 1.1.0 | close <= 5 (160) | 0.169 | 0.069 | -6.0 |
| 1.1.0 | mid (297) | 0.135 | 0.027 | -3.9 |
| 1.1.0 | blowout >= 20 (220) | 0.123 | 0.036 | -4.3 |
| 1.2.0 | close <= 5 (160) | 0.169 | 0.069 | -7.2 |
| 1.2.0 | mid (297) | 0.141 | 0.027 | -5.2 |
| 1.2.0 | blowout >= 20 (220) | 0.132 | 0.041 | -5.6 |
Close games have the heaviest upper total tail (17% above q90, 7% above q97.5: late fouling and free throws add points the simulation does not generate), in both releases. The 1.2.0 foul-bucket x late classes do **not** repair it and shift all means down. Lower tail (below q10) is not too heavy (3-6%); blowouts are slightly high above q90 (12-13%) only through the shared total bias.

## Implication
The missing structure is **lead-dependent late behaviour** (intentional fouling by the trailing team, clock draining by the leader), not just the bonus state. A class on (late x lead bucket) with fitted trip, duration and FT% would address it; not built here: it needs a kernel change to carry the score margin into `ci` (the hook exists: `ParamTable.classes` can take margin) and a points-per-possession calibration (the 1.2.0 lesson). Not done: timeouts available (the feed has timeouts but not who holds how many), foul trouble by player (roster session), substitution effects.
