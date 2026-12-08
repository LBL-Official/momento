# STRYKE-NCAAB Advanced Stats on hz-1 (files only — NOTHING here is installed; every step needs the owner's approval)

Budget: the API + features build run inside the existing `momento-apps.slice` caps (API MemoryMax 1.4 G, build 1.28 G, one heavy
job at a time: the nightly daily unit, the features build and the precompute never overlap — the timer fires after the daily
units, the precompute is one background thread). Added disk: derived store (~0.3 GB) + payload cache (see
`docs/PLAYER_PAGE.md` for the measured size). No new instance: the existing CPX32/CX53 host. Cost delta: $0.

Order of steps (each one a separate approval):
1. rsync `ncaab/` to `/opt/momento/ncaab-src` (the existing sync used for the daily unit); `uv pip install -r ncaab/deploy/requirements.txt`
   (numpy is already pinned there; no new package beyond it — see the file).
2. `install -m0644 momento-ncaab-stryke-api.service momento-ncaab-features.{service,timer} /etc/systemd/system/` ; `systemctl daemon-reload`.
3. First build + warm (one time, ~15 min): `systemctl start momento-ncaab-features.service`.
4. `systemctl enable --now momento-ncaab-stryke-api.service momento-ncaab-features.timer`.
5. Public page. Two options for `stryke.momentosystems.com/ncaab`:
   * A (recommended, no new open port): `publish_advanced.py` writes static JSON for the default view of every rotation player;
     sync to the public bucket under `stryke/ncaab/` like `publish/stryke_publish.py`, and a read-only Astro page in
     `momentosystems-web/sites/stryke` renders it (filters disabled, labelled "default view"). Static = the first open is a file read.
   * B: live filters through `Caddyfile.snippet` (needs a DNS name, TLS and rate limits; owner call).
Rollback: `systemctl disable --now` the three units; delete `/var/lib/momento/ncaab/stryke/features`. Nothing else is touched.
