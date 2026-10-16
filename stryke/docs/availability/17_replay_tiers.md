# 17. Historical Replay Integrity Tiers

| Tier | Admits | Produced when | Caveat |
|---|---|---|---|
| **A** strict observed-as-of | observations with a recorded receipt time ≤ cutoff | live games archived by `live/archive.py` (2026-27) | the only tier equivalent to live operation |
| **B** verified publication | injury-report rows by slot publication time; Q1 events by feed wallclock + 45 s | historical games with report coverage | STRYKE did not receive these live; publication proof is the filename slot |
| **C** reconstructed | Q1 events by wallclock + latency; rosters from prior games; no report rows | games/seasons without report coverage | eligibility of bench players is probabilistic; nothing is filled from the box |
| **oracle** | final box-score participation as hindsight | diagnostics only | never persisted as a forecast, never served to MACHINE (`validate` rejects it) |
| **D** labels | realized Q2 rotations, minutes, final box | training / evaluation | never an input (`test_K`) |

Backtest results are reported per tier (`rotation_validation.tier`), never pooled into one number.
