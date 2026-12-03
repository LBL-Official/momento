# NCAAB — STRYKE-NCAAB + NCAA men's rules engine

Part III of the NCAAB production expansion (owner directive 2026-11-02; plan
`docs/research_lab/NCAAB_EXPANSION_PLAN.md` §2, §4). Fully independent college basketball data + feature
system. The NBA systems (`stryke/`, `machine/`) are untouched; shared patterns are **recorded forks** with a
provenance note in each module, never imports from `stryke/`. Research only; submits nothing; **coverage is
never trading eligibility**. `ncaab/machine/` (MACHINE-NCAAB, Part IV) is owned separately.

## Layout

```
ncaab/
  rules/                 NCAA men's rules engine, versioned by season
    seasons/2026-27.yaml rule values + citations (official 2026-27 Rules Book + NCAA.org 2026-05-08)
    engine.py, model.py  interpretation; one YAML per season, no NBA logic anywhere
  stryke/                STRYKE-NCAAB (ESPN-primary, raw-first, PIT)
    http.py              polite stdlib client (~2.2 req/s ceiling, request_sent/received ns)
    store/raw.py         append-only revisions: every CHANGED document version kept forever + poll log
    store/db.py          DuckDB, SINGLE WRITER (flock); readers open read_only
    ingest/              espn.py endpoints; season.py checkpointed backfill; load.py normalize
    identities/          permanent ESPN-spine team/player maps (Kalshi/NCAA id slots)
    availability/        injury/availability signals (full schema, modest v1 sources)
    export.py            PIT Parquet export for featurestore (manifest + sha256)
    api/app.py           read-only FastAPI on 127.0.0.1:3011
    cli.py               ingest-season / load / identities / availability / export / daily / status
  tests/                 rules (one test per state transition), store, normalize, identities, export
  deploy/                momento-hz-1 units + install.sh + backfill.sh (systemd-run only)
  bin/ncaab-stryke       Mac launcher (api | test | any cli command)
```

Data: `~/MomentoArchive/ncaab/stryke` (Mac), `/var/lib/momento/ncaab/stryke` (momento-hz-1). Code on the
server: `/opt/momento/ncaab-src` + `/opt/momento/ncaab-venv`.

## Rules engine

Built from the official NCAA 2026-27 Men's Basketball Rules Book (`PRMBB_RulesBook.pdf`, retrieved
2026-11-02) — two 20-minute halves (5-6.1), 5-minute OTs extending the second half (5-9), AP arrow (6-3/6-4,
second half starts by arrow, every OT by jump ball), 30-second shot clock with the full Rule 2-11.6 reset
table (offensive rebound = 20 s), **the one-and-one still exists**: 7th–9th team foul one-and-one, 10th+
double bonus, per half, PC/TC fouls excluded (8-2), five-foul DQ incl. Class A technicals (4-12), timeouts
(5-14.8/.10), media timeout marks 15/10/5 or 16/12/8/4 (5-14.10.c), coach's challenge (11-4: one per game,
+1 final on an overturn, requires a timeout) and appeals (11-5). 2026-27 administration changes verified from
NCAA.org (2026-05-08): the 10-second backcourt count is called **when the shot clock reaches 19** (was 20),
and **the game clock must run before a second consecutive media timeout**. Every rule group carries `sources`.

## Point-in-time semantics

Every fetch records `request_sent_at_ns` / `received_at_ns`; every changed revision is kept (append-only).
Game rows carry `pit_known_at_ns` + `pit_basis`: `recorded` (true receipt, live-forward), `reconstructed`
(backfill: last play wallclock + 3 h), `reconstructed_schedule`. Feature sets join on `pit_known_at_ns` only.

## Feature store (league: ncaab)

Registry YAMLs `featurestore/registry/ncaab_*.yaml`; sets `featurestore/sets/ncaab_*`; outputs
`/var/lib/momento/fs/offline-ncaab/<set>/<def_hash>/`; `featurestore/core` reused unchanged, zero shared
feature definitions with the NBA sets. v1 groups (all pregame; live groups are a later phase):
`ncaab_team_strength` (ridge-shrunk adjusted efficiencies + tempo + SOS + chronological evaluation vs the
home-court baseline), `ncaab_possession_profile` (four factors, EB-shrunk to the as-of league mean),
`ncaab_rotation_profile` (minutes HHI, bench dependency, lineup uncertainty), `ncaab_schedule_context`
(rest/density/site/altitude). Tests: `featurestore/tests/test_ncaab_sets.py` (future-scramble + byte
determinism + shrinkage sanity).

## Server schedule (momento-hz-1, momento-apps.slice, Nice 19, MemoryMax 1280M)

- `momento-ncaab-stryke-evening.timer` 01:10/03:40/05:50 UTC — live-forward current-season sweep
- `momento-ncaab-stryke-daily.timer` 14:40 UTC — full nightly (ingest, load, identities, availability, export)
- `momento-fs-ncaab-{team-strength,possession-profile,rotation-profile,schedule-context}.timer`
  15:30/15:50/16:10/16:25 UTC
- Historical ingest ONLY via `systemd-run --slice=momento-apps.slice -p MemoryMax=1280M -p RuntimeMaxSec=...`
  (`deploy/backfill.sh`), `free -m` checked first; stop at < 25 GB free on /.

## Known gaps (v1)

- On-floor lineup/substitution reconstruction from PBP (starters come from the box; sub events are stored in
  `plays`).
- Travel distance (no venue coordinates in the ESPN site API); altitude is a curated city list.
- Official team/conference announcement scrapers (availability v1 = ESPN injuries + box DNP signals);
  coaching-change feed (no public machine-readable source found).
- Kalshi ticker mapping (identity slots exist; the mapping belongs to the archive/market side).
- ESPN historical play wallclocks are coarse (batched) for backfilled seasons — pit_basis says `reconstructed`.
- Women's ruleset / model family: schema has the `league` column; no women's YAML yet.
