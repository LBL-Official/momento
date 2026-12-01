# momento-gap — halftime pace gap on STRYKE / MACHINE, NCAAB and NBA (research)

Interactive explorer for the NCAAB halftime pace-gap study (`research/ncaab_1h_pace_gap_notebook/`), rebuilt as a static
browser app in the spirit of `momento-replay/` and extended with **MACHINE-NCAAB** run from each archived halftime state.
Research only. Submits nothing. Not deployed anywhere.

## Run

```bash
cd momento-gap
uv run --python 3.12 --with numpy --with pandas --with pyarrow --with pyyaml python build.py private   # needs ~/MomentoArchive/gap/private/pack_private.json
python3 serve.py private            # http://127.0.0.1:3791  (company-only, red banner); NBA at ?league=nba, or use the NCAAB / NBA switch in the header
python3 build.py public && python3 serve.py public --port 3792   # http://127.0.0.1:3792  (model + ESPN only)
```

Leagues: `ncaab` and `nba`. NBA extras: `nba_states.py` (halftime states from the NBA play-by-play mirror, regular seasons 2025-26 and 2026-27) and `nba_tape.py` (PRIVATE: the archive's tick-level KXNBATOTAL top-of-book from S3 `normalized/topbook`, `plan` / `pull` / `build`; owner-approved read of about 19 GB, about $1.70 egress, 2026-12-01) and `ncaab_tape.py` (PRIVATE: the NCAAB ladder timeline from the momento-replay game packs) .

Tests: `uv run --python 3.12 --with pytest --with numpy --with pandas --with pyarrow --with pyyaml python -m pytest tests -q`

## The two data layers (hard constraint)

Until Kalshi authorises it in writing, nothing Kalshi-derived is published (AGENTS.md; `docs/operations/KALSHI_PERMISSIONS_REQUEST.md`;
MARKET REPLAY stays private).

| Layer | Contents | Where it lives |
| --- | --- | --- |
| PUBLIC | ESPN first-half box, PPA / xPA / luck, the NCAA rules context, MACHINE-NCAAB distribution of the final total, the model's own pace gap, MACHINE vs a public statistical baseline | `export/pack_public_<league>.json` (committed), `dist/public/` |
| PRIVATE | Kalshi ladder, market-implied total and gap, NO bid / ask, spreads, tickers, fills, market-vs-MACHINE scores | `~/MomentoArchive/gap/private/pack_private_<league>.json` (outside the repo), `dist/private/` (git-ignored) |

`python build.py public` emits no market code, no market fields and no market text; `tests/test_gap.py` greps the output for the
forbidden tokens and for every private ticker. `build.py private` refuses to run without both private packs.

## Pipeline

1. `run_machine.py grid <league>` — DEV-only config grid for the MACHINE halftime run (ratio of 2H to 1H possessions, weight on observed 1H pace, shrink of 1H shooting). Chosen by mean CRPS of the 2H-points forecast on DEV; EVAL is never used.
2. `run_machine.py final <league>` — chosen config + a pace shock measured on DEV, 4,000 paths per game, every game with an ESPN box (`~/MomentoArchive/gap/runs.pkl`).
3. `build_packs.py <league>` — scoring (CRPS, calibration, strike-level Brier / log loss, game-clustered bootstrap) and the two packs.
4. `build.py public|private` — static app in `dist/`.

## What MACHINE is here (maturity)

`ncaab/machine` (kernel `ncaab-machine-kernel-0.1.0`, contract `ncaab-machine-results/0.1`) is a v0 scaffold: team-level, one base state class,
PROVISIONAL college coefficients (never fitted on college data), no home-court term, no players. Rules come from the canonical `ncaab/rules`
2026-27 engine (two 20-minute halves, 1-and-1 at 7 team fouls, double bonus at 10, fouls reset at the half, 30 s shot clock). This app starts
the kernel at period 2, 20:00, with the observed halftime score; both offences use the game's own first-half rates (shrunk toward earlier-date league
rates, point-in-time) because per-team inputs do not exist yet. Runs are classified `retrospective_research`. It is a model, not a signal.

## Site integration (prepared, not merged, not deployed)

"strykemachine.com" is the owner's name for the STRYKE + MACHINE web presence: the repo only shows it as the planned domain for the live-slate
page (`momento-nba/deploy/vercel/README_DEPLOY.md`) and as a hostname placeholder (`momento-replay/deploy/Caddyfile.snippet`). The live sites are the two
Astro projects in `momentosystems-web/`: `sites/machine` (machine.momentosystems.com) and `sites/stryke` (stryke.momentosystems.com).

Ready-to-merge branch: `feature/gap-halftime-page` in `momentosystems-web` (worktree `~/MomentoArchive/worktrees/msw-gap`, based on `origin/main` 23d3c5c, one commit,
not pushed). It adds only `sites/machine/public/gap/` (the PUBLIC build; Astro serves `public/` as is, so the page appears at `/gap/`). No layout, nav or
page file changed and nothing links to it. To refresh it: `python build.py public`, copy `dist/public/*` over `sites/machine/public/gap/`.

Before merging: (1) the owner's go; (2) the sites currently answer 503 with the Dec-1 launch notice (`src/middleware.ts` OFFLINE), so `/gap/` is also behind it; (3) the PRIVATE build must never be
copied there: it carries Kalshi-derived data and stays blocked until Kalshi authorises it in writing (an authorised version would need a login, e.g. the
HTTP-Basic pattern of `replay/deploy/hetzner`); (4) the public pack redistributes ESPN box-score numbers: confirm that is acceptable before it goes public.


## NBA specifics and what differs from NCAAB

- **State:** halftime = end of Q2, start of period 3, 24 of 48 minutes; marks at 18/12/6/2 minutes left; gap = I/S - 2 as before. Box inputs include observed turnovers and offensive rebounds.
- **Rules:** a provisional NBA `ConfigRules` (4 x 12 min, 24 s clock, penalty from the 5th team foul per quarter, fouls reset each quarter and each OT). Not a canonical rules engine; the last-two-minutes penalty rule and OT foul carry are not modelled.
- **MACHINE:** the NCAAB v0 kernel with NBA rules and PIT-estimated rates. It is NOT the STRYKE-driven NBA MACHINE (that needs STRYKE live inference, which is not ready), so it does not use players, lineups or rotations.
- **Split:** DEV = 2025-26 regular season (config chosen on every 3rd game), EVAL = 2026-27 regular season through 2026-11-11 (the local play-by-play stops there). Market comparison exists only for 2026-27 games whose ladder was fetched.
- **Market layer (both leagues, order book):** the archive's top-of-book NO bid / ask by strike, sampled at the first two-sided quote within 60 s of every game minute (NCAAB from the replay packs, ~1 Hz; NBA from the S3 topbook ticks), kept as a per-game timeline: ladder heat-strip, implied total with band, spread, ladder at the scrubbed minute. Depth beyond the best level is not in these sources. The NCAAB half-time ladder used for the fill P&L is still the study's frozen panel.


## Deployed: StrykeMachine pace-spread (hz-1, 2026-12-01)

Owner decisions 2026-12-01: served from momento-hz-1; no password; the full order-book layer is published (the owner states Kalshi confirmed authorisation the week before; the written reply should be filed next to
`docs/operations/KALSHI_PERMISSIONS_REQUEST.md`, and AGENTS.md still says "pending" until it is).

- **Origin:** `deploy/hz1/deploy.sh` builds `dist/full` (page + both leagues' packs, no red banner), rsyncs it to `/var/www/pace-spread` on hz-1, installs `/etc/nginx/conf.d/momento-pace-spread.conf` (port 8082, static, GET/HEAD only, rate-limited, gzip), opens tcp/8082 in ufw, runs `nginx -t` and a graceful reload, then checks the page and both packs through the public port. Nothing else on the host is touched. Live: http://116.203.95.242:8082/ (`?league=nba`).
- **strykemachine.com:** the domain was registered 2026-12-01 on Vercel DNS and Vercel's project is the slate page in `momento-nba/deploy/vercel`. That kit now has a rewrite `/pace-spread/*` -> the hz-1 origin, a redirect `/pace-spread` -> `/pace-spread/`, and a "Pace spread" link injected into the built slate page header (`build.py`; `web/slate.html` is untouched). It takes effect when the owner runs the Vercel deploy (`SLATE_DATA_BASE=... python3 build.py && vercel --prod` in that folder); no Vercel CLI or login exists on this Mac.
- **Order-book extras:** per-minute ladder heat-strip, implied total with band, spread, ladder at the scrubbed minute, and an executable-edge table (MACHINE P(under) minus the book's price, fee included, by fill basis).
