# Frontend → NCAAB API requests (fork C, 2026-12-04)

The NCAAB mode of `stryke/frontend` (`src/NcaabApp.tsx`, `src/league.ts`) calls only these routes (through the Vite proxy `/ncaab-api` -> :3011, prefix stripped):

| Route | Shape the UI reads |
|---|---|
| `GET /api/teams/list?season=` | `[{team_id,name,abbr,logo,conference}]` or `{teams:[...]}` |
| `GET /api/teams/{team_id}/roster?season=` | `{team:{name,logo,conference}, players:[{pid,name,gp,mpg,ppg,pos,jersey,class,headshot?}]}` (array also accepted) |
| `GET /api/players/search?q=&season=&limit=` | `{players:[{pid,name,team,gp?,mpg?,headshot?}]}` |
| `GET /api/players/{pid}?season=` | identity: `{pid,name,team_id,team?,logo?,pos?,jersey?,class?,height?}` (NEW: needed for the player header; 404 degrades to "Player <pid>") |
| `GET /api/features/definitions` | registry; each feature may carry `college:{status:supported|partial|unavailable,reason}` (shown in the info popover and the coverage strip) |
| `GET /api/features/player/{pid}?season&stype&as_of&mode&last_n&<filters>` | same payload names as NBA; `opp` = ESPN team id; `period` = comma list of 1,2 (halves) / 3,4,5,6 (OT) |
| `GET /api/features/player/{pid}/{feature}` (`timeline`, `changepoints`, `multi_horizon`, `shots`, ...) | same as NBA (Temporal / Shot Lab drill-downs) |
| `GET /api/features/player/{pid}/games?season&stype` | `{games:[[date,gid],...]}` (Game Log tab) |
| `GET /api/features/team/{team}/lie`, `/api/features/league/archetypes` | optional; the UI tolerates 404 (blocks show empty) |

Conventions the UI relies on
- A block that college data cannot supply: `{unsupported:true, reason:"Unavailable for college: <why>"}`. A reason starting with "Unavailable" / "college" / "not available|recorded" renders the "Unavailable for college: …" state; any other `unsupported` reason renders the NBA "Insufficient data" state (sample too small).
- Shots: `x,y` feet relative to the basket (x lateral, y toward half court), `zone`/`zone11` same vocabulary as NBA, `period` 1,2 = halves, 3+ = OT (UI labels H1/H2/OT).
- Not called (so not required): `/api/meta`, `/api/players/{pid}/overview|shots|usage|...`, `/api/prefetch` (the UI does not hover-prefetch in NCAAB mode; warm is server-side).
