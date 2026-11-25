# Trade frame: NCAAB full-game total, buy NO on the over ladder (feature collection v1)

Status: EXPLORATORY feature data science on every game in our archive (2026-11-02 … latest normalized). The frozen
pace study (`../PROTOCOL.md`, `../REPORT.md`) spent Nov 18–23 for its own rule. Anything chosen here gets its
holdout from games on or after 2026-11-25.

## The trade

* **Instrument.** Kalshi `KXNCAAMBTOTAL-<game>-<K>`: YES = over K−0.5 … i.e. final total (OT included) > floor
  strike. We buy **NO** (the under) on any strike of the ladder.
* **Price band.** The NO best bid (= 1 − yes best ask) is between **25¢ and 60¢**.
* **Windows.**
  * `HALF`: from our first scoreboard receipt showing Halftime to the first 2H in-progress receipt.
  * `2H_EARLY`: 2H game clock 20:00 → 15:00. The first 2H media timeout falls inside this window.
* **Signal.** For each (game, strike, window), the **first** quote update in the window where the NO bid is in the
  band. Both sides must be quoted, the spread must be ≤ 10¢, and the quote must be ≤ 60 s old. A strike created
  mid-game counts only after its `open_time`.
* **Fill.** Assumed at the NO best bid (resting maker order, assumed filled). Maker fee is 0.0175·P·(1−P), rounded up
  to the cent per 100-contract order. This is an optimistic price benchmark; real maker fills are adversely
  selected (see the motivating trade).
* **Outcome.** `pnl_c` = 100·(1{under} − P − fee). `excess` = 1{under} − market P(under) at the signal
  (market P(under) = 1 − mid). Settlement comes from the archive catalog.
* **Units.** A row is one (game, strike, window) signal. Strikes of one game are correlated: every statistic
  reports unique games and uses game-clustered intervals. `first_in_game` marks the earliest signal per game and
  window (tie → strike closest to 42.5¢).

## Hypothesis lens

H0 (from the pace study): the live total is centred on the **pregame expectation** of remaining scoring, not the
observed first-half pace. A slow first half in a game priced high still projects ~13.6 + 0.43·pregame-total
second-half points (2024-26 P5 history).

The under trade works only where the market leans too hard on that pregame anchor. That is the case when the slow
start comes from something persistent (pace), not from something that mean-reverts (shooting luck, few free throws,
an early lopsided score).

Feature families, all at decision time and receipt-stamped:

| Family | Examples |
|---|---|
| Anchor | pregame (closing) total and spread; market final median and SD; market remaining vs straight-line remaining vs pregame remaining; **market anchor weight** = (mkt_rem − straight_rem)/(pre_rem − straight_rem) |
| Pace | pregame-implied possessions vs observed 1H possessions (`pace_ratio`); 2H pace so far; points/min observed vs pregame |
| Efficiency / luck | PPP observed vs pregame-implied; 3P% vs league; **3P luck points** = 3·(3PM − 3PA·lg3P%); 2P%, eFG, FT% |
| Shot profile | 3PA rate, 3PA/FGA, FTA rate, OREB, TO |
| Fouls / bonus | team fouls this half, bonus / double-bonus status, fouls to bonus, 1H total fouls, FT trips |
| Game state | margin, \|margin\|, pregame spread, margin surprise vs expected, **expected blowout × actual close** quadrants, favourite leading |
| Required scoring | H, required pts/min vs observed and vs pregame rate (raw acceleration both ways) |
| Context | window, clock, neutral site, D-I vs D-I, conference game, date |

Receipt timing: the scoreboard lags the event by ~25 s and plays by ~60 s. Play features count only plays received
by the signal time. Labels (`rem_reg`, `final_total`, `ot`) are retrospective and never features.
