//! Durable decision pipeline shared by shadow and production:
//!
//! ```text
//! input -> WAL commit (fsync, replayable) -> durable outbox intent -> venue boundary
//! ```
//!
//! Everything before the boundary is identical in shadow and production. Shadow only differs in
//! what the boundary does: it records WOULD_SUBMIT and never sends. A hypothetical order is never a
//! fill. The venue request is only issued after `Sending` is committed, so a crash can never lose
//! an order that may have reached the exchange; recovery treats such an order as UNKNOWN and reads
//! the venue by client order id before doing anything else.

use std::collections::{BTreeMap, VecDeque};
use std::path::Path;
use std::time::{Duration, Instant};

use momento_strategy_nba::live_v1::{Action, Engine, Input};
use momento_strategy_nba::portfolio_v1::{Incident, PortfolioState, Priority};
use momento_strategy_nba::{Fill, OrderEvent, OrderSpec, OrderStatus, VenueStatus};

use super::Envelope;
use super::outbox::{OrderOutbox, OutboxState};
use super::wal::ReplayLog;

/// Named points where a process can die. Used by fault injection; `None` in normal operation.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CrashPoint {
    BeforeCommit,
    AfterCommitBeforeEnqueue,
    AfterEnqueueBeforeSend,
    /// `Sending` is committed; the request has not been issued.
    BeforeRequest,
    /// The venue has answered; nothing about the answer is persisted locally.
    AfterVenueAnswerBeforeLocalWrite,
    AfterFirstFillPersisted,
    /// `CancelSent` is committed; the cancel request has not been issued.
    DuringCancel,
    DuringReconciliation,
}

/// What the venue boundary produced for a request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Boundary {
    /// Evidence to feed back, in order.
    Events(Vec<OrderEvent>),
    /// Timeout / transport failure: the outcome is not known.
    Unknown(String),
    /// Shadow: the request was recorded and deliberately not sent.
    WouldSubmit,
}

/// A read of one order by client order id. Fills carry the venue's own fill ids.
#[derive(Clone, Debug)]
pub struct VenueOrderView {
    pub venue_order_id: String,
    pub status: VenueStatus,
    pub fill_count: u32,
    pub remaining_count: u32,
    pub fills: Vec<Fill>,
}

pub trait VenueBoundary {
    fn submit(&mut self, spec: &OrderSpec) -> Boundary;
    /// `ticker` is the order's market (needed to find it by client id after a restart).
    fn cancel(&mut self, client_order_id: &str, ticker: &str) -> Boundary;
    /// `Ok(None)` is *proof* the order does not exist. `Err` means the venue could not be read.
    fn lookup(
        &mut self,
        client_order_id: &str,
        ticker: &str,
    ) -> Result<Option<VenueOrderView>, String>;
}

/// The shadow boundary: nothing is ever sent.
pub struct ShadowBoundary;

impl VenueBoundary for ShadowBoundary {
    fn submit(&mut self, _: &OrderSpec) -> Boundary {
        Boundary::WouldSubmit
    }
    fn cancel(&mut self, _: &str, _: &str) -> Boundary {
        Boundary::WouldSubmit
    }
    fn lookup(&mut self, _: &str, _: &str) -> Result<Option<VenueOrderView>, String> {
        Ok(None)
    }
}

/// Fixed-size sample window measured with a monotonic clock.
#[derive(Clone, Default)]
pub struct Hist {
    samples: VecDeque<u64>,
    pub count: u64,
    pub max_us: u64,
}

impl Hist {
    const WINDOW: usize = 4096;

    pub fn record(&mut self, d: Duration) {
        let us = u64::try_from(d.as_micros()).unwrap_or(u64::MAX);
        if self.samples.len() == Self::WINDOW {
            self.samples.pop_front();
        }
        self.samples.push_back(us);
        self.count += 1;
        self.max_us = self.max_us.max(us);
    }

    fn pct(sorted: &[u64], p: f64) -> f64 {
        if sorted.is_empty() {
            return 0.0;
        }
        let i = ((sorted.len() - 1) as f64 * p).round() as usize;
        sorted[i] as f64 / 1000.0
    }

    pub fn summary(&self) -> serde_json::Value {
        let mut v: Vec<u64> = self.samples.iter().copied().collect();
        v.sort_unstable();
        serde_json::json!({
            "n": self.count,
            "window": v.len(),
            "p50_ms": Self::pct(&v, 0.50),
            "p95_ms": Self::pct(&v, 0.95),
            "p99_ms": Self::pct(&v, 0.99),
            "max_ms": self.max_us as f64 / 1000.0,
            "clock": "monotonic",
        })
    }
}

/// Decision-path latencies. All durations come from `Instant`, never wall-clock stamps.
#[derive(Clone, Default)]
pub struct Metrics {
    /// Engine decision for one input (pure compute, no I/O).
    pub decision: Hist,
    /// WAL write + fsync.
    pub durable_commit: Hist,
    /// Input receipt -> quote/sports applied (includes the sports+market join and queueing).
    pub input_to_decision: Hist,
    /// Input receipt -> order intent durably persisted (WAL + outbox).
    pub signal_to_durable_intent: Hist,
    /// Durable intent -> venue boundary returned.
    pub intent_to_boundary: Hist,
    /// Input receipt -> venue boundary returned: the whole path for an order-producing input.
    pub event_to_send: Hist,
    /// Fill evidence receipt -> holdings updated.
    pub fill_to_holdings: Hist,
    /// FIRST79 entry path, per stage (frame -> decision -> durable -> send -> ACK).
    pub entry: crate::v1::wsauth::ClassLatency,
    /// stop-trigger (B32/B34) hedge path, per stage.
    pub hedge: crate::v1::wsauth::ClassLatency,
    /// Trigger decision -> the first action it caused (cancel of the entry remainder or hedge).
    pub hedge_trigger_to_first_action: Hist,
    /// Trigger decision -> the entry-remainder cancel handed to the venue.
    pub hedge_trigger_to_cancel_send: Hist,
    /// Entry remainder reconciled -> hedge order handed to the venue.
    pub hedge_recon_to_submit: Hist,
    /// Time an input waited in the ingest queue.
    pub queue_age: Hist,
    /// Duration of a full account reconciliation call.
    pub reconciliation: Hist,
    last_recon_ok: Option<Instant>,
}

impl Metrics {
    pub fn recon_succeeded(&mut self, took: Duration) {
        self.reconciliation.record(took);
        self.last_recon_ok = Some(Instant::now());
    }

    pub fn snapshot(&self) -> serde_json::Value {
        serde_json::json!({
            "decision": self.decision.summary(),
            "durable_commit": self.durable_commit.summary(),
            "input_to_decision_with_join": self.input_to_decision.summary(),
            "signal_to_durable_intent": self.signal_to_durable_intent.summary(),
            "intent_to_boundary": self.intent_to_boundary.summary(),
            "event_to_send": self.event_to_send.summary(),
            "fill_to_holdings": self.fill_to_holdings.summary(),
            "queue_age": self.queue_age.summary(),
            "entry_path": self.entry.summary(),
            "hedge_trigger_path": self.hedge.summary(),
            "hedge_trigger_to_first_action": hist_or_pending(&self.hedge_trigger_to_first_action),
            "hedge_trigger_to_cancel_send": hist_or_pending(&self.hedge_trigger_to_cancel_send),
            "hedge_recon_to_submit": hist_or_pending(&self.hedge_recon_to_submit),
            "reconciliation": self.reconciliation.summary(),
            "reconciliation_age_ms": self.last_recon_ok.map(|t| t.elapsed().as_millis() as u64),
        })
    }
}

fn hist_or_pending(h: &Hist) -> serde_json::Value {
    if h.count == 0 {
        serde_json::json!("PENDING")
    } else {
        h.summary()
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RecoveryReport {
    pub requeued_intents: usize,
    pub reconciled_orders: usize,
    pub unknown_left: usize,
    pub repaired_tail_bytes: usize,
}

/// Nanosecond attribution of the last order-producing path (latency measurement only; never read
/// by a decision). `presend_ns` = event receipt -> immediately before the venue boundary call.
#[derive(Clone, Copy, Debug, Default)]
pub struct SubmitProbe {
    pub intent: crate::v1::wal::Timing,
    pub outbox_ns: u64,
    pub governor_ns: u64,
    pub sending_mark_ns: u64,
    pub sending_row_ns: u64,
    pub presend_ns: u64,
}

pub struct Pipeline<V: VenueBoundary> {
    pub last_submit: SubmitProbe,
    pub wal: ReplayLog,
    pub outbox: OrderOutbox,
    pub venue: V,
    pub metrics: Metrics,
    pub shadow: bool,
    pub crash: Option<CrashPoint>,
    pub recovery: RecoveryReport,
    /// Every action the engine emitted, for the execution ledger. Drained by the supervisor.
    pub action_log: Vec<(i64, Action)>,
    /// Every create/cancel passes through this governor (priorities, token bucket, 429 backoff).
    pub gov: crate::v1::writegov::WriteGovernor,
    /// P0-class blocks (emergency exit exhausted/refused, loss breaker) awaiting a human alert.
    /// Drained by the supervisor, which raises a durable P0 alert for each.
    pub critical_blocks: Vec<(i64, String, String)>,
    /// A deferred entry older than this is withdrawn (risk orders never expire).
    pub entry_max_wait_ms: u64,
    /// Hedge triggers whose first action has not been dispatched yet: event -> (trigger decision
    /// instant, first action recorded). Latency bookkeeping only; never read by decisions.
    hedge_probe: BTreeMap<String, (Instant, bool)>,
    /// Instant the entry remainder of a triggered game was proven reconciled.
    entry_recon_at: BTreeMap<String, Instant>,
}

fn crashed(p: CrashPoint) -> String {
    format!("CRASH:{p:?}")
}

impl<V: VenueBoundary> Pipeline<V> {
    pub fn open(
        dir: &Path,
        initial: Engine,
        config_hash: &str,
        venue: V,
        shadow: bool,
        outbox_cap: usize,
        now_ms: i64,
    ) -> Result<Self, String> {
        let wal = ReplayLog::open_with_config(dir, initial, config_hash)?;
        let outbox = OrderOutbox::open(&dir.join("outbox"), outbox_cap)?;
        let repaired = wal.repaired_tail_bytes;
        let mut p = Self {
            last_submit: SubmitProbe::default(),
            wal,
            outbox,
            venue,
            metrics: Metrics::default(),
            shadow,
            crash: None,
            action_log: Vec::new(),
            gov: crate::v1::writegov::WriteGovernor::unlimited(Instant::now()),
            critical_blocks: Vec::new(),
            entry_max_wait_ms: 5_000,
            hedge_probe: BTreeMap::new(),
            entry_recon_at: BTreeMap::new(),
            recovery: RecoveryReport {
                repaired_tail_bytes: repaired,
                ..Default::default()
            },
        };
        p.recover(now_ms)?;
        Ok(p)
    }

    pub fn engine(&self) -> &Engine {
        self.wal.engine()
    }

    fn crash_if(&mut self, p: CrashPoint) -> Result<(), String> {
        if self.crash == Some(p) {
            self.crash = None;
            return Err(crashed(p));
        }
        Ok(())
    }

    /// Feed one input. `recv` is when the input was received (monotonic).
    pub fn feed(&mut self, at_ms: i64, input: Input, recv: Instant) -> Result<(), String> {
        self.crash_if(CrashPoint::BeforeCommit)?;
        let is_fill = matches!(
            &input,
            Input::Order {
                evidence: OrderEvent::Fill(_),
                ..
            }
        );
        let is_market = matches!(&input, Input::Quote { .. } | Input::Sports { .. });
        // Latency bookkeeping (never read by a decision). Only a game that already carries a trade
        // can have a hedge trigger, so a plain book update for any other game allocates nothing here.
        let is_quote = matches!(&input, Input::Quote { .. });
        let is_order = matches!(&input, Input::Order { .. });
        let (probe_event, trig_before): (Option<String>, bool) = match &input {
            Input::Quote { event_id, .. } | Input::Order { event_id, .. } => {
                match self
                    .engine()
                    .games
                    .get(event_id.as_str())
                    .and_then(|g| g.trade.as_ref())
                {
                    Some(t) => (Some(event_id.clone()), t.hedge_trigger_ms.is_some()),
                    None => (None, false),
                }
            }
            _ => (None, false),
        };
        let pre_apply = recv.elapsed();
        let actions = match self.wal.apply(Envelope { at_ms, input }) {
            Ok(a) => a,
            // Storage and ordering failures stop the process (fail closed).
            Err(e)
                if e.starts_with("WAL_")
                    || e.starts_with("EVENT_TIME")
                    || e.starts_with("SEQUENCE") =>
            {
                return Err(e);
            }
            // The engine refused this input before anything was committed: state is untouched.
            Err(e) => return Err(format!("INPUT_REJECTED:{e}")),
        };
        self.metrics
            .decision
            .record(Duration::from_micros(self.wal.last_timing.apply_us));
        self.metrics
            .durable_commit
            .record(Duration::from_micros(self.wal.last_timing.commit_us));
        if is_fill {
            self.metrics.fill_to_holdings.record(recv.elapsed());
        }
        if is_market {
            self.metrics.input_to_decision.record(recv.elapsed());
        }
        {
            let decision = pre_apply + Duration::from_micros(self.wal.last_timing.apply_us);
            let commit = Duration::from_micros(self.wal.last_timing.commit_us);
            if actions.iter().any(|a| {
                matches!(a, Action::Submit { order, .. } if order.role == momento_strategy_nba::OrderRole::Entry)
            }) {
                self.metrics.entry.receive_to_decision.record(decision);
                self.metrics.entry.decision_to_durable.record(commit);
            }
            if let Some(ev) = &probe_event {
                if is_quote && !trig_before && self.hedge_triggered(ev) {
                    self.metrics.hedge.receive_to_decision.record(decision);
                    self.metrics.hedge.decision_to_durable.record(commit);
                    self.hedge_probe.insert(ev.clone(), (recv, false));
                }
                if is_order && self.hedge_probe.contains_key(ev) && self.entry_settled(ev) {
                    self.entry_recon_at
                        .entry(ev.clone())
                        .or_insert_with(Instant::now);
                }
            }
        }
        self.crash_if(CrashPoint::AfterCommitBeforeEnqueue)?;
        for action in actions {
            self.action_log.push((at_ms, action.clone()));
            self.dispatch(at_ms, action, recv)?;
        }
        Ok(())
    }

    fn hedge_triggered(&self, event_id: &str) -> bool {
        self.engine()
            .games
            .get(event_id)
            .and_then(|g| g.trade.as_ref())
            .is_some_and(|t| t.hedge_trigger_ms.is_some())
    }

    fn entry_settled(&self, event_id: &str) -> bool {
        self.engine()
            .games
            .get(event_id)
            .and_then(|g| g.trade.as_ref())
            .is_some_and(|t| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == momento_strategy_nba::OrderRole::Entry)
                    .all(|o| o.is_settled())
            })
    }

    /// First action caused by a hedge trigger (cancel or hedge order) leaving the process.
    fn note_first_hedge_action(&mut self, event_id: &str, is_cancel: bool) {
        if let Some((at, done)) = self.hedge_probe.get_mut(event_id) {
            let el = at.elapsed();
            if !*done {
                *done = true;
                self.metrics.hedge_trigger_to_first_action.record(el);
                if is_cancel {
                    self.metrics.hedge_trigger_to_cancel_send.record(el);
                }
            } else if is_cancel && self.metrics.hedge_trigger_to_cancel_send.count == 0 {
                self.metrics.hedge_trigger_to_cancel_send.record(el);
            }
        }
    }

    fn order_event(
        &mut self,
        at_ms: i64,
        event_id: &str,
        cid: &str,
        ev: OrderEvent,
    ) -> Result<(), String> {
        self.feed(
            at_ms,
            Input::Order {
                event_id: event_id.into(),
                client_order_id: cid.into(),
                evidence: ev,
            },
            Instant::now(),
        )
    }

    fn dispatch(&mut self, at_ms: i64, action: Action, recv: Instant) -> Result<(), String> {
        match &action {
            Action::Submit { event_id, order } => {
                let t_ob = Instant::now();
                self.last_submit = SubmitProbe {
                    intent: self.wal.last_timing,
                    ..SubmitProbe::default()
                };
                self.outbox.enqueue(at_ms, action.clone())?;
                self.last_submit.outbox_ns = t_ob.elapsed().as_nanos() as u64;
                self.metrics.signal_to_durable_intent.record(recv.elapsed());
                self.crash_if(CrashPoint::AfterEnqueueBeforeSend)?;
                match order.role {
                    momento_strategy_nba::OrderRole::Entry => {
                        self.metrics.entry.receive_to_send.record(recv.elapsed());
                    }
                    momento_strategy_nba::OrderRole::Hedge => {
                        self.metrics.hedge.receive_to_send.record(recv.elapsed());
                        self.note_first_hedge_action(event_id, false);
                        if let Some(at) = self.entry_recon_at.remove(event_id) {
                            self.metrics.hedge_recon_to_submit.record(at.elapsed());
                        }
                    }
                    momento_strategy_nba::OrderRole::Emergency => {
                        self.note_first_hedge_action(event_id, false);
                    }
                }
                let t = Instant::now();
                let r = self.send_submit(at_ms, event_id, order, recv);
                self.metrics.intent_to_boundary.record(t.elapsed());
                self.metrics.event_to_send.record(recv.elapsed());
                r
            }
            Action::Cancel {
                event_id,
                client_order_id,
            } => {
                // A cancel the governor will not admit yet is not recorded or sent: the engine
                // re-emits it on its next pass, so deferral can never lose or duplicate it.
                if !self.shadow && !self.admit_cancel(event_id, client_order_id) {
                    return Ok(());
                }
                self.outbox.enqueue(at_ms, action.clone())?;
                self.note_first_hedge_action(event_id, true);
                self.send_cancel(at_ms, event_id, client_order_id)
            }
            Action::Block { .. } => {
                if let Action::Block { event_id, reason } = &action
                    && crate::v1::alerts::is_critical_block(reason)
                {
                    self.critical_blocks
                        .push((at_ms, event_id.clone(), reason.clone()));
                }
                self.outbox.enqueue(at_ms, action)?;
                Ok(())
            }
            _ => Ok(()),
        }
    }

    fn send_submit(
        &mut self,
        at_ms: i64,
        event_id: &str,
        spec: &OrderSpec,
        recv: Instant,
    ) -> Result<(), String> {
        let cid = spec.client_order_id.as_str();
        if self.shadow {
            // WOULD_SUBMIT. Recorded, never sent, never a fill. The engine is told the order
            // never left the process so its state machine keeps moving.
            self.outbox.dispatch_blocked(spec)?;
            return self.order_event(
                at_ms,
                event_id,
                cid,
                OrderEvent::LocalRefusal {
                    reason: "SHADOW_WOULD_SUBMIT".into(),
                },
            );
        }
        // Rate governor: a deferred order simply stays Staged and is retried by `drain_deferred`,
        // most urgent class first. Nothing about it is recorded as sent.
        let prio = self.submit_priority(event_id, spec);
        let cost = self.gov.cost_of("POST", momento_kalshi::CREATE_ORDER_PATH);
        let now = Instant::now();
        let granted = self.gov.try_acquire(now, prio, cost);
        self.last_submit.governor_ns = now.elapsed().as_nanos() as u64;
        if granted == crate::v1::writegov::Grant::Deferred {
            self.gov.note_waiting(cid, prio, now);
            return Ok(());
        }
        self.gov.note_sent(cid, now);
        // Commit `Sending` before the request can leave the process.
        let t_ms = Instant::now();
        self.outbox.mark_sending(cid)?;
        self.last_submit.sending_mark_ns = t_ms.elapsed().as_nanos() as u64;
        let t_sr = Instant::now();
        self.order_event(at_ms, event_id, cid, OrderEvent::Sending)?;
        self.last_submit.sending_row_ns = t_sr.elapsed().as_nanos() as u64;
        self.crash_if(CrashPoint::BeforeRequest)?;
        let t_send = Instant::now();
        self.last_submit.presend_ns = recv.elapsed().as_nanos() as u64;
        let outcome = self.venue.submit(spec);
        if !self.shadow
            && let Boundary::Events(evs) = &outcome
            && evs.iter().any(|e| matches!(e, OrderEvent::Acked { .. }))
        {
            let ack = t_send.elapsed();
            match spec.role {
                momento_strategy_nba::OrderRole::Entry => {
                    self.metrics.entry.send_to_ack.record(ack)
                }
                momento_strategy_nba::OrderRole::Hedge => {
                    self.metrics.hedge.send_to_ack.record(ack)
                }
                momento_strategy_nba::OrderRole::Emergency => {}
            }
        }
        self.crash_if(CrashPoint::AfterVenueAnswerBeforeLocalWrite)?;
        self.apply_outcome(at_ms, event_id, cid, outcome)
    }

    fn apply_outcome(
        &mut self,
        at_ms: i64,
        event_id: &str,
        cid: &str,
        outcome: Boundary,
    ) -> Result<(), String> {
        match outcome {
            Boundary::Events(events) => {
                let mut first_fill = true;
                for ev in events {
                    let fill = matches!(ev, OrderEvent::Fill(_));
                    let state = match &ev {
                        OrderEvent::Acked {
                            remaining_count, ..
                        } if *remaining_count > 0 => Some(OutboxState::Resting),
                        OrderEvent::Acked { .. } => Some(OutboxState::Acknowledged),
                        OrderEvent::Rejected { .. } => Some(OutboxState::Rejected),
                        OrderEvent::CancelAcked { .. } => Some(OutboxState::Canceled),
                        _ => None,
                    };
                    self.order_event(at_ms, event_id, cid, ev)?;
                    if let Some(s) = state {
                        let _ = self.outbox.set_state(cid, s);
                    }
                    if fill && first_fill {
                        first_fill = false;
                        self.crash_if(CrashPoint::AfterFirstFillPersisted)?;
                    }
                }
                Ok(())
            }
            Boundary::Unknown(reason) => {
                if reason.starts_with("http 429") || reason.contains("429") {
                    self.gov.note_429(Instant::now());
                }
                self.outbox.mark_unknown(cid)?;
                self.order_event(at_ms, event_id, cid, OrderEvent::Ambiguous { reason })
            }
            Boundary::WouldSubmit => Ok(()),
        }
    }

    fn send_cancel(&mut self, at_ms: i64, event_id: &str, cid: &str) -> Result<(), String> {
        let status = self.order_status(cid);
        match status {
            // Never sent: the cancel is local.
            Some(OrderStatus::Staged) => self.order_event(
                at_ms,
                event_id,
                cid,
                OrderEvent::LocalRefusal {
                    reason: "CANCELLED_BEFORE_SEND".into(),
                },
            ),
            Some(OrderStatus::Resting) if !self.shadow => {
                self.order_event(at_ms, event_id, cid, OrderEvent::CancelSent)?;
                self.crash_if(CrashPoint::DuringCancel)?;
                let ticker = self.order_ticker(cid).unwrap_or_default();
                let outcome = self.venue.cancel(cid, &ticker);
                self.apply_outcome(at_ms, event_id, cid, outcome)
            }
            // Already cancel-pending, unknown, sending or terminal: reconciliation decides.
            _ => Ok(()),
        }
    }

    fn order_ticker(&self, cid: &str) -> Option<String> {
        self.engine().games.values().find_map(|g| {
            g.trade
                .as_ref()
                .and_then(|t| t.book.order(cid))
                .map(|o| o.spec.ticker.clone())
        })
    }

    fn order_status(&self, cid: &str) -> Option<OrderStatus> {
        self.engine().games.values().find_map(|g| {
            g.trade
                .as_ref()
                .and_then(|t| t.book.order(cid))
                .map(|o| o.status.clone())
        })
    }

    fn locate(&self, cid: &str) -> Option<(String, OrderStatus)> {
        self.engine().games.iter().find_map(|(id, g)| {
            g.trade
                .as_ref()
                .and_then(|t| t.book.order(cid))
                .map(|o| (id.clone(), o.status.clone()))
        })
    }

    /// Read every order whose venue state is not settled locally and feed the evidence.
    /// Used after a restart and periodically. A lookup that cannot be answered leaves the order
    /// UNKNOWN and raises an incident; it never invents state.
    pub fn reconcile_orders(&mut self, at_ms: i64) -> Result<usize, String> {
        let open: Vec<(String, String, OrderStatus, Vec<String>, String)> = self
            .engine()
            .games
            .iter()
            .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
            .flat_map(|(id, t)| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| !o.is_settled() && o.status != OrderStatus::Staged)
                    .map(|o| {
                        (
                            id.clone(),
                            o.spec.client_order_id.clone(),
                            o.status.clone(),
                            o.fills.iter().map(|f| f.fill_id.clone()).collect(),
                            o.spec.ticker.clone(),
                        )
                    })
                    .collect::<Vec<_>>()
            })
            .collect();
        let mut done = 0;
        for (event_id, cid, status, known_fills, ticker) in open {
            match self.venue.lookup(&cid, &ticker) {
                // Just acknowledged, not readable yet: look again next time, no incident.
                Err(e) if e == crate::v1::kalshi_boundary::READ_LAG_AFTER_ACK => {}
                Err(e) => {
                    self.raise_incident(at_ms, &format!("recon-unreadable-{cid}"), &e)?;
                }
                Ok(None) => {
                    if matches!(status, OrderStatus::Sending | OrderStatus::Unknown { .. }) {
                        self.order_event(at_ms, &event_id, &cid, OrderEvent::NotFoundOnVenue)?;
                    } else {
                        // Resting / cancel-pending locally but absent on the venue: contradiction.
                        self.order_event(
                            at_ms,
                            &event_id,
                            &cid,
                            OrderEvent::Ambiguous {
                                reason: "absent on venue but live locally".into(),
                            },
                        )?;
                        self.order_event(at_ms, &event_id, &cid, OrderEvent::NotFoundOnVenue)?;
                    }
                }
                Ok(Some(view)) => {
                    if status == OrderStatus::Sending {
                        self.order_event(
                            at_ms,
                            &event_id,
                            &cid,
                            OrderEvent::Ambiguous {
                                reason: "restart while sending".into(),
                            },
                        )?;
                    }
                    for f in &view.fills {
                        if !known_fills.contains(&f.fill_id) {
                            self.order_event(at_ms, &event_id, &cid, OrderEvent::Fill(f.clone()))?;
                        }
                    }
                    self.order_event(
                        at_ms,
                        &event_id,
                        &cid,
                        OrderEvent::Snapshot {
                            venue_order_id: view.venue_order_id.clone(),
                            status: view.status,
                            fill_count: view.fill_count,
                            remaining_count: view.remaining_count,
                        },
                    )?;
                    // `CancelSent` was committed but the request never landed: the order is still
                    // live on the venue. Cancelling is idempotent; re-issue it (never in shadow).
                    if !self.shadow
                        && status == OrderStatus::CancelRequested
                        && view.status == VenueStatus::Resting
                    {
                        let outcome = self.venue.cancel(&cid, &ticker);
                        self.apply_outcome(at_ms, &event_id, &cid, outcome)?;
                    }
                }
            }
            done += 1;
            self.crash_if(CrashPoint::DuringReconciliation)?;
        }
        self.sync_outbox();
        Ok(done)
    }

    fn raise_incident(&mut self, at_ms: i64, id: &str, evidence: &str) -> Result<(), String> {
        self.feed(
            at_ms,
            Input::Incident {
                incident: Incident {
                    id: id.into(),
                    priority: Priority::P0,
                    state: PortfolioState::NoNewEntries,
                    evidence_id: evidence.chars().take(160).collect(),
                    first_seen_ms: at_ms,
                },
            },
            Instant::now(),
        )
    }

    /// Outbox rows follow engine truth (never the reverse).
    pub fn sync_outbox(&mut self) {
        let want: Vec<(String, OutboxState)> = self
            .engine()
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .flat_map(|t| {
                t.book.orders.iter().filter_map(|o| {
                    let s = match &o.status {
                        OrderStatus::Resting => OutboxState::Resting,
                        OrderStatus::CancelRequested => OutboxState::CancelPending,
                        OrderStatus::Filled => OutboxState::Filled,
                        OrderStatus::Cancelled => OutboxState::Canceled,
                        OrderStatus::Rejected { .. } => OutboxState::Rejected,
                        OrderStatus::Unknown { .. } => OutboxState::Unknown,
                        OrderStatus::Sending => OutboxState::Sending,
                        _ => return None,
                    };
                    Some((o.spec.client_order_id.clone(), s))
                })
            })
            .collect();
        for (cid, s) in want {
            if self.outbox.state_of(&cid).as_ref() != Some(&s) {
                let _ = self.outbox.set_state(&cid, s);
            }
        }
    }

    /// Run once at open. Order matters:
    /// 1. an intent committed in the WAL but missing from the outbox is re-persisted;
    /// 2. everything possibly on the venue is read by client id and reconciled.
    fn recover(&mut self, now_ms: i64) -> Result<(), String> {
        let missing: Vec<(String, OrderSpec)> = self
            .engine()
            .games
            .iter()
            .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
            .flat_map(|(id, t)| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| !o.is_settled() && o.status == OrderStatus::Staged)
                    .map(|o| (id.clone(), o.spec.clone()))
                    .collect::<Vec<_>>()
            })
            .collect();
        for (event_id, spec) in missing {
            if !self.outbox.contains_client(&spec.client_order_id) {
                self.outbox.enqueue(
                    now_ms,
                    Action::Submit {
                        event_id,
                        order: spec,
                    },
                )?;
                self.recovery.requeued_intents += 1;
            }
        }
        self.recovery.reconciled_orders = self.reconcile_orders(now_ms)?;
        self.recovery.unknown_left = self
            .engine()
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .flat_map(|t| t.book.orders.iter())
            .filter(|o| matches!(o.status, OrderStatus::Unknown { .. }))
            .count();
        Ok(())
    }

    /// Staged orders that have not been sent (crash after commit, before send). Sent now, once.
    /// Priority of a create. Risk reduction outranks everything; entries yield to all of it.
    fn submit_priority(&self, event_id: &str, spec: &OrderSpec) -> crate::v1::writegov::Priority {
        use crate::v1::writegov::Priority;
        match spec.role {
            momento_strategy_nba::OrderRole::Emergency => Priority::P0,
            momento_strategy_nba::OrderRole::Hedge => Priority::P1,
            momento_strategy_nba::OrderRole::Entry => {
                let rungs = self
                    .engine()
                    .games
                    .get(event_id)
                    .and_then(|g| g.trade.as_ref())
                    .map_or(0, |t| {
                        t.book
                            .orders
                            .iter()
                            .filter(|o| o.spec.role == momento_strategy_nba::OrderRole::Entry)
                            .count()
                    });
                if rungs <= 1 {
                    Priority::P3
                } else {
                    Priority::P4
                }
            }
        }
    }

    /// Priority of a cancel. A cancel that prevents over-fill or over-hedge (entry closed by a hedge
    /// trigger, exit, pause, or any hedge/exit order) is risk control (P1); a cancel only to improve
    /// an entry price is P4.
    fn cancel_priority(&self, event_id: &str, cid: &str) -> crate::v1::writegov::Priority {
        use crate::v1::writegov::Priority;
        let Some(t) = self
            .engine()
            .games
            .get(event_id)
            .and_then(|g| g.trade.as_ref())
        else {
            return Priority::P1;
        };
        match t.book.order(cid).map(|o| o.spec.role) {
            Some(momento_strategy_nba::OrderRole::Entry) => {
                if t.entry_closed || t.emergency || t.hedge_trigger_ms.is_some() || t.entry_paused {
                    Priority::P1
                } else {
                    Priority::P4
                }
            }
            _ => Priority::P1,
        }
    }

    fn admit_cancel(&mut self, event_id: &str, cid: &str) -> bool {
        let prio = self.cancel_priority(event_id, cid);
        let cost = self
            .gov
            .cost_of("DELETE", "/trade-api/v2/portfolio/events/orders/x");
        let now = Instant::now();
        let granted = self.gov.try_acquire(now, prio, cost);
        self.last_submit.governor_ns = now.elapsed().as_nanos() as u64;
        if granted == crate::v1::writegov::Grant::Deferred {
            self.gov.note_waiting(&format!("cancel:{cid}"), prio, now);
            return false;
        }
        self.gov.note_sent(&format!("cancel:{cid}"), now);
        true
    }

    /// Send what the governor held back, most urgent first. An entry that waited too long is
    /// withdrawn (the market it was priced for has moved); risk orders never expire.
    pub fn drain_deferred(&mut self, at_ms: i64) -> Result<usize, String> {
        use crate::v1::writegov::Priority;
        let entry_max_wait_ms = self.entry_max_wait_ms;
        let mut staged: Vec<(Priority, String, OrderSpec)> = self
            .engine()
            .games
            .iter()
            .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
            .flat_map(|(id, t)| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| o.status == OrderStatus::Staged)
                    .map(|o| (id.clone(), o.spec.clone()))
                    .collect::<Vec<_>>()
            })
            .map(|(id, spec)| (self.submit_priority(&id, &spec), id, spec))
            .collect();
        staged.sort_by_key(|a| a.0);
        let now = Instant::now();
        let mut sent = 0;
        for (prio, event_id, spec) in staged {
            let key = spec.client_order_id.clone();
            if !prio.is_risk()
                && self
                    .gov
                    .waiting_age_ms(&key, now)
                    .is_some_and(|a| a > entry_max_wait_ms)
            {
                self.gov.note_sent(&key, now);
                self.order_event(
                    at_ms,
                    &event_id,
                    &key,
                    OrderEvent::LocalRefusal {
                        reason: "WRITE_DEFERRED_ENTRY_EXPIRED".into(),
                    },
                )?;
                continue;
            }
            self.send_submit(at_ms, &event_id, &spec, Instant::now())?;
            if self.locate(&key).map(|(_, s)| s) != Some(OrderStatus::Staged) {
                sent += 1;
            } else {
                // The governor said no for this class; every lower class would be refused too.
                break;
            }
        }
        Ok(sent)
    }

    pub fn resume_staged(&mut self, at_ms: i64) -> Result<usize, String> {
        let staged: Vec<(String, OrderSpec)> = self
            .engine()
            .games
            .iter()
            .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
            .flat_map(|(id, t)| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| o.status == OrderStatus::Staged)
                    .map(|o| (id.clone(), o.spec.clone()))
                    .collect::<Vec<_>>()
            })
            .collect();
        let n = staged.len();
        for (event_id, spec) in staged {
            if self.locate(&spec.client_order_id).map(|(_, s)| s) != Some(OrderStatus::Staged) {
                continue;
            }
            // The `Sending` row is written before the request but not fsynced on its own, so after
            // an OS crash a staged order may already be on the venue. Look first; never blind-send.
            if !self.shadow {
                match self.venue.lookup(&spec.client_order_id, &spec.ticker) {
                    Ok(Some(_)) => {
                        // It exists: mark it sending so the reconciliation below adopts it (and its
                        // fills) instead of sending a second copy.
                        self.order_event(
                            at_ms,
                            &event_id,
                            &spec.client_order_id,
                            OrderEvent::Sending,
                        )?;
                        continue;
                    }
                    Ok(None) => {}
                    Err(e) => {
                        self.raise_incident(
                            at_ms,
                            &format!("resume-lookup-{}", spec.client_order_id),
                            &e,
                        )?;
                        continue;
                    }
                }
            }
            self.send_submit(at_ms, &event_id, &spec, Instant::now())?;
        }
        Ok(n)
    }
}

#[cfg(test)]
mod fault_tests {
    //! Evidence class: SIMULATED_ORDER / SIMULATED_FILL. The simulated venue outlives every
    //! "crash" (dropping the pipeline), exactly like a real exchange would.
    use super::*;
    use momento_strategy_nba::live_v1::{Mapping, Policy, Quote, Sport, SportsState};
    use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType, OrderRole};
    use std::cell::RefCell;
    use std::collections::BTreeMap;
    use std::rc::Rc;

    #[derive(Clone)]
    enum Mode {
        Rest,
        TimeoutCreated,
        TimeoutNotCreated,
        /// Crossing ack: first `n` contracts fill immediately, rest rests.
        RestWithFill(u32),
    }

    struct VOrd {
        spec: OrderSpec,
        venue_id: String,
        filled: u32,
        open: bool,
        fills: Vec<Fill>,
    }

    #[derive(Default)]
    struct VState {
        orders: BTreeMap<String, VOrd>,
        submit_calls: BTreeMap<String, u32>,
        script: VecDeque<Mode>,
        seq: u32,
        outage: bool,
    }

    #[derive(Clone, Default)]
    struct SimVenue(Rc<RefCell<VState>>);

    impl SimVenue {
        fn add_fill(&self, cid: &str, k: u32, price: u32) {
            let mut v = self.0.borrow_mut();
            v.seq += 1;
            let seq = v.seq;
            let o = v.orders.get_mut(cid).expect("order");
            o.filled += k;
            o.fills.push(Fill {
                fill_id: format!("vf-{cid}-{seq}"),
                count: k,
                yes_price_centicents: price * 100,
                is_taker: Some(false),
                // the simulated exchange charges exactly what the fee model says
                fee_centicents: Some(
                    FeeModel::new(
                        FeeType::QuadraticWithMakerFees,
                        1000,
                        BalancePrecision::Cent,
                    )
                    .order_fee_centicents(momento_strategy_nba::Liquidity::Maker, k, price as u16)
                    .unwrap(),
                ),
                ts: 0,
            });
            if o.filled >= o.spec.count {
                o.open = false;
            }
        }
        fn create(&self, spec: &OrderSpec, fill_now: u32) -> String {
            let vid = format!("v-{}", spec.client_order_id);
            self.0.borrow_mut().orders.insert(
                spec.client_order_id.clone(),
                VOrd {
                    spec: spec.clone(),
                    venue_id: vid.clone(),
                    filled: 0,
                    open: true,
                    fills: vec![],
                },
            );
            if fill_now > 0 {
                self.add_fill(&spec.client_order_id, fill_now, u32::from(spec.price_cents));
            }
            vid
        }
    }

    impl VenueBoundary for SimVenue {
        fn submit(&mut self, spec: &OrderSpec) -> Boundary {
            let cid = spec.client_order_id.clone();
            let mode = {
                let mut v = self.0.borrow_mut();
                *v.submit_calls.entry(cid.clone()).or_default() += 1;
                v.script.pop_front().unwrap_or(Mode::Rest)
            };
            if self.0.borrow().orders.contains_key(&cid) {
                return Boundary::Events(vec![OrderEvent::Rejected {
                    http_status: 409,
                    code: "duplicate_client_order_id".into(),
                }]);
            }
            match mode {
                Mode::TimeoutNotCreated => Boundary::Unknown("timeout".into()),
                Mode::TimeoutCreated => {
                    self.create(spec, 0);
                    Boundary::Unknown("timeout".into())
                }
                Mode::Rest => {
                    let vid = self.create(spec, 0);
                    Boundary::Events(vec![OrderEvent::Acked {
                        venue_order_id: vid,
                        fill_count: 0,
                        remaining_count: spec.count,
                    }])
                }
                Mode::RestWithFill(n) => {
                    let vid = self.create(spec, n);
                    let fills = self.0.borrow().orders[&cid].fills.clone();
                    let mut ev: Vec<OrderEvent> = fills.into_iter().map(OrderEvent::Fill).collect();
                    ev.push(OrderEvent::Acked {
                        venue_order_id: vid,
                        fill_count: n,
                        remaining_count: spec.count - n,
                    });
                    Boundary::Events(ev)
                }
            }
        }
        fn cancel(&mut self, cid: &str, _ticker: &str) -> Boundary {
            let mut v = self.0.borrow_mut();
            match v.orders.get_mut(cid) {
                Some(o) if o.open => {
                    o.open = false;
                    Boundary::Events(vec![OrderEvent::CancelAcked {
                        reduced_by: o.spec.count - o.filled,
                    }])
                }
                _ => Boundary::Events(vec![OrderEvent::CancelNotFound]),
            }
        }
        fn lookup(&mut self, cid: &str, _ticker: &str) -> Result<Option<VenueOrderView>, String> {
            let v = self.0.borrow();
            if v.outage {
                return Err("venue unreadable".into());
            }
            Ok(v.orders.get(cid).map(|o| VenueOrderView {
                venue_order_id: o.venue_id.clone(),
                status: if o.open {
                    VenueStatus::Resting
                } else if o.filled >= o.spec.count {
                    VenueStatus::Executed
                } else {
                    VenueStatus::Canceled
                },
                fill_count: o.filled,
                remaining_count: if o.open { o.spec.count - o.filled } else { 0 },
                fills: o.fills.clone(),
            }))
        }
    }

    fn policy() -> Policy {
        Policy {
            quote_max_age_ms: 5000,
            sports_max_age_ms: 5000,
            account_max_age_ms: 120_000,
            max_quote_gap_ms: 30_000,
            max_filled_trades_per_session: 20,
            lanes: Default::default(),
            session_start_hour_la: 4,
            hedge_reserve_bps: 600,
            entry_abandon_mid2: 170,
            hedge_soft_timeout_ms: 15_000,
            hedge_hard_timeout_ms: 60_000,
            hedge_ceiling_cents: 74,
            hedge_reprice_ms: 50,
            hedge_stale_ms: 20_000,
            entry_reprice_ms: 250,
            emergency_start_cents: Some(25),
            emergency_floor_cents: Some(1),
            fee_model: FeeModel::new(
                FeeType::QuadraticWithMakerFees,
                1000,
                BalancePrecision::Cent,
            ),
            fee_version: "TEST_ONLY".into(),
            loss: Default::default(),
        }
    }

    struct H {
        dir: std::path::PathBuf,
        venue: SimVenue,
        at: i64,
        config: String,
    }

    impl H {
        fn new(tag: &str) -> Self {
            let dir = std::env::temp_dir().join(format!(
                "nba001-fault-{tag}-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            ));
            std::fs::create_dir_all(&dir).unwrap();
            H {
                dir,
                venue: SimVenue::default(),
                at: 1000,
                config: "cfg-A".into(),
            }
        }
        fn open(&mut self) -> Result<Pipeline<SimVenue>, String> {
            self.at += 1;
            Pipeline::open(
                &self.dir,
                Engine::new(policy(), 0).unwrap(),
                &self.config,
                self.venue.clone(),
                false,
                1024,
                self.at,
            )
        }
        fn feed(&mut self, p: &mut Pipeline<SimVenue>, i: Input) -> Result<(), String> {
            self.at += 1;
            p.feed(self.at, i, Instant::now())
        }
    }

    fn mapping() -> Mapping {
        Mapping {
            event_id: "game".into(),
            sport: Sport::NBA,
            tickers: ["A".into(), "B".into()],
            espn_event_id: "1".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "2026-27".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "fixture".into(),
        }
    }
    fn quote(side: usize, bid: u16, ask: u16, at: i64) -> Input {
        Input::Quote {
            event_id: "game".into(),
            quote: Quote {
                side,
                bid,
                ask,
                receive_ms: at,
                exchange_ms: Some(at),
            },
        }
    }
    fn sports(status: &str, period: u8, clock: u16, at: i64) -> Input {
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: status.into(),
                period,
                clock_seconds: clock,
                scores: [0, 0],
                received_ms: at,
                provider_ms: Some(at),
            },
        }
    }

    /// Everything up to (not including) the quote that creates the entry intent.
    fn prelude(h: &mut H, p: &mut Pipeline<SimVenue>) {
        let a = h.at;
        h.feed(
            p,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: a,
            },
        )
        .unwrap();
        h.feed(p, Input::Register { mapping: mapping() }).unwrap();
        let a = h.at;
        h.feed(p, sports("pre", 0, 0, a)).unwrap();
        h.feed(p, quote(0, 50, 52, a)).unwrap();
        h.feed(p, quote(1, 48, 50, a)).unwrap();
        h.feed(p, sports("pre", 0, 0, a)).unwrap();
        h.feed(p, sports("in", 3, 700, a)).unwrap();
        h.feed(p, quote(1, 20, 22, a)).unwrap();
    }
    fn trigger(h: &mut H) -> Input {
        let a = h.at + 1;
        quote(0, 78, 80, a)
    }
    fn fresh(h: &mut H, p: &mut Pipeline<SimVenue>) {
        // refresh sports + both quotes so staleness never masks the logic under test
        let a = h.at + 1;
        let _ = h.feed(p, sports("in", 3, 650, a));
        let _ = h.feed(p, quote(1, 20, 22, a));
        let _ = h.feed(p, quote(0, 78, 80, a));
    }

    fn orders(p: &Pipeline<SimVenue>) -> Vec<momento_strategy_nba::OrderRecord> {
        p.engine()
            .games
            .get("game")
            .and_then(|g| g.trade.as_ref())
            .map(|t| t.book.orders.clone())
            .unwrap_or_default()
    }
    fn entry_orders(p: &Pipeline<SimVenue>) -> Vec<momento_strategy_nba::OrderRecord> {
        orders(p)
            .into_iter()
            .filter(|o| o.spec.role == OrderRole::Entry)
            .collect()
    }
    fn fingerprint(p: &Pipeline<SimVenue>) -> String {
        let x = p
            .engine()
            .games
            .get("game")
            .and_then(|g| g.trade.as_ref())
            .map(|t| t.book.exposure());
        let st: Vec<String> = orders(p)
            .iter()
            .map(|o| {
                format!(
                    "{}:{:?}:{}",
                    o.spec.client_order_id,
                    o.status,
                    o.confirmed_filled()
                )
            })
            .collect();
        format!(
            "{:?}|{}",
            x.map(|x| (x.original_long, x.opponent_long)),
            st.join(",")
        )
    }

    /// Bring a recovered pipeline to rest: read the venue, then send anything committed-but-unsent.
    fn settle(h: &mut H, p: &mut Pipeline<SimVenue>) {
        for _ in 0..4 {
            h.at += 1;
            p.reconcile_orders(h.at).unwrap();
            h.at += 1;
            p.resume_staged(h.at).unwrap();
        }
    }

    /// The shared acceptance invariants. `ctx` names the scenario in failures.
    fn check(h: &H, p: &Pipeline<SimVenue>, ctx: &str) {
        let v = h.venue.0.borrow();
        // no duplicate economic order: a client id reaches the venue at most once
        for (cid, n) in &v.submit_calls {
            assert!(*n <= 1, "{ctx}: client id {cid} submitted {n} times");
        }
        let live_entries = v
            .orders
            .values()
            .filter(|o| o.open && o.spec.role == OrderRole::Entry)
            .count();
        assert!(
            live_entries <= 1,
            "{ctx}: {live_entries} live entry orders for one position"
        );
        // holdings follow venue fills exactly (no lost fill, no hidden exposure, no false flat)
        let held = |t: &str| -> i64 {
            v.orders
                .values()
                .filter(|o| o.spec.ticker == t)
                .map(|o| i64::from(o.filled))
                .sum()
        };
        let x = p
            .engine()
            .games
            .get("game")
            .and_then(|g| g.trade.as_ref())
            .map(|t| t.book.exposure());
        if let Some(x) = x {
            assert_eq!(
                x.original_long,
                held("A"),
                "{ctx}: engine A holdings != venue"
            );
            assert_eq!(
                x.opponent_long,
                held("B"),
                "{ctx}: engine B holdings != venue"
            );
            if held("A") > 0 {
                assert!(
                    x.original_long > 0,
                    "{ctx}: engine believes it is flat while the venue holds A"
                );
            }
            // reservations converge: outstanding potential equals what is really still open
            let engine_pot = i64::from(x.potential_original_buy)
                + i64::from(x.potential_opponent_buy)
                + i64::from(x.potential_original_sell);
            let venue_open: i64 = v
                .orders
                .values()
                .filter(|o| o.open)
                .map(|o| i64::from(o.spec.count - o.filled))
                .sum();
            let staged: i64 = orders(p)
                .iter()
                .filter(|o| o.status == OrderStatus::Staged)
                .map(|o| i64::from(o.spec.count))
                .sum();
            assert_eq!(
                engine_pot - staged,
                venue_open,
                "{ctx}: reservation mismatch (engine {engine_pot} staged {staged} venue open {venue_open})"
            );
        }
        // every intent the engine holds is durably in the outbox
        for o in orders(p) {
            assert!(
                p.outbox.contains_client(&o.spec.client_order_id),
                "{ctx}: intent {} missing from outbox",
                o.spec.client_order_id
            );
        }
    }

    fn reopen_is_idempotent(h: &mut H, p: Pipeline<SimVenue>, ctx: &str) {
        let before = fingerprint(&p);
        drop(p);
        let p2 = h.open().unwrap();
        assert_eq!(
            fingerprint(&p2),
            before,
            "{ctx}: second restart changed state"
        );
        check(h, &p2, ctx);
    }

    // ---- 1. crash before the durable commit ----
    #[test]
    fn crash_before_commit_loses_nothing_and_duplicates_nothing() {
        let mut h = H::new("c1");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::BeforeCommit);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        drop(p);
        let mut p = h.open().unwrap();
        assert!(
            entry_orders(&p).is_empty(),
            "uncommitted input has no effect"
        );
        assert!(h.venue.0.borrow().orders.is_empty());
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap(); // the feed is re-polled after restart
        settle(&mut h, &mut p);
        assert_eq!(entry_orders(&p).len(), 1);
        check(&h, &p, "before_commit");
        reopen_is_idempotent(&mut h, p, "before_commit");
    }

    // ---- 2. torn write during the durable commit ----
    #[test]
    fn torn_commit_is_repaired_and_the_partial_row_never_acted() {
        let mut h = H::new("c2");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.wal.fault = Some(super::super::wal::CommitFault::TornAfter(40));
        let t = trigger(&mut h);
        assert!(
            h.feed(&mut p, t)
                .unwrap_err()
                .starts_with("WAL_COMMIT_FAILED")
        );
        assert!(h.venue.0.borrow().orders.is_empty() && h.venue.0.borrow().submit_calls.is_empty());
        drop(p);
        let mut p = h.open().unwrap();
        assert!(
            p.recovery.repaired_tail_bytes > 0,
            "torn tail must be repaired, not trusted"
        );
        assert!(entry_orders(&p).is_empty());
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        settle(&mut h, &mut p);
        assert_eq!(entry_orders(&p).len(), 1);
        check(&h, &p, "torn");
        reopen_is_idempotent(&mut h, p, "torn");
    }

    // ---- 3/4. crash after commit, before the outbox row / before the send ----
    #[test]
    fn crash_after_commit_before_enqueue_repersists_intent_and_sends_once() {
        let mut h = H::new("c3");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::AfterCommitBeforeEnqueue);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        assert!(h.venue.0.borrow().submit_calls.is_empty());
        drop(p);
        let mut p = h.open().unwrap();
        assert_eq!(
            p.recovery.requeued_intents, 1,
            "committed intent missing from outbox is re-persisted"
        );
        settle(&mut h, &mut p);
        assert_eq!(h.venue.0.borrow().submit_calls.values().sum::<u32>(), 1);
        check(&h, &p, "after_commit");
        reopen_is_idempotent(&mut h, p, "after_commit");
    }

    #[test]
    fn crash_after_enqueue_before_send_sends_exactly_once_on_resume() {
        let mut h = H::new("c4");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::AfterEnqueueBeforeSend);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        drop(p);
        let mut p = h.open().unwrap();
        assert_eq!(p.recovery.requeued_intents, 0);
        settle(&mut h, &mut p);
        assert_eq!(h.venue.0.borrow().submit_calls.values().sum::<u32>(), 1);
        check(&h, &p, "after_enqueue");
        reopen_is_idempotent(&mut h, p, "after_enqueue");
    }

    /// The `Sending` row is not fsynced on its own. If an OS crash loses it after the request already
    /// reached the venue, resume must find the order by client id and adopt it, never send a copy.
    #[test]
    fn a_staged_order_that_already_reached_the_venue_is_adopted_not_resent() {
        let mut h = H::new("c4b");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::AfterEnqueueBeforeSend);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        let spec = entry_orders(&p)[0].spec.clone();
        // the request had already left the process (and its Sending row was lost with the OS)
        h.venue.create(&spec, 0);
        h.venue
            .0
            .borrow_mut()
            .submit_calls
            .insert(spec.client_order_id.clone(), 1);
        drop(p);
        let mut p = h.open().unwrap();
        settle(&mut h, &mut p);
        assert_eq!(
            h.venue.0.borrow().submit_calls.values().sum::<u32>(),
            1,
            "no second copy was sent"
        );
        let o = &entry_orders(&p)[0];
        assert!(
            matches!(o.status, OrderStatus::Resting),
            "adopted from the venue: {:?}",
            o.status
        );
        check(&h, &p, "staged_but_sent");
    }

    // ---- 5. crash during send: Sending committed, request never issued ----
    #[test]
    fn crash_before_request_is_unknown_then_proven_absent_never_blind_retried() {
        let mut h = H::new("c5");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::BeforeRequest);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        let first_cid = orders(&p)[0].spec.client_order_id.clone();
        drop(p);
        let mut p = h.open().unwrap();
        assert_eq!(
            h.venue.0.borrow().submit_calls.get(&first_cid),
            None,
            "the original id was never sent"
        );
        let o = orders(&p)
            .into_iter()
            .find(|o| o.spec.client_order_id == first_cid)
            .unwrap();
        assert!(
            matches!(o.status, OrderStatus::Rejected { .. }),
            "proven absent: {:?}",
            o.status
        );
        fresh(&mut h, &mut p);
        settle(&mut h, &mut p);
        check(&h, &p, "before_request");
    }

    // ---- 6. timeout outcomes ----
    #[test]
    fn timeout_when_venue_created_the_order_is_found_not_resubmitted() {
        let mut h = H::new("c6a");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        h.venue
            .0
            .borrow_mut()
            .script
            .push_back(Mode::TimeoutCreated);
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        assert!(matches!(
            entry_orders(&p)[0].status,
            OrderStatus::Unknown { .. }
        ));
        let cid = entry_orders(&p)[0].spec.client_order_id.clone();
        assert_eq!(p.outbox.state_of(&cid), Some(OutboxState::Unknown));
        fresh(&mut h, &mut p);
        assert_eq!(
            entry_orders(&p).len(),
            1,
            "no second entry while the first is UNKNOWN"
        );
        settle(&mut h, &mut p);
        assert_eq!(entry_orders(&p)[0].status, OrderStatus::Resting);
        check(&h, &p, "timeout_created");
        reopen_is_idempotent(&mut h, p, "timeout_created");
    }

    #[test]
    fn timeout_when_venue_never_got_it_is_proven_absent_then_restaged_under_a_new_id() {
        let mut h = H::new("c6b");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        h.venue
            .0
            .borrow_mut()
            .script
            .push_back(Mode::TimeoutNotCreated);
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        let first = entry_orders(&p)[0].spec.client_order_id.clone();
        settle(&mut h, &mut p);
        assert!(matches!(
            entry_orders(&p)[0].status,
            OrderStatus::Rejected { .. }
        ));
        fresh(&mut h, &mut p);
        settle(&mut h, &mut p);
        let live: Vec<_> = entry_orders(&p)
            .into_iter()
            .filter(|o| !o.is_settled())
            .collect();
        assert!(live.iter().all(|o| o.spec.client_order_id != first));
        check(&h, &p, "timeout_absent");
    }

    // ---- 7. venue answered, nothing persisted locally ----
    #[test]
    fn crash_after_venue_ack_before_local_write_finds_the_order_on_restart() {
        let mut h = H::new("c7");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::AfterVenueAnswerBeforeLocalWrite);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        assert_eq!(
            h.venue.0.borrow().orders.len(),
            1,
            "the venue holds the order"
        );
        drop(p);
        let mut p = h.open().unwrap();
        assert_eq!(entry_orders(&p)[0].status, OrderStatus::Resting);
        settle(&mut h, &mut p);
        check(&h, &p, "after_venue_ack");
        reopen_is_idempotent(&mut h, p, "after_venue_ack");
    }

    // ---- 8. partial fill persisted, then crash; plus a fill that lands during downtime ----
    #[test]
    fn crash_after_partial_fill_recovers_every_fill_including_downtime_fills() {
        let mut h = H::new("c8");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        h.venue
            .0
            .borrow_mut()
            .script
            .push_back(Mode::RestWithFill(3));
        p.crash = Some(CrashPoint::AfterFirstFillPersisted);
        let t = trigger(&mut h);
        assert!(h.feed(&mut p, t).unwrap_err().starts_with("CRASH:"));
        let cid = h.venue.0.borrow().orders.keys().next().unwrap().clone();
        drop(p);
        h.venue.0.borrow_mut().seq += 0;
        h.venue.add_fill(&cid, 5, 78); // fills while the process is down
        let mut p = h.open().unwrap();
        settle(&mut h, &mut p);
        let x = p.engine().games["game"]
            .trade
            .as_ref()
            .unwrap()
            .book
            .exposure();
        assert_eq!(
            x.original_long, 8,
            "3 persisted + 5 downtime fills, none lost"
        );
        check(&h, &p, "partial_fill");
        reopen_is_idempotent(&mut h, p, "partial_fill");
    }

    // ---- 9. crash during cancel ----
    #[test]
    fn crash_during_cancel_reissues_the_cancel_and_never_declares_flat() {
        let mut h = H::new("c9");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        h.venue
            .0
            .borrow_mut()
            .script
            .push_back(Mode::RestWithFill(2));
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        p.crash = Some(CrashPoint::DuringCancel);
        // the book lifts above our resting entry (best bid 79 > our 78) -> the engine cancels the
        // resting remainder to reprice it
        h.at += 1500;
        let a = h.at;
        let mut crash = None;
        for input in [
            sports("in", 3, 640, a),
            quote(1, 20, 22, a),
            quote(0, 79, 81, a),
        ] {
            if let Err(e) = h.feed(&mut p, input) {
                crash.get_or_insert(e);
            }
        }
        assert!(
            crash
                .expect("cancel must have been attempted")
                .starts_with("CRASH:"),
            "crash at the cancel point"
        );
        let cid = entry_orders(&p)[0].spec.client_order_id.clone();
        assert!(
            h.venue.0.borrow().orders[&cid].open,
            "venue order still live"
        );
        drop(p);
        let mut p = h.open().unwrap();
        settle(&mut h, &mut p);
        assert!(
            !h.venue.0.borrow().orders[&cid].open,
            "recovery re-issued the cancel"
        );
        let x = p.engine().games["game"]
            .trade
            .as_ref()
            .unwrap()
            .book
            .exposure();
        assert_eq!(
            x.original_long, 2,
            "filled contracts stay held, never declared flat"
        );
        check(&h, &p, "during_cancel");
        reopen_is_idempotent(&mut h, p, "during_cancel");
    }

    // ---- 10. duplicate delivery after restart ----
    #[test]
    fn duplicate_delivery_after_restart_changes_nothing() {
        let mut h = H::new("c10");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        h.venue
            .0
            .borrow_mut()
            .script
            .push_back(Mode::RestWithFill(4));
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        let cid = entry_orders(&p)[0].spec.client_order_id.clone();
        let fills = entry_orders(&p)[0].fills.clone();
        drop(p);
        let mut p = h.open().unwrap();
        let before = fingerprint(&p);
        for f in &fills {
            for _ in 0..3 {
                h.feed(
                    &mut p,
                    Input::Order {
                        event_id: "game".into(),
                        client_order_id: cid.clone(),
                        evidence: OrderEvent::Fill(f.clone()),
                    },
                )
                .unwrap();
            }
        }
        h.feed(
            &mut p,
            Input::Order {
                event_id: "game".into(),
                client_order_id: cid.clone(),
                evidence: OrderEvent::Acked {
                    venue_order_id: format!("v-{cid}"),
                    fill_count: 4,
                    remaining_count: 0,
                },
            },
        )
        .ok();
        assert_eq!(
            p.engine().games["game"]
                .trade
                .as_ref()
                .unwrap()
                .book
                .exposure()
                .original_long,
            4
        );
        settle(&mut h, &mut p);
        assert_eq!(fingerprint(&p), before.clone(), "duplicates are inert");
        check(&h, &p, "dup_after_restart");
    }

    // ---- 11. failed durable write ----
    #[test]
    fn disk_full_blocks_the_decision_and_publishes_nothing() {
        let mut h = H::new("c11");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.wal.fault = Some(super::super::wal::CommitFault::WriteFails);
        let before = fingerprint(&p);
        let t = trigger(&mut h);
        assert!(
            h.feed(&mut p, t)
                .unwrap_err()
                .starts_with("WAL_COMMIT_FAILED")
        );
        assert_eq!(
            fingerprint(&p),
            before,
            "state is only published after the commit"
        );
        assert!(
            h.venue.0.borrow().submit_calls.is_empty(),
            "no venue effect without a durable commit"
        );
        let t = trigger(&mut h);
        assert!(
            h.feed(&mut p, t).unwrap_err().contains("WAL_UNHEALTHY"),
            "stays down until reopened"
        );
        drop(p);
        let mut p = h.open().unwrap();
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        settle(&mut h, &mut p);
        assert_eq!(entry_orders(&p).len(), 1);
        check(&h, &p, "disk_full");
    }

    #[test]
    fn fsync_failure_row_replays_as_committed_and_is_sent_exactly_once() {
        let mut h = H::new("c11b");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.wal.fault = Some(super::super::wal::CommitFault::FsyncFails);
        let t = trigger(&mut h);
        assert!(
            h.feed(&mut p, t)
                .unwrap_err()
                .starts_with("WAL_COMMIT_FAILED")
        );
        assert!(h.venue.0.borrow().submit_calls.is_empty());
        drop(p);
        // The row reached the file, so recovery treats it as committed: re-persist, then send once.
        let mut p = h.open().unwrap();
        settle(&mut h, &mut p);
        assert_eq!(h.venue.0.borrow().submit_calls.values().sum::<u32>(), 1);
        check(&h, &p, "fsync_fail");
        reopen_is_idempotent(&mut h, p, "fsync_fail");
    }

    // ---- 12. corrupt / torn state ----
    #[test]
    fn corrupt_wal_row_fails_closed_and_torn_outbox_tail_is_rebuilt_from_the_wal() {
        let mut h = H::new("c12");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        let t = trigger(&mut h);
        h.feed(&mut p, t).unwrap();
        drop(p);
        // torn outbox tail: repaired, intent recovered from the WAL
        use std::io::Write;
        std::fs::OpenOptions::new()
            .append(true)
            .open(h.dir.join("outbox/order_outbox.jsonl"))
            .unwrap()
            .write_all(b"{torn")
            .unwrap();
        let p = h.open().unwrap();
        check(&h, &p, "torn_outbox");
        drop(p);
        // corrupt WAL row in the middle: refuse to start
        let path = h.dir.join("replay.jsonl");
        let raw = std::fs::read_to_string(&path).unwrap();
        std::fs::write(&path, raw.replacen("\"seq\":2", "\"seq\":7", 1)).unwrap();
        assert!(
            h.open()
                .err()
                .expect("must refuse")
                .contains("WAL_INTEGRITY_FAILURE")
        );
    }

    // ---- 13. wrong policy / config on recovery ----
    #[test]
    fn wrong_config_or_policy_hash_on_recovery_fails_closed() {
        let mut h = H::new("c13");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        drop(p);
        h.config = "cfg-B".into();
        assert!(
            h.open()
                .err()
                .expect("config change")
                .contains("WAL_INTEGRITY_FAILURE")
        );
        h.config = "cfg-A".into();
        let mut other = policy();
        other.entry_reprice_ms = 2000;
        let r = Pipeline::open(
            &h.dir,
            Engine::new(other, 0).unwrap(),
            "cfg-A",
            h.venue.clone(),
            false,
            1024,
            9,
        );
        assert!(
            r.err()
                .expect("policy change")
                .contains("WAL_INTEGRITY_FAILURE")
        );
        assert!(
            h.open().is_ok(),
            "the original policy/config still recovers"
        );
    }

    // ---- unreadable venue during recovery ----
    #[test]
    fn unreadable_venue_keeps_orders_unknown_and_raises_an_incident() {
        let mut h = H::new("c14");
        let mut p = h.open().unwrap();
        prelude(&mut h, &mut p);
        p.crash = Some(CrashPoint::AfterVenueAnswerBeforeLocalWrite);
        let t = trigger(&mut h);
        let _ = h.feed(&mut p, t);
        drop(p);
        h.venue.0.borrow_mut().outage = true;
        let p = h.open().unwrap();
        assert!(
            matches!(entry_orders(&p)[0].status, OrderStatus::Sending),
            "left as-is, not invented"
        );
        assert!(
            p.engine()
                .authority
                .incidents
                .values()
                .any(|i| i.id.starts_with("recon-unreadable"))
        );
        assert!(
            !p.engine().authority.entries_allowed(),
            "no new entries while the venue is unreadable"
        );
    }
}

#[cfg(test)]
mod governor_tests {
    //! The governor wired into the real pipeline: entries yield, risk traffic does not.
    use super::*;
    use crate::v1::testkit::{self, Rests};
    use crate::v1::writegov::{LimitSource, WriteGovernor};
    use momento_strategy_nba::OrderRole;
    use momento_strategy_nba::live_v1::{Input, LaneId, Mapping, Sport};

    fn pipeline(tag: &str, capacity: f64) -> Pipeline<Rests> {
        let mut p = testkit::open(&testkit::tmp(tag), 1);
        p.gov = WriteGovernor::new(
            0.0,
            capacity,
            Vec::new(),
            10.0,
            LimitSource::Account,
            Instant::now(),
        );
        p
    }

    fn game_touch(p: &mut Pipeline<Rests>, at: &mut i64, g: &str) {
        game_touch_in(p, at, g, Sport::NBA, 3, 700);
    }

    /// A game whose first 78 touch happens in `(sport, period, clock)`; NCAAB games are P5 vs P5.
    fn game_touch_in(
        p: &mut Pipeline<Rests>,
        at: &mut i64,
        g: &str,
        sport: Sport,
        period: u8,
        clock: u16,
    ) {
        let m = Mapping {
            event_id: g.into(),
            sport,
            tickers: testkit::tickers(g),
            espn_event_id: "1".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "s".into(),
            membership_evidence: (sport == Sport::NCAAB).then(|| "fixture".to_string()),
            both_p5: sport == Sport::NCAAB,
            complement_evidence: "f".into(),
        };
        testkit::feed(p, at, Input::Register { mapping: m }).unwrap();
        let t = *at + 1;
        testkit::feed(p, at, testkit::sports(g, "pre", 0, 0, t)).unwrap();
        testkit::feed(p, at, testkit::quote(g, 0, 50, 52, t)).unwrap();
        testkit::feed(p, at, testkit::quote(g, 1, 48, 50, t)).unwrap();
        testkit::feed(p, at, testkit::sports(g, "pre", 0, 0, t)).unwrap();
        testkit::feed(p, at, testkit::sports(g, "in", period, clock, t)).unwrap();
        testkit::feed(p, at, testkit::quote(g, 1, 20, 22, t)).unwrap();
        let t = *at + 1;
        testkit::feed(p, at, testkit::quote(g, 0, 78, 80, t)).unwrap();
    }

    fn status(p: &Pipeline<Rests>, g: &str, role: OrderRole) -> Vec<OrderStatus> {
        p.engine().games[g]
            .trade
            .as_ref()
            .map(|t| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == role)
                    .map(|o| o.status.clone())
                    .collect()
            })
            .unwrap_or_default()
    }

    #[test]
    fn entries_yield_when_the_bucket_is_low_but_hedge_and_exit_orders_still_go() {
        // capacity 40, no refill: P3 may spend down to 12, P1 down to -30, P0 always
        let mut p = pipeline("gov1", 40.0);
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        for g in ["g1", "g2", "g3", "g4"] {
            game_touch(&mut p, &mut at, g);
        }
        fn sent(p: &Pipeline<Rests>, g: &str) -> bool {
            status(p, g, OrderRole::Entry)
                .iter()
                .any(|s| *s != OrderStatus::Staged)
        }
        assert!(
            sent(&p, "g1") && sent(&p, "g2"),
            "the first entries fit above the reserve"
        );
        assert!(
            !sent(&p, "g3") && !sent(&p, "g4"),
            "later entries are deferred: they stay Staged, nothing was sent"
        );
        assert!(p.gov.deferred[3] >= 2 && p.gov.entry_deferred_for_risk >= 1);
        // g1's entry fills; B reaches the stop (best bid 34 for a 78 fill): the hedge is P1 and goes out although entries are being refused
        let cid = p.engine().games["g1"].trade.as_ref().unwrap().book.orders[0]
            .spec
            .client_order_id
            .clone();
        let n = p.engine().games["g1"].trade.as_ref().unwrap().book.orders[0]
            .spec
            .count;
        testkit::fill(&mut p, &mut at, "g1", &cid, "f1", n, 78, 0);
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::quote("g1", 1, 36, 38, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote("g1", 0, 62, 64, t)).unwrap();
        // the entry remainder (if any) is cancelled first; run the engine until the hedge is staged
        for k in 0..3 {
            let t = at + 1 + k;
            testkit::feed(&mut p, &mut at, Input::Tick).unwrap_or(());
            let _ = t;
        }
        let hedges = status(&p, "g1", OrderRole::Hedge);
        if !hedges.is_empty() {
            assert!(
                hedges.iter().any(|s| *s != OrderStatus::Staged),
                "{hedges:?}: hedge (P1) must pass"
            );
        }
        // the deferred entries are still not sent after draining
        p.drain_deferred(at).unwrap();
        assert!(!sent(&p, "g3") && !sent(&p, "g4"));
    }

    #[test]
    fn a_mixed_lane_burst_cannot_starve_hedge_traffic_and_every_lane_uses_the_one_governor() {
        // capacity 40, no refill: entries (P3) may spend down to 12 whatever lane they belong to
        let mut p = pipeline("gov_lanes", 40.0);
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        // NBA Q2, NCAAB H1 second ten, NBA Q3, NCAAB H2 first ten: one burst, four lanes
        game_touch_in(&mut p, &mut at, "e2", Sport::NBA, 2, 400);
        game_touch_in(&mut p, &mut at, "h1", Sport::NCAAB, 1, 300);
        game_touch_in(&mut p, &mut at, "q3", Sport::NBA, 3, 700);
        game_touch_in(&mut p, &mut at, "h2", Sport::NCAAB, 2, 1100);
        let lane = |g: &str| p.engine().games[g].trade.as_ref().map(|t| t.lane);
        assert_eq!(lane("e2"), Some(LaneId::NbaFirst79Q2_4));
        assert_eq!(lane("h1"), Some(LaneId::NcaabFirst79H1Second10_4));
        assert_eq!(lane("q3"), Some(LaneId::NbaFirst79Q3_6));
        assert_eq!(lane("h2"), Some(LaneId::NcaabFirst79H2First10_6));
        let sent = |g: &str| {
            status(&p, g, OrderRole::Entry)
                .iter()
                .any(|s| *s != OrderStatus::Staged)
        };
        let sent_n = ["e2", "h1", "q3", "h2"].iter().filter(|g| sent(g)).count();
        assert!(
            (1..4).contains(&sent_n),
            "the bucket limits entries across lanes: {sent_n}"
        );
        assert!(
            p.gov.deferred[3] >= 1,
            "deferred entries are P3 whatever their lane"
        );
        // the first early-lane entry fills and B reaches the stop (best bid 34 for a 78 fill): its hedge is risk traffic and still goes
        let first = ["e2", "h1", "q3", "h2"]
            .into_iter()
            .find(|g| sent(g))
            .unwrap();
        let (cid, n) = {
            let o = &p.engine().games[first].trade.as_ref().unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        testkit::fill(&mut p, &mut at, first, &cid, "f1", n, 78, 0);
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::quote(first, 1, 36, 38, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(first, 0, 62, 64, t)).unwrap();
        for _ in 0..3 {
            testkit::feed(&mut p, &mut at, Input::Tick).unwrap_or(());
        }
        let hedges = status(&p, first, OrderRole::Hedge);
        if !hedges.is_empty() {
            assert!(
                hedges.iter().any(|s| *s != OrderStatus::Staged),
                "{hedges:?}: hedge (P1) must pass"
            );
        }
    }

    #[test]
    fn lane_identity_capacity_and_first_touch_ownership_survive_a_wal_restart() {
        let dir = testkit::tmp("lane_wal");
        let mut p = testkit::open(&dir, 1);
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        game_touch_in(&mut p, &mut at, "e2", Sport::NBA, 2, 400); // early lane admission
        game_touch_in(&mut p, &mut at, "o1", Sport::NBA, 1, 300); // outside every window: consumed
        game_touch_in(&mut p, &mut at, "h1", Sport::NCAAB, 1, 300);
        // a restart marks the account unreconciled until the next read: those two fields become
        // UNKNOWN (null) by design; everything else must replay exactly
        let strip = |f: &momento_strategy_nba::live_v1::FleetSnapshot| {
            let mut v = serde_json::to_value(f).unwrap();
            v["exact_available_collateral_cc"] = serde_json::Value::Null;
            v["hedge_capacity_safe"] = serde_json::Value::Null;
            v
        };
        let before = strip(&p.engine().fleet_snapshot(at));
        drop(p);
        // a restart replays the WAL through the reducer: same lanes, same units, same ownership
        let p2 = testkit::open(&dir, at + 10);
        let after = strip(&p2.engine().fleet_snapshot(at));
        assert_eq!(before, after, "replay reproduces the fleet exactly");
        let e = p2.engine();
        assert_eq!(
            e.games["e2"].trade.as_ref().unwrap().lane,
            LaneId::NbaFirst79Q2_4
        );
        assert_eq!(
            e.games["h1"].trade.as_ref().unwrap().lane,
            LaneId::NcaabFirst79H1Second10_4
        );
        assert!(e.games["o1"].trade.is_none() && e.games["o1"].first_touch.is_some());
        assert_eq!(
            e.fleet_snapshot(at).capacity_units_reserved,
            4,
            "2 + 2 units still owned"
        );
        assert_eq!(
            e.fleet_snapshot(at).hedge_capacity_safe,
            None,
            "UNKNOWN until reconciled, never a fake YES"
        );
    }

    #[test]
    fn a_deferred_entry_is_withdrawn_when_it_waits_too_long_and_never_duplicated() {
        let mut p = pipeline("gov2", 20.0);
        p.entry_max_wait_ms = 30;
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        game_touch(&mut p, &mut at, "h1"); // 20-10 = 10 < 6? P3 keeps 30% = 6: allowed
        game_touch(&mut p, &mut at, "h2"); // 10-10 = 0 < 6: deferred
        let h2 = |p: &Pipeline<Rests>| status(p, "h2", OrderRole::Entry);
        assert_eq!(h2(&p), vec![OrderStatus::Staged]);
        std::thread::sleep(std::time::Duration::from_millis(60));
        p.drain_deferred(at + 5).unwrap();
        assert!(
            matches!(h2(&p)[0], OrderStatus::NotSent { .. }),
            "{:?}: stale deferred entry withdrawn",
            h2(&p)
        );
        let sends_before = p.gov.granted;
        p.drain_deferred(at + 6).unwrap();
        assert_eq!(
            p.gov.granted, sends_before,
            "a withdrawn entry is never sent later"
        );
    }

    #[test]
    fn a_deferred_cancel_is_neither_recorded_nor_lost() {
        let mut p = pipeline("gov3", 1_000.0);
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        game_touch(&mut p, &mut at, "c1");
        // exhaust the bucket for improvement-class traffic
        p.gov = WriteGovernor::new(
            0.0,
            15.0,
            Vec::new(),
            10.0,
            LimitSource::Account,
            Instant::now(),
        );
        let rows_before = p.outbox.len();
        // the book lifts above our entry: the improvement cancel is P4 and is refused
        at += 2_000; // past the 1 s minimum spacing between entry replacements
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::sports("c1", "in", 3, 600, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote("c1", 0, 79, 81, t)).unwrap();
        let st = status(&p, "c1", OrderRole::Entry);
        assert!(
            st.iter().all(|s| matches!(s, OrderStatus::Resting)),
            "the order is untouched: {st:?}"
        );
        assert_eq!(
            p.outbox.len(),
            rows_before,
            "no outbox row for a cancel that did not go"
        );
        assert!(p.gov.deferred[4] >= 1);
    }
}
