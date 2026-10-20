# ROLLER live evaluation (FIRST78_67)

Read-only evaluation of one day's NBA games against the registered 2026-27
season strategy, FIRST78→67
(`research/season_strategy/2026_27/FIRST78_67_OFFICIAL_V1.json`). Consumer:
the MOMENTO TERMINAL ROLLER-01 Opportunity Queue.

```text
RESEARCH_ONLY · SHADOW · CANDLE_PATH_NOT_FILL
LIVE EXECUTION = FALSE · NO ORDERS · NO WRITES
A QUEUE ROW IS NOT AN ORDER, AN INTENT OR A FILL
```

```text
GET /momento/live-evaluation?date=YYYY-MM-DD    (ROLLER research API :8791)
  → Momento Desk GET /api/slate (127.0.0.1:8787)         games, live quotes
      fallback: Kalshi public GET /events, /events/{e}
  → Kalshi public candlesticks (1-minute; hourly bounds)  rule input
  → Kalshi public live_data basketball_game              game clock
  → /choosin-texas/first78?variant=67 (in process)       historical S / EV
```

`date` defaults to today in America/Los_Angeles (the artifact's zone and the
desk's "today"). A bad date is HTTP 400 `BAD_DATE`.

## Surfaces

| Piece | Path |
|---|---|
| Module | `ROLLER/roller/momento/live_eval.py` |
| Route | `ROLLER/scripts/terminal_api.py` (`/momento/live-evaluation`) |
| Rule code (reused, unchanged) | `ROLLER/roller/choosin_texas/first78/eligibility.py` (`find_entry`, `stop_after`) |
| Tests | `ROLLER/tests/test_momento_live_eval.py` |
| Terminal adapter | `terminal/backend/terminal_gateway/adapters/roller.py` (`roller.opportunities`) |

## What it evaluates

Parameters come from the artifact (through `momento/registry/season_strategy.json`):
entry 78, stop 67, NBA slices Q2 / Q3, selection `CONTRACT_WISE_FIRST`. Per
contract it runs the research functions on Kalshi 1-minute YES-bid closes:

- **Entry**: the contract's *first* quality minute close at or above 78 after a
  quality close below 78. If that first up-cross falls outside Q2/Q3 the
  contract is consumed for the game (`CONSUMED_OUTSIDE_SLICE`). A first quality
  close already at or above 78 is `EXCLUDED_UNPROVEN_FIRST`.
- **Stop**: a strictly later quality close at or below 67. A low at or below 67
  inside the entry bar is `intrabar_ambiguity`, not the stop.
- **Selection**: per game, the earliest in-slice entry (then contract id).

`queue_status` per contract, in queue order:

| Status | Meaning |
|---|---|
| `TRIGGER_MET_NOW` | The newest settled close is the in-slice entry signal (≤ 120 s old). |
| `ARMED_IN_SLICE` | Seen below 78, game in Q2/Q3 now: a close ≥ 78 would be the entry. |
| `ENTERED_HOLDING` | Selected entry earlier; no close ≤ 67 since. Hold to settlement. |
| `ARMED_WAITING_FOR_SLICE` | Seen below 78, game not in Q2/Q3 (pregame, Q1, break). A cross now would consume the contract. |
| `STOPPED` | Selected entry, then a close ≤ 67. |
| `EVALUATING` | History not fully read yet (first call after a restart). |
| `CLOCK_UNAVAILABLE_AT_SIGNAL` | Crossed, but no clock evidence for the signal minute. |
| `NOT_SELECTED_LATER_CONTRACT` / `GAME_ALREADY_SELECTED` | The other contract was selected first. |
| `NO_QUALITY_CLOSE_YET`, `CONSUMED_OUTSIDE_SLICE`, `SLICE_PASSED`, `EXCLUDED_*` | No entry possible. |

Distance to trigger is `78 − last quality close` (`distance.cents_to_trigger`),
with the game's period and clock. `live_quote` (desk or Kalshi) is shown for
context; its `bid_at_or_above_trigger` is not the trigger.

Evidence: the 78/67 cell of `/choosin-texas/first78?variant=67` for NBA Q2 and
Q3 (`evidence.nba_q2`, `evidence.nba_q3`) and all slices. It is the historical
derived-four book (FIRST80-conditioned 2025-26 membership N=936, 854 qualified
up-crosses), candle path, fee applicability unverified. It is not a forecast
for this game.

## Where the live trigger differs from the research definition

AGENTS.md: prospective observation follows the candle-close signal; a
live-quote trigger is a separate specification. This route follows the candle
close. Differences that remain (also in the payload under
`differences_from_research_definition`):

1. **Clock.** Research snaps the signal minute to a modeled PBP clock. Live uses
   Kalshi `live_data` observations taken when the route is called: the nearest
   observation within 90 s of the signal (NBA-001's rule); otherwise a sound
   bound (signal before the Kalshi milestone start → pregame; observations on
   both sides in the same quarter; a later Q1 or earlier Q4 observation). Else
   `CLOCK_UNAVAILABLE_AT_SIGNAL`. Observations live in process memory: a cross
   that happens while nobody calls the route can stay unresolved. Once resolved,
   a signal's slice is kept.
2. **Bars.** Kalshi public candles, settled bars only (end ≥ 5 s ago), instead
   of the warehouse. The quality filter is the research one.
3. **History.** Read from the market's open, sparsely: an hour is read at
   1-minute resolution only when its hourly YES-bid high / low / volume could
   change the rule state (before the first quality close: volume > 0; armed:
   high ≥ 78; entered: low ≤ 67), plus the last two hours. Hourly candles are
   used only once the hour ended ≥ 120 s ago. Kalshi's hourly bounds were
   checked against minute data (no violation in ~10 k minutes; volumes sum
   exactly), and the result equals a full minute scan on 24 settled 2026
   preseason contracts and on 120 random paths in the tests.
4. **NBA-001 top-out.** NBA-001 skips entries at or above 85. That is an
   execution-contract field, not the registered strategy: shown as
   `signal.nba001_top_out_85`, never applied.
5. **Season window.** The artifact window is 2026-11-01 … 2027-04-01. Dates
   outside it carry `OUTSIDE_REGISTERED_SEASON_WINDOW`.
6. **Scope.** NBA (`KXNBAGAME`) only. NCAAB H1_2 / H2_1 is not evaluated here.

## Timing and load

- The route answers within 1.5 s. A refresh that is not done by then keeps
  running on one background thread and the next call reads it. The first call
  after a restart is usually `PARTIAL` with `EVALUATING` rows; on 2026-10-20 a
  cold slate of three games finished in the background in 1–5 s.
- Warm call: one live_data GET per game and one batched
  `GET /markets/candlesticks` for every contract's last two hours, plus one
  hourly batch per hour. Full answers are cached 10 s.
- Kalshi requests are spaced ≥ 60 ms apart (≤ ~16/s) from this machine's IP.
  Nothing is sent from the production host.

## Response status

| `status` | Meaning |
|---|---|
| `OK` | Every contract evaluated on complete history. |
| `PARTIAL` | Some rows `EVALUATING`, or a source error (see `source_errors`). |
| `WARMING_UP` | First call, game list not read within the budget. |
| `NO_GAMES` | No NBA game for the date. |
| `SOURCE_UNAVAILABLE` | Neither the desk nor Kalshi answered for the game list. |

## Run

```text
cd ROLLER && .venv/bin/python scripts/terminal_api.py
curl 'http://127.0.0.1:8791/momento/live-evaluation?date=2026-10-20'
.venv/bin/python -m pytest tests/test_momento_live_eval.py -q
```

## Do not

- Add an order path, a signed request or a file write to this route.
- Change the artifact, `first80.py`, the 80/40 book or `eligibility.py` from here.
- Touch `momento-nba-001` / `momento-live` or what feeds their binaries.
- Read a queue row as a fill, an intent or live EV.
