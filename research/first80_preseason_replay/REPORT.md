# FIRST80 + 2839MRRV replay, 2026 NBA preseason (Oct 3-10, 32 games)

Question (owner, 2026-10-11): how would the live bots have done if they had been up for every signal since Oct 3?

Method: `fetch.py` (public Kalshi 1-minute bid/ask candles + full trade tape per market, ESPN play-by-play wall
clocks) and `simulate.py` (the live V5 rules: ask >= 80 inside Q2/Q3, maker bid at ask-1 following up to 81 / 82 in
Q4, dead at 86, hold to settlement; 2839MRRV on Q1 tip-off asks 28-39). Sized at today's base ($8,351.97: bot_1
$125.27, bot_2 $33.40 per trade). Two fill models: touch (a YES sell at or below our bid fills us) and through
(strictly below: our queue position surely reached). Full output: `replay_output.txt`.

Validated against the live slate of Oct 10: the replay reproduces the four 79-80c fills, HOU@DAL / ATL@IND no-fill and
both unfilled bot_2 triggers. Minute candles cannot order an 80 -> 86 jump inside one minute; such signals are counted
as no fill (conservative; ATL@IND live).

| | touch | through |
|---|---|---|
| bot_1 signals / fills / W-L | 23 / 18 / 14-4 | 25 / 19 / 15-4 |
| bot_1 P&L | -$1.56 | +$168.82 |
| bot_2 triggers / fills | 9 / 4 (0 wins) | 9 / 2 (0 wins) |
| bot_2 P&L | -$96.09 | -$66.52 |
| total | -$97.65 | +$102.30 |

Reading: bot_1 won ~78% of filled trades (the research base rate is ~80%), so a win pays ~+$32 and a loss costs
~-$124 at this size: four losses (OKC 10/6, PHX 10/7, NYK 10/8, PHX 10/5 partial) erase about fifteen wins.
Net is roughly break-even, consistent with the tape study's "no demonstrated edge". bot_2 had no winning fill in
the preseason (small sample: 2-4 fills).
