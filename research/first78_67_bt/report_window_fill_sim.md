# B9-B12, Nov 15 - Apr 1 window, getting into ~70% of trades

Window trades available: 265 B9-B12 (NBA 164, NCAAB 101); all buckets 568. Weeks in window: 19.7. 70% fill => expected 186 trades taken (about 9.4 per week).
In-window B9-B12 results if every trade is taken: win 49.4%, gross EV +5.31c per contract.

Fill-rate scenarios (probability of getting into a trade): random = 70% for all; adverse = 60% for trades that end up winners, 80% for trades that end up stopped; favorable = 80% / 60%. All average about 70%.

| fills | scenario | trades taken (median) | median final $ | 5th - 95th pct | median return | median max DD | 95th pct max DD | P(finish < $20,000) |
|---|---|---|---|---|---|---|---|---|
| 78 in / 67 out | random 70% | 185 | 38,792 | 33,262 - 45,956 | +94% | 6.5% | 8.8% | 0.0% |
| 78 in / 67 out | adverse 60/80 | 186 | 27,917 | 23,727 - 32,632 | +40% | 8.3% | 11.7% | 0.1% |
| 78 in / 67 out | favorable 80/60 | 185 | 53,510 | 45,954 - 61,855 | +168% | 5.3% | 7.2% | 0.0% |
| observed candle | random 70% | 186 | 25,421 | 21,463 - 30,161 | +27% | 11.2% | 16.0% | 1.4% |
| observed candle | adverse 60/80 | 186 | 17,643 | 14,966 - 21,044 | -12% | 22.8% | 33.3% | 88.2% |
| observed candle | favorable 80/60 | 185 | 36,280 | 30,834 - 42,861 | +81% | 8.0% | 11.2% | 0.0% |

Reference, 100% of in-window trades taken (265): assumed +154.9% (DD 8.0%), observed +39.5% (DD 11.1%)
NBA-only, 100% taken (164 trades): assumed +58.2% (DD 7.9%), observed +9.9% (DD 13.4%); at 70% that is about 115 trades