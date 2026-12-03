"""MACHINE-NCAAB availability layer (injury input for the team-level model).

Source reality (checked 2026-12-03): the ESPN college injuries feed returns ZERO injuries in all 25 captured snapshots, and the store's
availability_signals hold only retrospective box-score DNPs (no reason text). There is NO pre-game injury report for NCAAB. This layer therefore
derives availability from PARTICIPATION HISTORY (point-in-time: only games dated before the target game) and exposes a signal hook for any
future listing source. Absence of a report is never availability: every probability is a model output, not a fact.
"""
