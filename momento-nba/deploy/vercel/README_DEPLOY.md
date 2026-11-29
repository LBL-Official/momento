# Deploy the slate page to Vercel (owner steps)

## PUBLIC MODE (read first)

Any public deployment is **PUBLIC MODE: forecasts only**. This is the default of `build.py` (it writes
`window.PUBLIC_MODE = true;` into config.js) and the build refuses to produce a deploy without it unless you pass the
explicit `--private` flag (for a non-public, access-controlled host only). In public mode the page shows the banner
"Forecasts only. No market prices are shown. Development-grade models.", hides every Kalshi / Pinnacle / signal element
(SIGNALS strip, gap columns, Kalshi cells, drift panel, Pinnacle column, signal toggle, L5 grid cells and label, quote
ages) and never requests `kalshi_data.json` or `drift_families.json`.

**The data base MUST be the PUBLIC feed, never the private one.** The public feed is a separate directory
(V1 feed-sync writes `/var/lib/momento-v1/feed-public/`) produced by
`python3 bin/public_feed_filter.py --in <private feed dir or web/> --out <public feed dir>`. The filter drops every
Kalshi- and Pinnacle-derived field, omits `kalshi_data.json` and `drift_families.json`, omits any file with no schema
rule, scans its own output and writes nothing if the scan fails. The hosted page also hides the UI, but the filter is the
real control: do not point a public page at the private feed.

**Why (owner decision needed to change it).** No written Kalshi authorization exists (V1: market_inventory/PERMISSION_QUESTION.md,
AGENTS.md, D-OWNER-2026-10-29), and the Kalshi Data Terms prohibit public display and derivative use. Pinnacle values are
sportsbook-terms data, private. So Kalshi- and Pinnacle-derived values, and anything computed from them (gaps, signals,
drift, the market-informed L5 cells), stay on the private local page (:3761). Showing any of it publicly is an OWNER
decision that requires written provider permission first; until then the owner's Dec 1 spec stands: forecasts only,
served as static JSON.

Local preview of public mode on the private server: `slate.html?public=1` (honoured only while config.js has
`PUBLIC_MODE = false`; it is ignored in a built deploy). Point it at filtered output for a faithful check.

## Deploy

Static site only (slate.html + config.js + logo.png), no functions. Data is fetched
cross-origin from the PUBLIC feed (filter: bin/public_feed_filter.py; publisher: bin/publish_feed.py or feed-sync;
nginx CORS: deploy/vercel/nginx_cors.conf.example).
Prereq: `npm i -g vercel`, and the feed URL already serving the JSON with CORS allowing your Vercel domain.

```
cd /Users/user/Desktop/Momento/momento-nba/deploy/vercel
export SLATE_DATA_BASE=https://<feed-host>/nba/     # where the PUBLIC (filtered) feed is served
python3 build.py                                    # PUBLIC_MODE=true; writes public/ (slate.html, logo.png, config.js)
# python3 build.py --private                        # private-only deploy (Kalshi/Pinnacle UI); never on a public URL
vercel login
vercel link                                         # root directory = deploy/vercel
vercel --prod                                       # uploads public/ (vercel.json: outputDirectory=public, no build)
```
Then in the Vercel dashboard add the domain (strykemachine.com; for /nba either a dedicated
subdomain or a rewrite on the main site to this deployment). Only relative asset paths are used.
Changing the feed URL = re-run build.py with the new SLATE_DATA_BASE and `vercel --prod`.
Rollback: Dashboard > Deployments > Promote a previous one.

Page behaviour: red "DATA FEED UNREACHABLE" banner when a feed fails (network/CORS/host down);
"STALE FEED" line for any feed older than 120 s (age from the file's built_utc/generated_utc,
else Last-Modified); a FEED AGES table lists every file. Labels/content are unchanged.
