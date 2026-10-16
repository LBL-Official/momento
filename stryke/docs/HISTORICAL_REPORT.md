# STRYKE Phase II.c — historical intelligence, point-in-time reconstruction and zero-leakage replay: final report

Generated 2026-10-16T21:40+00:00 from the running API (`stryke/historical/report.py`). Companion documents: `docs/ARCHITECTURE.md` (design), `docs/ENGINEERING_REPORT.md` (Phase II.c addendum), `docs/ACCEPTANCE_REPORT.md` (model acceptance), methodology chapter *Historical & time travel* in the app.

## 1. Historical coverage (stored, reconstructed games)

| Season | Competition | Games | First | Last | Possessions | Shots | With XY | Event wallclock | Mean min diff | Pts mismatch | Non-5v5 segs | Source | Timestamp quality |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2015-16 | playoffs | 86 | 2016-04-16 | 2016-06-19 | 16241 | 14294 | 1.000 | 0.992 | 1.013 | 4 | 0 | espn_site_api | ESPN event wallclock only; no correction times |
| 2015-16 | preseason | 100 | 2015-10-02 | 2015-10-23 | 19521 | 16303 | 1.000 | 0.992 | 1.084 | 65 | 0 | espn_site_api | ESPN event wallclock only; no correction times |
| 2015-16 | regular | 1229 | 2015-10-27 | 2016-04-13 | 234184 | 204284 | 1.000 | 0.991 | 0.896 | 586 | 8 | espn_site_api | ESPN event wallclock only; no correction times |
| 2016-17 | playoffs | 79 | 2017-04-15 | 2017-06-12 | 15114 | 13216 | 1.000 | 0.992 | 0.995 | 3 | 1 | espn_site_api | ESPN event wallclock only; no correction times |
| 2016-17 | preseason | 97 | 2016-10-01 | 2016-10-21 | 19607 | 16262 | 1.000 | 0.992 | 0.977 | 3 | 2 | espn_site_api | ESPN event wallclock only; no correction times |
| 2016-17 | regular | 1230 | 2016-10-25 | 2017-04-12 | 240243 | 210064 | 1.000 | 0.992 | 0.858 | 34 | 20 | espn_site_api | ESPN event wallclock only; no correction times |
| 2017-18 | playoffs | 82 | 2018-04-14 | 2018-06-08 | 15748 | 13818 | 1.000 | 0.992 | 2.234 | 2 | 22 | espn_site_api | ESPN event wallclock only; no correction times |
| 2017-18 | preseason | 68 | 2017-09-30 | 2017-10-13 | 13656 | 11333 | 1.000 | 0.976 | 2.844 | 9 | 17 | espn_site_api | ESPN event wallclock only; no correction times |
| 2017-18 | regular | 1230 | 2017-10-17 | 2018-04-11 | 240954 | 211519 | 1.000 | 0.992 | 1.624 | 21 | 141 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | playoffs | 82 | 2019-04-13 | 2019-06-13 | 16159 | 14258 | 1.000 | 0.992 | 2.583 | 1 | 23 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | preseason | 64 | 2018-09-28 | 2018-10-12 | 13570 | 11313 | 1.000 | 0.993 | 2.168 | 3 | 7 | espn_site_api | ESPN event wallclock only; no correction times |
| 2018-19 | regular | 1230 | 2018-10-16 | 2019-04-10 | 247930 | 219462 | 1.000 | 0.992 | 2.432 | 29 | 315 | espn_site_api | ESPN event wallclock only; no correction times |
| 2019-20 | playoffs | 83 | 2020-08-17 | 2020-10-11 | 16447 | 14092 | 1.000 | 0.999 | 3.263 | 2 | 291 | nba_livedata_s3+espn_fill | mixed: liveData timeActual + edited for mirror games; ESPN event wallclock only for filled games |
| 2019-20 | regular | 1059 | 2019-10-22 | 2020-08-14 | 215327 | 188121 | 1.000 | 0.998 | 0.828 | 3 | 111 | nba_livedata_s3+espn_fill | mixed: liveData timeActual + edited for mirror games; ESPN event wallclock only for filled games |
| 2020-21 | playin | 6 | 2021-05-18 | 2021-05-21 | 1262 | 1133 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2020-21 | playoffs | 85 | 2021-05-22 | 2021-07-20 | 16629 | 14771 | 1.000 | 1.000 | 0.015 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2020-21 | regular | 1080 | 2020-12-22 | 2021-05-16 | 217513 | 190970 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2021-22 | playin | 6 | 2022-04-12 | 2022-04-15 | 1173 | 1027 | 1.000 | 1.000 | 0.017 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2021-22 | playoffs | 87 | 2022-04-16 | 2022-06-16 | 16761 | 14572 | 1.000 | 1.000 | 0.015 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2021-22 | regular | 1230 | 2021-10-19 | 2022-04-10 | 245236 | 216713 | 1.000 | 1.000 | 0.016 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2022-23 | playin | 6 | 2023-04-11 | 2023-04-14 | 1185 | 1046 | 1.000 | 1.000 | 0.020 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2022-23 | playoffs | 84 | 2023-04-15 | 2023-06-12 | 16397 | 14651 | 1.000 | 1.000 | 0.015 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2022-23 | regular | 1230 | 2022-10-18 | 2023-04-09 | 247788 | 217221 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2023-24 | cup | 1 | 2023-12-09 | 2023-12-09 | 212 | 183 | 1.000 | 1.000 | 0.030 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2023-24 | playin | 6 | 2024-04-16 | 2024-04-19 | 1167 | 1064 | 1.000 | 1.000 | 0.012 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2023-24 | playoffs | 82 | 2024-04-20 | 2024-06-17 | 15426 | 13840 | 1.000 | 1.000 | 0.015 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2023-24 | regular | 1230 | 2023-10-24 | 2024-04-14 | 245771 | 218693 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3+espn_fill | mixed: liveData timeActual + edited for mirror games; ESPN event wallclock only for filled games |
| 2024-25 | cup | 1 | 2024-12-17 | 2024-12-17 | 194 | 167 | 1.000 | 1.000 | 0.010 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2024-25 | playin | 6 | 2025-04-15 | 2025-04-18 | 1183 | 1069 | 1.000 | 1.000 | 0.013 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2024-25 | playoffs | 84 | 2025-04-19 | 2025-06-22 | 16332 | 14377 | 1.000 | 1.000 | 0.015 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2024-25 | regular | 1230 | 2024-10-22 | 2025-04-13 | 246924 | 219529 | 1.000 | 1.000 | 0.012 | 0 | 2 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | playoffs | 80 | 2026-04-18 | 2026-06-13 | 15608 | 13630 | 1.000 | 1.000 | 0.003 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | preseason | 43 | 2025-10-10 | 2025-10-17 | 8975 | 7653 | 1.000 | 1.000 | 0.001 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2025-26 | regular | 1229 | 2025-10-21 | 2026-04-12 | 248460 | 218984 | 1.000 | 1.000 | 0.009 | 0 | 0 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |
| 2026-27 | preseason | 55 | 2026-10-03 | 2026-10-15 | 11475 | 9544 | 1.000 | 1.000 | 0.186 | 0 | 6 | nba_livedata_s3 | event wallclock (feed timeActual) + edited |

Ingestion job at report time: phase `done`, season `2024-25`, done 2, failed 0, errors 0. Supported seasons: 2015-16, 2016-17, 2017-18, 2018-19, 2019-20, 2020-21, 2021-22, 2022-23, 2023-24, 2024-25, 2025-26, 2026-27; liveData from 2019-20, ESPN before.

Checkpoint (per season: stored ids / absent / failed): 2015-16: 1415/29/0; 2016-17: 1406/11/0; 2017-18: 1380/10/0; 2018-19: 1378/58/0; 2019-20: 787/761/0; 2020-21: 1171/496/0; 2021-22: 1323/344/0; 2022-23: 1320/347/0; 2023-24: 1319/349/0; 2024-25: 1321/311/0

## 2. Walk-forward model comparison (each window scored by a bundle trained strictly before its cutoff)

**2018-19 regular** — 4 windows; shot-weighted: make log-loss 0.6371 vs league pre-cutoff 0.6901; zone log-loss 1.4453 vs league 1.5693; usage log-loss 1.5684 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2018-11-15 | 201 | none | 0.0/0.0/0.0 | 216 | 38284 | 0.6371 | 0.6901 | 1.4606 | 1.5724 | 1.5686 | `1016-212405-ad98f184` |
| 2018-12-15 | 419 | none | 0.0/0.0/0.0 | 216 | 38340 | 0.6376 | 0.6900 | 1.4482 | 1.5724 | 1.5696 | `1016-212550-12cf2855` |
| 2019-01-14 | 640 | none | 0.0/0.0/0.0 | 208 | 36919 | 0.6360 | 0.6906 | 1.4396 | 1.5673 | 1.5691 | `1016-212849-33a23d88` |
| 2019-02-13 | 847 | none | 0.0/0.0/0.0 | 173 | 31152 | 0.6380 | 0.6897 | 1.4296 | 1.5641 | 1.5659 | `1016-213156-b957cab5` |

**2019-20 regular** — 9 windows; shot-weighted: make log-loss 0.6370 vs league pre-cutoff 0.6904; zone log-loss 1.3950 vs league 1.4988; usage log-loss 1.5663 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2019-11-21 | 201 | none | 0.0/0.0/0.0 | 217 | 38481 | 0.6374 | 0.6896 | 1.3297 | 1.4160 | 1.5671 | `1016-210004-ada4d980` |
| 2019-12-21 | 419 | none | 0.0/0.0/0.0 | 209 | 37280 | 0.6368 | 0.6901 | 1.2701 | 1.3780 | 1.5675 | `1016-210127-58b397d4` |
| 2020-01-20 | 637 | none | 0.0/0.0/0.0 | 180 | 31997 | 0.6349 | 0.6910 | 1.5833 | 1.6792 | 1.5634 | `1016-210406-9bb8f631` |
| 2020-02-19 | 818 | none | 0.0/0.0/0.0 | 153 | 26983 | 0.6354 | 0.6910 | 1.4720 | 1.6033 | 1.5655 | `1016-210725-696e8793` |
| 2020-03-20 | 971 | none | 0.0/0.0/0.0 | 0 | 0 | — | — | — | — | — | `1016-211008-cd69fd98` |
| 2020-04-19 | 971 | none | 0.0/0.0/0.0 | 0 | 0 | — | — | — | — | — | `1016-211239-1556c30a` |
| 2020-05-19 | 971 | none | 0.0/0.0/0.0 | 0 | 0 | — | — | — | — | — | `1016-211528-6df83558` |
| 2020-06-18 | 971 | none | 0.0/0.0/0.0 | 0 | 0 | — | — | — | — | — | `1016-211834-bd3c9cbe` |
| 2020-07-18 | 971 | none | 0.0/0.0/0.0 | 88 | 15655 | 0.6432 | 0.6905 | 1.3355 | 1.4417 | 1.5688 | `1016-212249-7d0653fc` |

**2020-21 regular** — 4 windows; shot-weighted: make log-loss 0.6430 vs league pre-cutoff 0.6911; zone log-loss 1.2321 vs league 1.3506; usage log-loss 1.5644 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2021-01-21 | 200 | none | 0.0/0.0/0.0 | 225 | 39736 | 0.6477 | 0.6911 | 1.2495 | 1.3524 | 1.5638 | `1016-205326-c4949505` |
| 2021-02-20 | 425 | none | 0.0/0.0/0.0 | 192 | 33697 | 0.6401 | 0.6911 | 1.2235 | 1.3441 | 1.5590 | `1016-205421-b58877b7` |
| 2021-03-22 | 620 | none | 0.0/0.0/0.0 | 238 | 42067 | 0.6422 | 0.6909 | 1.2338 | 1.3556 | 1.5677 | `1016-205556-81688e1d` |
| 2021-04-21 | 859 | none | 0.0/0.0/0.0 | 216 | 38401 | 0.6414 | 0.6912 | 1.2196 | 1.3490 | 1.5662 | `1016-205822-b1ffa594` |

**2021-22 regular** — 5 windows; shot-weighted: make log-loss 0.6388 vs league pre-cutoff 0.6907; zone log-loss 1.2360 vs league 1.3495; usage log-loss 1.5679 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2021-11-18 | 212 | none | 0.0/0.0/0.0 | 215 | 37644 | 0.6428 | 0.6897 | 1.2579 | 1.3529 | 1.5737 | `1016-204312-044e8c2c` |
| 2021-12-18 | 430 | none | 0.0/0.0/0.0 | 207 | 36474 | 0.6370 | 0.6892 | 1.2413 | 1.3490 | 1.5697 | `1016-204438-57cc6ee8` |
| 2022-01-17 | 642 | none | 0.0/0.0/0.0 | 222 | 39113 | 0.6384 | 0.6907 | 1.2320 | 1.3517 | 1.5667 | `1016-204651-e8bd9a6e` |
| 2022-02-16 | 860 | none | 0.0/0.0/0.0 | 177 | 31283 | 0.6382 | 0.6919 | 1.2223 | 1.3491 | 1.5630 | `1016-204922-234857a3` |
| 2022-03-18 | 1043 | none | 0.0/0.0/0.0 | 186 | 32625 | 0.6372 | 0.6925 | 1.2226 | 1.3439 | 1.5657 | `1016-205229-2be1355e` |

**2022-23 regular** — 5 windows; shot-weighted: make log-loss 0.6387 vs league pre-cutoff 0.6922; zone log-loss 1.4927 vs league 1.6182; usage log-loss 1.5628 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2022-11-17 | 210 | none | 0.0/0.0/0.0 | 217 | 38217 | 0.6370 | 0.6918 | 1.5123 | 1.6133 | 1.5648 | `1016-203133-80f56883` |
| 2022-12-17 | 427 | none | 0.0/0.0/0.0 | 218 | 38496 | 0.6382 | 0.6920 | 1.5047 | 1.6236 | 1.5605 | `1016-203303-fbd5973c` |
| 2023-01-16 | 650 | none | 0.0/0.0/0.0 | 216 | 37954 | 0.6400 | 0.6928 | 1.4846 | 1.6195 | 1.5590 | `1016-203536-cdf5ccc1` |
| 2023-02-15 | 866 | none | 0.0/0.0/0.0 | 175 | 30980 | 0.6382 | 0.6918 | 1.4770 | 1.6202 | 1.5619 | `1016-203829-9d8702d9` |
| 2023-03-17 | 1041 | none | 0.0/0.0/0.0 | 184 | 32761 | 0.6403 | 0.6925 | 1.4800 | 1.6142 | 1.5687 | `1016-204155-ac7aaf26` |

**2023-24 regular** — 5 windows; shot-weighted: make log-loss 0.6392 vs league pre-cutoff 0.6920; zone log-loss 1.4874 vs league 1.6099; usage log-loss 1.5641 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023-11-23 | 206 | none | 0.0/0.0/0.0 | 197 | 35383 | 0.6431 | 0.6920 | 1.5147 | 1.6163 | 1.5672 | `1016-201231-d62ace35` |
| 2023-12-23 | 411 | none | 0.0/0.0/0.0 | 216 | 38367 | 0.6406 | 0.6922 | 1.4883 | 1.6072 | 1.5606 | `1016-201433-35701f22` |
| 2024-01-22 | 628 | none | 0.0/0.0/0.0 | 187 | 33349 | 0.6376 | 0.6927 | 1.4729 | 1.6040 | 1.5658 | `1016-202534-eee1ac30` |
| 2024-02-21 | 820 | none | 0.0/0.0/0.0 | 219 | 38689 | 0.6371 | 0.6915 | 1.4807 | 1.6127 | 1.5629 | `1016-202714-92cc85e4` |
| 2024-03-22 | 1032 | none | 0.0/0.0/0.0 | 190 | 33539 | 0.6375 | 0.6915 | 1.4801 | 1.6088 | 1.5644 | `1016-202954-f2c86ea1` |

**2024-25 regular** — 5 windows; shot-weighted: make log-loss 0.6407 vs league pre-cutoff 0.6911; zone log-loss 1.4704 vs league 1.5917; usage log-loss 1.5681 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2024-11-21 | 217 | none | 0.0/0.0/0.0 | 180 | 31871 | 0.6391 | 0.6908 | 1.4777 | 1.5823 | 1.5680 | `1016-200053-a1b82a28` |
| 2024-12-21 | 402 | none | 0.0/0.0/0.0 | 219 | 39115 | 0.6422 | 0.6909 | 1.4851 | 1.6055 | 1.5655 | `1016-200143-36e90e42` |
| 2025-01-20 | 618 | none | 0.0/0.0/0.0 | 190 | 34183 | 0.6383 | 0.6910 | 1.4657 | 1.5936 | 1.5648 | `1016-200312-95de289a` |
| 2025-02-19 | 814 | none | 0.0/0.0/0.0 | 228 | 40898 | 0.6412 | 0.6912 | 1.4654 | 1.5908 | 1.5694 | `1016-200521-6e404dc5` |
| 2025-03-21 | 1037 | none | 0.0/0.0/0.0 | 188 | 33542 | 0.6422 | 0.6918 | 1.4571 | 1.5838 | 1.5730 | `1016-200746-4751a5fe` |

**2025-26 regular** — 5 windows; shot-weighted: make log-loss 0.6384 vs league pre-cutoff 0.6916; zone log-loss 1.4697 vs league 1.5982; usage log-loss 1.5678 vs uniform 1.6094.

| Cutoff | Train games | Prior | Strength u/s/m | Games | Shots | make LL | league | zone LL | league | usage LL | bundle |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2025-11-20 | 213 | 2024-25_regular | 2.0/0.5/2.0 | 184 | 32864 | 0.6410 | 0.6917 | 1.4768 | 1.6021 | 1.5681 | `1016-075129-cc0509a5` |
| 2025-12-20 | 401 | 2024-25_regular | 0.5/0.5/2.0 | 226 | 40466 | 0.6396 | 0.6912 | 1.4781 | 1.6076 | 1.5646 | `1016-075339-0c1c2026` |
| 2026-01-19 | 627 | 2024-25_regular | 2.0/0.5/2.0 | 186 | 32999 | 0.6368 | 0.6910 | 1.4748 | 1.6024 | 1.5662 | `1016-075702-c0a734d4` |
| 2026-02-18 | 818 | 2024-25_regular | 2.0/0.5/2.0 | 225 | 39896 | 0.6368 | 0.6913 | 1.4645 | 1.5935 | 1.5673 | `1016-080220-1a8bc75d` |
| 2026-03-20 | 1035 | 2024-25_regular | 0.0/0.5/2.0 | 186 | 33122 | 0.6380 | 0.6928 | 1.4538 | 1.5842 | 1.5736 | `1016-080857-380ff424` |

## 3. Backtests

### Pregame (cutoff = tip, projected starters, bundle trained before the cutoff)

| Run | Window | Mode | Games | Predicted | Team PPP RMSE model | RMSE league pre-cutoff | mean xPPP | mean observed | Starters matched (of 5) |
|---|---|---|---|---|---|---|---|---|---|
| `pregame-2018-19-2019-01-20-8082f1` | 2019-01-20 → 2019-01-27 | completed_game | 30 | 30 | 0.1009 | 0.1014 | 1.1030 | 1.0955 | 4.03 |
| `pregame-2019-20-2020-01-25-02a40f` | 2020-01-25 → 2020-02-01 | completed_game | 30 | 30 | 0.1102 | 0.1110 | 1.1294 | 1.1177 | 4.23 |
| `pregame-2020-21-2021-02-20-823c38` | 2021-02-20 → 2021-02-27 | completed_game | 30 | 30 | 0.1001 | 0.1071 | 1.1208 | 1.1108 | 4.55 |
| `pregame-2022-23-2023-01-20-a739f4` | 2023-01-20 → 2023-01-27 | completed_game | 30 | 30 | 0.1191 | 0.1251 | 1.1467 | 1.1643 | 4.65 |
| `pregame-2025-26-2026-01-05-5210ee` | 2026-01-05 → 2026-01-12 | completed_game | 40 | 40 | 0.1269 | 0.1236 | 1.1681 | 1.1176 | 4.58 |

### In-game (reconstructed intragame states, cutoff = event wallclock + 45 s)

`ingame-0022500502-172519` game 0022500502 (reconstructed_intragame): 

## 4. Mandatory demonstration (one game per era; pregame cutoff = tip; eligible bundle; determinism)

| Game | Season | Date | Cutoff | Mode | Source | Bundle | Trained through | Knowledge cutoff | Max eligible obs | Deterministic | Status | Projected = eventual (home / away) | home xPPP | away xPPP |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E152400827933 | 2015-16 regular | 2015-11-02 | 2015-11-02T16:00:00-08:00 | completed_game | espn_site_api:summary:400827933 | `20261016-082114-d82f2dc3` | 2015-11-01 | 2015-11-02T16:00:00-08:00 | 2015-11-01 20:54:08-08:00 | True | validated | 3/5 / 5/5 | 1.076 | 1.085 |
| E182401070733 | 2018-19 regular | 2018-10-24 | 2018-10-24T16:00:00-07:00 | completed_game | espn_site_api:summary:401070733 | `20261016-081928-b0fb373b` | 2018-10-23 | 2018-10-24T16:00:00-07:00 | 2018-10-23 20:14:29-07:00 | True | validated | 5/5 / 5/5 | 1.048 | 0.985 |
| 0022000141 | 2020-21 regular | 2021-01-10 | 2021-01-10T12:00:00-08:00 | completed_game | nba_livedata_s3:playbyplay_0022000141 | `20261016-081312-99f8bf69` | 2021-01-09 | 2021-01-10T12:00:00-08:00 | 2021-01-09 21:27:46.100000-08:00 | True | validated | 5/5 / 5/5 | 1.152 | 1.022 |
| 0022300120 | 2023-24 regular | 2023-11-01 | 2023-11-01T16:30:00-07:00 | completed_game | nba_livedata_s3:playbyplay_0022300120 | `20261016-081112-608db976` | 2023-10-31 | 2023-11-01T16:30:00-07:00 | 2023-10-31 21:59:39.600000-07:00 | True | validated | 5/5 / 4/5 | 1.086 | 1.124 |
| 0022500502 | 2025-26 regular | 2026-01-05 | 2026-01-05T16:00:00-08:00 | completed_game | /Users/user/MomentoArchive/rotations/data/raw/2025-26/0022500502_pbp.json.gz | `20261016-081518-99ce5767` | 2026-01-04 | 2026-01-05T00:00:00+00:00 | 2026-01-04 14:59:06.900000-08:00 | True | validated | 5/5 / 4/5 | 1.161 | 1.165 |

Each record (`STATE/demo/<gid>.json`) stores the permitted feature snapshot per team (games eligible, last eligible observation, per-player gp / USG / TS / pts-per-min as of the cutoff), the projected five with evidence, the eventual starters as an evaluation target only, the full inference, the exclusions list, the prediction hash from two identical calls and the pointer to the future-game mutation test.

### Possession-by-possession replay — game 0022500502 (reconstructed_intragame)

| Elapsed | Period | Clock | Score (home–away) | Ball | Information cutoff | Events seen | Bundle trained through | xPPP | Note |
|---|---|---|---|---|---|---|---|---|---|
| 496.0 | 1 | 224.0 | 24–22 | NYK | 2026-01-06T00:29:10.500000+00:00 | 85 | 2026-01-04 | 1.130 |  |
| 956.0 | 2 | 484.0 | 43–36 | DET | 2026-01-06T00:48:22.800000+00:00 | 167 | 2026-01-04 | 1.073 |  |
| 1439.0 | 2 | 1.0 | 64–54 | DET | 2026-01-06T01:07:23.500000+00:00 | 245 | 2026-01-04 | 1.108 |  |
| 1983.0 | 3 | 177.0 | 83–65 | DET | 2026-01-06T01:50:01+00:00 | 357 | 2026-01-04 | 1.158 |  |
| 2363.0 | 4 | 517.0 | 101–73 | DET | 2026-01-06T02:14:02.700000+00:00 | 452 | 2026-01-04 | 1.107 |  |
| 2865.8 | 4 | 14.2 | 121–90 | NYK | 2026-01-06T02:26:06+00:00 | 523 | 2026-01-04 | 1.137 |  |

each inference uses events up to the state's wallclock + 45 s and a bundle trained before the game date; later possessions never enter

### Possession-by-possession replay — game E182401070733 (reconstructed_intragame)

| Elapsed | Period | Clock | Score (home–away) | Ball | Information cutoff | Events seen | Bundle trained through | xPPP | Note |
|---|---|---|---|---|---|---|---|---|---|
| 749.0 | 2 | 691.0 | 22–42 | DAL | 2018-10-24T23:49:40+00:00 | 146 | 2018-10-23 | 1.148 |  |
| 1440.0 | 3 | 720.0 | 48–58 | None | 2018-10-25T00:36:15+00:00 | 307 | 2018-10-23 | 1.090 |  |
| 2160.0 | 4 | 720.0 | 80–87 | None | 2018-10-25T01:08:41+00:00 | 450 | 2018-10-23 | 1.131 |  |
| 2880.0 | 4 | 0.0 | 111–104 | DAL | 2018-10-25T01:50:35+00:00 | 619 | 2018-10-23 | 1.023 |  |

each inference uses events up to the state's wallclock + 45 s and a bundle trained before the game date; later possessions never enter

## 5. Validation summary

- `tests/test_leakage.py` (temp store, 70 games of 2025-26): future-game mutation (flipped shot results and tripled points in a later game change neither the pinned prediction nor a refit through the same cutoff), future-lineup mutation, future-model rejection (409) with labelled retrospective override, season-average contamination, strict-mode exclusion of games without a finalization wallclock, cross-season prior older than the cutoff, lineup hindsight kept as evaluation target only, same-day timestamp precision — 8 passed.
- Every historical answer carries `prediction_timestamp`, `feature_data_cutoff`, `training_data_cutoff`, `max_eligible_observation`, the replay-integrity block and the exclusions list (machine-readable audit record).
- Replay integrity: **no mode is certified zero-leakage**. The archived feeds carry event wallclocks, not publication logs; `reconstructed_intragame` is the best available level and is labelled as reconstructed.

## 6. Missing datasets and limitations (never fabricated)

- 2015-16 → 2018-19 come from ESPN: no `possession` field (inferred from the acting team), no NBA area labels (zones from coordinates only), integer minutes in the box (minutes reconciliation tolerance), players outside the NBA personId cross-reference get synthetic ids.
- ESPN feeds omit some made field goals (box FGM − play-by-play made FG per game): 2015-16 preseason 0.92; 2015-16 regular 1.34; 2017-18 preseason 0.51. Team scores stay exact (running score); player shot counts are therefore slightly low in those seasons and the gap is reported, never filled in.
- Games whose source play feed is empty are recorded as `pbp_unavailable` and never stored as reconstructed games: 2015-16 playoffs: 1; 2015-16 preseason: 1; 2015-16 regular: 1; 2017-18 playoffs: 2; 2017-18 preseason: 2; 2017-18 regular: 2; 2018-19 playoffs: 2; 2018-19 preseason: 2; 2018-19 regular: 2.
- **2019-20: the NBA liveData mirror does not serve 336 regular-season game ids inside the schedule** (403 on boxscore and/or play-by-play for most games between 2020-01-23 and the 2020-03-11 suspension plus 31 earlier ones, and 67 files in a legacy play-by-play variant the reconstruction refuses). 355 games were ingested from the ESPN site API instead (ids `E19…`, `source_box` / `source_pbp` labelled per game, every ESPN limitation above applies to them, coverage source `nba_livedata_s3+espn_fill`). A game on neither source stays absent; nothing is interpolated.
- **2023-24: the NBA liveData mirror does not serve 1 regular-season game id inside the schedule** (0022301104 ATL @ DET 2024-04-03 ships a full play-by-play under a boxscore still marked `pregame`). 1 game was ingested from the ESPN site API instead (ids `E23…`, `source_box` / `source_pbp` labelled per game, every ESPN limitation above applies to them, coverage source `nba_livedata_s3+espn_fill`). A game on neither source stays absent; nothing is interpolated.
- Scheduled ids whose mirror boxscore is still `pregame` (never played: the 2019-20 games cancelled by the suspension, postponed ids) are recorded as `not_final` and never stored: 2019-20: 16; 2023-24: 1.
- No historical injury reports, lineup announcements, shot-clock readings, defender locations or tracking data; the lineup engine's historical status is therefore `PROJECTED` from eligible games and the inactive list recorded in the box score of the target game (that list is the only target-game field used, documented as availability ambiguity).
- Correction time is unavailable (single archived snapshots); revision-time tests therefore cover only first-observed vs ingestion time.
- Cross-season priors require the previous season's bundle; the first ingested season of each era is a labelled cold start.
- Performance: liveData ingestion ≈ 60 games/min on this machine; ESPN ≈ 20 games/min (rate-limited); cutoff bundle fit 20–60 s per season-to-date; replay state ≈ 50–150 ms; inference ≈ 30–80 ms per state.

## 7. Classification (never promoted automatically)

- **Walk-forward make / zone / usage models (2025-26 regular, 5 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw. Shot-weighted make LL 0.6384 vs league 0.6916; zone 1.4697 vs 1.5982; usage 1.5678 vs uniform 1.6094. Consistent with the game-clustered holdout audit in `docs/ACCEPTANCE_REPORT.md`.
- **Walk-forward make / zone / usage models (2024-25 regular, 5 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw. Shot-weighted make LL 0.6407 vs league 0.6911; zone 1.4704 vs 1.5917; usage 1.5681 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2023-24 regular, 5 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw; season mixes mirror games with 1 ESPN-filled game (see §6). Shot-weighted make LL 0.6392 vs league 0.6920; zone 1.4874 vs 1.6099; usage 1.5641 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2022-23 regular, 5 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw. Shot-weighted make LL 0.6387 vs league 0.6922; zone 1.4927 vs 1.6182; usage 1.5628 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2021-22 regular, 5 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw. Shot-weighted make LL 0.6388 vs league 0.6907; zone 1.2360 vs 1.3495; usage 1.5679 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2020-21 regular, 4 windows)**: VALIDATED — every one of the 4 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw. Shot-weighted make LL 0.6430 vs league 0.6911; zone 1.2321 vs 1.3506; usage 1.5644 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2019-20 regular, 9 windows)**: VALIDATED — every one of the 5 scored windows beats the pre-cutoff league baseline on make, zone and usage on games it never saw; 4 window(s) contain no games (the 2020 suspension) and are not scored; season mixes mirror games with 345 ESPN-filled games (see §6). Shot-weighted make LL 0.6370 vs league 0.6904; zone 1.3950 vs 1.4988; usage 1.5663 vs uniform 1.6094.
- **Walk-forward make / zone / usage models (2018-19 regular, 4 windows)**: EXPERIMENTAL — ESPN era: 4 scored windows, 0 below a baseline; synthetic player ids and the source gaps above make the score not comparable with liveData seasons. Shot-weighted make LL 0.6371 vs league 0.6901; zone 1.4453 vs 1.5693; usage 1.5684 vs uniform 1.6094.
- **Pregame team-PPP backtest `pregame-2018-19-2019-01-20-8082f1`** (30 games): EXPERIMENTAL — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1009 vs league constant 0.1014; mean xPPP 1.103 vs observed 1.095 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.03 of 5.
- **Pregame team-PPP backtest `pregame-2019-20-2020-01-25-02a40f`** (30 games): EXPERIMENTAL — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1102 vs league constant 0.1110; mean xPPP 1.129 vs observed 1.118 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.23 of 5.
- **Pregame team-PPP backtest `pregame-2020-21-2021-02-20-823c38`** (30 games): EXPERIMENTAL — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1001 vs league constant 0.1071; mean xPPP 1.121 vs observed 1.111 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.55 of 5.
- **Pregame team-PPP backtest `pregame-2022-23-2023-01-20-a739f4`** (30 games): EXPERIMENTAL — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1191 vs league constant 0.1251; mean xPPP 1.147 vs observed 1.164 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.65 of 5.
- **Pregame team-PPP backtest `pregame-2025-26-2026-01-05-5210ee`** (40 games): DESCRIPTIVE ONLY — first-possession xPPP of the projected starters vs the game's observed PPP: RMSE 0.1269 vs league constant 0.1236; mean xPPP 1.168 vs observed 1.118 (starters-only xPPP is not a full-game PPP forecast: bench possessions and garbage time are not modelled). Starters matched 4.58 of 5.
- **ESPN-era inference (2015-16 → 2018-19)**: EXPERIMENTAL — early-season cutoffs train on a handful of eligible games with a cold-start prior, most players carry synthetic ids, and the feeds have the source gaps listed above; records are reproducible and cutoff-clean but not performance-validated.
- **Replay integrity**: no mode is certified zero-leakage; `reconstructed_intragame` is the best supportable level (event wallclock + 45 s) and is labelled as such on every answer.
