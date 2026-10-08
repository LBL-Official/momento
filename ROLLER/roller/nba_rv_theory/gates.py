"""Hard freshness / kill-switch gates. Every suppressed candidate records exact reject reasons."""

from __future__ import annotations

from roller.nba_rv_theory.config import FreshnessConfig, ModelConfig, SignalConfig

READY = "READY"
STALE_EXTERNAL = "STALE_EXTERNAL"
STALE_KALSHI = "STALE_KALSHI"
GAME_STATE_UNCERTAIN = "GAME_STATE_UNCERTAIN"
BOOK_SEQUENCE_GAP = "BOOK_SEQUENCE_GAP"
RESYNCING = "RESYNCING"
MARKET_SUSPENDED = "MARKET_SUSPENDED"
MODEL_UNCERTAIN = "MODEL_UNCERTAIN"
SURFACE_INFEASIBLE = "SURFACE_INFEASIBLE"
MAPPING_ERROR = "MAPPING_ERROR"
SHADOW_ONLY = "SHADOW_ONLY"
LEDGER_INCONSISTENT = "LEDGER_INCONSISTENT"
LIKELY_STALE_EXTERNAL_QUOTE = "LIKELY_STALE_EXTERNAL_QUOTE"
QUOTE_TOO_WIDE = "QUOTE_TOO_WIDE"
INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"
GAME_FINAL = "GAME_FINAL"
NO_DEPTH = "NO_DEPTH"
FEE_MISMATCH = "FEE_MISMATCH"


def game_gate_reasons(now_ns: int, actor, fcfg: FreshnessConfig, mcfg: ModelConfig, kalshi_alive_wall_ns: int = 0) -> list[str]:
    """Game-level reasons blocking NEW entries (empty list == READY)."""
    reasons: list[str] = []
    if actor.mapping_error:
        reasons.append(MAPPING_ERROR)
    if actor.resyncing:
        reasons.append(RESYNCING)
    if actor.seq_gap:
        reasons.append(BOOK_SEQUENCE_GAP)
    alive = max(kalshi_alive_wall_ns, actor.last_kalshi_wall_ns)
    if not alive or now_ns - alive > fcfg.kalshi_max_age_ms * 1_000_000:
        reasons.append(STALE_KALSHI)
    if not actor.warm:
        reasons.append(INSUFFICIENT_INFORMATION)
    st = actor.state
    if st.status == "in":
        if fcfg.game_state_required_live and (now_ns - st.wall_ns > fcfg.game_state_max_age_ms * 1_000_000):
            reasons.append(GAME_STATE_UNCERTAIN)
        if st.anomaly:
            reasons.append(GAME_STATE_UNCERTAIN)
    if st.status == "post" or st.final:
        reasons.append(GAME_FINAL)
    ext = actor.external
    if fcfg.external_required_for_entry and (ext.status != "open" or now_ns - ext.observed_wall_ns > fcfg.external_max_age_ms * 1_000_000):
        reasons.append(STALE_EXTERNAL)
    if actor.fit is None:
        reasons.append(MODEL_UNCERTAIN)
    elif actor.fit_dirty and now_ns - actor.dirty_since_wall_ns > mcfg.stale_fair_ms * 1_000_000:
        reasons.append(MODEL_UNCERTAIN)   # inputs changed and the slow path has not caught up
    if actor.ledger_inconsistent:
        reasons.append(LEDGER_INCONSISTENT)
    return reasons


def market_gate_reasons(fv, top: dict, scfg: SignalConfig, mcfg: ModelConfig, suspended: bool, fee_mismatch: bool = False) -> list[str]:
    reasons: list[str] = []
    if suspended:
        reasons.append(MARKET_SUSPENDED)
    if fee_mismatch:
        reasons.append(FEE_MISMATCH)
    if not top.get("synced"):
        reasons.append(RESYNCING)
    bid, ask = top.get("bid_e4"), top.get("ask_e4")
    if bid is None or ask is None:
        reasons.append(NO_DEPTH)
    elif (ask - bid) / 100.0 > scfg.max_market_spread_cents:
        reasons.append(QUOTE_TOO_WIDE)
    if fv.sd_logit > mcfg.max_fair_sd_logit:
        reasons.append(MODEL_UNCERTAIN)
    if fv.n_points < mcfg.min_nontarget_points:
        reasons.append(INSUFFICIENT_INFORMATION)
    return reasons
