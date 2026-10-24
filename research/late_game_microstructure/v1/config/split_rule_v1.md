# Split rule v1 — written 2026-10-24 04:51Z, BEFORE any price, return or trade outcome was examined

Scope: 2026-27 NBA **regular-season** games (league gameId prefix `002`) that are final and were captured live by
the archive host's WebSocket collector. No preseason, no prior season, no synthetic or REST-reconstructed books.

## Eligibility (data completeness only)

A game is eligible when ALL hold, checked from the replayed tapes without looking at prices or returns:

1. League feed shows the game final (an `end`/`game` period-end action of the last period, or box score status 3).
2. Both `KXNBAGAME` winner markets have ONE exact book generation (snapshot-started, no sequence gap /
   reorder / disconnect / negative quantity) that spans from the first-seen start of the 4th quarter to 60 s
   after the first-seen final buzzer.
3. League play-by-play polling for the game has no interval > 5 s during the 4th quarter / overtime.
4. No collector `DROPPED_BACKPRESSURE`, process restart or rec_idx hole inside that window.

## Holdout (out-of-sample, OOS) — chronological

The 5 eligible games with the latest scheduled tip time (ties: later first-seen final buzzer first, then
`game_key` ascending) form the OOS set, **after one pre-declared exclusion**:

* `KXNBAGAME-26OCT23NOPUTA` (NOP @ UTA, 2026-10-24 01:30Z tip) is EXCLUDED from the OOS set. The owner's request
  arrived ~04:30Z on 2026-10-24, minutes after that game's close finish, and cites watching the closing seconds of
  Utah Jazz games. A game that plausibly generated the hypothesis cannot test it. It is kept in the development set,
  flagged `hypothesis_source = true`, and every development result is also reported without it.

All other eligible games form the development set (chronological validation inside it). No game moves between sets
after this file is written. OOS outcomes are not loaded by any development script (`lgm.data.load(..., oos=False)`
raises if an OOS key is requested); OOS evaluation runs only after `config/frozen_specs_v1.json` exists and its
SHA-256 is recorded in the OOS report.

## Amendment A1 — 2026-10-24 04:54Z (still before any price / return / trade outcome was examined)

Criterion 3 is replaced. Measured on the feed tapes only: every one of the 28 regular-season games has league
play-by-play poll gaps > 5 s in the 4th quarter (host agent cadence; max gaps 66–526 s), and first-seen lag of made
baskets vs the league's `timeActual` has a 9–120 s median per game. Criterion 3 as written would exclude every game,
so it measured the poller, not the data the study depends on. New criterion 3: the latest revision of the league
play-by-play contains the game through its `game end` action with `timeActual` stamps for 4th-quarter / overtime
actions. Consequences fixed now: game state (clock, score, possession) at wall time T is labelled ex post from
`timeActual` of the latest non-removed revision; the first-seen (live-observable) state is used only in a
sensitivity analysis. A live implementation would need a faster clock/score source than the archive's poller.

## Amendment A2 — 2026-10-24T05:09Z (before any price / return / trade outcome was examined)

Criterion 2 is restated. Measured from the replayed books (structure only): every game's two winner books are a
single SUBSCRIBE-started exact generation through the game; the generation ends when the exchange clears the settled
market's book (the collector's next snapshot is empty / one-sided, flagged SNAPSHOT_MISMATCH), 31–248 s after the
league's final-buzzer `timeActual`, which is before or near the first-seen buzzer + 60 s. Book data after the
market is settled is not needed: a position still open then is valued at settlement. New criterion 2: both winner
books are one exact generation from the 4th-quarter start to the final buzzer (league `timeActual`) + 30 s, or to
the exchange's post-settlement clearing if that comes first after the buzzer.
