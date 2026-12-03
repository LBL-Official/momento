"""Shared library for the NCAAB V1 pregame models M5-M8 (transposed from the NBA V1 program, machine-stryke-v1-impl).

Standing rules enforced here, not by convention:
  * FITTING / CALIBRATION data = 2026-27 only (`hist.require_fit_season`); older seasons exist only behind `infra=True`
    and every output built from them carries NOT_FOR_FORECASTS.
  * Point in time = ET-date rule shared with M1: a game dated D may use only games dated < D (never same-day games).
  * Nothing here reads a market price as a model input (the lines are used only by `baselines` for comparison).
Research only; submits nothing."""
