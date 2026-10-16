# 6. Active Rosters and Eligibility

Roster membership is derived from **prior completed games only**: `snapshot.prior_roster(team, season, before)` returns every player who appeared for the team in its last 15 games whose `final_at < cutoff`, with games played, starts, minutes and last appearance. A player traded in February is on his old team in a November snapshot because only earlier games are read (`test_G`). Final-season rosters are never used.

Separate states (never collapsed): contract/roster membership (prior appearances) · game eligibility (report status or confirmed appearance) · pregame reported availability (report status) · confirmed participation (Q1 appearance) · currently on court (Q1-end lineup) · projected future participation (`p_enter_q2`).

Groups at the cutoff: **A** confirmed Q1 participant · **B** confirmed eligible but unused (report AVAILABLE / PROBABLE) · **C** plausible unconfirmed bench (prior roster, no confirmation; `eligibility_prior` = shrunk appearance rate scaled by a QUESTIONABLE/DOUBTFUL report) · **D** confirmed unavailable (OUT / suspension / not with team / G League at the latest slot ≤ cutoff) · **E** unknown (early season, no prior games). Non-appearance in Q1 is never unavailability; a DNP in the final box never removes a candidate (`test_A`, `test_C`).
