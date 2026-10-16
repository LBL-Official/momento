# 14. MACHINE Feature Integration (backend contract)

Schema `machine-features/2.0.0` (`GET /api/machine/v2/schema`). MACHINE's simulation logic is **not** part of STRYKE; these operations are what it will read.

| Operation | Route | Returns |
|---|---|---|
| player_features_asof | `GET /api/machine/v2/player/{pid}/features` | CSS, OEI rates, FGI, TSM distribution, player ORRP, xSV (quality / conversion / actual), exposure |
| player_usage_distribution | `GET /api/machine/v2/player/{pid}/usage?teammate_off=` | shot share and the normalized per-possession terminal-event distribution (FGA / trip / turnover / other player / team) |
| player_shot_distribution | `GET /api/machine/v2/player/{pid}/shots` | normalized zone and family distributions, two/three, make probabilities by zone (both specs) |
| player_efficiency_profile | `GET /api/machine/v2/player/{pid}/efficiency` | xSV, CSMR, SSS, TACR, FGI, POE by origin |
| temporal_player_profile | `GET /api/machine/v2/player/{pid}/temporal` | season rates, last-3/10/25 with z, game-decayed estimates, across-game change-points |
| lineup_features_asof | `GET /api/machine/v2/lineup/features?lineup=a-b-c-d-e` | possessions, PPP raw / shrunk, duration, OREB / TOV rates, shot-share distribution, role entropy, pair interactions |
| team_possession_profile | `GET /api/machine/v2/team/{team}/possession` | origin distribution and per-origin profile, ORRP, possession-duration quantiles, turnover severity |
| feature_definition | `GET /api/machine/v2/feature/{fid}` | registry entry |
| provenance | `GET /api/machine/v2/provenance` | eligible games, dates, sources, unavailable inputs |

All take `season`, `stype`, optional `cutoff` (ISO) and `mode`.

## Envelope (every response)
`schema`, `feature_version`, `subject`, `requested_cutoff`, `knowledge_mode`, `actual_availability_cutoff` (last eligible observation in the store), `model` (bundle id, model version, train_through, knowledge cutoff, last eligible observation), `replay_integrity` (mode, assumptions, `certified_zero_leakage: false`), `quality` (insufficient / low / moderate / high), `fallbacks` (documented reasons when something is unavailable), `generated_at`.

## Rules
- Distributions sum to one (Dirichlet-smoothed, normalized); estimates carry intervals and effective n where defined.
- Missing data yields `quality: insufficient` and a `fallbacks` entry telling the consumer what to use instead (league priors); no fabricated precision.
- A cutoff with no eligible bundle makes model-based fields null with a fallback note; the consumer must not substitute a later bundle.
- Compatibility: additive fields bump the minor version; renames or removals bump the major version; bundle ids pin artefacts.

## Example
```
GET /api/machine/v2/player/1630178/usage?season=2025-26&stype=regular&cutoff=2026-01-05T00:00:00Z
→ {"schema":"machine-features/2.0.0","subject":{"type":"player","pid":1630178},"requested_cutoff":"2026-01-05T00:00:00+00:00",
   "actual_availability_cutoff":"2026-01-04 23:59:06-08:00","model":{"bundle_id":"2025-26_regular_at_2026-01-05-…","train_through":"2026-01-04",…},
   "shot_share":{"estimate":0.30,"lo":0.28,"hi":0.32,"eff_n":1873},"terminal_event_distribution":{"fga":0.233,"ft_trip":0.033,"turnover":0.031,"other_player_ending":0.680,"team_attributed_ending":0.023},"quality":"high","fallbacks":[]}
```
Contract tests: `tests/test_features.py::test_machine_contract_distributions_normalized`.
