# 4. Pregame Lineup Ingestion

Two streams are distinguished by design: **projected** starters (predictions) and **confirmed** starters (official announcements), each with publication and receipt times. Status today:

- Confirmed lineups from the NBA.com daily lineups JSON: blocked (stats.nba.com unreachable). The liveData box score's `starter` flags are archived during live games with their receipt time; before the game starts they are not populated, and after the game the finalized file is Tier D.
- Projected lineups from third parties: not integrated (no permitted free source identified; paid providers excluded).
- STRYKE's own starter model: implemented for the Q1-ending cutoff as part of the rotation model (Q1 starters are observed), and for pregame cutoffs through the Phase II lineup engine (`lineup/engine.py`, position-aware, with the inactive list only when it is cutoff-eligible).

Realized box-score starters are never treated as confirmed before an announcement with a timestamp exists.
