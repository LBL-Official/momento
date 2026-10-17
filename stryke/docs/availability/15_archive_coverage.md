# 15. Historical Injury Archive Coverage

Probed 2026-10-16 (`availability/injury_reports.py`, `GET /api/availability/status` → `coverage`):

| Season | Official report PDFs | Slot format | Starting lineup announcements | In-game official updates | Rotations / minutes (labels) |
|---|---|---|---|---|---|
| 2015-16 → 2018-19 | none (policy began 2019-20) | — | none | none | ESPN plays (reconstructed) |
| 2019-20 → 2024-25 | yes, from 2019-11 | hourly `_HHPM` | none free | none | liveData |
| 2025-26 | yes | hourly until ~Dec 2025, then 15-min `_HH_MMPM` | none free | none | liveData |
| 2026-27 | preseason: none (403); regular season expected | 15-min | live box `starter` with receipt time | live box status changes with receipt time | live archive + liveData |

## Backfilled (actual, 2026-10-17)

| Season | Dates with reports | Files | Games with report rows | Player match | NOT YET SUBMITTED rows |
|---|---|---|---|---|---|
| 2019-20 | 192 | 460 | 1136 | 99.0% | 2443 |
| 2020-21 | 191 | 573 | 1171 | 100.0% | 4183 |
| 2021-22 | 213 | 852 | 1323 | 100.0% | 5112 |
| 2022-23 | 212 | 848 | 1320 | 100.0% | 5031 |
| 2023-24 | 207 | 827 | 1318 | 100.0% | 5048 |
| 2024-25 | 213 | 851 | 1321 | 100.0% | 5382 |
| 2025-26 | 204 | 816 | 1309 | 99.4% | 5477 |

283 further files over 94 dates carry rows for dates with no stored game (All-Star, cancelled or unstored games) and are kept unmatched.

Store totals: 5227 files, 488883 observations, 107946 status changes; first/last report date 2019-10-22 / 2026-06-13.

Backfill: `POST /api/availability/injury-reports/backfill?seasons=2025-26` samples four slots per game date (01/05/06/08 PM, or 01:30/05:30/06:30/07:30 PM); every file is archived with hash and slot time. The live matrix is `GET /api/availability/status`. Where reports are absent the replay tier is C and the snapshot says so.
