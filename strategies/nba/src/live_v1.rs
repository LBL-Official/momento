//! FIRST78 midpoint policy. Pure deterministic reducer; never performs I/O.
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
    /// Owner choice pending. Defaults reproduce the shadow behaviour exactly.
    /// Combined NBA + NCAAB cap on initiated trades per session.
    #[serde(default = "default_max_trades_per_session")]
    pub max_trades_per_session: u32,
    /// Session boundary: hour (America/Los_Angeles, 0-23) at which a new session starts.
    /// 0 = the LA calendar day.
    #[serde(default)]
    pub session_start_hour_la: u8,
    /// Deterioration comparator: the hedge is deteriorating when the opponent midpoint (in
    /// half-cents, mid2) exceeds its post-trigger low by MORE than this margin. 0 = any rise.
    #[serde(default)]
    pub deterioration_margin_mid2: u32,
    /// Exposure limit: refuse admission when reserved trade budgets (open trades) plus the new
    /// budget would exceed this many cents. None = no limit beyond cash and the session cap.
    #[serde(default)]
    pub max_reserved_budget_cents: Option<u64>,
    /// Longest silence between two books of the same contract before FIRST78 history is no longer
    /// trustworthy (an outage or restart could hide a touch). In-game history cannot be rebuilt,
    /// so the game becomes ineligible. Engineering default; flagged for owner review.
    #[serde(default = "default_max_quote_gap_ms")]
    pub max_quote_gap_ms: i64,
    pub entry_reprice_ms: i64,
    /// First residual-A reduce-only IOC limit. Owner-named with floor.
    #[serde(default)]
    pub emergency_start_cents: Option<u16>,
    /// Lowest authorized residual-A IOC limit. Owner-named 25→01 ladder.
    pub emergency_floor_cents: Option<u16>,
    pub fee_model: FeeModel,
    pub fee_version: String,
}
pub fn default_account_max_age_ms() -> i64 {
    120_000
}
pub fn default_max_trades_per_session() -> u32 {
    8
}
pub fn default_max_quote_gap_ms() -> i64 {
    30_000
}
impl Policy {
    pub fn validate(&self) -> Result<(), String> {
        if self.quote_max_age_ms <= 0
            || self.sports_max_age_ms <= 0
            || self.account_max_age_ms <= 0
            || self.max_trades_per_session == 0
            || self.session_start_hour_la > 23
            || self.max_quote_gap_ms <= 0
            || self.entry_reprice_ms <= 0
            || self.fee_version.is_empty()
        {
            return Err("INVALID_V1_POLICY".into());
        }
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
}
/// How residual original A is being reduced. `Floor25` is a trigger from a
/// still-working or recovery hedge. It is never the successor of
/// `Deterioration` merely because exposure remains.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExitKind {
    #[default]
    None,
    Deterioration,
    Floor25,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Trade {
    pub selected: usize,
    pub budget: AdmissionBudget,
    pub book: GameBook,
    pub hedge_trigger_mid2: Option<u32>,
    pub hedge_low_mid2: Option<u32>,
    pub hedge_limit: u16,
    pub emergency: bool,
    pub exit_kind: ExitKind,
    pub direct_exit_attempts: u32,
    pub entry_closed: bool,
    pub last_entry_price: u16,
    pub last_entry_ms: i64,
    pub completed: bool,
    pub net_pnl_centicents: Option<i64>,
    pub initial_contracts: u32,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Game {
    pub mapping: Mapping,
    pub sports: Option<SportsState>,
    pub quotes: [Option<Quote>; 2],
    pub history_complete: bool,
    pub pregame_ready: bool,
    pub first_touch: Option<FirstTouch>,
    pub trade: Option<Trade>,
    pub blocker: Option<String>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Engine {
    pub policy: Policy,
    pub authority: crate::portfolio_v1::Authority,
    pub epochs: Option<SizingEpochs>,
    pub games: BTreeMap<String, Game>,
    pub daily_admissions: BTreeMap<String, u32>,
    pub account_clean: bool,
    pub account_observed_ms: Option<i64>,
    pub account_cash_centicents: i64,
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
    Gap {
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
}
fn utc(ms: i64) -> Result<DateTime<Utc>, String> {
    DateTime::from_timestamp_millis(ms).ok_or_else(|| "INVALID_TIMESTAMP".into())
}
impl Engine {
    pub fn new(policy: Policy, now: i64) -> Result<Self, String> {
        policy.validate()?;
        utc(now)?;
        Ok(Self {
            policy,
            authority: Default::default(),
            epochs: None,
            games: BTreeMap::new(),
            daily_admissions: BTreeMap::new(),
            account_clean: false,
            account_observed_ms: None,
            account_cash_centicents: 0,
        })
    }
    /// Worker calls on a clone, journals input + actions durably, then publishes.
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
                            mapping,
                            sports: None,
                            quotes: [None, None],
                            history_complete: false,
                            pregame_ready: false,
                            first_touch: None,
                            trade: None,
                            blocker: None,
                        },
                    );
                }
            }
            Input::Gap { reason } => {
                self.account_clean = false;
                for g in self.games.values_mut() {
                    g.quotes = [None, None];
                    g.pregame_ready = false;
                    g.history_complete = false;
                    g.blocker = Some(format!("FIRST78_HISTORY_UNCERTAIN:{reason}"));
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
                g.sports = Some(state);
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
                let in_game = g.sports.as_ref().is_none_or(|s| {
                    s.status != "pre" || now - s.received_ms > self.policy.sports_max_age_ms
                });
                if in_game && quote.mid2() >= 156 && g.first_touch.is_none() {
                    let sports = g.sports.clone();
                    let reason = if !g.history_complete {
                        Some("FIRST78_HISTORY_UNCERTAIN")
                    } else if sports.as_ref().is_none_or(|s| {
                        now < s.received_ms || now - s.received_ms > self.policy.sports_max_age_ms
                    }) {
                        Some("SPORTS_STATE_STALE")
                    } else if !window(g.mapping.sport, sports.as_ref().unwrap()) {
                        Some("PRIOR_FIRST78_OUTSIDE_WINDOW")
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
                    });
                    if let Some(r) = reason {
                        g.blocker = Some(r.into());
                        out.push(Action::Block {
                            event_id: event_id.clone(),
                            reason: r.into(),
                        });
                    } else {
                        self.admit(&event_id, quote.side, now, &mut out)?;
                    }
                }
                self.manage(&event_id, now, &mut out)?;
            }
            Input::Order {
                event_id,
                client_order_id,
                evidence,
            } => {
                let t = self
                    .games
                    .get_mut(&event_id)
                    .and_then(|g| g.trade.as_mut())
                    .ok_or("UNKNOWN_TRADE")?;
                let applied = t
                    .book
                    .order_mut(&client_order_id)
                    .ok_or("UNKNOWN_ORDER")?
                    .apply(now, evidence);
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
            Input::Tick => {
                for id in self.games.keys().cloned().collect::<Vec<_>>() {
                    self.manage(&id, now, &mut out)?;
                }
            }
        }
        Ok(out)
    }
    fn admit(
        &mut self,
        id: &str,
        side: usize,
        now: i64,
        out: &mut Vec<Action>,
    ) -> Result<(), String> {
        // Session = LA calendar day shifted by the configured start hour (0 = the calendar day).
        let day = (utc(now)?.with_timezone(&Los_Angeles)
            - chrono::Duration::hours(i64::from(self.policy.session_start_hour_la)))
        .date_naive()
        .to_string();
        let Some(epochs) = self.epochs.as_ref() else {
            out.push(Action::Block {
                event_id: id.into(),
                reason: "ACCOUNT_BASELINE_REQUIRED".into(),
            });
            return Ok(());
        };
        let budget = epochs.admission_budget();
        // Conservative shadow reservation: keep one daily slot for every admitted
        // attempt, including nonfills. Production slot-release policy remains gated.
        let used = *self.daily_admissions.get(&day).unwrap_or(&0);
        let reserved = self
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .filter(|t| !t.completed)
            .try_fold(0i64, |sum, t| {
                sum.checked_add(t.budget.acquisition_budget_cents as i64 * 100)
            })
            .ok_or("RESERVATION_OVERFLOW")?;
        let g = self.games.get_mut(id).unwrap();
        let reason = if !self.authority.entries_allowed() {
            Some("PORTFOLIO_ENTRIES_BLOCKED")
        } else if g.quotes[side].as_ref().unwrap().mid2() >= 172 {
            Some("MID_86_WITHOUT_FILL")
        } else if used >= self.policy.max_trades_per_session {
            Some("DAILY_CAP")
        } else if !self.account_clean
            || self
                .account_observed_ms
                .is_none_or(|ts| now < ts || now - ts > self.policy.account_max_age_ms)
        {
            Some("ACCOUNT_UNRECONCILED")
        } else if self.policy.max_reserved_budget_cents.is_some_and(|max| {
            reserved + budget.acquisition_budget_cents as i64 * 100 > max as i64 * 100
        }) {
            Some("EXPOSURE_LIMIT")
        } else if self.account_cash_centicents - reserved
            < budget.acquisition_budget_cents as i64 * 100
        {
            Some("INSUFFICIENT_AVAILABLE_CASH")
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
        g.trade = Some(Trade {
            selected: side,
            budget,
            book,
            hedge_trigger_mid2: None,
            hedge_low_mid2: None,
            hedge_limit: 35,
            emergency: false,
            exit_kind: ExitKind::None,
            direct_exit_attempts: 0,
            entry_closed: false,
            last_entry_price: 78,
            last_entry_ms: now,
            completed: false,
            net_pnl_centicents: None,
            initial_contracts: 0,
        });
        *self.daily_admissions.entry(day).or_default() += 1;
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
        if !self.authority.entries_allowed()
            || !self.account_clean
            || self
                .account_observed_ms
                .is_none_or(|ts| now < ts || now - ts > self.policy.account_max_age_ms)
        {
            t.entry_closed = true;
        }
        if g.sports.as_ref().is_none_or(|s| {
            !window(g.mapping.sport, s)
                || s.received_ms > now
                || now - s.received_ms > self.policy.sports_max_age_ms
        }) {
            t.entry_closed = true;
        }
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
        let selected = g.quotes[t.selected]
            .as_ref()
            .filter(|q| q.valid(now, self.policy.quote_max_age_ms));
        let opp = g.quotes[1 - t.selected]
            .as_ref()
            .filter(|q| q.valid(now, self.policy.quote_max_age_ms));
        if selected.is_some_and(|q| q.mid2() >= 172) {
            t.entry_closed = true;
        }
        if e.original_long > 0
            && opp.is_some_and(|q| q.mid2() >= 72)
            && t.hedge_trigger_mid2.is_none()
        {
            let m = opp.unwrap().mid2();
            t.hedge_trigger_mid2 = Some(m);
            t.hedge_low_mid2 = Some(m);
            t.entry_closed = true;
        }
        if t.exit_kind == ExitKind::None {
            if let (Some(low), Some(q)) = (t.hedge_low_mid2, opp) {
                if q.mid2() <= 50 {
                    t.exit_kind = ExitKind::Floor25;
                    t.emergency = true;
                } else if q.mid2() > low + self.policy.deterioration_margin_mid2 {
                    t.exit_kind = ExitKind::Deterioration;
                    t.emergency = true;
                }
                if q.mid2() < low {
                    t.hedge_low_mid2 = Some(q.mid2());
                    t.hedge_limit = t
                        .hedge_limit
                        .min((q.mid2() / 2).saturating_sub(1).clamp(25, 35) as u16);
                }
            }
        }
        let mut cancel = Vec::new();
        for o in &t.book.orders {
            if o.status.is_terminal() {
                continue;
            }
            let needs = match o.spec.role {
                OrderRole::Entry => {
                    t.entry_closed
                        || (now - t.last_entry_ms >= self.policy.entry_reprice_ms
                            && t.last_entry_price < 82)
                }
                OrderRole::Hedge => t.emergency || o.spec.price_cents > t.hedge_limit,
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
            return Ok(());
        }
        if t.emergency {
            let policy = match (
                self.policy.emergency_start_cents,
                self.policy.emergency_floor_cents,
            ) {
                (Some(start), Some(floor)) => EmergencyPolicy::SellOriginal {
                    floor_cents: emergency_ioc_cents(start, floor, t.direct_exit_attempts),
                },
                _ => EmergencyPolicy::Unresolved,
            };
            let next_id = format!("v1-{}-{}", id, t.book.orders.len());
            match t.book.plan_emergency(policy, &next_id, None) {
                PlanStep::Submit(order) => {
                    t.direct_exit_attempts = t.direct_exit_attempts.saturating_add(1);
                    stage(t, id, order, out)?;
                }
                PlanStep::PolicyUnresolved { .. } => out.push(Action::Block {
                    event_id: id.into(),
                    reason: "EMERGENCY_PRICE_POLICY_UNRESOLVED".into(),
                }),
                PlanStep::AwaitReconciliation { .. } | PlanStep::CancelWorking { .. } => {}
                _ => {}
            }
            return Ok(());
        }
        if t.hedge_trigger_mid2.is_some() {
            if let Residual::Reconciled { unhedged, .. } = t.book.reconciled_residual() {
                if unhedged > 0 && opp.is_some_and(|q| t.hedge_limit < q.ask) {
                    let order = spec(t, id, OrderRole::Hedge, t.hedge_limit, unhedged);
                    stage(t, id, order, out)?;
                }
            }
        } else if !t.entry_closed {
            let Some(q) = selected else { return Ok(()) };
            let price = if t.book.orders.is_empty() {
                78
            } else {
                t.last_entry_price.saturating_add(1).min(82)
            };
            if price >= q.ask {
                return Ok(());
            } // preserve maker intent
            if t.book
                .orders
                .iter()
                .flat_map(|o| &o.fills)
                .any(|f| f.fee_centicents.is_none())
            {
                return Ok(());
            }
            let spent = t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Entry)
                .flat_map(|o| &o.fills)
                .try_fold(0i64, |sum, f| {
                    i64::from(f.count)
                        .checked_mul(i64::from(f.yes_price_centicents))
                        .and_then(|v| v.checked_add(f.fee_centicents.unwrap()))
                        .and_then(|v| sum.checked_add(v))
                })
                .ok_or("CASHFLOW_OVERFLOW")?;
            let remaining = t.budget.acquisition_budget_cents as i64 * 100 - spent;
            if remaining < 0 {
                self.account_clean = false;
                return Err("ENTRY_BUDGET_BREACH".into());
            }
            let fee = self
                .policy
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

pub fn window(sport: Sport, s: &SportsState) -> bool {
    s.status == "in"
        && match sport {
            Sport::NBA => s.period == 3 && s.clock_seconds <= 720,
            Sport::NCAAB => s.period == 2 && (600..=1200).contains(&s.clock_seconds),
        }
}
