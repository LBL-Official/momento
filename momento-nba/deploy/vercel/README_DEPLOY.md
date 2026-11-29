# Deploy the slate page to Vercel (owner steps)

Static site only (slate.html + config.js + logo.png), no functions. Data is fetched
cross-origin from the hz-1 feed (publisher: bin/publish_feed.py; nginx CORS: deploy/vercel/nginx_cors.conf.example).
Prereq: `npm i -g vercel`, and the feed URL already serving the JSON with CORS allowing your Vercel domain.

```
cd /Users/user/Desktop/Momento/momento-nba/deploy/vercel
export SLATE_DATA_BASE=https://<feed-host>/nba/     # where publish_feed.py output is served
python3 build.py                                    # writes public/ (slate.html, logo.png, config.js)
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
