# Forward shadow test: late-game NO entries with realistic fills (frozen 2026-11-29 BEFORE any 11-28-or-later game was looked at)

Origin: notebook sections 5d-5f (`../pace_gap_1h.ipynb`) found that entering NO at about 5 minutes left at the NO BID with the bid at 40-75c "pays" about +10c; development +13c, EVAL1 +3.6c.
Sections 5g onward (and this spec) test whether that is a spread / fill artifact. Research only: no orders, nothing written to any account, no tuning on new days.

## Hypotheses (one primary, one pre-declared control)
Unit = a strike of the KXNCAAMBTOTAL ladder at the first scoreboard receipt with 5.0 minutes of regulation left in the 2nd half (clock <= 5:00; receipt must be within 150 s of 5:00).
* **PRIMARY**: |halftime margin| <= 15 (home minus away at the first receipt with the 1st-half clock 0:00), NO best bid between 40 and 75 cents inclusive at the mark, quote two-sided (bid < ask), strike not already beaten (floor(K)+1 > score), quote age <= 60 s.
* **SECONDARY (control)**: identical, with |halftime margin| >= 16.
Not conditioned on anything else (no spread cap, no moneyness, no pace-gap filter). All qualifying strikes of a game are kept; each game is one outcome (entries averaged within the game).
Margin at the mark is logged but is not part of the rule.

## Scoring of every qualifying entry (three assumption-labelled variants, all held to settlement, OT included, net of fees)
* ASK (taker): price = NO best ask at the mark; fee 0.07 p(1-p) per 100 contracts, ceil to the cent. Assumes the ask is lifted at the receipt time (no latency, depth unknown).
* MID (reference, not executable): price = mid; maker fee. Shows how much of the bid result is half-spread.
* BID (resting, needs a fill): a NO bid at the best bid placed 1 s after the mark and cancelled after 300 s (primary) or left until the game ends (secondary reporting). It fills from Kalshi trade prints only:
  STRICT (primary, conservative) = a YES-taker print whose NO price is strictly below our bid; OPTIMISTIC = at or below. An unfilled order earns 0; fill probability, time to fill and markouts (NO bid 30 s / 1 / 3 min after the fill) are logged. Maker fee on fills.
The headline forward number is the strict-fill, 300 s BID result unconditional on fill (unfilled = 0), next to the ASK result. Nothing here is a claim about queue position or depth.

## Data and scorer
Ladder recorder `~/MomentoArchive/momento-ncaab/ladder/*.jsonl` (bid/ask and L1 sizes, ESPN score/clock stamped on each record); trade prints from the S3 normalized trades (read-only sync).
`score.py` (run daily via `forward_score.sh`) scores only complete games dated 2026-11-28 or later that are not already in `forward/ledger_entries.parquet`, appends them, and rewrites `forward/FORWARD.md` / `summary.json`
(unique games, entries, game-clustered 95% bootstrap intervals for each variant). Games dated 2026-11-28 are the first forward day (nothing from them was read before this file was hashed). The owner's own games (DELSTON, UCSBLEH, VILLKU) are excluded.
Decision rule (no rule change after the first scored game): after >= 100 unique primary games, the primary is SUPPORTED only if the ASK result is > 0 with the lower bound of its 95% interval > 0 AND the strict 300 s BID unconditional result is > 0 with lower bound > 0; if only the BID rows are positive, the +10c is a fill/spread artifact; otherwise NOT SUPPORTED. Report both, regardless.

Disclosure: the 11-28 recorder games were already panelled for `research/ncaab_ga_oos_v1` (first-half windows scored for five frozen genomes; the 2H windows were built but never printed). No 5-minute-left entry, spread, fill or outcome from 11-28 was examined by this notebook before this file was hashed (hash rewritten once, immediately after adding this paragraph).
