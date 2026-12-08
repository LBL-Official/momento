# Media-timeout decision chain: first run on real games (2026-12-03)

Research only; no orders. Script: `lcommon/chain_replay.py` (`python -m lcommon.chain_replay`). Store: `~/MomentoArchive/ncaab/machine/live/chain_2026-12-03/chain.jsonl`.

**Receipts are RECONSTRUCTED** (archive wallclock + lag), not recorded poller stamps. Every row carries `pit_basis = reconstructed`. This exercises the chain mechanics on stored games; it is not evidence of live timing.

Setup: 40 EVAL games (`sample_games(prep, 40)`, outcome-blind), plays from the STRYKE-NCAAB DuckDB (read-only, 1 GB memory limit), M1 contract via `M1Provider` (as in `lcommon/replay.py`), methods L3 and L8. One game had too few plays (< 150) and was skipped, so 39 games are in the chain; no errors.

| Item | Result |
|---|---|
| Rows | 320 (about 8 per game), one per game and OfficialTVTimeOut |
| SERVED / MISSED_OPPORTUNITY | 320 / 0 (no miss reasons occurred) |
| Games with a `first_2h_media_timeout` row | 39 of 39 (exactly one each) |
| `pit_basis` | reconstructed on all 320 rows |
| Forecast status | 640 of 640 method forecasts OK |
| `verify()` | ok, n=320, head 67044182ac60... |
| Re-run | appended 0 rows; file sha1 unchanged (531d60d7...) |
| Deadline margin (deadline - ready) | min 4.98 s, p05 59.0 s, median 90.0 s, max 90.0 s; 19 rows below 89.9 s (play resumed before the 90 s cap) |
| Method runtime | median 0.4 ms, max 15.5 ms |

Caveats: all 320 served is expected here because the forecasts take milliseconds against a 90 s deadline; the chain's miss paths are exercised by `live_tests/test_chain.py` with an injected slow runtime, not by this replay. The tightest margin (4.98 s) is set by play resuming 5 s after the receipt, which also leaves it served. Real hosts, real receipt lag and contract compute time (done before the trigger here) are untested.
