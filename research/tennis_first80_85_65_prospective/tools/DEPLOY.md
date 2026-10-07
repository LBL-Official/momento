# Deploying the tennis collector (autonomous capture)

Nothing here runs automatically. Capture needs a **dedicated Kalshi API key for the archiver**, which the study's analysis code never uses and
which this repository does not create or guess; `tfx.deploy` only checks its *shape* (exists, mode 0600, three key names) and never prints a value. The archive collector's convention is `~/.kalshi/archiver.json`:

```json
{ "environment": "production", "api_key_id": "...", "private_key_pem": "-----BEGIN ... -----" }
```
(mode `0600`; production *market data* only; create a read-only key for it in your Kalshi account. The existing `~/.kalshi/demo.json`
and `private_key.pem` are NOT used.)

## Step 0: create the key (you, in your Kalshi account; nothing here can or will do this for you)

The WebSocket refuses unauthenticated connections (HTTP 401, verified), so a key is required. Kalshi's docs describe key *types* only: I
found **no read-only scope**, so treat this key as able to trade. Mitigations: it is dedicated and revocable; the collector has no order
code and a three-command allowlist; the study never loads it; consider a Kalshi subaccount with minimal funds.

1. Kalshi -> account / API keys (docs: https://docs.kalshi.com/getting_started/api_keys) -> create a key of type **RSA** (NOT Ed25519:
   the collector signs RSA-PSS only). Kalshi shows the private key PEM once: download it, note the key id.
2. In your own terminal:
   `tools/make_archiver_secret.sh --pem ~/Downloads/<the-downloaded>.pem`   (prompts for the key id with hidden input; writes
   `~/.kalshi/archiver.json`, mode 0600, never prints a value, refuses Ed25519, refuses to overwrite). Then delete the downloaded PEM.
3. Tell the assistant "key is in place". It checks only the file's shape (`tfx.deploy` reports exists / mode / three key names / environment).

## Steps

```bash
cd research/tennis_first80_85_65_prospective

# 1. build the unmodified collector into a private target dir and hash its source
tools/hash_collector.sh      # re-hash the CURRENT collector source (it is shared and can change; record any change in CHANGELOG_AFTER_FREEZE.md)
tools/build_collector.sh "$HOME/MomentoArchive/tennis-runtime/build/target"

# 2. dry run: prints the layout, secret SHAPE check (no values), both plists and the launchctl commands
PYTHONPATH=src ../../ROLLER/.venv/bin/python -m tfx.deploy --secret ~/.kalshi/archiver.json

# 3. install + start (copies src/ and the binary to ~/MomentoArchive/tennis-runtime, writes plists, launchctl bootstrap)
PYTHONPATH=src ../../ROLLER/.venv/bin/python -m tfx.deploy --apply --secret ~/.kalshi/archiver.json \
    --collector-binary "$HOME/MomentoArchive/tennis-runtime/build/target/release/momento-tape"
```

Everything the jobs touch lives under `~/MomentoArchive` (launchd cannot read `~/Desktop`):

| path | purpose |
|---|---|
| `~/MomentoArchive/tennis-2026-27/tape/{kalshi,rest}` | append-only hash-chained tapes (raw truth) |
| `.../registry/games/` | what the collector subscribes (written by the agent) |
| `.../metadata/*.jsonl` | match metadata, series fee snapshots, discovery audit (append-only) |
| `.../health/{collector,tennis_agent,coverage}.json`, `.../alerts/alerts.jsonl` | heartbeats, alerts |
| `~/MomentoArchive/tennis-runtime/{bin,src,INSTALL.json}` | the installed copies the services run |
| `~/MomentoArchive/logs/tennis-{collector,agent}.log` | service logs |

## Operating

* Health: `PYTHONPATH=src ../../ROLLER/.venv/bin/python -m tfx.coverage --write` (exit 1 if the collector is disconnected or live-state polling is stale).
* Stop cleanly: `touch ~/MomentoArchive/tennis-2026-27/health/STOP` (collector) and `.../health/TENNIS_AGENT_STOP` (agent), or `launchctl bootout gui/$UID/com.momento.tennis.collector`.
* Load: one extra WebSocket connection on the account and about 1 request/second of public REST (`/live_data/batch` of 100 matches per call every 10 s, plus discovery every 2 minutes).
* Disk: a few hundred MB to a few GB per day (zstd tapes). The collector warns / halts at the archive's thresholds.
* Laptop sleep creates tape gaps (`HOST_SLEEP_GAP`); they are detected, counted and excluded, never filled. Keep the machine awake while matches are live (the collector spawns `caffeinate`).
* `--subscription-mode shared` (default, the archive's tested mode) carries every market on one subscription: a sequence gap blanks all books until each resnapshots. If gaps are frequent switch to `per_game` and log it in `CHANGELOG_AFTER_FREEZE.md` (an operational change, not a strategy change).

## Analysis (anytime, read-only)

```bash
tools/run_all.sh                      # tests -> ledgers -> reports -> freeze verification
research/replay_tennis_first80 --market <TICKER>
```
