//! FIRST79 midpoint policy (strategy version FIRST79_LIVE_V2). Pure deterministic reducer; never performs I/O.
//! Whole-contract execution uses the existing audited order/exposure primitives.
//! Production stays blocked until fractional-fill support and all live gates pass.
use crate::sizing_epoch::{AdmissionBudget, ReconciledEquity, SizingEpochs};
use crate::{
    BookSide, EmergencyPolicy, FeeModel, GameBook, Liquidity, OrderEvent, OrderRecord, OrderRole,
    OrderSpec, PlanStep, Residual, TimeInForce,
};
use chrono::{DateTime, Utc};
use chrono_tz::America::Los_Angeles;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum Sport {
    NBA,
    NCAAB,
}

// ------------------------------------------------------------------------------------------
// FIRST79 lanes. One strategy family; a lane is the SIGNAL window (sport window, entry budget, capacity).
// The lane is fixed by when the signal occurs and never changes with the period the fill happens in.
// ------------------------------------------------------------------------------------------

/// Integer capacity units. A standard 6% position is 3, an early 4% position is 2 (4/6 = 2/3
/// exactly), and the portfolio holds 24, so the old maximum of eight 6% positions is preserved.
/// No floating point, no rounding, no "0.67".
pub const STANDARD_6_PERCENT_CAPACITY_UNITS: u32 = 3;
pub const EARLY_4_PERCENT_CAPACITY_UNITS: u32 = 2;
pub const PORTFOLIO_CAPACITY_UNITS: u32 = 24;
pub const STANDARD_ENTRY_BPS: u32 = 600;
pub const EARLY_ENTRY_BPS: u32 = 400;

/// Strategy family and version of every trade this reducer creates.
pub const STRATEGY_VERSION: &str = "FIRST79_LIVE_V2";
/// The signal: the first verified in-game midpoint >= 79c, in integer half-cents (`bid + ask`).
pub const SIGNAL_MID2: u32 = 158;
/// Legal intentional A limits after the signal, inclusive.
pub const ENTRY_MIN_CENTS: u16 = 77;
pub const ENTRY_MAX_CENTS: u16 = 83;
/// The signal is terminal for new A acquisition once the best ask is ABOVE this.
pub const SIGNAL_DEAD_ASK_ABOVE: u16 = 86;
/// An actual confirmed A fill at or below this is LOW bucket (stop at B34), above it HIGH (B32).
pub const LOW_BUCKET_MAX_FILL_CENTS: u16 = 78;
pub const STOP_B_BID_LOW: u16 = 34;
pub const STOP_B_BID_HIGH: u16 = 32;
/// B best bid at or above this while A is unpaired: stop adding B and exit the exact unpaired A.
pub const CATASTROPHE_B_BID: u16 = 75;

/// Immutable strategy identity of a trade. Persisted at admission, never inferred afterwards.
#[derive(
    Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
pub enum LaneId {
    /// The original late NBA lane (kept as the serde default so pre-lane state decodes unchanged).
    #[default]
    #[serde(rename = "NBA_FIRST79_Q3_6")]
    NbaFirst79Q3_6,
    #[serde(rename = "NBA_FIRST79_Q2_4")]
    NbaFirst79Q2_4,
    #[serde(rename = "NCAAB_FIRST79_H2_FIRST10_6")]
    NcaabFirst79H2First10_6,
    #[serde(rename = "NCAAB_FIRST79_H1_SECOND10_4")]
    NcaabFirst79H1Second10_4,
}

impl LaneId {
    pub const ALL: [LaneId; 4] = [
        LaneId::NbaFirst79Q3_6,
        LaneId::NbaFirst79Q2_4,
        LaneId::NcaabFirst79H2First10_6,
        LaneId::NcaabFirst79H1Second10_4,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            LaneId::NbaFirst79Q3_6 => "NBA_FIRST79_Q3_6",
            LaneId::NbaFirst79Q2_4 => "NBA_FIRST79_Q2_4",
            LaneId::NcaabFirst79H2First10_6 => "NCAAB_FIRST79_H2_FIRST10_6",
            LaneId::NcaabFirst79H1Second10_4 => "NCAAB_FIRST79_H1_SECOND10_4",
        }
    }

    pub fn sport(self) -> Sport {
        match self {
            LaneId::NbaFirst79Q3_6 | LaneId::NbaFirst79Q2_4 => Sport::NBA,
            LaneId::NcaabFirst79H2First10_6 | LaneId::NcaabFirst79H1Second10_4 => Sport::NCAAB,
        }
    }

    pub fn window(self) -> LaneWindow {
        match self {
            LaneId::NbaFirst79Q3_6 => LaneWindow::NbaQ3,
            LaneId::NbaFirst79Q2_4 => LaneWindow::NbaQ2,
            LaneId::NcaabFirst79H2First10_6 => LaneWindow::NcaabH2First10,
            LaneId::NcaabFirst79H1Second10_4 => LaneWindow::NcaabH1Second10,
        }
    }

    /// The lane that owns the late window of a sport (used for the legacy `window` helpers).
    pub fn is_late(self) -> bool {
        matches!(
            self,
            LaneId::NbaFirst79Q3_6 | LaneId::NcaabFirst79H2First10_6
        )
    }
}

/// Sports windows, from the frozen research code (`backtest.py`: period 2/3 and rem > 0;
/// `backtest_ncaab.py`: period 1 and 0 < rem <= 600, period 2 and 600 <= rem <= 1200) and the
/// authoritative contract (`resolved.sport_windows`). Clock is seconds remaining in the period.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum LaneWindow {
    NbaQ2,
    NbaQ3,
    NcaabH1Second10,
    NcaabH2First10,
}

impl LaneWindow {
    pub fn contains(self, s: &SportsState) -> bool {
        s.status == "in"
            && match self {
                LaneWindow::NbaQ2 => s.period == 2 && s.clock_seconds > 0 && s.clock_seconds <= 720,
                LaneWindow::NbaQ3 => s.period == 3 && s.clock_seconds <= 720,
                LaneWindow::NcaabH1Second10 => {
                    s.period == 1 && s.clock_seconds > 0 && s.clock_seconds <= 600
                }
                LaneWindow::NcaabH2First10 => {
                    s.period == 2 && (600..=1200).contains(&s.clock_seconds)
                }
            }
    }

    /// The game is in progress but this window has not opened yet and opens within `lead_s`
    /// seconds of game clock (period breaks count: halftime and quarter breaks are "about to
    /// open"). Used only to warm the REST fallback; it never admits anything.
    pub fn opens_within(self, s: &SportsState, lead_s: u16) -> bool {
        s.status == "in"
            && match self {
                // Q2 opens at the start of period 2: last `lead_s` of Q1, including the break.
                LaneWindow::NbaQ2 => s.period == 1 && s.clock_seconds <= lead_s,
                // Q3 opens after halftime: last `lead_s` of Q2, including halftime (clock 0).
                LaneWindow::NbaQ3 => s.period == 2 && s.clock_seconds <= lead_s,
                // H1 second ten opens when H1 reaches 10:00 remaining.
                LaneWindow::NcaabH1Second10 => {
                    s.period == 1 && s.clock_seconds > 600 && s.clock_seconds - 600 <= lead_s
                }
                // H2 first ten opens after halftime: end of H1 (the whole last `lead_s` and the break).
                LaneWindow::NcaabH2First10 => s.period == 1 && s.clock_seconds <= lead_s,
            }
    }

    /// Where an ALIVE signal of this lane may still work its entry. The early lanes carry into the
    /// next lane's window (NBA Q2 signal through Q3; NCAAB H1-second-10 through the H2 first 10);
    /// the late lanes end with their own window. Halftime is inside the span (ownership is never
    /// erased by an intermission).
    pub fn entry_open(self, s: &SportsState) -> bool {
        s.status == "in"
            && match self {
                LaneWindow::NbaQ2 => {
                    (s.period == 2 && s.clock_seconds <= 720)
                        || (s.period == 3 && s.clock_seconds > 0)
                }
                LaneWindow::NbaQ3 => s.period == 3 && s.clock_seconds > 0 && s.clock_seconds <= 720,
                LaneWindow::NcaabH1Second10 => {
                    (s.period == 1 && s.clock_seconds <= 600)
                        || (s.period == 2 && (600..=1200).contains(&s.clock_seconds))
                }
                LaneWindow::NcaabH2First10 => {
                    s.period == 2 && (600..=1200).contains(&s.clock_seconds)
                }
            }
    }

    /// The final execution window of the signal is over for good: NBA end of Q3, NCAAB end of the
    /// H2 first ten minutes, or the game is final. Never reopens.
    pub fn entry_ended(self, s: &SportsState) -> bool {
        s.status == "post"
            || match self {
                LaneWindow::NbaQ2 | LaneWindow::NbaQ3 => {
                    s.period > 3 || (s.period == 3 && s.clock_seconds == 0)
                }
                LaneWindow::NcaabH1Second10 | LaneWindow::NcaabH2First10 => {
                    s.period > 2 || (s.period == 2 && s.clock_seconds < 600)
                }
            }
    }

    /// The SIGNAL window is over (a later period...). Used for the signal-owner window only.
    pub fn ended(self, s: &SportsState) -> bool {
        s.status == "post"
            || match self {
                LaneWindow::NbaQ2 => s.period > 2 || (s.period == 2 && s.clock_seconds == 0),
                LaneWindow::NbaQ3 => s.period > 3 || (s.period == 3 && s.clock_seconds == 0),
                LaneWindow::NcaabH1Second10 => {
                    s.period > 1 || (s.period == 1 && s.clock_seconds == 0)
                }
                LaneWindow::NcaabH2First10 => {
                    s.period > 2 || (s.period == 2 && s.clock_seconds < 600)
                }
            }
    }
}

/// One lane's owner-resolved parameters (the window and sport are fixed by the lane identity).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LaneSpec {
    pub id: LaneId,
    pub entry_budget_bps: u32,
    pub capacity_units: u32,
}

/// The authoritative lane table: every lane exactly once, plus the shared portfolio capacity.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LaneTable {
    pub portfolio_capacity_units: u32,
    pub lanes: Vec<LaneSpec>,
}

impl Default for LaneTable {
    fn default() -> Self {
        let l = |id, bps, units| LaneSpec {
            id,
            entry_budget_bps: bps,
            capacity_units: units,
        };
        Self {
            portfolio_capacity_units: PORTFOLIO_CAPACITY_UNITS,
            lanes: vec![
                l(
                    LaneId::NbaFirst79Q3_6,
                    STANDARD_ENTRY_BPS,
                    STANDARD_6_PERCENT_CAPACITY_UNITS,
                ),
                l(
                    LaneId::NbaFirst79Q2_4,
                    EARLY_ENTRY_BPS,
                    EARLY_4_PERCENT_CAPACITY_UNITS,
                ),
                l(
                    LaneId::NcaabFirst79H2First10_6,
                    STANDARD_ENTRY_BPS,
                    STANDARD_6_PERCENT_CAPACITY_UNITS,
                ),
                l(
                    LaneId::NcaabFirst79H1Second10_4,
                    EARLY_ENTRY_BPS,
                    EARLY_4_PERCENT_CAPACITY_UNITS,
                ),
            ],
        }
    }
}

impl LaneTable {
    /// Same lanes, a different portfolio size (tests and what-if sizing).
    pub fn with_portfolio_units(units: u32) -> Self {
        Self {
            portfolio_capacity_units: units,
            ..Self::default()
        }
    }

    pub fn spec(&self, id: LaneId) -> Option<&LaneSpec> {
        self.lanes.iter().find(|l| l.id == id)
    }

    pub fn validate(&self) -> Result<(), String> {
        let mut seen = std::collections::BTreeSet::new();
        for l in &self.lanes {
            if !seen.insert(l.id)
                || !(1..=10_000).contains(&l.entry_budget_bps)
                || l.capacity_units == 0
                || l.capacity_units > self.portfolio_capacity_units
            {
                return Err("INVALID_LANE_TABLE".into());
            }
        }
        if seen.len() != LaneId::ALL.len() || self.portfolio_capacity_units == 0 {
            return Err("INVALID_LANE_TABLE".into());
        }
        Ok(())
    }

    /// Some lane of `sport` opens within `lead_s` (and none is open now).
    pub fn approaching(&self, sport: Sport, s: &SportsState, lead_s: u16) -> bool {
        self.classify(sport, s).is_none()
            && LaneId::ALL.into_iter().any(|l| {
                l.sport() == sport && self.spec(l).is_some() && l.window().opens_within(s, lead_s)
            })
    }

    /// The lane that owns a first touch observed in sports state `s`, or `None` when the touch is
    /// outside every lane's window (the game is still consumed).
    pub fn classify(&self, sport: Sport, s: &SportsState) -> Option<LaneId> {
        LaneId::ALL
            .into_iter()
            .find(|l| l.sport() == sport && l.window().contains(s) && self.spec(*l).is_some())
    }
}

/// Portfolio loss limits, in basis points of the frozen epoch's starting equity. **Owner economic
/// decision**: no value exists in the owner's instructions, so every limit is unset (`None`) and the
/// breaker is inert until the owner names them. Unset fields are not serialized, so adding the
/// mechanism does not change the policy hash.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct LossLimits {
    /// Realized (completed, reconciled) loss in one session.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_session_realized_loss_bps: Option<u32>,
    /// Realized plus conservatively marked open loss in one session.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_session_total_loss_bps: Option<u32>,
    /// Realized drawdown from the epoch's peak cumulative P&L.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_epoch_drawdown_bps: Option<u32>,
}

impl LossLimits {
    pub fn is_unset(&self) -> bool {
        *self == Self::default()
    }
    pub fn resolved(&self) -> bool {
        self.max_session_realized_loss_bps.is_some()
            && self.max_session_total_loss_bps.is_some()
            && self.max_epoch_drawdown_bps.is_some()
    }
}

/// Latched loss-breaker state. Replay-deterministic (rebuilt from the WAL).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct LossState {
    /// Session the session latch belongs to; a new session clears it.
    pub session: String,
    pub session_tripped: Option<String>,
    pub epoch_number: u64,
    pub epoch_realized_cc: i64,
    pub epoch_peak_cc: i64,
    pub epoch_tripped: Option<String>,
}

/// One modeled-vs-exchange fee comparison on a real fill.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeeCompare {
    #[serde(default)]
    pub strategy_id: String,
    pub event_id: String,
    pub client_order_id: String,
    pub fill_id: String,
    pub maker: bool,
    pub count: u32,
    pub price_cents: u16,
    pub expected_fee_cc: i64,
    pub actual_fee_cc: i64,
    pub delta_cc: i64,
    pub at_ms: i64,
}

/// Running record of every fill whose exchange fee was read. A nonzero delta raises a P1
/// NoNewEntries incident (`fee-actual-mismatch`) that only the owner resolves.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct FeeAudit {
    pub compared: u64,
    pub mismatches: u64,
    /// Fills whose fee or liquidity flag was not read (never treated as zero).
    pub unread: u64,
    pub last: Option<FeeCompare>,
    pub last_mismatch: Option<FeeCompare>,
}

/// Deploy-guard view of live exposure (see `Engine::exposure_report`).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct ExposureReport {
    pub flat: bool,
    pub open_positions: Vec<String>,
    pub nonfinal_orders: Vec<String>,
    pub unknown_orders: Vec<String>,
    pub unsettled: Vec<String>,
    pub open_entries: Vec<String>,
}

/// Per-lane fleet status (Control Room).
#[derive(Clone, Debug, Serialize)]
pub struct LaneStatus {
    pub strategy_id: &'static str,
    pub sport: &'static str,
    pub entry_budget_bps: u32,
    pub capacity_units: u32,
    pub candidate_games: usize,
    pub consumed_games: usize,
    pub open_positions: usize,
    pub reserved_positions: usize,
    pub completions: usize,
    pub realized_pnl_centicents: i64,
    pub sizing_epoch: Option<u64>,
}

/// Per-game FIRST79 ownership (Control Room).
#[derive(Clone, Debug, Serialize)]
pub struct GameFirst79 {
    pub event_id: String,
    pub first79_consumed: bool,
    pub first79_timestamp_ms: Option<i64>,
    pub first79_period: Option<u8>,
    pub first79_clock_seconds: Option<u16>,
    /// A high quote seen while the sports state could not say pre-vs-in-game (NOT a touch).
    pub unverified_high_quote_ms: Option<i64>,
    /// OUTSIDE_WINDOW | NBA_Q2_4 | NBA_Q3_6 | NCAAB_H1_SECOND10_4 | NCAAB_H2_FIRST10_6 | NOT_TOUCHED
    pub classification: &'static str,
    pub strategy_id: Option<&'static str>,
    pub blocked_reason: Option<String>,
}

/// Fleet-level capacity and hedge-reserve view. `None` means UNKNOWN, never zero.
#[derive(Clone, Debug, Serialize)]
pub struct FleetSnapshot {
    pub portfolio_capacity_units: u32,
    pub capacity_units_used: u32,
    pub capacity_units_reserved: u32,
    pub capacity_units_available: u32,
    pub exact_required_hedge_reserve_cc: i64,
    pub conservative_reserved_cc: i64,
    pub exact_available_collateral_cc: Option<i64>,
    pub hedge_capacity_safe: Option<bool>,
    pub lanes: Vec<LaneStatus>,
    pub games: Vec<GameFirst79>,
}

pub fn lane_label(l: LaneId) -> &'static str {
    match l {
        LaneId::NbaFirst79Q3_6 => "NBA_Q3_6",
        LaneId::NbaFirst79Q2_4 => "NBA_Q2_4",
        LaneId::NcaabFirst79H2First10_6 => "NCAAB_H2_FIRST10_6",
        LaneId::NcaabFirst79H1Second10_4 => "NCAAB_H1_SECOND10_4",
    }
}

/// A point-in-time view for the Control Room.
#[derive(Clone, Debug, Serialize)]
pub struct LossSnapshot {
    pub session: String,
    pub limits: LossLimits,
    pub limits_resolved: bool,
    pub session_realized_cc: i64,
    pub open_conservative_cc: i64,
    pub session_total_cc: i64,
    pub unmarked_positions: usize,
    pub epoch_realized_cc: i64,
    pub epoch_peak_cc: i64,
    pub epoch_drawdown_cc: i64,
    pub session_threshold_realized_cc: Option<i64>,
    pub session_threshold_total_cc: Option<i64>,
    pub epoch_threshold_cc: Option<i64>,
    pub session_state: String,
    pub epoch_state: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Policy {
    pub quote_max_age_ms: i64,
    pub sports_max_age_ms: i64,
    /// Maximum age of the reconciled account snapshot at admission, resize and management.
    /// Deliberately NOT the sports bound: the account is read on a slower cycle (60 s), and a
    /// terminal first touch must not be lost to a snapshot that is merely a few seconds old.
    /// Engineering default = two reconciliation cycles; flagged for owner review.
    #[serde(default = "default_account_max_age_ms")]
    pub account_max_age_ms: i64,
    /// Session trade cap: filled trades per session (NBA + NCAAB combined). Owner-resolved: 20.
    #[serde(default = "default_max_filled_trades_per_session")]
    pub max_filled_trades_per_session: u32,
    /// FIRST79 lanes and the shared portfolio capacity (24 integer units = eight 6% positions).
    #[serde(default)]
    pub lanes: LaneTable,
    /// Session boundary hour in America/Los_Angeles. Owner-resolved: 4 (04:00).
    #[serde(default = "default_session_start_hour_la")]
    pub session_start_hour_la: u8,
    /// Capital reserved per trade for its complementary hedge, in basis points of the epoch
    /// equity. Owner-stated "approximately 6%": 600.
    #[serde(default = "default_hedge_reserve_bps")]
    pub hedge_reserve_bps: u32,
    /// Entry is abandoned when the selected midpoint (half-cent units) reaches this. 170 = 85c.
    #[serde(default = "default_entry_abandon_mid2")]
    pub entry_abandon_mid2: u32,
    /// Hedge urgency starts here (ms from the first valid hedge trigger). Owner: 15 s.
    #[serde(default = "default_hedge_soft_timeout_ms")]
    pub hedge_soft_timeout_ms: i64,
    /// Passive hedge abandoned here if any residual is unpaired. Owner: 60 s. Never reset.
    #[serde(default = "default_hedge_hard_timeout_ms")]
    pub hedge_hard_timeout_ms: i64,
    /// Hard catastrophe ceiling for the passive B bid, cents. Owner: 50.
    #[serde(default = "default_hedge_ceiling_cents")]
    pub hedge_ceiling_cents: u16,
    /// Longest silence between two books of the same contract before FIRST79 history is no longer
    /// trustworthy (an outage or restart could hide a touch). Engineering default; owner review.
    #[serde(default = "default_max_quote_gap_ms")]
    pub max_quote_gap_ms: i64,
    /// Engineering (owner review): minimum time between hedge reprices.
    #[serde(default = "default_hedge_reprice_ms")]
    pub hedge_reprice_ms: i64,
    /// Engineering (owner review): an opponent book older than this while a hedge is live is stale.
    #[serde(default = "default_hedge_stale_ms")]
    pub hedge_stale_ms: i64,
    pub entry_reprice_ms: i64,
    /// First residual-A reduce-only IOC limit. Owner-named with floor.
    #[serde(default)]
    pub emergency_start_cents: Option<u16>,
    /// Lowest authorized residual-A IOC limit. Owner-named 25→01 ladder.
    pub emergency_floor_cents: Option<u16>,
    pub fee_model: FeeModel,
    pub fee_version: String,
    /// Portfolio loss limits (owner decision; unset = breaker inert).
    #[serde(default, skip_serializing_if = "LossLimits::is_unset")]
    pub loss: LossLimits,
}
pub fn default_account_max_age_ms() -> i64 {
    120_000
}
pub fn default_max_filled_trades_per_session() -> u32 {
    20
}
pub fn default_session_start_hour_la() -> u8 {
    4
}
pub fn default_hedge_reserve_bps() -> u32 {
    600
}
/// Retained for policy compatibility only; the FIRST79 signal ends on `best ask > 86`.
pub fn default_entry_abandon_mid2() -> u32 {
    170
}
pub fn default_hedge_soft_timeout_ms() -> i64 {
    15_000
}
pub fn default_hedge_hard_timeout_ms() -> i64 {
    60_000
}
pub fn default_hedge_ceiling_cents() -> u16 {
    // Highest B price a stop hedge may rest at: strictly below the catastrophe boundary (B bid 75).
    CATASTROPHE_B_BID - 1
}
pub fn default_hedge_reprice_ms() -> i64 {
    // Anti-thrash only (10 ms, selected by the dwell sweep: non-binding at the venue round trip, so
    // the hedge follows B as fast as the venue can act), not a strategy timer.
    10
}
pub fn default_hedge_stale_ms() -> i64 {
    20_000
}
pub fn default_max_quote_gap_ms() -> i64 {
    30_000
}
impl Policy {
    pub fn validate(&self) -> Result<(), String> {
        if self.quote_max_age_ms <= 0
            || self.sports_max_age_ms <= 0
            || self.account_max_age_ms <= 0
            || self.max_filled_trades_per_session == 0
            || self.hedge_soft_timeout_ms <= 0
            || self.hedge_hard_timeout_ms <= self.hedge_soft_timeout_ms
            || !(1..=99).contains(&self.hedge_ceiling_cents)
            || self.hedge_reprice_ms <= 0
            || self.hedge_stale_ms <= 0
            || self.session_start_hour_la > 23
            || self.max_quote_gap_ms <= 0
            || self.entry_reprice_ms <= 0
            || self.fee_version.is_empty()
        {
            return Err("INVALID_V1_POLICY".into());
        }
        self.lanes.validate()?;
        match (self.emergency_start_cents, self.emergency_floor_cents) {
            (None, None) => {}
            (Some(start), Some(floor))
                if (1..=99).contains(&floor) && (1..=99).contains(&start) && floor <= start => {}
            _ => return Err("INVALID_V1_POLICY".into()),
        }
        self.fee_model
            .order_fee_centicents(Liquidity::Maker, 1, 78)
            .map_err(|e| format!("{e:?}"))?;
        Ok(())
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Mapping {
    pub event_id: String,
    pub sport: Sport,
    pub tickers: [String; 2],
    pub espn_event_id: String,
    pub espn_team_ids: [String; 2], // same order as tickers, verified mapping
    pub season: String,
    pub membership_evidence: Option<String>,
    pub both_p5: bool,
    pub complement_evidence: String,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct SportsState {
    pub event_id: String,
    pub status: String, // pre, in, post
    pub period: u8,
    pub clock_seconds: u16,
    pub scores: [u32; 2],
    pub received_ms: i64,
    pub provider_ms: Option<i64>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Quote {
    pub side: usize,
    pub bid: u16,
    pub ask: u16,
    pub receive_ms: i64,
    pub exchange_ms: Option<i64>,
}
impl Quote {
    pub fn mid2(&self) -> u32 {
        u32::from(self.bid) + u32::from(self.ask)
    }
    pub fn valid(&self, now: i64, max_age: i64) -> bool {
        self.side < 2
            && self.bid <= self.ask
            && self.ask <= 100
            && now >= self.receive_ms
            && now - self.receive_ms <= max_age
            && self
                .exchange_ms
                .is_none_or(|ts| ts <= now && now - ts <= max_age)
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FirstTouch {
    pub quote: Quote,
    pub sports: Option<SportsState>,
    pub reason: Option<String>,
    /// The lane that owns this touch (`None` = outside every lane's window: the game is consumed
    /// and can never trade). Fixed at the touch; never recomputed.
    #[serde(default)]
    pub lane: Option<LaneId>,
}
/// Why residual original A is being sold directly instead of paired. A rising B is never a trigger
/// by itself; the only economic trigger is `B75Catastrophe` (B best bid >= 75 with A unpaired). The
/// others are safety exits: collateral short for the hedge, or the market stopped trading.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExitKind {
    #[default]
    None,
    HedgeCollateral,
    MarketInactive,
    /// Opponent best bid reached 75c with A unpaired: B stopped, exact unpaired A sold at 25 -> 1.
    B75Catastrophe,
}

/// The direct-exit (emergency) ladder, one state per trade. The ladder is finite: rungs
/// `start, start-1, ..., floor` are each sent at most once, and a rung only counts once the venue
/// has definitively finished it. After the floor rung the residual is never re-sold automatically.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ExitLadderState {
    #[default]
    NotStarted,
    /// A rung is staged, sent or finished and another rung remains.
    Active,
    /// The floor rung is staged or in flight.
    FloorAttemptPending,
    /// The floor rung has finished; the residual is being reconciled.
    FloorAttempted,
    /// Every rung is spent and unpaired exposure remains: unmanaged risk, P0, no new entries.
    FloorExhausted,
    Flat,
    /// Something unsettled or inconsistent: nothing new is sent until the venue answers.
    ReconciliationRequired,
    /// An exit order's state is UNKNOWN: it is read back, never retried.
    Unknown,
}

/// Exit orders that never reached the exchange (refused or rejected) may be retried at the same
/// rung this many times before the ladder holds and raises an incident.
pub const MAX_UNSENT_EXIT_ATTEMPTS: usize = 3;

/// Entry lifecycle reason codes (owner-defined). Derived inside the engine, so they are
/// deterministic and survive restart through the WAL.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EntryState {
    #[default]
    EntryActive,
    EntryPartial,
    EntryExpiredAskAbove86,
    EntryExpiredQ3End,
    /// The lane's window ended (early lanes; the late NBA lane keeps `EntryExpiredQ3End`).
    EntryExpiredWindowEnd,
    EntryExpiredUnfilled,
    EntryPartialRemainderCanceled,
}

/// The pair-vs-exit comparison only runs when A's and B's books come from the same observation
/// instant. They arrive as two inputs, so for a moment one is new and the other old; deciding on
/// that inconsistent snapshot could abandon the hedge (irreversibly) for no reason.
pub const PAIR_SKEW_MS: i64 = 0;

/// Most entry orders one trade may create (rungs, retries, refusals). A bound, not a policy.
pub const MAX_ENTRY_ORDERS: usize = 12;

/// Best-first resting YES bids: (price in cents, whole contracts).
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BookDepth {
    pub bids: Vec<(u16, u32)>,
    pub receive_ms: i64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Trade {
    /// Immutable strategy identity (= the SIGNAL lane), fixed at admission. Sizing and capacity come
    /// from it forever, whatever period the fills happen in.
    #[serde(default)]
    pub lane: LaneId,
    /// Durable signal record, written once at admission (`FIRST79_LIVE_V2`).
    #[serde(default)]
    pub signal: SignalRecord,
    /// First stop trigger of each bucket: engine time and the trusted B best bid that triggered it.
    /// Sticky: never cleared, never re-armed.
    #[serde(default)]
    pub stop_high: Option<StopTrigger>,
    #[serde(default)]
    pub stop_low: Option<StopTrigger>,
    /// Engine time and sports period of the first and the latest confirmed A fill (evidence only).
    #[serde(default)]
    pub first_fill_ms: Option<i64>,
    #[serde(default)]
    pub first_fill_period: Option<u8>,
    #[serde(default)]
    pub last_fill_period: Option<u8>,
    pub selected: usize,
    pub budget: AdmissionBudget,
    pub book: GameBook,
    /// Session this trade was admitted in (America/Los_Angeles, shifted by the session start hour).
    #[serde(default)]
    pub session: String,
    #[serde(default)]
    pub entry_state: EntryState,
    #[serde(default)]
    pub entry_end_reason: Option<String>,
    /// Frozen at admission: epoch equity x hedge_reserve_bps.
    #[serde(default)]
    pub hedge_reserve_cents: u64,
    pub hedge_trigger_mid2: Option<u32>,
    /// Engine time of the first valid hedge trigger. Never reset by reprices or partial fills.
    #[serde(default)]
    pub hedge_trigger_ms: Option<i64>,
    #[serde(default)]
    pub hedge_last_reprice_ms: i64,
    /// Price the passive hedge should rest at now (None = hold what is working).
    #[serde(default)]
    pub hedge_target_cents: Option<u16>,
    #[serde(default)]
    pub hedge_last_decision_key: Option<String>,
    pub emergency: bool,
    pub exit_kind: ExitKind,
    pub direct_exit_attempts: u32,
    #[serde(default)]
    pub exit_state: ExitLadderState,
    pub entry_closed: bool,
    /// Entry is being worked but data/authority is not good enough right now (non-terminal).
    #[serde(default)]
    pub entry_paused: bool,
    pub last_entry_price: u16,
    pub last_entry_ms: i64,
    pub completed: bool,
    pub net_pnl_centicents: Option<i64>,
    pub initial_contracts: u32,
}
/// The immutable economic ownership record of a FIRST79 signal.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SignalRecord {
    pub strategy_version: String,
    pub strategy_id: String,
    pub signal_id: String,
    pub event_id: String,
    pub sport: String,
    pub selected_side: usize,
    pub signal_ms: i64,
    pub signal_period: u8,
    pub signal_clock_seconds: u16,
    pub signal_bid: u16,
    pub signal_ask: u16,
    pub signal_mid2: u32,
    pub entry_budget_bps: u32,
    pub capacity_units: u32,
    pub sizing_epoch: u64,
    pub frozen_epoch_equity_cents: u64,
}

/// One bucket's stop trigger evidence.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct StopTrigger {
    pub at_ms: i64,
    /// Trusted opponent best bid (cents) that crossed the bucket threshold.
    pub b_best_bid: u16,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Game {
    /// Immutable after registration; shared so a state copy is a pointer copy.
    pub mapping: std::sync::Arc<Mapping>,
    pub sports: Option<SportsState>,
    pub quotes: [Option<Quote>; 2],
    #[serde(default)]
    pub depth: [Option<BookDepth>; 2],
    /// Per side: Some(false) when the market is not trading.
    #[serde(default)]
    pub market_active: [Option<bool>; 2],
    pub history_complete: bool,
    pub pregame_ready: bool,
    pub first_touch: Option<FirstTouch>,
    pub trade: Option<Trade>,
    pub blocker: Option<String>,
    /// Receive time of the first midpoint >= 78c seen while the sports state could not say whether
    /// the game had started (stale, or none yet). It is NOT a FIRST79 touch: it only means the
    /// interval is unverifiable. A later fresh `pre` proves it was pregame and clears it; a later
    /// fresh in-game state proves the interval may contain the tip and makes history uncertain.
    #[serde(default)]
    pub unverified_touch_ms: Option<i64>,
}
/// What `Engine::apply_confined` saved so an uncommitted apply can be undone exactly.
#[derive(Debug)]
pub struct Undo {
    id: String,
    game: Option<Game>,
    account_clean: bool,
}
/// Filled trades of the CURRENT session carried in from a previous WAL generation (a migration),
/// so the session cap survives a WAL change. Dormant once the session key changes (04:00 LA).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SessionImport {
    pub session: String,
    pub filled: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Engine {
    #[serde(default)]
    pub session_import: Option<SessionImport>,
    #[serde(default)]
    pub loss: LossState,
    #[serde(default)]
    pub fee_audit: FeeAudit,
    /// Immutable for the life of an engine; shared so a state copy is a pointer copy.
    pub policy: std::sync::Arc<Policy>,
    pub authority: crate::portfolio_v1::Authority,
    pub epochs: Option<SizingEpochs>,
    pub games: BTreeMap<String, Game>,
    pub account_clean: bool,
    pub account_observed_ms: Option<i64>,
    pub account_cash_centicents: i64,
    /// Test hook: refuse the next confined apply after it ran, to prove the rollback.
    #[serde(skip)]
    pub fault_after_confined_apply: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "kind")]
pub enum Input {
    Register {
        mapping: Mapping,
    },
    Sports {
        state: SportsState,
    },
    Quote {
        event_id: String,
        quote: Quote,
    },
    /// Resting YES bids for one side, best first. Used to price a direct exit from real depth.
    Depth {
        event_id: String,
        side: usize,
        bids: Vec<(u16, u32)>,
        receive_ms: i64,
    },
    /// Whether one side's market is trading (status == active).
    MarketStatus {
        event_id: String,
        side: usize,
        active: bool,
        receive_ms: i64,
    },
    Gap {
        reason: String,
    },
    /// One game's first-touch history is no longer provable (its stream book was judged
    /// untrustworthy). Unlike `Gap` it names a single game and leaves every other game alone.
    GameHistoryUncertain {
        event_id: String,
        reason: String,
    },
    Account {
        clean: bool,
        cash_centicents: i64,
        equity_cents: u64,
        snapshot_id: String,
        observed_ms: i64,
    },
    Order {
        event_id: String,
        client_order_id: String,
        evidence: OrderEvent,
    },
    Complete {
        event_id: String,
        net_pnl_centicents: i64,
        initial_contracts: u32,
        reconciliation_id: String,
    },
    Resize {
        equity_cents: u64,
        snapshot_id: String,
        observed_ms: i64,
        clean: bool,
    },
    Incident {
        incident: crate::portfolio_v1::Incident,
    },
    /// Owner action: clear a latched loss breaker (`SESSION`, `EPOCH` or `ALL`).
    BreakerReset {
        scope: String,
    },
    ResolveIncident {
        id: String,
        evidence_id: String,
    },
    Tick,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "action")]
pub enum Action {
    Submit {
        event_id: String,
        order: OrderSpec,
    },
    Cancel {
        event_id: String,
        client_order_id: String,
    },
    Block {
        event_id: String,
        reason: String,
    },
    Completed {
        event_id: String,
    },
    Resized {
        epoch: u64,
    },
    SizeBelowMinimum {
        event_id: String,
        remaining_centicents: i64,
    },
    /// Admission record: the trade exists, owned by `strategy_id` (a lane), with its frozen budget
    /// and integer capacity. Emitted once per trade, at admission.
    Admitted {
        event_id: String,
        strategy_id: String,
        entry_budget_bps: u32,
        capacity_units: u32,
        budget_cents: u64,
        epoch: u64,
        first_touch_period: u8,
        first_touch_clock_seconds: u16,
        /// The durable, immutable signal record (FIRST79_LIVE_V2).
        signal: SignalRecord,
    },
    /// Entry lifecycle transition (ledger record).
    EntryState {
        event_id: String,
        state: EntryState,
        reason: Option<String>,
    },
    /// Every hedge pricing / ceiling decision with both alternatives, so the owner's thresholds
    /// can be tuned from live evidence.
    HedgeDecision {
        event_id: String,
        at_ms: i64,
        residual: u32,
        candidate_cents: u16,
        urgent: bool,
        elapsed_ms: i64,
        pairing_value_centicents: i64,
        direct_exit_value_centicents: i64,
        exit_priced_from_depth: bool,
        ceiling_cents: u16,
        decision: String,
        /// `Some(reason)` when the pairing-vs-exit comparison could not be computed honestly.
        #[serde(default)]
        comparison_unavailable: Option<String>,
        #[serde(default)]
        depth_qty: u32,
        #[serde(default)]
        depth_age_ms: Option<i64>,
    },
}
fn utc(ms: i64) -> Result<DateTime<Utc>, String> {
    DateTime::from_timestamp_millis(ms).ok_or_else(|| "INVALID_TIMESTAMP".into())
}
impl Engine {
    pub fn new(policy: Policy, now: i64) -> Result<Self, String> {
        policy.validate()?;
        utc(now)?;
        Ok(Self {
            policy: std::sync::Arc::new(policy),
            fee_audit: Default::default(),
            authority: Default::default(),
            epochs: None,
            games: BTreeMap::new(),
            account_clean: false,
            account_observed_ms: None,
            account_cash_centicents: 0,
            fault_after_confined_apply: false,
            loss: LossState::default(),
            session_import: None,
        })
    }
    /// Seed the economic state a previous WAL generation carried (a migration genesis). Only ever
    /// called on a fresh engine before its first row; every restart seeds the same values again.
    pub fn seed_economic_state(
        &mut self,
        epochs: Option<SizingEpochs>,
        loss: LossState,
        fee_audit: FeeAudit,
        authority: crate::portfolio_v1::Authority,
        session_import: Option<SessionImport>,
    ) {
        self.epochs = epochs;
        self.loss = loss;
        self.fee_audit = fee_audit;
        self.authority = authority;
        self.session_import = session_import;
    }
    /// Worker calls on a clone, journals input + actions durably, then publishes.
    /// The one game an input is confined to. `apply` of such an input reads the whole engine
    /// (portfolio admission reads every trade) but writes only (a) that game and (b)
    /// `account_clean`: `manage` and `admit` mutate nothing else, and the one arm that also touches
    /// the fee audit and the authority (`Order` fill evidence) is excluded. Registrations,
    /// accounts, gaps, ticks, completions, resizes, incidents and fills are never confined.
    pub fn confined_game<'a>(&self, input: &'a Input) -> Option<&'a str> {
        match input {
            Input::Quote { event_id, .. }
            | Input::Depth { event_id, .. }
            | Input::MarketStatus { event_id, .. }
            | Input::GameHistoryUncertain { event_id, .. } => Some(event_id),
            Input::Sports { state } => Some(&state.event_id),
            Input::Order {
                event_id, evidence, ..
            } if !matches!(evidence, OrderEvent::Fill(_)) => Some(event_id),
            _ => None,
        }
    }

    /// `apply` for a confined input, in place: only the confined game and `account_clean` are
    /// saved (not every game). A refused input is rolled back here; for an accepted one the caller
    /// keeps the `Undo` until its WAL row is durable and calls `rollback` if the commit fails, so
    /// nothing is published before it is durable. Equivalent to copy-apply-commit
    /// (property-tested against it).
    pub fn apply_confined(
        &mut self,
        now: i64,
        input: Input,
    ) -> Result<(Vec<Action>, Undo), String> {
        let undo = self.confined_undo(&input).ok_or("NOT_CONFINED")?;
        self.apply_confined_with(now, input, undo)
    }

    /// The saved state for a confined input (the game it names and `account_clean`).
    pub fn confined_undo(&self, input: &Input) -> Option<Undo> {
        let id = self.confined_game(input)?;
        Some(Undo {
            game: self.games.get(id).cloned(),
            id: id.to_owned(),
            account_clean: self.account_clean,
        })
    }

    /// `apply_confined` with the undo already taken (so the two costs can be measured apart).
    pub fn apply_confined_with(
        &mut self,
        now: i64,
        input: Input,
        undo: Undo,
    ) -> Result<(Vec<Action>, Undo), String> {
        let result = match self.apply(now, input) {
            Ok(_) if std::mem::take(&mut self.fault_after_confined_apply) => {
                Err("INJECTED_FAULT_AFTER_APPLY".to_string())
            }
            other => other,
        };
        match result {
            Ok(a) => Ok((a, undo)),
            Err(e) => {
                self.rollback(undo);
                Err(e)
            }
        }
    }

    /// Put back exactly what `apply_confined` saved.
    pub fn rollback(&mut self, undo: Undo) {
        if let Some(game) = undo.game {
            self.games.insert(undo.id, game);
        }
        self.account_clean = undo.account_clean;
    }

    pub fn apply(&mut self, now: i64, input: Input) -> Result<Vec<Action>, String> {
        let mut out = Vec::new();
        match input {
            Input::Incident { incident } => {
                self.authority.raise(incident)?;
            }
            Input::ResolveIncident { id, evidence_id } => {
                self.authority.resolve(&id, &evidence_id)?;
            }
            Input::Register { mapping } => {
                if mapping.event_id.is_empty()
                    || mapping.tickers[0] == mapping.tickers[1]
                    || mapping.tickers.iter().any(|s| s.is_empty())
                    || mapping.complement_evidence.is_empty()
                    || mapping.espn_team_ids[0] == mapping.espn_team_ids[1]
                {
                    return Err("INVALID_MAPPING".into());
                }
                if let Some(old) = self.games.get(&mapping.event_id) {
                    if serde_json::to_value(&old.mapping).unwrap()
                        != serde_json::to_value(&mapping).unwrap()
                    {
                        return Err("MAPPING_CHANGED_RECONCILIATION_REQUIRED".into());
                    }
                } else {
                    self.games.insert(
                        mapping.event_id.clone(),
                        Game {
                            mapping: std::sync::Arc::new(mapping),
                            sports: None,
                            quotes: [None, None],
                            depth: [None, None],
                            market_active: [None, None],
                            history_complete: false,
                            pregame_ready: false,
                            first_touch: None,
                            unverified_touch_ms: None,
                            trade: None,
                            blocker: None,
                        },
                    );
                }
            }
            Input::Depth {
                event_id,
                side,
                bids,
                receive_ms,
            } => {
                if side >= 2 {
                    return Err("INVALID_SIDE".into());
                }
                let g = self.games.get_mut(&event_id).ok_or("UNKNOWN_EVENT")?;
                if g.depth[side]
                    .as_ref()
                    .is_some_and(|d| receive_ms < d.receive_ms)
                {
                    return Ok(out);
                }
                g.depth[side] = Some(BookDepth { bids, receive_ms });
            }
            Input::MarketStatus {
                event_id,
                side,
                active,
                ..
            } => {
                if side >= 2 {
                    return Err("INVALID_SIDE".into());
                }
                let g = self.games.get_mut(&event_id).ok_or("UNKNOWN_EVENT")?;
                g.market_active[side] = Some(active);
                if g.trade.is_some() {
                    self.manage(&event_id, now, &mut out)?;
                }
            }
            Input::GameHistoryUncertain { event_id, reason } => {
                let g = self.games.get_mut(&event_id).ok_or("UNKNOWN_EVENT")?;
                g.pregame_ready = false;
                g.history_complete = false;
                g.blocker = Some(format!("FIRST79_HISTORY_UNCERTAIN:{reason}"));
            }
            Input::Gap { reason } => {
                // A market-data gap is market-data evidence only. It never marks the ACCOUNT dirty:
                // account trust is `local economic state provably equals Kalshi's`, and a price feed
                // gap says nothing about that. (Positions, orders and reconciliation set it.)
                for g in self.games.values_mut() {
                    // FIRST79 history is unprovable for every game: a gap may hide a touch.
                    g.pregame_ready = false;
                    g.history_complete = false;
                    g.blocker = Some(format!("FIRST79_HISTORY_UNCERTAIN:{reason}"));
                    // A game that already carries a live position keeps its last books: they age out
                    // on their own (`quote_max_age_ms`, `hedge_stale_ms`) and the fallback feed
                    // refreshes them. Erasing them here would make the hedge supervision read
                    // "no opponent book" and abandon a working hedge into the exit ladder merely
                    // because the stream hiccuped. Management must never stop on a feed gap.
                    if g.trade.as_ref().is_some_and(|t| !t.completed) {
                        continue;
                    }
                    g.quotes = [None, None];
                    g.depth = [None, None];
                }
            }
            Input::Account {
                clean,
                cash_centicents,
                equity_cents,
                snapshot_id,
                observed_ms,
            } => {
                if self
                    .account_observed_ms
                    .is_some_and(|prev| observed_ms < prev)
                {
                    return Err("ACCOUNT_SNAPSHOT_REGRESSION".into());
                }
                self.account_clean = clean
                    && cash_centicents >= 0
                    && !snapshot_id.trim().is_empty()
                    && equity_cents <= (i64::MAX / 100) as u64
                    && observed_ms <= now
                    && now - observed_ms <= self.policy.account_max_age_ms;
                if self.account_clean && self.epochs.is_none() {
                    self.epochs = Some(
                        SizingEpochs::new(equity_cents, utc(now)?, snapshot_id)
                            .map_err(|e| format!("{e:?}"))?,
                    );
                }
                self.account_cash_centicents = cash_centicents;
                self.account_observed_ms = Some(observed_ms);
            }
            Input::Sports { state } => {
                let g = self.games.get_mut(&state.event_id).ok_or("UNKNOWN_EVENT")?;
                if state.received_ms > now {
                    return Err("FUTURE_SPORTS_TIMESTAMP".into());
                }
                // A provider timestamp, when one exists, is authoritative about the state's age:
                // a state the provider itself dated as stale is not a fresh observation, however
                // recently we received it.
                if state
                    .provider_ms
                    .is_some_and(|p| state.received_ms - p > self.policy.sports_max_age_ms)
                {
                    g.sports = None;
                    g.blocker = Some("SPORTS_PROVIDER_STALE".into());
                    let id = state.event_id.clone();
                    self.manage(&id, now, &mut out)?;
                    return Ok(out);
                }
                if let Some(prev) = &g.sports {
                    if state.received_ms < prev.received_ms {
                        return Ok(out);
                    }
                    // An older provider state delivered later never replaces a newer one.
                    if state
                        .provider_ms
                        .zip(prev.provider_ms)
                        .is_some_and(|(new, old)| new < old)
                    {
                        return Ok(out);
                    }
                    let rank = |s: &str| match s {
                        "pre" => 0u8,
                        "in" => 1,
                        _ => 2,
                    };
                    if rank(&state.status) < rank(&prev.status)
                        || state.period < prev.period
                        || state.scores.iter().zip(prev.scores).any(|(a, b)| *a < b)
                        || (state.period == prev.period
                            && state.clock_seconds > prev.clock_seconds
                            && prev.status == "in")
                    {
                        g.sports = None;
                        g.history_complete = false;
                        g.pregame_ready = false;
                        g.blocker = Some("SPORTS_STATE_REGRESSION".into());
                        // An open trade must close entry now, not at the next quote.
                        let id = state.event_id.clone();
                        self.manage(&id, now, &mut out)?;
                        return Ok(out);
                    }
                }
                if state.status == "pre" {
                    // A fresh pregame state proves any earlier unverified high quote was pregame
                    // (status only moves forward), so it can never have been a first touch.
                    g.unverified_touch_ms = None;
                }
                if state.status != "pre"
                    && g.unverified_touch_ms.is_some()
                    && g.first_touch.is_none()
                {
                    // A high quote arrived while we could not tell pre from in-game, and the game
                    // has now provably started: it may have been the real first touch. Fail closed.
                    g.history_complete = false;
                    g.pregame_ready = false;
                    g.blocker =
                        Some("FIRST79_HISTORY_UNCERTAIN:UNVERIFIED_INTERVAL_SPANS_TIP".into());
                }
                if state.status == "pre"
                    && g.quotes.iter().all(|q| {
                        q.as_ref()
                            .is_some_and(|q| q.valid(now, self.policy.quote_max_age_ms))
                    })
                    && g.first_touch.is_none()
                {
                    // An observed pregame state establishes start coverage; a late
                    // attachment to an in-progress game cannot invent earlier history.
                    g.pregame_ready = true;
                    g.history_complete = true;
                    g.blocker = None;
                }
                if state.status == "in" && !g.pregame_ready {
                    g.history_complete = false;
                }
                let ev = state.event_id.clone();
                g.sports = Some(state);
                // An open trade re-evaluates at once: Q3 ending must not wait for the next quote.
                if g.trade.is_some() {
                    self.manage(&ev, now, &mut out)?;
                }
            }
            Input::Quote { event_id, quote } => {
                if quote.side >= 2 {
                    return Err("INVALID_SIDE".into());
                }
                let g = self.games.get_mut(&event_id).ok_or("UNKNOWN_EVENT")?;
                if g.quotes[quote.side]
                    .as_ref()
                    .is_some_and(|p| quote.receive_ms < p.receive_ms)
                {
                    return Ok(out);
                }
                if !quote.valid(now, self.policy.quote_max_age_ms) {
                    g.history_complete = false;
                    g.blocker = Some("INVALID_OR_STALE_QUOTE_HISTORY".into());
                    g.quotes[quote.side] = None;
                    return Ok(out);
                }
                if let Some(prev) = &g.quotes[quote.side] {
                    if quote.receive_ms - prev.receive_ms > self.policy.max_quote_gap_ms {
                        // Unobserved time: a touch could have happened in it. Pregame history is
                        // re-established by the next observed pregame state; in-game it is lost.
                        g.history_complete = false;
                        g.pregame_ready = false;
                        g.blocker = Some("QUOTE_GAP_HISTORY_UNCERTAIN".into());
                    }
                }
                g.quotes[quote.side] = Some(quote.clone());
                // What the sports state can verify right now. Pregame prices never consume FIRST79;
                // a stale (or missing) state whose last word was `pre` is NOT proof the game
                // started, so it neither burns the touch nor counts as in-game; a stale state
                // whose last word was in-game still is in-game (the touch is taken and refused).
                let fresh_state = g.sports.as_ref().is_some_and(|s| {
                    now >= s.received_ms && now - s.received_ms <= self.policy.sports_max_age_ms
                });
                let last_status_pre = g.sports.as_ref().is_none_or(|s| s.status == "pre");
                if quote.mid2() >= SIGNAL_MID2
                    && g.first_touch.is_none()
                    && !fresh_state
                    && last_status_pre
                {
                    if g.unverified_touch_ms.is_none() {
                        g.unverified_touch_ms = Some(quote.receive_ms);
                    }
                    g.blocker = Some("UNVERIFIED_SPORTS_STATE_HIGH_QUOTE".into());
                }
                let in_game = g.sports.as_ref().is_some_and(|s| s.status != "pre");
                if in_game && quote.mid2() >= SIGNAL_MID2 && g.first_touch.is_none() {
                    let sports = g.sports.clone();
                    // The lane is decided by the sports window of THIS first touch, once. A touch
                    // outside every lane's window still consumes the game.
                    let lane = sports
                        .as_ref()
                        .and_then(|s| self.policy.lanes.classify(g.mapping.sport, s));
                    let reason = if !g.history_complete {
                        Some("FIRST79_HISTORY_UNCERTAIN")
                    } else if sports.as_ref().is_none_or(|s| {
                        now < s.received_ms || now - s.received_ms > self.policy.sports_max_age_ms
                    }) {
                        Some("SPORTS_STATE_STALE")
                    } else if lane.is_none() {
                        Some("PRIOR_FIRST79_OUTSIDE_WINDOW")
                    } else if g.mapping.sport == Sport::NCAAB
                        && (!g.mapping.both_p5 || g.mapping.membership_evidence.is_none())
                    {
                        Some("NCAAB_P5_MEMBERSHIP_UNVERIFIED")
                    } else {
                        None
                    };
                    g.first_touch = Some(FirstTouch {
                        quote: quote.clone(),
                        sports,
                        reason: reason.map(str::to_string),
                        lane,
                    });
                    if let Some(r) = reason {
                        g.blocker = Some(r.into());
                        out.push(Action::Block {
                            event_id: event_id.clone(),
                            reason: r.into(),
                        });
                    } else if let Some(lane) = lane {
                        self.admit(&event_id, quote.side, lane, now, &mut out)?;
                    }
                }
                self.manage(&event_id, now, &mut out)?;
            }
            Input::Order {
                event_id,
                client_order_id,
                evidence,
            } => {
                let sports_period = self
                    .games
                    .get(&event_id)
                    .and_then(|g| g.sports.as_ref())
                    .map(|s| s.period);
                let t = self
                    .games
                    .get_mut(&event_id)
                    .and_then(|g| g.trade.as_mut())
                    .ok_or("UNKNOWN_TRADE")?;
                let lane_id = t.lane;
                // Fee audit: only a fill not seen before is compared (duplicates are inert).
                let fresh_fill = match (&evidence, t.book.order_mut(&client_order_id)) {
                    (OrderEvent::Fill(f), Some(o))
                        if !o.fills.iter().any(|x| x.fill_id == f.fill_id) =>
                    {
                        Some((f.clone(), o.spec.price_cents))
                    }
                    _ => None,
                };
                let applied = t
                    .book
                    .order_mut(&client_order_id)
                    .ok_or("UNKNOWN_ORDER")?
                    .apply(now, evidence);
                if let (Some((_, _)), Ok(_)) = (&fresh_fill, &applied)
                    && t.book
                        .order(&client_order_id)
                        .is_some_and(|o| o.spec.role == OrderRole::Entry)
                {
                    // evidence only: when (and in which period) A fills arrived
                    t.first_fill_ms.get_or_insert(now);
                    if t.first_fill_period.is_none() {
                        t.first_fill_period = sports_period;
                    }
                    t.last_fill_period = sports_period.or(t.last_fill_period);
                }
                if let (Some((f, _spec_price)), Ok(_)) = (fresh_fill, &applied) {
                    let model = self.policy.fee_model;
                    match (f.fee_centicents, f.is_taker) {
                        (Some(actual), Some(taker)) => {
                            let price =
                                u16::try_from((f.yes_price_centicents + 50) / 100).unwrap_or(0);
                            let liq = if taker {
                                Liquidity::Taker
                            } else {
                                Liquidity::Maker
                            };
                            match model.order_fee_centicents(liq, f.count, price) {
                                Ok(expected) => {
                                    let cmp = FeeCompare {
                                        strategy_id: lane_id.as_str().to_string(),
                                        event_id: event_id.clone(),
                                        client_order_id: client_order_id.clone(),
                                        fill_id: f.fill_id.clone(),
                                        maker: !taker,
                                        count: f.count,
                                        price_cents: price,
                                        expected_fee_cc: expected,
                                        actual_fee_cc: actual,
                                        delta_cc: actual - expected,
                                        at_ms: now,
                                    };
                                    self.fee_audit.compared += 1;
                                    if cmp.delta_cc != 0 {
                                        self.fee_audit.mismatches += 1;
                                        self.fee_audit.last_mismatch = Some(cmp.clone());
                                        let _ = self
                                            .authority
                                            .raise(crate::portfolio_v1::Incident {
                                            id: "fee-actual-mismatch".into(),
                                            priority: crate::portfolio_v1::Priority::P1,
                                            state:
                                                crate::portfolio_v1::PortfolioState::NoNewEntries,
                                            evidence_id: format!(
                                                "{}: expected {} actual {} delta {} cc",
                                                f.fill_id, expected, actual, cmp.delta_cc
                                            ),
                                            first_seen_ms: now,
                                        });
                                        out.push(Action::Block {
                                            event_id: event_id.clone(),
                                            reason: format!(
                                                "FEE_ACTUAL_MISMATCH:expected={expected}:actual={actual}"
                                            ),
                                        });
                                    }
                                    self.fee_audit.last = Some(cmp);
                                }
                                Err(_) => self.fee_audit.unread += 1,
                            }
                        }
                        _ => self.fee_audit.unread += 1,
                    }
                }
                // Contradictory evidence is recorded by the order (it goes Inconsistent) and must
                // still re-evaluate staged work; never skip `manage` because evidence was refused.
                if let Err(e) = applied {
                    out.push(Action::Block {
                        event_id: event_id.clone(),
                        reason: format!("ORDER_EVIDENCE_REJECTED:{client_order_id}:{e:?}"),
                    });
                }
                self.manage(&event_id, now, &mut out)?;
            }
            Input::Complete {
                event_id,
                net_pnl_centicents,
                initial_contracts,
                reconciliation_id,
            } => {
                let t = self
                    .games
                    .get_mut(&event_id)
                    .and_then(|g| g.trade.as_mut())
                    .ok_or("UNKNOWN_TRADE")?;
                if t.completed {
                    return Ok(out);
                }
                let actual: u32 = t
                    .book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Entry)
                    .map(|o| o.confirmed_filled())
                    .sum();
                if reconciliation_id.is_empty()
                    || initial_contracts == 0
                    || actual != initial_contracts
                    || t.book.orders.iter().any(|o| !o.is_settled())
                {
                    return Err("COMPLETION_UNRECONCILED".into());
                }
                // Caller must verify settlement/flatness and authoritative cash-flow
                // P&L. No live caller exists until the ledger reconciler is integrated.
                t.completed = true;
                t.net_pnl_centicents = Some(net_pnl_centicents);
                t.initial_contracts = actual;
                self.epochs
                    .as_mut()
                    .ok_or("ACCOUNT_BASELINE_REQUIRED")?
                    .record_completion(&event_id, true)
                    .map_err(|e| format!("{e:?}"))?;
                self.roll_epoch_ledger();
                self.loss.epoch_realized_cc = self
                    .loss
                    .epoch_realized_cc
                    .saturating_add(net_pnl_centicents);
                self.loss.epoch_peak_cc = self.loss.epoch_peak_cc.max(self.loss.epoch_realized_cc);
                out.push(Action::Completed { event_id });
            }
            Input::Resize {
                equity_cents,
                snapshot_id,
                observed_ms,
                clean,
            } => {
                if equity_cents > (i64::MAX / 100) as u64 {
                    return Err("EQUITY_OVERFLOW".into());
                }
                let constructing = self
                    .games
                    .values()
                    .filter_map(|g| g.trade.as_ref())
                    .any(|t| {
                        t.book
                            .orders
                            .iter()
                            .any(|o| o.spec.role == OrderRole::Entry && !o.is_settled())
                    });
                self.epochs = Some(
                    self.epochs
                        .as_ref()
                        .ok_or("ACCOUNT_BASELINE_REQUIRED")?
                        .propose_resize(
                            utc(now)?,
                            &ReconciledEquity {
                                snapshot_id,
                                equity_cents,
                                observed_at: utc(observed_ms)?,
                                reconciliation_clean: clean,
                            },
                            self.policy.account_max_age_ms,
                            constructing,
                        )
                        .map_err(|e| format!("{e:?}"))?,
                );
                out.push(Action::Resized {
                    epoch: self.epochs.as_ref().unwrap().active().number,
                });
            }
            Input::BreakerReset { scope } => {
                match scope.as_str() {
                    // Only the epoch latch is owner-resettable: the reset rebases the peak to the
                    // current realized level so the same drawdown cannot re-trip it at once. A
                    // session latch ends only with its session (never by decree mid-session).
                    "EPOCH" => {
                        self.loss.epoch_tripped = None;
                        self.loss.epoch_peak_cc = self.loss.epoch_realized_cc;
                    }
                    _ => return Err("BREAKER_RESET_SCOPE_INVALID".into()),
                }
                out.push(Action::Block {
                    event_id: "*".into(),
                    reason: format!("LOSS_BREAKER_RESET_BY_OWNER:{scope}"),
                });
            }
            Input::Tick => {
                for id in self.games.keys().cloned().collect::<Vec<_>>() {
                    self.manage(&id, now, &mut out)?;
                }
            }
        }
        self.evaluate_loss(now, &mut out);
        Ok(out)
    }
    /// A new sizing epoch starts a new drawdown ledger and clears its latch.
    fn roll_epoch_ledger(&mut self) {
        let number = self.epochs.as_ref().map_or(0, |e| e.active().number);
        if self.loss.epoch_number != number {
            self.loss.epoch_number = number;
            self.loss.epoch_realized_cc = 0;
            self.loss.epoch_peak_cc = 0;
            self.loss.epoch_tripped = None;
        }
    }

    fn loss_base_cc(&self) -> Option<i64> {
        self.epochs
            .as_ref()
            .and_then(|e| i64::try_from(e.active().starting_equity_cents).ok())
            .and_then(|c| c.checked_mul(100))
    }

    fn bps_cc(base: Option<i64>, bps: Option<u32>) -> Option<i64> {
        let (b, n) = (base?, bps?);
        i64::try_from(i128::from(b) * i128::from(n) / 10_000).ok()
    }

    /// Conservative open P&L of one trade (centicents) and whether any part could not be marked.
    /// Pairs are worth their certain 100c; the unpaired residual is worth what the *fresh* depth
    /// ladder would pay a taker, net of fees; with no fresh depth it is worth zero. Never a midpoint.
    fn trade_open_pnl_cc(&self, g: &Game, t: &Trade, now: i64) -> (i64, bool) {
        if t.completed {
            return (0, false);
        }
        let cost = cashflow_cc(t, OrderRole::Entry).unwrap_or(0)
            + cashflow_cc(t, OrderRole::Hedge).unwrap_or(0);
        if cost == 0 {
            return (0, false);
        }
        let mut unmarked = false;
        let mut proceeds = 0i64;
        for o in t
            .book
            .orders
            .iter()
            .filter(|o| o.spec.role == OrderRole::Emergency)
        {
            for f in &o.fills {
                if f.fee_centicents.is_none() {
                    unmarked = true;
                }
                proceeds += i64::from(f.count) * i64::from(f.yes_price_centicents)
                    - f.fee_centicents.unwrap_or(0);
            }
        }
        let x = t.book.exposure();
        let pairs = x.original_long.min(x.opponent_long).max(0);
        let resid = u32::try_from(x.unhedged_original.max(0)).unwrap_or(u32::MAX);
        let mut residual_value = 0i64;
        if resid > 0 {
            let fresh = g.depth[t.selected].as_ref().filter(|d| {
                now >= d.receive_ms && now - d.receive_ms <= self.policy.hedge_stale_ms
            });
            match fresh {
                Some(d) => {
                    let mut left = resid;
                    for (price, size) in &d.bids {
                        if left == 0 {
                            break;
                        }
                        let take = left.min(*size);
                        let fee = self
                            .policy
                            .fee_model
                            .order_fee_centicents(Liquidity::Taker, take, *price)
                            .unwrap_or(0);
                        residual_value += i64::from(take) * i64::from(*price) * 100 - fee;
                        left -= take;
                    }
                    if left > 0 {
                        unmarked = true; // visible depth cannot absorb it all: the rest is worth 0
                    }
                }
                None => unmarked = true,
            }
        }
        (proceeds + pairs * 10_000 + residual_value - cost, unmarked)
    }

    /// Deploy-guard view: is this engine provably flat with nothing in flight? Computed only
    /// from engine/WAL state. `flat` is true only when every trade is completed or has no
    /// position, no order, and no open entry.
    pub fn exposure_report(&self) -> ExposureReport {
        let mut r = ExposureReport::default();
        for (id, g) in &self.games {
            let Some(t) = g.trade.as_ref() else { continue };
            if t.completed {
                continue;
            }
            let ex = t.book.exposure();
            if ex.original_long != 0 || ex.opponent_long != 0 {
                r.open_positions.push(id.clone());
            }
            for o in &t.book.orders {
                match &o.status {
                    crate::OrderStatus::Unknown { .. }
                    | crate::OrderStatus::Inconsistent { .. } => {
                        r.unknown_orders.push(o.spec.client_order_id.clone());
                    }
                    s if !s.is_terminal() => r.nonfinal_orders.push(o.spec.client_order_id.clone()),
                    _ => {}
                }
            }
            if !ex.unsettled.is_empty() || !ex.inconsistent.is_empty() {
                r.unsettled.push(id.clone());
            }
            if !t.entry_closed {
                r.open_entries.push(id.clone());
            }
        }
        r.flat = r.open_positions.is_empty()
            && r.nonfinal_orders.is_empty()
            && r.unknown_orders.is_empty()
            && r.unsettled.is_empty()
            && r.open_entries.is_empty();
        r
    }

    /// Capacity, exact hedge reserve and per-lane / per-game FIRST79 ownership. Computed from
    /// engine state only (hence replay-deterministic).
    pub fn fleet_snapshot(&self, now: i64) -> FleetSnapshot {
        let (mut used, mut reserved, mut exact_cc, mut cons_cc) = (0u32, 0u32, 0i64, 0i64);
        for t in self.games.values().filter_map(|g| g.trade.as_ref()) {
            if !holds_slot(t) {
                continue;
            }
            let u = lane_units(&self.policy, t);
            if entry_filled(t) > 0 {
                used = used.saturating_add(u);
            } else {
                reserved = reserved.saturating_add(u);
            }
            exact_cc = exact_cc.saturating_add(exact_required_cc(&self.policy, t));
            cons_cc = cons_cc.saturating_add(remaining_reservation_cc(&self.policy, t));
        }
        let portfolio = self.policy.lanes.portfolio_capacity_units;
        let account_ok = self.account_clean
            && self
                .account_observed_ms
                .is_some_and(|ts| now >= ts && now - ts <= self.policy.account_max_age_ms);
        let epoch = self.epochs.as_ref().map(|e| e.active().number);
        let lanes = LaneId::ALL
            .into_iter()
            .filter_map(|id| self.policy.lanes.spec(id).map(|sp| (id, sp)))
            .map(|(id, sp)| {
                let mut ls = LaneStatus {
                    strategy_id: id.as_str(),
                    sport: if id.sport() == Sport::NBA {
                        "NBA"
                    } else {
                        "NCAAB"
                    },
                    entry_budget_bps: sp.entry_budget_bps,
                    capacity_units: sp.capacity_units,
                    candidate_games: 0,
                    consumed_games: 0,
                    open_positions: 0,
                    reserved_positions: 0,
                    completions: 0,
                    realized_pnl_centicents: 0,
                    sizing_epoch: epoch,
                };
                for g in self
                    .games
                    .values()
                    .filter(|g| g.mapping.sport == id.sport())
                {
                    match &g.first_touch {
                        Some(f) if f.lane == Some(id) => ls.consumed_games += 1,
                        Some(_) => {}
                        None => {
                            if g.sports.as_ref().is_some_and(|s| !id.window().ended(s)) {
                                ls.candidate_games += 1;
                            }
                        }
                    }
                    if let Some(t) = g.trade.as_ref().filter(|t| t.lane == id) {
                        if t.completed {
                            ls.completions += 1;
                            ls.realized_pnl_centicents += t.net_pnl_centicents.unwrap_or(0);
                        } else if holds_slot(t) {
                            if entry_filled(t) > 0 {
                                ls.open_positions += 1;
                            } else {
                                ls.reserved_positions += 1;
                            }
                        }
                    }
                }
                ls
            })
            .collect();
        let games = self
            .games
            .iter()
            .map(|(id, g)| {
                let ft = g.first_touch.as_ref();
                GameFirst79 {
                    event_id: id.clone(),
                    first79_consumed: ft.is_some(),
                    first79_timestamp_ms: ft.map(|f| f.quote.receive_ms),
                    first79_period: ft.and_then(|f| f.sports.as_ref()).map(|s| s.period),
                    first79_clock_seconds: ft
                        .and_then(|f| f.sports.as_ref())
                        .map(|s| s.clock_seconds),
                    unverified_high_quote_ms: g.unverified_touch_ms,
                    classification: match ft {
                        None => "NOT_TOUCHED",
                        Some(f) => f.lane.map_or("OUTSIDE_WINDOW", lane_label),
                    },
                    strategy_id: ft.and_then(|f| f.lane).map(LaneId::as_str),
                    blocked_reason: ft.and_then(|f| f.reason.clone()),
                }
            })
            .collect();
        FleetSnapshot {
            portfolio_capacity_units: portfolio,
            capacity_units_used: used,
            capacity_units_reserved: reserved,
            capacity_units_available: portfolio.saturating_sub(used).saturating_sub(reserved),
            exact_required_hedge_reserve_cc: exact_cc,
            conservative_reserved_cc: cons_cc,
            exact_available_collateral_cc: account_ok.then_some(self.account_cash_centicents),
            hedge_capacity_safe: account_ok.then_some(exact_cc <= self.account_cash_centicents),
            lanes,
            games,
        }
    }

    /// Everything the loss breaker looks at, computed from engine state only.
    pub fn loss_snapshot(&self, now: i64) -> LossSnapshot {
        let key = self.session_key(now).unwrap_or_default();
        let base = self.loss_base_cc();
        let (mut realized, mut open, mut unmarked) = (0i64, 0i64, 0usize);
        for g in self.games.values() {
            let Some(t) = g.trade.as_ref() else { continue };
            if t.session != key {
                continue;
            }
            if t.completed {
                realized += t.net_pnl_centicents.unwrap_or(0);
            } else {
                let (o, u) = self.trade_open_pnl_cc(g, t, now);
                open += o;
                unmarked += usize::from(u);
            }
        }
        let l = &self.policy.loss;
        let epoch_dd = (self.loss.epoch_peak_cc - self.loss.epoch_realized_cc).max(0);
        let state = |t: &Option<String>| match (t, l.resolved()) {
            (Some(r), _) => format!("TRIPPED:{r}"),
            (None, true) => "NORMAL".to_string(),
            (None, false) => "THRESHOLDS_UNRESOLVED".to_string(),
        };
        LossSnapshot {
            session: key,
            limits: l.clone(),
            limits_resolved: l.resolved(),
            session_realized_cc: realized,
            open_conservative_cc: open,
            session_total_cc: realized + open,
            unmarked_positions: unmarked,
            epoch_realized_cc: self.loss.epoch_realized_cc,
            epoch_peak_cc: self.loss.epoch_peak_cc,
            epoch_drawdown_cc: epoch_dd,
            session_threshold_realized_cc: Self::bps_cc(base, l.max_session_realized_loss_bps),
            session_threshold_total_cc: Self::bps_cc(base, l.max_session_total_loss_bps),
            epoch_threshold_cc: Self::bps_cc(base, l.max_epoch_drawdown_bps),
            session_state: state(&self.loss.session_tripped),
            epoch_state: state(&self.loss.epoch_tripped),
        }
    }

    /// Latch the loss breaker. It only ever blocks NEW entries (`admit`); cancels, hedges, exits,
    /// reconciliation and settlement are untouched. A latch is cleared only by a new session
    /// (session limits), a new epoch (drawdown) or an explicit owner reset: an improving mark never
    /// re-arms it.
    fn evaluate_loss(&mut self, now: i64, out: &mut Vec<Action>) {
        if self.policy.loss.is_unset() {
            return;
        }
        let Ok(key) = self.session_key(now) else {
            return;
        };
        if self.loss.session != key {
            self.loss.session = key;
            self.loss.session_tripped = None;
        }
        self.roll_epoch_ledger();
        let snap = self.loss_snapshot(now);
        let mut tripped: Option<(&str, bool)> = None; // (reason, is_session)
        if self.loss.session_tripped.is_none() {
            if let Some(thr) = snap.session_threshold_realized_cc
                && -snap.session_realized_cc >= thr
                && thr > 0
            {
                tripped = Some(("SESSION_REALIZED_LOSS", true));
            } else if let Some(thr) = snap.session_threshold_total_cc
                && -snap.session_total_cc >= thr
                && thr > 0
            {
                tripped = Some(("SESSION_TOTAL_LOSS", true));
            }
        }
        if tripped.is_none()
            && self.loss.epoch_tripped.is_none()
            && let Some(thr) = snap.epoch_threshold_cc
            && snap.epoch_drawdown_cc >= thr
            && thr > 0
        {
            tripped = Some(("EPOCH_DRAWDOWN", false));
        }
        if let Some((reason, is_session)) = tripped {
            if is_session {
                self.loss.session_tripped = Some(reason.into());
            } else {
                self.loss.epoch_tripped = Some(reason.into());
            }
            out.push(Action::Block {
                event_id: "*".into(),
                reason: format!("LOSS_BREAKER_TRIPPED:{reason}"),
            });
        }
    }

    /// Session key: America/Los_Angeles local time shifted back by the session start hour, so
    /// a session runs from `session_start_hour_la:00` to the same time the next day (DST-aware).
    pub fn session_key(&self, now: i64) -> Result<String, String> {
        Ok((utc(now)?.with_timezone(&Los_Angeles)
            - chrono::Duration::hours(i64::from(self.policy.session_start_hour_la)))
        .date_naive()
        .to_string())
    }

    fn admit(
        &mut self,
        id: &str,
        side: usize,
        lane: LaneId,
        now: i64,
        out: &mut Vec<Action>,
    ) -> Result<(), String> {
        let key = self.session_key(now)?;
        let Some(spec) = self.policy.lanes.spec(lane).cloned() else {
            let g = self.games.get_mut(id).unwrap();
            g.blocker = Some("LANE_UNCONFIGURED".into());
            g.first_touch.as_mut().unwrap().reason = Some("LANE_UNCONFIGURED".into());
            out.push(Action::Block {
                event_id: id.into(),
                reason: "LANE_UNCONFIGURED".into(),
            });
            return Ok(());
        };
        let Some(epochs) = self.epochs.as_ref() else {
            out.push(Action::Block {
                event_id: id.into(),
                reason: "ACCOUNT_BASELINE_REQUIRED".into(),
            });
            return Ok(());
        };
        let budget = epochs
            .admission_budget_bps(u64::from(spec.entry_budget_bps))
            .map_err(|e| format!("{e:?}"))?;
        // The hedge reserve scales with the lane exactly (4/6): integer basis points, no rounding.
        let hedge_bps = u128::from(self.policy.hedge_reserve_bps)
            * u128::from(spec.entry_budget_bps)
            / u128::from(STANDARD_ENTRY_BPS);
        let hedge_reserve_cents =
            u64::try_from(u128::from(epochs.active().starting_equity_cents) * hedge_bps / 10_000)
                .map_err(|_| "RESERVE_OVERFLOW")?;
        // Portfolio-wide state, rebuilt from trades (hence from the WAL) every time.
        let (mut filled, mut unfilled_open, mut units_used, mut reserved_cc, mut exact_cc) =
            (0u32, 0u32, 0u32, 0i64, 0i64);
        for t in self.games.values().filter_map(|g| g.trade.as_ref()) {
            let holds = holds_slot(t);
            if holds {
                units_used = units_used.saturating_add(lane_units(&self.policy, t));
                reserved_cc = reserved_cc
                    .checked_add(remaining_reservation_cc(&self.policy, t))
                    .ok_or("RESERVATION_OVERFLOW")?;
                exact_cc = exact_cc
                    .checked_add(exact_required_cc(&self.policy, t))
                    .ok_or("RESERVATION_OVERFLOW")?;
            }
            if t.session == key {
                if entry_filled(t) > 0 {
                    filled += 1;
                } else if holds {
                    unfilled_open += 1;
                }
            }
        }
        // the session's filled trades carried in from an earlier WAL generation (migration)
        filled += self
            .session_import
            .as_ref()
            .filter(|s| s.session == key)
            .map_or(0, |s| s.filled);
        let emergency_unresolved = self
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .any(|t| {
                t.exit_state == ExitLadderState::FloorExhausted
                    && t.book.exposure().unhedged_original > 0
            });
        let new_reserve_cc = i64::try_from(budget.acquisition_budget_cents + hedge_reserve_cents)
            .map_err(|_| "RESERVE_OVERFLOW")?
            * 100;
        // Exact, independent proof: the new trade's full entry plus the worst authorized hedge of
        // the most it could fill, on top of every existing trade's exact requirement.
        let new_exact_cc =
            new_trade_exact_required_cc(&self.policy, budget.acquisition_budget_cents)?;
        let g = self.games.get_mut(id).unwrap();
        let reason = if !self.authority.entries_allowed() {
            Some("PORTFOLIO_ENTRIES_BLOCKED")
        } else if self.loss.session_tripped.is_some() {
            Some("LOSS_BREAKER_SESSION")
        } else if self.loss.epoch_tripped.is_some() {
            Some("LOSS_BREAKER_EPOCH")
        } else if emergency_unresolved {
            Some("EMERGENCY_EXPOSURE_UNRESOLVED")
        } else if g.quotes[side].as_ref().unwrap().ask > SIGNAL_DEAD_ASK_ABOVE {
            Some("ENTRY_EXPIRED_ASK_ABOVE_86")
        } else if filled + unfilled_open >= self.policy.max_filled_trades_per_session {
            Some("SESSION_TRADE_CAP_REACHED")
        } else if units_used.saturating_add(spec.capacity_units)
            > self.policy.lanes.portfolio_capacity_units
        {
            Some("CONCURRENT_HEDGE_CAPACITY_LIMIT")
        } else if !self.account_clean
            || self
                .account_observed_ms
                .is_none_or(|ts| now < ts || now - ts > self.policy.account_max_age_ms)
        {
            Some("ACCOUNT_UNRECONCILED")
        } else if self.account_cash_centicents - reserved_cc < new_reserve_cc {
            Some("INSUFFICIENT_HEDGE_COLLATERAL")
        } else if exact_cc.saturating_add(new_exact_cc) > self.account_cash_centicents {
            Some("INSUFFICIENT_EXACT_HEDGE_COLLATERAL")
        } else {
            None
        };
        if let Some(reason) = reason {
            g.blocker = Some(reason.into());
            g.first_touch.as_mut().unwrap().reason = Some(reason.into());
            out.push(Action::Block {
                event_id: id.into(),
                reason: reason.into(),
            });
            return Ok(());
        }
        let book = GameBook::new(id, &g.mapping.tickers[side], &g.mapping.tickers[1 - side]);
        let ft_period = g
            .first_touch
            .as_ref()
            .and_then(|f| f.sports.as_ref())
            .map_or(0, |s| s.period);
        let ft_clock = g
            .first_touch
            .as_ref()
            .and_then(|f| f.sports.as_ref())
            .map_or(0, |s| s.clock_seconds);
        let sq = g.quotes[side]
            .clone()
            .expect("selected side has the signal quote");
        let signal = SignalRecord {
            strategy_version: STRATEGY_VERSION.into(),
            strategy_id: lane.as_str().into(),
            signal_id: format!("{id}:{}", lane.as_str()),
            event_id: id.into(),
            sport: format!("{:?}", g.mapping.sport),
            selected_side: side,
            signal_ms: now,
            signal_period: ft_period,
            signal_clock_seconds: ft_clock,
            signal_bid: sq.bid,
            signal_ask: sq.ask,
            signal_mid2: sq.mid2(),
            entry_budget_bps: spec.entry_budget_bps,
            capacity_units: spec.capacity_units,
            sizing_epoch: budget.epoch,
            frozen_epoch_equity_cents: epochs.active().starting_equity_cents,
        };
        out.push(Action::Admitted {
            event_id: id.into(),
            strategy_id: lane.as_str().into(),
            entry_budget_bps: spec.entry_budget_bps,
            capacity_units: spec.capacity_units,
            budget_cents: budget.acquisition_budget_cents,
            epoch: budget.epoch,
            first_touch_period: ft_period,
            first_touch_clock_seconds: ft_clock,
            signal: signal.clone(),
        });
        g.trade = Some(Trade {
            signal,
            stop_high: None,
            stop_low: None,
            first_fill_ms: None,
            first_fill_period: None,
            last_fill_period: None,
            lane,
            selected: side,
            budget,
            book,
            session: key,
            entry_state: EntryState::EntryActive,
            entry_end_reason: None,
            hedge_reserve_cents,
            hedge_trigger_mid2: None,
            hedge_trigger_ms: None,
            hedge_last_reprice_ms: 0,
            hedge_target_cents: None,
            hedge_last_decision_key: None,
            emergency: false,
            exit_kind: ExitKind::None,
            direct_exit_attempts: 0,
            exit_state: ExitLadderState::NotStarted,
            entry_closed: false,
            entry_paused: false,
            last_entry_price: ENTRY_MIN_CENTS,
            last_entry_ms: 0,
            completed: false,
            net_pnl_centicents: None,
            initial_contracts: 0,
        });
        out.push(Action::EntryState {
            event_id: id.into(),
            state: EntryState::EntryActive,
            reason: None,
        });
        self.manage(id, now, out)
    }

    fn manage(&mut self, id: &str, now: i64, out: &mut Vec<Action>) -> Result<(), String> {
        let g = self.games.get_mut(id).ok_or("UNKNOWN_EVENT")?;
        let Some(t) = g.trade.as_mut() else {
            return Ok(());
        };
        if t.completed {
            return Ok(());
        }
        let policy = &self.policy;
        // Non-terminal pause: not enough trustworthy data/authority to work an ENTRY right now.
        let account_ok = self.account_clean
            && self
                .account_observed_ms
                .is_some_and(|ts| now >= ts && now - ts <= policy.account_max_age_ms);
        let sports_fresh = g
            .sports
            .as_ref()
            .filter(|s| s.received_ms <= now && now - s.received_ms <= policy.sports_max_age_ms);
        let lane_window = t.lane.window();
        // The signal's final execution window (NBA: end of Q3; NCAAB: end of the H2 first ten).
        let eligibility_over = sports_fresh.is_some_and(|s| lane_window.entry_ended(s));
        let market_inactive = g.market_active.contains(&Some(false));
        // Working an entry needs a verified in-game state inside the signal's carry span. An
        // intermission without a verified in-game state pauses the working order; it never erases
        // the signal's ownership.
        t.entry_paused = !self.authority.entries_allowed()
            || !account_ok
            || sports_fresh.is_none_or(|s| !lane_window.entry_open(s))
            || market_inactive;
        let e = t.book.exposure();
        // A staged (unsent) direct exit is a claim on a residual that fill evidence may
        // have moved (late hedge fill). Withdraw it; the plan below re-derives the size.
        let stale: Vec<String> = t
            .book
            .orders
            .iter()
            .filter(|o| o.spec.role == OrderRole::Emergency)
            .filter(|o| matches!(o.status, crate::OrderStatus::Staged))
            .filter(|o| {
                !e.inconsistent.is_empty() || i64::from(o.spec.count) != e.unhedged_original
            })
            .map(|o| o.spec.client_order_id.clone())
            .collect();
        for client_order_id in stale {
            if let Some(o) = t.book.order_mut(&client_order_id) {
                o.apply(
                    now,
                    OrderEvent::LocalRefusal {
                        reason: "RESIDUAL_CHANGED_BEFORE_SEND".into(),
                    },
                )
                .map_err(|e| format!("{e:?}"))?;
            }
            t.direct_exit_attempts = t.direct_exit_attempts.saturating_sub(1);
            out.push(Action::Cancel {
                event_id: id.into(),
                client_order_id,
            });
        }
        if !e.inconsistent.is_empty() || e.unhedged_original < 0 {
            self.account_clean = false;
            out.push(Action::Block {
                event_id: id.into(),
                reason: "POSITION_RECONCILIATION_REQUIRED".into(),
            });
            return Ok(());
        }
        let valid = |q: &Option<Quote>| {
            q.as_ref()
                .filter(|q| q.valid(now, policy.quote_max_age_ms))
                .cloned()
        };
        let selected = valid(&g.quotes[t.selected]);
        let opp_idx = 1 - t.selected;
        let opp = valid(&g.quotes[opp_idx]);
        let filled_now = entry_filled(t);
        // ---- terminal entry conditions (owner): best ask above 86c (never resurrected), the signal's
        // final execution window over, or the entry-order bound. Cancel -> reconcile happens below;
        // nothing is released before that.
        if !t.entry_closed {
            let end = if selected
                .as_ref()
                .is_some_and(|q| q.ask > SIGNAL_DEAD_ASK_ABOVE)
            {
                Some("ASK_ABOVE_86")
            } else if eligibility_over {
                Some(
                    if matches!(t.lane, LaneId::NbaFirst79Q3_6 | LaneId::NbaFirst79Q2_4) {
                        "Q3_END"
                    } else {
                        "WINDOW_END"
                    },
                )
            } else if t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Entry)
                .count()
                >= MAX_ENTRY_ORDERS
                && t.book.orders.iter().all(|o| o.is_settled())
            {
                Some("ENTRY_ORDERS_EXHAUSTED")
            } else {
                None
            };
            if let Some(reason) = end {
                close_entry(t, id, reason, out);
            } else if filled_now > 0 && t.entry_state == EntryState::EntryActive {
                t.entry_state = EntryState::EntryPartial;
                out.push(Action::EntryState {
                    event_id: id.into(),
                    state: EntryState::EntryPartial,
                    reason: None,
                });
            }
        }
        // ---- stop triggers: per bucket, from the ACTUAL confirmed A fills and the trusted opponent
        // BEST BID (never midpoint, never VWAP). LOW bucket (fills 77-78) stops at B34, HIGH
        // (79-83) at B32. A trigger is sticky; the first one ends new A acquisition at once.
        let (low_a, high_a) = bucket_a_qty(t);
        if let Some(q) = opp.as_ref() {
            if high_a > 0 && t.stop_high.is_none() && q.bid >= STOP_B_BID_HIGH {
                t.stop_high = Some(StopTrigger {
                    at_ms: now,
                    b_best_bid: q.bid,
                });
            }
            if low_a > 0 && t.stop_low.is_none() && q.bid >= STOP_B_BID_LOW {
                t.stop_low = Some(StopTrigger {
                    at_ms: now,
                    b_best_bid: q.bid,
                });
            }
            if (t.stop_high.is_some() || t.stop_low.is_some()) && t.hedge_trigger_ms.is_none() {
                t.hedge_trigger_mid2 = Some(u32::from(q.bid));
                t.hedge_trigger_ms = Some(now);
                close_entry(t, id, "STOP_TRIGGER", out);
            }
        }
        // ---- stop hedge supervision
        t.hedge_target_cents = None;
        if let (Some(trigger_ms), false, true) =
            (t.hedge_trigger_ms, t.emergency, e.unhedged_original > 0)
        {
            let residual = u32::try_from(e.unhedged_original).map_err(|_| "RESIDUAL_OVERFLOW")?;
            let need = hedge_need(t, &e);
            let elapsed = now - trigger_ms;
            let mut abandon: Option<ExitKind> = None;
            let mut decision = String::new();
            let mut candidate = 0u16;
            if opp.as_ref().is_some_and(|q| q.bid >= CATASTROPHE_B_BID) {
                // B is at 75 or more with A still unpaired: stop adding B, exit the exact unpaired A.
                abandon = Some(ExitKind::B75Catastrophe);
            } else if market_inactive {
                abandon = Some(ExitKind::MarketInactive);
            } else if let Some(q) = opp.as_ref() {
                if need > 0 {
                    // Floor: a triggered bucket's hedge is never intentionally priced below its stop.
                    let floor = if t.stop_low.is_some() {
                        STOP_B_BID_LOW
                    } else {
                        STOP_B_BID_HIGH
                    };
                    // Join the CURRENT best bid (never a stale trigger price), maker side only.
                    let price = q.bid.max(floor).min(policy.hedge_ceiling_cents);
                    candidate = price;
                    let need_u = u32::try_from(need).map_err(|_| "RESIDUAL_OVERFLOW")?;
                    let cost_cc = i64::from(need_u) * i64::from(price) * 100
                        + policy
                            .fee_model
                            .order_fee_centicents(Liquidity::Maker, need_u, price)
                            .unwrap_or(0);
                    if cost_cc > self.account_cash_centicents {
                        abandon = Some(ExitKind::HedgeCollateral);
                        decision = "ABANDON_INSUFFICIENT_COLLATERAL".into();
                    } else if price >= q.ask {
                        // No maker room at the floor right now: hold what is working.
                        decision = "STOP_HEDGE_NO_MAKER_ROOM".into();
                    } else {
                        t.hedge_target_cents = Some(price);
                        decision = "STOP_HEDGE_JOIN_BID".into();
                    }
                } else {
                    decision = "STOP_HEDGE_NOTHING_TRIGGERED_UNPAIRED".into();
                }
            } else {
                // No trustworthy B book right now. Existing orders keep working; REST fallback will
                // refresh the book. Never invent a price and never fire-sale on a data gap.
                decision = "STOP_HEDGE_OPPONENT_BOOK_UNAVAILABLE".into();
            }
            if abandon.is_none() && !decision.is_empty() {
                let key = format!("{decision}:{candidate}:{need}:{residual}");
                if t.hedge_last_decision_key.as_deref() != Some(key.as_str()) {
                    t.hedge_last_decision_key = Some(key);
                    out.push(Action::HedgeDecision {
                        event_id: id.into(),
                        at_ms: now,
                        residual: u32::try_from(need.max(0)).unwrap_or(0),
                        candidate_cents: candidate,
                        urgent: true,
                        elapsed_ms: elapsed,
                        pairing_value_centicents: 0,
                        direct_exit_value_centicents: 0,
                        exit_priced_from_depth: false,
                        ceiling_cents: policy.hedge_ceiling_cents,
                        decision,
                        comparison_unavailable: None,
                        depth_qty: 0,
                        depth_age_ms: None,
                    });
                }
            }
            if let Some(kind) = abandon {
                t.exit_kind = kind;
                t.emergency = true;
                t.hedge_target_cents = None;
                out.push(Action::HedgeDecision {
                    event_id: id.into(),
                    at_ms: now,
                    residual,
                    candidate_cents: 0,
                    urgent: true,
                    elapsed_ms: elapsed,
                    pairing_value_centicents: 0,
                    direct_exit_value_centicents: 0,
                    exit_priced_from_depth: false,
                    ceiling_cents: policy.hedge_ceiling_cents,
                    decision: format!("STOP_HEDGE_ABANDONED:{kind:?}"),
                    comparison_unavailable: None,
                    depth_qty: 0,
                    depth_age_ms: None,
                });
            }
        }
        // ---- cancels (always cancel -> reconcile before anything is re-sent or released)
        let mut cancel = Vec::new();
        for o in &t.book.orders {
            if o.status.is_terminal() {
                continue;
            }
            let needs = match o.spec.role {
                OrderRole::Entry => {
                    // Event-driven: replace whenever the book's legal maker target (join the best bid
                    // inside 77-83, up OR down) differs from the working price. Only an anti-thrash
                    // dwell (`entry_reprice_ms`) separates two replacements.
                    t.entry_closed
                        || t.entry_paused
                        || (now - t.last_entry_ms >= policy.entry_reprice_ms
                            && selected
                                .as_ref()
                                .and_then(entry_target)
                                .is_some_and(|p| p != o.spec.price_cents))
                }
                OrderRole::Hedge => {
                    let need = hedge_need(t, &e);
                    let potential = i64::from(e.potential_opponent_buy);
                    t.emergency
                        || market_inactive
                        // never carry more B than the triggered unpaired A (no overhedge) and add
                        // quantity when more became triggered (late A fill, second bucket)
                        || (t.hedge_trigger_ms.is_some() && potential != need)
                        // follow B upward as soon as the current bid is above the working price
                        || t.hedge_target_cents.is_some_and(|p| {
                            p > o.spec.price_cents
                                && now - t.hedge_last_reprice_ms >= policy.hedge_reprice_ms
                        })
                }
                OrderRole::Emergency => false,
            };
            if needs && !matches!(o.status, crate::OrderStatus::CancelRequested) {
                cancel.push(o.spec.client_order_id.clone());
            }
        }
        if !cancel.is_empty() {
            for client_order_id in cancel {
                out.push(Action::Cancel {
                    event_id: id.into(),
                    client_order_id,
                });
            }
            return Ok(());
        }
        if t.book.orders.iter().any(|o| !o.is_settled()) {
            if t.emergency {
                // Something unsettled while exiting: say what the ladder is waiting on.
                let floor = policy.emergency_floor_cents.unwrap_or(1);
                let exit_orders = || {
                    t.book
                        .orders
                        .iter()
                        .filter(|o| o.spec.role == OrderRole::Emergency)
                };
                if exit_orders().any(|o| matches!(o.status, crate::OrderStatus::Unknown { .. })) {
                    t.exit_state = ExitLadderState::Unknown;
                } else if let Some(p) = exit_orders()
                    .filter(|o| !o.is_settled())
                    .map(|o| o.spec.price_cents)
                    .max()
                {
                    t.exit_state = if p == floor {
                        ExitLadderState::FloorAttemptPending
                    } else {
                        ExitLadderState::Active
                    };
                } else if t.exit_state == ExitLadderState::NotStarted {
                    t.exit_state = ExitLadderState::ReconciliationRequired;
                }
            }
            return Ok(());
        }
        // Everything is settled/reconciled. A zero-fill closed entry is now definitively over.
        if t.entry_closed
            && entry_filled(t) == 0
            && t.entry_state != EntryState::EntryExpiredUnfilled
        {
            t.entry_state = EntryState::EntryExpiredUnfilled;
            out.push(Action::EntryState {
                event_id: id.into(),
                state: EntryState::EntryExpiredUnfilled,
                reason: t.entry_end_reason.clone(),
            });
        }
        if t.emergency {
            if market_inactive {
                return Ok(()); // an IOC into a halted market would only be refused
            }
            let (Some(start), Some(floor)) =
                (policy.emergency_start_cents, policy.emergency_floor_cents)
            else {
                out.push(Action::Block {
                    event_id: id.into(),
                    reason: "EMERGENCY_PRICE_POLICY_UNRESOLVED".into(),
                });
                return Ok(());
            };
            let ladder_len = usize::from(start.saturating_sub(floor)) + 1;
            // Rungs are counted from venue evidence, so the count survives restart and replay: an
            // IOC that finished (filled or cancelled) used its rung; one that never reached the
            // exchange did not. A withdrawn-stale staged exit is neither.
            let emergency_orders = || {
                t.book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Emergency)
            };
            let rungs_done = emergency_orders()
                .filter(|o| {
                    matches!(
                        o.status,
                        crate::OrderStatus::Filled | crate::OrderStatus::Cancelled
                    )
                })
                .count();
            let unsent = emergency_orders()
                .filter(|o| match &o.status {
                    crate::OrderStatus::Rejected { .. } => true,
                    crate::OrderStatus::NotSent { reason } => {
                        reason != "RESIDUAL_CHANGED_BEFORE_SEND"
                    }
                    _ => false,
                })
                .count();
            let any_unknown =
                emergency_orders().any(|o| matches!(o.status, crate::OrderStatus::Unknown { .. }));
            let in_flight = emergency_orders()
                .filter(|o| !o.is_settled())
                .map(|o| o.spec.price_cents)
                .max();
            let prev_state = t.exit_state;
            let next_price =
                emergency_ioc_cents(start, floor, u32::try_from(rungs_done).unwrap_or(u32::MAX));
            let next_id = format!("v1-{}-{}", id, t.book.orders.len());
            let plan = t.book.plan_emergency(
                EmergencyPolicy::SellOriginal {
                    floor_cents: next_price,
                },
                &next_id,
                None,
            );
            let mut state = prev_state;
            match plan {
                PlanStep::Submit(order) => {
                    if rungs_done >= ladder_len {
                        // The floor rung already ran and residual remains. Do not send another.
                        state = ExitLadderState::FloorExhausted;
                    } else if unsent >= MAX_UNSENT_EXIT_ATTEMPTS * (rungs_done + 1) {
                        state = ExitLadderState::ReconciliationRequired;
                        out.push(Action::Block {
                            event_id: id.into(),
                            reason: "EXIT_ORDER_REFUSED_REPEATEDLY".into(),
                        });
                    } else {
                        state = if next_price == floor {
                            ExitLadderState::FloorAttemptPending
                        } else {
                            ExitLadderState::Active
                        };
                        t.direct_exit_attempts = t.direct_exit_attempts.saturating_add(1);
                        stage(t, id, order, out)?;
                    }
                }
                PlanStep::Flat { .. } => state = ExitLadderState::Flat,
                PlanStep::PolicyUnresolved { .. } => out.push(Action::Block {
                    event_id: id.into(),
                    reason: "EMERGENCY_PRICE_POLICY_UNRESOLVED".into(),
                }),
                PlanStep::AwaitReconciliation { .. }
                | PlanStep::CancelWorking { .. }
                | PlanStep::Hold { .. } => {
                    state = if any_unknown {
                        ExitLadderState::Unknown
                    } else if let Some(p) = in_flight {
                        if p == floor {
                            ExitLadderState::FloorAttemptPending
                        } else {
                            ExitLadderState::Active
                        }
                    } else if rungs_done >= ladder_len {
                        ExitLadderState::FloorAttempted
                    } else {
                        ExitLadderState::ReconciliationRequired
                    };
                }
                _ => {}
            }
            t.exit_state = state;
            if state == ExitLadderState::FloorExhausted
                && prev_state != ExitLadderState::FloorExhausted
            {
                out.push(Action::Block {
                    event_id: id.into(),
                    reason: "EXIT_FLOOR_EXHAUSTED".into(),
                });
            }
            return Ok(());
        }
        if t.hedge_trigger_ms.is_some() {
            if let (Residual::Reconciled { unhedged, .. }, Some(price)) =
                (t.book.reconciled_residual(), t.hedge_target_cents)
            {
                // exact: the triggered unpaired A, never more than the whole unpaired A
                let qty = hedge_need(t, &t.book.exposure()).min(i64::from(unhedged));
                if qty > 0 {
                    let order = spec(
                        t,
                        id,
                        OrderRole::Hedge,
                        price,
                        u32::try_from(qty).map_err(|_| "QUANTITY_OVERFLOW")?,
                    );
                    t.hedge_last_reprice_ms = now;
                    stage(t, id, order, out)?;
                }
            }
        } else if !t.entry_closed && !t.entry_paused {
            let Some(q) = selected else { return Ok(()) };
            let rungs_started = t
                .book
                .orders
                .iter()
                .any(|o| o.spec.role == OrderRole::Entry);
            // Anti-thrash dwell between entry orders, so a refused or rejected order can never be
            // re-staged in a loop and a flickering book cannot spend the write budget.
            if rungs_started && now - t.last_entry_ms < policy.entry_reprice_ms {
                return Ok(());
            }
            // Join the best bid inside 77-83 (the working price follows the book up and down);
            // never at or through the ask: a legal maker price must exist.
            let Some(price) = entry_target(&q) else {
                return Ok(());
            };
            if t.book
                .orders
                .iter()
                .flat_map(|o| &o.fills)
                .any(|f| f.fee_centicents.is_none())
            {
                return Ok(());
            }
            let remaining = i64::try_from(t.budget.acquisition_budget_cents)
                .map_err(|_| "BUDGET_OVERFLOW")?
                * 100
                - entry_spent_cc(t)?;
            if remaining < 0 {
                self.account_clean = false;
                return Err("ENTRY_BUDGET_BREACH".into());
            }
            let fee = policy
                .fee_model
                .order_fee_centicents(Liquidity::Maker, 1, price)
                .map_err(|e| format!("{e:?}"))?;
            let qty = u32::try_from(remaining / (i64::from(price) * 100 + fee))
                .map_err(|_| "QUANTITY_OVERFLOW")?;
            if qty > 0 {
                let order = spec(t, id, OrderRole::Entry, price, qty);
                t.last_entry_price = price;
                t.last_entry_ms = now;
                stage(t, id, order, out)?;
            } else {
                out.push(Action::SizeBelowMinimum {
                    event_id: id.into(),
                    remaining_centicents: remaining,
                });
            }
        }
        Ok(())
    }
}

impl Engine {
    /// Per-fill-price evidence for FIRST79 entries (77..=83), built only from the engine's own
    /// durable state: attempts, fills, signal-to-fill timing, adverse move, and the outcome of the
    /// trades whose FIRST fill was at that price. Gross/net P&L per cohort appears once trades
    /// complete; nothing here is a forecast.
    pub fn fill_price_report(&self) -> serde_json::Value {
        #[derive(Default)]
        struct Acc {
            attempts: u32,
            filled_orders: u32,
            fills: u32,
            qty: u64,
            dt_sum_ms: i64,
            adverse_sum: i64,
            buckets: [u32; 5],
            first_n: u32,
            first_stopped: u32,
            first_cross_period: u32,
            first_completed: u32,
            first_wins: u32,
            net_cc: i64,
        }
        let mut by: BTreeMap<u16, Acc> = BTreeMap::new();
        for t in self.games.values().filter_map(|g| g.trade.as_ref()) {
            let sig = &t.signal;
            for o in t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Entry)
            {
                by.entry(o.spec.price_cents).or_default().attempts += 1;
            }
            let mut fills: Vec<(i64, u16, u32)> = Vec::new();
            for o in t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Entry)
            {
                if o.confirmed_filled() > 0 {
                    by.entry(o.spec.price_cents).or_default().filled_orders += 1;
                }
                for f in &o.fills {
                    fills.push((
                        f.ts,
                        u16::try_from((f.yes_price_centicents + 50) / 100).unwrap_or(0),
                        f.count,
                    ));
                }
            }
            fills.sort();
            for (ts, p, n) in &fills {
                let a = by.entry(*p).or_default();
                a.fills += 1;
                a.qty += u64::from(*n);
                let dt = (ts - sig.signal_ms).max(0);
                a.dt_sum_ms += dt;
                a.adverse_sum += i64::from(sig.signal_bid) - i64::from(*p);
                let b = match dt {
                    0..=1_000 => 0,
                    1_001..=5_000 => 1,
                    5_001..=15_000 => 2,
                    15_001..=30_000 => 3,
                    _ => 4,
                };
                a.buckets[b] += 1;
            }
            if let Some((_, p, _)) = fills.first() {
                let a = by.entry(*p).or_default();
                a.first_n += 1;
                if t.stop_high.is_some() || t.stop_low.is_some() {
                    a.first_stopped += 1;
                }
                if t.first_fill_period.is_some() && t.first_fill_period != Some(sig.signal_period)
                    || t.last_fill_period.is_some() && t.last_fill_period != Some(sig.signal_period)
                {
                    a.first_cross_period += 1;
                }
                if t.completed {
                    a.first_completed += 1;
                    if t.net_pnl_centicents.is_some_and(|v| v > 0) {
                        a.first_wins += 1;
                    }
                    a.net_cc += t.net_pnl_centicents.unwrap_or(0);
                }
            }
        }
        let mut out = serde_json::Map::new();
        for p in ENTRY_MIN_CENTS..=ENTRY_MAX_CENTS {
            let a = by.remove(&p).unwrap_or_default();
            let fills = a.fills.max(1);
            out.insert(
                p.to_string(),
                serde_json::json!({
                    "attempt_orders": a.attempts,
                    "filled_orders": a.filled_orders,
                    "fill_probability": if a.attempts == 0 { serde_json::Value::Null } else { serde_json::json!(f64::from(a.filled_orders) / f64::from(a.attempts)) },
                    "fills": a.fills,
                    "fill_qty": a.qty,
                    "avg_signal_to_fill_ms": if a.fills == 0 { serde_json::Value::Null } else { serde_json::json!(a.dt_sum_ms / i64::from(fills)) },
                    "avg_adverse_move_cents": if a.fills == 0 { serde_json::Value::Null } else { serde_json::json!(a.adverse_sum as f64 / f64::from(fills)) },
                    "signal_to_fill": {"immediate_le_1s": a.buckets[0], "1_5s": a.buckets[1], "5_15s": a.buckets[2], "15_30s": a.buckets[3], "gt_30s": a.buckets[4]},
                    "first_fill_cohort": {
                        "trades": a.first_n, "stopped": a.first_stopped, "cross_period": a.first_cross_period,
                        "completed": a.first_completed, "wins": a.first_wins, "net_pnl_centicents": a.net_cc,
                    },
                }),
            );
        }
        serde_json::Value::Object(out)
    }
}

/// The legal maker price for an entry now: join the trusted best bid, clamped into 77-83, and only
/// if it is strictly below the ask (a maker order never crosses). `None` = no legal maker room.
pub fn entry_target(q: &Quote) -> Option<u16> {
    let p = q.bid.clamp(ENTRY_MIN_CENTS, ENTRY_MAX_CENTS);
    (p < q.ask).then_some(p)
}

/// Confirmed A contracts by stop bucket, from each ACTUAL venue fill price (never VWAP, never the
/// signal price or the order's limit): fills at 77-78 are LOW, 79-83 HIGH.
pub fn bucket_a_qty(t: &Trade) -> (u32, u32) {
    let (mut low, mut high) = (0u32, 0u32);
    for f in t
        .book
        .orders
        .iter()
        .filter(|o| o.spec.role == OrderRole::Entry)
        .flat_map(|o| &o.fills)
    {
        let cents = (f.yes_price_centicents + 50) / 100;
        if cents <= u32::from(LOW_BUCKET_MAX_FILL_CENTS) {
            low = low.saturating_add(f.count);
        } else {
            high = high.saturating_add(f.count);
        }
    }
    (low, high)
}

/// Unfilled B quantity the stop currently requires: the A of every TRIGGERED bucket, minus B already
/// bought and A already sold (both settle against the oldest triggered exposure first), never more
/// than the whole unpaired A. Confirmed venue fills only.
pub fn hedge_need(t: &Trade, e: &crate::exposure::Exposure) -> i64 {
    let (low, high) = bucket_a_qty(t);
    let triggered = i64::from(if t.stop_low.is_some() { low } else { 0 })
        + i64::from(if t.stop_high.is_some() { high } else { 0 });
    let bought = i64::from(low) + i64::from(high);
    let sold = (bought - e.original_long).max(0);
    (triggered - e.opponent_long - sold)
        .max(0)
        .min(e.unhedged_original.max(0))
}

/// Whole-contract entry quantity actually filled (reconciled evidence, not requests).
fn entry_filled(t: &Trade) -> u32 {
    t.book
        .orders
        .iter()
        .filter(|o| o.spec.role == OrderRole::Entry)
        .map(|o| o.confirmed_filled())
        .sum()
}

fn cashflow_cc(t: &Trade, role: OrderRole) -> Result<i64, String> {
    t.book
        .orders
        .iter()
        .filter(|o| o.spec.role == role)
        .flat_map(|o| &o.fills)
        .try_fold(0i64, |sum, f| {
            i64::from(f.count)
                .checked_mul(i64::from(f.yes_price_centicents))
                .and_then(|v| v.checked_add(f.fee_centicents.unwrap_or(0)))
                .and_then(|v| sum.checked_add(v))
        })
        .ok_or_else(|| "CASHFLOW_OVERFLOW".to_string())
}

fn entry_spent_cc(t: &Trade) -> Result<i64, String> {
    cashflow_cc(t, OrderRole::Entry)
}

/// A trade holds a concurrent slot from admission until either its zero-fill entry is
/// definitively over and reconciled, or the exchange has completed it (`completed`, set only from
/// authoritative settlement evidence). Exit, pairing and ESPN final never release a filled slot.
pub fn holds_slot(t: &Trade) -> bool {
    if t.completed {
        return false;
    }
    if entry_filled(t) > 0 {
        return true;
    }
    !(t.entry_closed && t.book.orders.iter().all(|o| o.is_settled()))
}

/// Integer capacity units this trade occupies while it holds a slot.
pub fn lane_units(policy: &Policy, t: &Trade) -> u32 {
    policy
        .lanes
        .spec(t.lane)
        .map_or(STANDARD_6_PERCENT_CAPACITY_UNITS, |l| l.capacity_units)
}

fn unspent_entry_cc(t: &Trade) -> i64 {
    if t.entry_closed {
        return 0;
    }
    let budget_cc =
        i64::try_from(t.budget.acquisition_budget_cents).unwrap_or(i64::MAX / 200) * 100;
    (budget_cc - cashflow_cc(t, OrderRole::Entry).unwrap_or(0)).max(0)
}

fn is_paired(t: &Trade) -> bool {
    t.entry_closed && entry_filled(t) > 0 && t.book.exposure().unhedged_original <= 0
}

/// Worst-case cost of buying B for `qty` unpaired contracts at the hard ceiling, maker fee
/// included (centicents). `None` when the fee model cannot price it (callers then fall back to the
/// conservative lane reserve; they never guess).
fn hedge_cost_at_ceiling_cc(policy: &Policy, qty: i64) -> Option<i64> {
    if qty <= 0 {
        return Some(0);
    }
    let q = u32::try_from(qty).ok()?;
    let ceiling = policy.hedge_ceiling_cents;
    let principal = qty.checked_mul(i64::from(ceiling))?.checked_mul(100)?;
    let fee = policy
        .fee_model
        .order_fee_centicents(Liquidity::Maker, q, ceiling)
        .ok()?;
    principal.checked_add(fee)
}

/// Exact hedge requirement of a trade: the unpaired quantity that is or could become filled
/// (`original_long + potential original buys - opponent_long`) priced at the hard B ceiling plus
/// maker fees. As B fills the residual falls and the reserve is released; a late A fill raises it
/// before the next admission is considered.
pub fn exact_hedge_cc(policy: &Policy, t: &Trade) -> i64 {
    if is_paired(t) {
        return 0;
    }
    let e = t.book.exposure();
    let worst_a = e
        .original_long
        .saturating_add(i64::from(e.potential_original_buy));
    let residual = (worst_a - e.opponent_long).max(0);
    hedge_cost_at_ceiling_cc(policy, residual)
        .unwrap_or_else(|| i64::try_from(t.hedge_reserve_cents).unwrap_or(i64::MAX / 200) * 100)
}

/// Independent exact requirement of one trade: unspent entry budget plus its exact hedge.
pub fn exact_required_cc(policy: &Policy, t: &Trade) -> i64 {
    if !holds_slot(t) {
        return 0;
    }
    unspent_entry_cc(t).saturating_add(exact_hedge_cc(policy, t))
}

/// Exact requirement of a trade that has not been created yet: its whole entry budget, and the
/// worst hedge of the most it could fill (the cheapest legal entry is 77c).
fn new_trade_exact_required_cc(policy: &Policy, budget_cents: u64) -> Result<i64, String> {
    let entry_cc = i64::try_from(budget_cents).map_err(|_| "RESERVE_OVERFLOW")? * 100;
    let max_qty =
        i64::try_from(budget_cents / u64::from(ENTRY_MIN_CENTS)).map_err(|_| "RESERVE_OVERFLOW")?;
    let hedge = hedge_cost_at_ceiling_cc(policy, max_qty).ok_or("UNSUPPORTED_FEE_MODEL")?;
    entry_cc
        .checked_add(hedge)
        .ok_or_else(|| "RESERVATION_OVERFLOW".to_string())
}

/// What this trade still needs from the account: unspent entry budget while the entry can still
/// fill, plus the hedge reserve until the position is paired. Before any fill the hedge reserve is
/// the lane's stricter frozen amount (6% / 4% of epoch equity); once A fills are authoritative it
/// is recomputed from the actual residual, so excess reservation is released as B fills.
pub fn remaining_reservation_cc(policy: &Policy, t: &Trade) -> i64 {
    if !holds_slot(t) {
        return 0; // released: nothing is reserved any more
    }
    let hedge_part = if is_paired(t) {
        0
    } else if entry_filled(t) == 0 {
        i64::try_from(t.hedge_reserve_cents).unwrap_or(i64::MAX / 200) * 100
    } else {
        exact_hedge_cc(policy, t)
    };
    unspent_entry_cc(t) + hedge_part
}

/// Close the entry for good (terminal for this game: no re-entry, ever).
fn close_entry(t: &mut Trade, id: &str, reason: &str, out: &mut Vec<Action>) {
    if t.entry_closed {
        return;
    }
    t.entry_closed = true;
    t.entry_end_reason = Some(reason.into());
    t.entry_state = if entry_filled(t) > 0 {
        EntryState::EntryPartialRemainderCanceled
    } else {
        match reason {
            "ASK_ABOVE_86" => EntryState::EntryExpiredAskAbove86,
            "Q3_END" => EntryState::EntryExpiredQ3End,
            "WINDOW_END" => EntryState::EntryExpiredWindowEnd,
            _ => EntryState::EntryExpiredUnfilled,
        }
    };
    out.push(Action::EntryState {
        event_id: id.into(),
        state: t.entry_state,
        reason: Some(reason.into()),
    });
}

/// Fee-adjusted value (centicents) of pairing the residual by buying B at `price`, versus selling
/// the residual A into the executable bids now. Actual prices and fees, never midpoints. When the
/// top of book cannot absorb the residual the depth ladder prices the rest; anything beyond the
/// visible depth is valued at zero (it cannot be exited). Returns (pairing, exit, from_depth).
/// Why the pairing-vs-direct-exit comparison could not be computed honestly.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ComparisonUnavailable {
    NoAQuote,
    StaleAQuote,
    NoDepth,
    StaleDepth,
    SkewedObservation,
    UnsupportedFeeModel,
    MalformedDepth,
}

impl ComparisonUnavailable {
    pub fn code(self) -> &'static str {
        match self {
            Self::NoAQuote => "NO_A_QUOTE",
            Self::StaleAQuote => "STALE_A_QUOTE",
            Self::NoDepth => "NO_DEPTH",
            Self::StaleDepth => "STALE_DEPTH",
            Self::SkewedObservation => "SKEWED_OBSERVATION",
            Self::UnsupportedFeeModel => "UNSUPPORTED_FEE_MODEL",
            Self::MalformedDepth => "MALFORMED_DEPTH",
        }
    }
}

/// The comparison is either computed from fresh, well-formed evidence or it is unavailable. It is
/// never filled in with an assumed liquidation value.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum EconomicComparison {
    Available {
        pairing_cc: i64,
        exit_cc: i64,
        depth_qty: u32,
        depth_age_ms: i64,
    },
    Unavailable(ComparisonUnavailable),
}

/// Pairing value (100c per pair minus the B price and maker fee) against the value of selling the
/// residual A into the executable depth ladder (taker fees included). Contracts the visible depth
/// cannot absorb are worth zero, so a thin book never flatters the exit.
#[allow(clippy::too_many_arguments)]
pub fn economic_comparison(
    policy: &Policy,
    a_raw: Option<&Quote>,
    a_valid: Option<&Quote>,
    b: &Quote,
    a_depth: &Option<BookDepth>,
    residual: u32,
    b_price: u16,
    now: i64,
) -> EconomicComparison {
    use ComparisonUnavailable as U;
    let Some(a_raw) = a_raw else {
        return EconomicComparison::Unavailable(U::NoAQuote);
    };
    let Some(a) = a_valid else {
        let _ = a_raw;
        return EconomicComparison::Unavailable(U::StaleAQuote);
    };
    if (a.receive_ms - b.receive_ms).abs() > PAIR_SKEW_MS {
        return EconomicComparison::Unavailable(U::SkewedObservation);
    }
    let Some(d) = a_depth.as_ref() else {
        return EconomicComparison::Unavailable(U::NoDepth);
    };
    if now < d.receive_ms || now - d.receive_ms > policy.hedge_stale_ms {
        return EconomicComparison::Unavailable(U::StaleDepth);
    }
    // An empty ladder read is real evidence (nothing to sell into): the exit is then worth zero.
    let well_formed = d.bids.iter().all(|(p, n)| (1..=99).contains(p) && *n > 0)
        && d.bids.windows(2).all(|w| w[0].0 > w[1].0);
    if !well_formed {
        return EconomicComparison::Unavailable(U::MalformedDepth);
    }
    let r = i64::from(residual);
    let Ok(pair_fee) = policy
        .fee_model
        .order_fee_centicents(Liquidity::Maker, residual, b_price)
    else {
        return EconomicComparison::Unavailable(U::UnsupportedFeeModel);
    };
    let pairing = r * (10_000 - i64::from(b_price) * 100) - pair_fee;
    let mut remaining = residual;
    let mut exit = 0i64;
    let mut depth_qty = 0u32;
    for (price, size) in &d.bids {
        depth_qty = depth_qty.saturating_add(*size);
        if remaining == 0 {
            continue;
        }
        let take = remaining.min(*size);
        let Ok(fee) = policy
            .fee_model
            .order_fee_centicents(Liquidity::Taker, take, *price)
        else {
            return EconomicComparison::Unavailable(U::UnsupportedFeeModel);
        };
        exit += i64::from(take) * i64::from(*price) * 100 - fee;
        remaining -= take;
    }
    EconomicComparison::Available {
        pairing_cc: pairing,
        exit_cc: exit,
        depth_qty,
        depth_age_ms: now - d.receive_ms,
    }
}

fn spec(t: &Trade, id: &str, role: OrderRole, price: u16, count: u32) -> OrderSpec {
    OrderSpec {
        client_order_id: format!("v1-{}-{}", id, t.book.orders.len()),
        role,
        ticker: if role == OrderRole::Hedge {
            t.book.opponent.clone()
        } else {
            t.book.original.clone()
        },
        side: BookSide::Bid,
        price_cents: price,
        count,
        tif: TimeInForce::GoodTillCanceled,
        post_only: true,
        reduce_only: false,
        expiration_ts: None,
        cancel_order_on_pause: true,
        subaccount: None,
    }
}
fn stage(t: &mut Trade, id: &str, order: OrderSpec, out: &mut Vec<Action>) -> Result<(), String> {
    t.book
        .orders
        .push(OrderRecord::new(order.clone()).map_err(|e| format!("{e:?}"))?);
    out.push(Action::Submit {
        event_id: id.into(),
        order,
    });
    Ok(())
}
/// Owner-named residual-A IOC: first attempt is `start`, then start-1 … `floor`.
/// Attempt 0 is 25¢ when start=25. Never jumps to the floor on the first send.
pub fn emergency_ioc_cents(start: u16, floor: u16, attempts: u32) -> u16 {
    let step = u16::try_from(attempts.min(u32::from(u16::MAX))).unwrap_or(u16::MAX);
    start.saturating_sub(step).max(floor)
}

/// The eligibility window is over (NBA: Q3 finished; NCAAB: the first ten minutes of H2 passed).
pub fn window_ended(sport: Sport, s: &SportsState) -> bool {
    s.status == "post"
        || match sport {
            Sport::NBA => s.period > 3 || (s.period == 3 && s.clock_seconds == 0),
            Sport::NCAAB => s.period > 2 || (s.period == 2 && s.clock_seconds < 600),
        }
}

/// True when ANY lane of the sport owns this state (used for observability, not for admission).
pub fn any_window(sport: Sport, s: &SportsState) -> bool {
    LaneTable::default().classify(sport, s).is_some()
}

/// The LATE lane window only (NBA Q3, NCAAB H2 first ten). Early lanes use `LaneWindow`.
pub fn window(sport: Sport, s: &SportsState) -> bool {
    s.status == "in"
        && match sport {
            Sport::NBA => s.period == 3 && s.clock_seconds <= 720,
            Sport::NCAAB => s.period == 2 && (600..=1200).contains(&s.clock_seconds),
        }
}
