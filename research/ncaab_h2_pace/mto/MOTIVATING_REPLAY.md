# Motivating order replay: App State vs Yale, 2026-11-24 (our receipts, raw tape)

NO bid/ask = 1 − YES ask / 1 − YES bid on the 113 strike (over 112.5) at that instant; +15/30/60 s = NO bid then. Scoreboard rows are shown when the scoreboard state changed. Play rows are the first summary poll containing the play; lag = our receipt − ESPN event wallclock.

| UTC | Source | What | NO bid/ask (113) | +15 s | +30 s | +60 s |
|---|---|---|---|---|---|---|
| 21:03:21.299 | ESPN scoreboard receipt | 19:47 - 2nd: 24-21 | 0.41/0.45 | 0.45 | 0.45 | 0.39 |
| 21:03:52.108 | ESPN scoreboard receipt | 19:16 - 2nd: 24-21 | 0.45/0.46 | 0.37 | 0.4 | 0.42 |
| 21:04:07.485 | ESPN scoreboard receipt | 19:16 - 2nd: 27-21 | 0.38/0.39 | 0.41 | 0.42 | 0.41 |
| 21:04:22.496 | ESPN scoreboard receipt | 19:05 - 2nd: 27-21 | 0.41/0.42 | 0.42 | 0.42 | 0.42 |
| 21:04:53.193 | ESPN scoreboard receipt | 18:39 - 2nd: 27-21 | 0.42/0.46 | 0.41 | 0.42 | 0.51 |
| 21:05:08.664 | ESPN scoreboard receipt | 18:34 - 2nd: 27-21 | 0.41/0.47 | 0.42 | 0.49 | 0.55 |
| 21:05:23.733 | ESPN scoreboard receipt | 18:23 - 2nd: 27-21 | 0.42/0.45 | 0.49 | 0.51 | 0.49 |
| 21:05:54.577 | ESPN scoreboard receipt | 18:04 - 2nd: 27-21 | 0.51/0.54 | 0.54 | 0.5 | 0.45 |
| 21:06:09.676 | ESPN scoreboard receipt | 17:55 - 2nd: 27-21 | 0.54/0.58 | 0.5 | 0.43 | 0.42 |
| 21:06:25.116 | ESPN scoreboard receipt | 17:32 - 2nd: 27-21 | 0.5/0.51 | 0.43 | 0.45 | 0.41 |
| 21:06:31.778 | ESPN play receipt (event 21:05:28, lag 64s) | 18:08 27-21 Chad Moodie misses 6-foot hook shot | 0.43/0.46 | 0.46 | 0.42 | 0.4 |
| 21:06:31.778 | ESPN play receipt (event 21:05:31, lag 61s) | 18:05 27-21 Trevor Mullin Defensive Rebound. | 0.43/0.46 | 0.46 | 0.42 | 0.4 |
| 21:06:31.778 | ESPN play receipt (event 21:05:38, lag 54s) | 17:59 27-21 Jack Sullivan misses 24-foot three point jumper | 0.43/0.46 | 0.46 | 0.42 | 0.4 |
| 21:06:31.778 | ESPN play receipt (event 21:05:40, lag 52s) | 17:56 27-21 Jaylen Colon Defensive Rebound. | 0.43/0.46 | 0.46 | 0.42 | 0.4 |
| 21:06:40.421 | ESPN scoreboard receipt | 17:27 - 2nd: 29-21 | 0.43/0.45 | 0.47 | 0.42 | 0.39 |
| 21:06:55.783 | ESPN scoreboard receipt | 17:08 - 2nd: 29-24 | 0.47/0.49 | 0.42 | 0.41 | 0.39 |
| 21:07:26.534 | ESPN scoreboard receipt | 16:38 - 2nd: 31-24 | 0.41/0.43 | 0.39 | 0.42 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:03, lag 89s) | 17:33 27-21 Chad Moodie misses layup | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:03, lag 89s) | 17:33 27-21 Jack Sullivan Block. | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:06, lag 86s) | 17:29 27-21 Chad Moodie Offensive Rebound. | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:08, lag 84s) | 17:28 29-21 Chad Moodie makes layup | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:27, lag 65s) | 17:10 29-24 Jack Sullivan makes 26-foot three point jumper | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:45, lag 47s) | 16:53 29-24 Eren Banks misses 9-foot step back jumpshot | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:47, lag 45s) | 16:49 29-24 Trevor Mullin Defensive Rebound. | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:53, lag 39s) | 16:44 29-24 Trevor Mullin misses 16-foot jumper | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:55, lag 37s) | 16:41 29-24 Ben Kopetzki Defensive Rebound. | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:32.225 | ESPN play receipt (event 21:06:58, lag 34s) | 16:38 31-24 Eren Banks makes layup (Ben Kopetzki assists) | 0.4/0.43 | 0.38 | 0.43 | 0.43 |
| 21:07:41.955 | ESPN scoreboard receipt | 16:15 - 2nd: 31-24 | 0.39/0.42 | 0.42 | 0.43 | 0.42 |
| 21:08:08.496 | account | ORDER submitted (NO 44c x600, later 800) | 0.43/0.44 | 0.43 | 0.42 | 0.47 |
| 21:08:32.532 | ESPN play receipt (event 21:07:25, lag 68s) | 16:15 31-24 Foul on Ted Neal. | 0.43/0.45 | 0.42 | 0.45 | 0.44 |
| 21:08:32.532 | ESPN play receipt (event 21:07:54, lag 39s) | 16:15 31-24 Jordan Brathwaite misses free throw 1 of 2 | 0.43/0.45 | 0.42 | 0.45 | 0.44 |
| 21:08:32.532 | ESPN play receipt (event 21:07:54, lag 39s) | 16:15 31-24 Yale Deadball Team Rebound. | 0.43/0.45 | 0.42 | 0.45 | 0.44 |
| 21:08:58.650 | ESPN scoreboard receipt | 16:15 - 2nd: 31-25 | 0.45/0.46 | 0.48 | 0.44 | 0.46 |
| 21:09:14.115 | ESPN scoreboard receipt | 15:53 - 2nd: 31-25 | 0.48/0.5 | 0.44 | 0.45 | 0.44 |
| 21:09:29.456 | ESPN scoreboard receipt | 15:39 - 2nd: 31-25 | 0.44/0.47 | 0.45 | 0.46 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:11, lag 82s) | 16:15 31-24 Ben Kopetzki subbing out for App State | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:11, lag 82s) | 16:15 31-24 Chad Moodie subbing out for App State | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:11, lag 82s) | 16:15 31-24 Jonathan Moss subbing in for App State | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:11, lag 82s) | 16:15 31-24 Rrezon Elezaj subbing in for App State | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:22, lag 71s) | 16:15 31-25 Jordan Brathwaite makes free throw 2 of 2 | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:25, lag 68s) | 16:15 31-25 Courtney Wallace subbing in for Yale | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:25, lag 68s) | 16:15 31-25 Jordan Brathwaite subbing out for Yale | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:32.596 | ESPN play receipt (event 21:08:53, lag 40s) | 15:55 31-25 Jonathan Moss misses 25-foot three point jumper | 0.44/0.47 | 0.46 | 0.45 | 0.44 |
| 21:09:44.782 | ESPN scoreboard receipt | 15:33 - 2nd: 31-25 | 0.45/0.47 | 0.46 | 0.44 | 0.44 |
| 21:10:00.171 | ESPN scoreboard receipt | 15:21 - 2nd: 31-28 | 0.46/0.48 | 0.44 | 0.44 | 0.44 |
| 21:10:30.981 | ESPN scoreboard receipt | 14:45 - 2nd: 33-28 | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:08:56, lag 97s) | 15:51 31-25 Courtney Wallace Defensive Rebound. | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:09:08, lag 85s) | 15:39 31-25 Courtney Wallace bad pass
turnover | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:09:08, lag 85s) | 15:39 31-25 Jonathan Moss Steal. | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:09:15, lag 78s) | 15:33 31-25 Courtney Wallace Steal. | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:09:15, lag 78s) | 15:33 31-25 Ted Neal bad pass
turnover | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:09:27, lag 66s) | 15:21 31-28 Trevor Mullin makes 23-foot three point jumper (Ri | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:10:32.596 | ESPN play receipt (event 21:10:01, lag 32s) | 14:46 33-28 Jonathan Moss makes 7-foot jumper | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:11:14.980 | account | FILL 4.33 @ NO 0.4400 | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:11:33.027 | ESPN play receipt (event 21:10:11, lag 82s) | 14:45 33-28 App State Timeout | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:11:33.027 | ESPN play receipt (event 21:10:15, lag 78s) | 14:45 33-28 Official TV Timeout | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:11:44.180 | account | FILL 20.78 @ NO 0.4400 | 0.44/0.45 | 0.44 | 0.44 | 0.44 |
| 21:13:08.403 | account | FILL 774.89 @ NO 0.4400 | 0.44/0.46 | 0.39 | 0.44 | 0.45 |
| 21:13:33.244 | ESPN play receipt (event 21:12:42, lag 51s) | 14:45 33-28 Andrin Njock subbing in for App State | 0.4/0.41 | 0.45 | 0.45 | 0.45 |
| 21:13:33.244 | ESPN play receipt (event 21:12:42, lag 51s) | 14:45 33-28 Ted Neal subbing out for App State | 0.4/0.41 | 0.45 | 0.45 | 0.45 |
| 21:13:34.821 | ESPN scoreboard receipt | 14:33 - 2nd: 33-30 | 0.4/0.42 | 0.45 | 0.45 | 0.45 |
| 21:13:50.154 | ESPN scoreboard receipt | 14:07 - 2nd: 33-30 | 0.45/0.46 | 0.45 | 0.45 | 0.45 |
