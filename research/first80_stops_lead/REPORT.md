# FIRST80 x stops (-15/-20/-25) x lead >= 13 — trade-tape backtest (preregistered 2026-10-12)

Rules, data and execution model: see the docstring of `study.py` (fixed before any result was seen). Full tables:
`report_output.txt`; machine-readable: `results.json`; per-signal rows: `rows.json`.

Realism: the trigger is the live window-scoped one (first in-window taker BUY >= 80; dead at 86). The entry is a maker
bid at ask-1 following up (cap 81/82), filled only by real taker SELL prints (through = strictly below, touch = at or
below). A stop fires at the first print <= fill - X during the game and exits 157 contracts as a TAKER by walking the
real taker-SELL prints from 2 s later (VWAP, taker fee); unsellable remainder and post-buzzer moves are held to
settlement. Mean slippage past the stop level was only 1-2c: the levels were tradable.

## Headline (ALL datasets pooled: 1,703 in-window signals; ¢ per contract, 95% bootstrap CI; $ at 157 contracts)

| | through | touch |
|---|---|---|
| hold, any lead (current bot) | -1.82 [-4.0, +0.4], 78.4% win | -1.09 [-3.2, +0.9], 79.0% |
| stop -15, any lead | -2.76 [-3.8, -1.7] | -1.83 [-2.8, -0.9] |
| stop -20, any lead | -2.70 [-3.8, -1.5] | -1.68 [-2.8, -0.5] |
| stop -25, any lead | -2.60 [-3.9, -1.3] | -1.84 [-3.1, -0.6] |
| hold, lead >= 13 | +1.94 [-3.5, +7.3], 82.3% win | +2.33 [-3.0, +7.3], 82.5% |
| stop -15, lead >= 13 | +0.99 [-1.6, +3.6] | +1.67 [-0.9, +4.2] |
| stop -20, lead >= 13 | +0.91 [-2.2, +3.9] | +1.60 [-1.3, +4.5] |
| stop -25, lead >= 13 | +0.45 [-2.9, +3.7] | +1.22 [-2.0, +4.4] |

NBA 2025-26 regular season alone (804 signals): hold/any -0.39 [-3.5,+2.7] (through), +0.43 [-2.5,+3.2] (touch);
hold/lead>=13 -0.93 / +0.41 (102 signals, 79.3-80.4% win: no win-rate gain from the lead filter in the NBA);
stops/any lead -1.0 to -2.0 (CI excludes 0 at -15 through).

## Findings
1. Stops lower EV in every dataset with any lead: ~60% of stopped trades would have won (e.g. NBA 260 of 394 at -15).
   Statistically significant harm pooled (all stop CIs below 0). The exits were tradable (slippage 1-2c), so this is
   not an execution artefact: the 80c favourite simply recovers too often.
2. Lead >= 13 raises the pooled win rate 78.4% -> 82.3% and moves EV to about +2c/contract, but the gain comes from
   NCAAB (87.8%, +7.4c) and WNBA (84.3%, +4.0c); in the NBA regular season it does nothing (79.3% vs 79.8%). It also
   keeps only ~14% of signals. No lead>=13 CI excludes zero.
3. No combination is significantly positive in any dataset or pooled. With 8 combinations x 5 datasets x 2 fill
   models, a few positive point estimates are expected by chance; none should be adopted on this evidence.
4. The NBA 2025 preseason was poor (68-71% win, ~-9 to -12c); the 2026 preseason good (86-88%, +5.6 to +7.9c): small
   samples (19-21 fills) swinging both ways.
5. Coverage: NCAAB 452 signals (only games with matched ESPN wall clock + tape); 281 NBA / 223 NCAAB / 132 WNBA games
   were dead at the first in-window touch (ask >= 86).
