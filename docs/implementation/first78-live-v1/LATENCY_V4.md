# Book event -> order boundary latency (V4)

Deployed 2026-10-04 09:34Z: `78999373a43bb363b6a4a0f1343e5ac3e1885666e171dc4f2728346225094f61` (previous `e06ce377…`, kept as `.bak`).
Policy `63353115…`, config `2c9e259e…`, contract `5f49aca5…` unchanged. Strategy and every safety invariant unchanged.

## Measurement boundary (what the numbers mean)
Graviton2 (Neoverse-N1, `c6g.xlarge`, the production host class), release build, 23 registered games, median of 5 runs.
"presend" = WS/book event received -> immediately before the venue call, i.e. reducer decision + admission + order spec +
intent row (encode, hash chain, write, fsync) + outbox enqueue + write governor + outbox SENDING mark + `Sending` WAL row.

| family | what it is | entry presend p50/p95/p99 | hedge presend p50/p95/p99 | no-action event p50 |
|---|---|---|---|---|
| A. CPU / in-process (tmpfs, fsync ~free) | baseline | 103.0 / 110.6 / 131.4 µs | 94.7 / 100.4 / 115.3 µs | 28.2 µs |
| A. CPU / in-process | optimized | 28.3 / 30.9 / 40.3 µs | 26.5 / 28.9 / 31.9 µs | 2.85 µs |
| A. + fat LTO, codegen-units=1 (shipped) | optimized | 26.1 / 28.8 / 39.9 µs | 25.3 / 26.9 / 29.1 µs | 2.7 µs |
| B. real disk (xfs EBS, real fsync) | baseline | 2228 / 2346 / 2412 µs | 2037 / 2153 / 2243 µs | 28.6 µs |
| B. real disk | optimized | 2072 / 2224 / 2305 µs | 1949 / 2076 / 2159 µs | 3.2 µs |

The real fsync is ~2.0 ms of the 2.07 ms (host fsync p50 1.96 ms, fdatasync identical): halving the CPU path halves family A,
not family B. The durable intent before send is not negotiable and is the lower bound.

## MLB comparison
The MLB benchmark's own annotation: strategy observe + risk approve + in-memory tracking + audit append (no fsync) + scripted send, "NO durable intent / fsync".
On the same Graviton2: MLB 35.2 / 38.7 / 42.2 µs. The earlier 26 µs MLB figure was a Graviton3 builder.

## Where the time went (profile of the baseline)
Whole-engine copy per WAL row (`Engine::clone`: 47.7% inclusive; malloc/free ~62% self), row encoding + SHA-256 (software compress), a
stat+open+write+close per outbox row, per-event probe allocations.

## Changes (all behaviour-preserving)
- `Arc<Policy>` / `Arc<Mapping>` (serde `rc`): state copies share them; JSON identical.
- Confined in-place apply with an exact `Undo`: every book/sports/depth/status update and every non-fill order event writes only its game and
  `account_clean`; only those are saved, and put back if the input is refused or the row fails to commit (nothing is published before durable).
  Fills, registrations, accounts, gaps, ticks, completions keep copy-then-commit.
- WAL row encoded in one pass (event/actions serialized once for both hash and row), reusable buffers, hex digest without `format!`; byte-identical.
- Hardware SHA-256 on aarch64 (`sha2` `asm`); same digest.
- Persistent outbox append handle (opened with the outbox), rollback via tracked length; same bytes.
- Probe bookkeeping allocates only for games with a trade.
- Recovery applies rows through the live confined path and still checks recorded actions (REPLAY_DIVERGENCE).
- Release build of this binary only: fat LTO + codegen-units=1.

## Not changed, on purpose
- Portfolio admission still recomputes from the trades: it runs only at the FIRST78 boundary and was 5 µs of the baseline row; an incremental
  aggregate would add state that must equal the recomputation for a gain below the noise. Revisit only if a profile ever shows it.
- Write governor: single-owner token bucket, 0.1 µs, no locks. No mutex/rwlock exists on the event -> boundary path.
- fdatasync vs fsync: no difference on this host. Preallocated-WAL tricks would change the file format; rejected.

## Equivalence evidence
- `equivalence_tests::golden_wal_engine_and_outbox_digests_are_unchanged`: byte-identical replay log, engine state and outbox against digests taken from the baseline.
- `encode_row_matches_the_reference_encoding`; `confined_apply_equals_copy_then_commit` (48 000 random events incl. orders, refusals and aborted commits, per-event
  state equality); `refused_confined_input_is_rolled_back_exactly`; `disk_full_blocks_the_decision_and_publishes_nothing`.
- Mutants killed: no rollback on commit failure, changed hash input, fills treated as confined, missing `account_clean` restore.
- Production WAL (11 697 tail rows) replayed by the new binary on a state copy: hash chain intact, every recorded action reproduced, no repair or quarantine.

## Incident 2026-10-04 (WS/REST convergence) and its fix
The convergence check compared the live stream book with a REST read sampled at another instant, tolerance 1c, two misses in a row forced a socket
reconnect, and a reconnect with WS authority marks every game's FIRST78 history uncertain. 754 logged disagreements in 16 h (median 3c) produced 84
reconnects and left both live games (GSW@LAC, UTA@DEN) ineligible. Empirical distribution of the quiet-window disagreement (`testdata/convergence_2026-10-04.csv`):
live games max 4c (p50 2, p90 3, p95 3, p99 4); pregame thin markets structural 14-23c (REST wide book), irrelevant to FIRST78.

Fix (`convergence.rs`): three failure classes are separate (`WS_SEQUENCE_GAP`, `WS_TRANSPORT_FAILURE` keep the sequence-safe resync/reconnect paths;
`WS_REST_CONVERGENCE_MISMATCH` is per-game evidence only). A sample is skipped if that market's top-of-book generation changed during the REST read;
quiet samples count only above 6c and only in game; 5 consecutive quiet in-game mismatches degrade that one game (latched). A degraded game with no
position gets `Input::GameHistoryUncertain` (blocks FIRST78 for that game only, never heals); with a position it is managed from fast REST. The socket is
never reconnected for a mismatch and no other game is touched.
