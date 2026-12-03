# NCAAB injuries / availability LISTINGS (2026-12-03)

Research only; GET-only, public pages, no logins/paywalls/bot walls touched; headline + excerpt + link only. Stdlib daemon (`bin/injuries`), SQLite store
(`~/MomentoArchive/ncaab/injuries/injuries.sqlite`), reader + calibrated table for `ncaab/machine/availability/signals.py`. **Not installed anywhere
long-running** (hz-1 install needs owner approval; run `bin/injuries daemon` locally to try it). Never touches NBA `machine/` / `stryke/` / bots.

## Survey (what is reachable, measured 2026-12-03)
| Source | Verdict |
|---|---|
| ESPN `/injuries`, team `/injuries`, core API injuries, roster `athletes[].injuries` + `status` (all 365 rosters, 5,577 athletes), game `summary.injuries` | **Empty / all "Active".** Kept only as an id spine + canary (`espn_roster`). |
| **Covers.com NCAAB injuries page** (`/sport/basketball/ncaab/injuries`, robots OK) | **Works.** One page, all 365 teams, ~110-125 listings/day: status (Out/Questionable/Doubtful/Probable) + body part + status date + blurb. State source, ~47 h median lead, but sparse and slow to change. Players need name mapping onto ESPN (initial + last, per team; 94% map). |
| **RotoWire CBB player news via Bluesky `rotowirecbb.bsky.social`** | **Works.** Public AppView (no login), uncached, `createdAt` = publish time, history back to 2026-10-14 (500 posts) so it is measurable. ~40% of posts are status items ("X: Questionable vs. MSU", "Ruled out Wednesday", "Officially available"). Median lead ~1.6 h (game day). Resolved by full name across rosters (97% unique). RotoWire RSS has only 5 items and the site's news page is recaps + paywalled analysis: not used. |
| CBS Sports / Fox injury pages | CBS is JS-rendered (no data in HTML), Fox 301s: not used. |
| NCAA.org | No injury data (rss = articles). Team/conference sites, Rothstein etc.: not built (no stable public machine-readable listing; Bluesky handle guess for Rothstein 400s). **Not surveyed deeply: team X/Instagram, school PR.** |
| Wayback Machine of Covers | 4 snapshots since 11-03 (11-09, 11-11, 11-18, 11-19): used as a capture-time PIT proxy to measure Covers retrospectively. |

## Built
- `sources/covers.py` (diff full page each poll: new listing / changed revision / `CLEARED` on removal; refuses to diff a page that parses < 20 items), `sources/rotowire_bsky.py`, `sources/espn.py`, `vocab.py` (OUT / DOUBTFUL / QUESTIONABLE / PROBABLE / UNKNOWN; "available/expected to play" = PROBABLE with `detail='confirm'`; recap posts dropped), `names.py`, `store.py`, `run.py`, `calibrate.py`, `hook.py`.
- Store is append-only: every fetch logged (url, time ns, status, bytes, etag, sha256, n_items, error); every CHANGED revision kept (`UNIQUE(source, skey, rev_hash)`); `receive_ts_ns` = our fetch time (live). Backfilled rows (`backfill=1`) use the source publish time (Bluesky) or Wayback capture time (Covers).
- Cadence: Covers 300 s (ETag, 1 page), Bluesky 60 s, roster walk daily (0.5 s gap). Commands: `bin/injuries {roster|poll|daemon|backfill-bsky|backfill-wayback|status}`.
- Reader: `store.status_asof(con, athlete_id, tip_ns)` = newest revision received **strictly before tip** (events expire after 72 h; Covers stands until `CLEARED`). `hook.py`: `STATUS_TABLE` (from `status_table.json`) and `p_plays_from_listing(athlete_id, tip_ns)`; None = no listing. Wiring `signals.py` is the model session's edit: `from ncaab.injuries.hook import STATUS_TABLE, p_plays_from_listing` (not done here).
- Tests: `python3 -m unittest ncaab.injuries.tests.test_injuries` (parse, mapping, dedupe, revision, CLEARED, PIT strictly-before, expiry, backfill, hook).

## Evidence (2026-27 only; truth = box-score minutes in STRYKE-NCAAB through 11-30; team games with >= 6 players played; `calibration_2026-12-03.json`)
**P(plays | newest status before tip)** (union of both sources, 72 h window; Wilson 95%):
| status | n | P(plays) | 95% | DEV <=11-17 -> EVAL 11-18..30 |
|---|---|---|---|---|
| OUT | 127 | 0.024 | 0.008-0.067 | 2/73 -> 1/54 |
| DOUBTFUL | 3 | (0.33) | too few | not calibrated |
| QUESTIONABLE | 52 | 0.365 | 0.25-0.50 | 12/37 -> 7/15 |
| PROBABLE / confirmed available | 43 | 0.93 | 0.81-0.98 | 19/21 -> 21/22 |
Listings are **accurate when they exist**: an OUT listing is almost never wrong, QUESTIONABLE is a coin flip (~1 in 3).

**Share of absences that ever got a listing before tip** (the honest headline; absent = appeared in an earlier game, minutes 0 now; rotation = >= 10 min per team game incl. zeros):
| | absences | listed OUT/DBT/Q before tip | share (95%) |
|---|---|---|---|
| rotation, any source | 1,164 | 51 | **4.4%** (3.3-5.7) |
| rotation, Bluesky only | 1,164 | 39 | 3.4% |
| rotation, Covers only (Wayback windows only: 359 absences) | 359 | 14 | 3.9% |
| rotation, both, inside Wayback windows | 359 | 28 | 7.8% (5.5-11) |
| all absences incl. bench | 7,102 | 73 | 1.0% |
~95% of rotation absences (mostly coach decisions, undisclosed, or never announced) have no public listing; for most a listing arrives on game day (Bluesky median 1.6 h before tip; Covers ~47 h but slow). Covers numbers use 4 snapshots, so its true coverage and lead are uncertain; the live daemon will measure them.

## Blocked / caveats
- Listing coverage is structurally small: even a perfect parser captures ~4-8% of rotation absences. Absence from the box score cannot separate injury from a coach's decision, so the denominator mixes both.
- n is small (OUT 127, Q 52, PROBABLE 43, DOUBTFUL 3); only OUT/QUESTIONABLE/PROBABLE are tabled. Refit (`calibrate.py`) after a few weeks of live polling; backfilled receipt = publish time under-states live lag.
- Truth data ends 11-30 (the Dec-1 db copy); ESPN spine = today's rosters (a mid-season transfer keeps the new team); 16 Covers + 7 Bluesky listings unmapped (names not on ESPN rosters).
- Nothing deployed to hz-1, nothing wired into a model; a college listing source with real coverage (team sites, beat reporters) would be new work.
