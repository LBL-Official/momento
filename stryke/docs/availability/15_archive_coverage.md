# 15. Historical Injury Archive Coverage

Probed 2026-10-16 (`availability/injury_reports.py`, `GET /api/availability/status` → `coverage`):

| Season | Official report PDFs | Slot format | Starting lineup announcements | In-game official updates | Rotations / minutes (labels) |
|---|---|---|---|---|---|
| 2015-16 → 2018-19 | none (policy began 2019-20) | — | none | none | ESPN plays (reconstructed) |
| 2019-20 → 2024-25 | yes, from 2019-11 | hourly `_HHPM` | none free | none | liveData |
| 2025-26 | yes | hourly until ~Dec 2025, then 15-min `_HH_MMPM` | none free | none | liveData |
| 2026-27 | preseason: none (403); regular season expected | 15-min | live box `starter` with receipt time | live box status changes with receipt time | live archive + liveData |

Backfill: `POST /api/availability/injury-reports/backfill?seasons=2025-26` samples four slots per game date (01/05/06/08 PM, or 01:30/05:30/06:30/07:30 PM); every file is archived with hash and slot time. The live matrix is `GET /api/availability/status`. Where reports are absent the replay tier is C and the snapshot says so.
