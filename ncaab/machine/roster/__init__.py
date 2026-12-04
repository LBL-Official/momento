"""MACHINE-NCAAB roster / minutes layer (SM V1 spec 3C). See docs/ROSTER_MINUTES.md.

history.py   point-in-time (PIT) per-(team game, pool player) features from the STRYKE-NCAAB store
model.py     p_play + conditional-minutes ridge models, complete 200(+25/OT) minutes allocation simulator
provider.py  registry-friendly provider: min-share distributions per player/team at a cutoff, team roster features, saved snapshots
experiment.py  starter-history experiment (prior-game five vs history vs team-only vs [no verified pre-tip source])
"""
