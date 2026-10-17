"""Q2 research subsystem (MACHINE prerequisite, not MACHINE): the Q2 12:00 forecasting boundary.

  features.py      cutoff-eligible game/team feature frame at Q2 12:00 (pregame priors from PRIOR games + Q1 evidence)
  assimilation.py  Q1 -> Q2 information assimilation (calibrated carry-over of Q1 surprises; team and player level)
  transitions.py   typed, normalised Q2 event-transition estimators (possession / shot / rebound / foul / turnover / time)
  benchmarks.py    seven statistical Q2 outcome benchmark models with joint (home, away) distributions and walk-forward scoring
  paths.py         Q2 trajectory research dataset (future labels; evaluation-mode access only)
  labels.py        Q2 path statistical labels (first-passage ordering, runs, droughts, excursions, ...)
  context.py       Q2PredictionContext v1.1 (versioned, validated, hashed)
The simulation loop, first-passage optimisation and any order logic are out of scope and absent."""
