# Shadow detector spec (what the running engine shows and logs)
Terminal `:3902` shows per game: pregame underdog, score/clock (ESPN age), Pinnacle live fair + age + last shock, Kalshi NO bid/ask/depth, divergence (gross, mid), stage, maker bid,
quantity, order status, sim/demo fills, latency (signal->send->ack), ESPN confirmation lag, markouts and the final ledger. Every candidate, missed signal and false positive is a row in
`bot/decisions.jsonl` (kinds: PIN_SHOCK, SHADOW_BUY_NO/BUY_NO, MISSED, SKIP, SCORE_CHANGE, ESPN_CONFIRMED, SIM_FILL_PRINT, SIM_EXIT_PRINT, CANCEL, MARKOUT, LEDGER, STAGE). Thresholds are
frozen by the launchd environment for the whole prospective sample; the manifest records the git revision and counts.
