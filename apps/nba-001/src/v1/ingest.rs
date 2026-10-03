//! Bounded, prioritized ingest. Risk-reducing traffic is never starved by new-entry or telemetry
//! traffic, and nothing that carries economic evidence is ever dropped.
//!
//! Priority (highest first):
//! 1. `Critical`  order/fill/cancel evidence, incidents — never dropped, never coalesced
//! 2. `Risk`      account reconciliation, completions, resizes
//! 3. `Exposed`   quotes/sports for games where a position or live order exists
//! 4. `Market`    quotes/sports for flat games, registrations, ticks (new-entry traffic)
//!
//! When the `Market`/`Exposed` classes overflow, an older quote for the same (game, side) is
//! replaced by the newer one. Skipping a quote could skip the first 78 touch, so every coalesce or
//! drop injects exactly one `Gap` (FIRST78 history becomes uncertain, which blocks new entries and
//! never creates one). Telemetry lives in a separate drop-oldest queue so a slow dashboard or
//! model can never delay the engine.

use std::collections::{HashSet, VecDeque};
use std::time::Instant;

use momento_strategy_nba::live_v1::Input;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Class {
    Critical = 0,
    Risk = 1,
    Exposed = 2,
    Market = 3,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Push {
    Accepted,
    /// An older quote for the same (game, side) was replaced; a Gap was injected.
    Coalesced,
    /// Dropped; a Gap was injected.
    Dropped,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Overflow {
    /// Critical evidence cannot be dropped. The caller must stop (fail closed), not discard it.
    CriticalCapacity(usize),
}

#[derive(Clone, Copy, Debug)]
pub struct Caps {
    pub critical: usize,
    pub risk: usize,
    pub exposed: usize,
    pub market: usize,
}

impl Default for Caps {
    fn default() -> Self {
        Caps {
            critical: 65_536,
            risk: 1_024,
            exposed: 4_096,
            market: 4_096,
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Stats {
    pub accepted: u64,
    pub coalesced: u64,
    pub dropped: u64,
    pub gaps_injected: u64,
    pub max_depth: usize,
}

pub struct IngestQueue {
    q: [VecDeque<(Input, Instant)>; 4],
    caps: Caps,
    exposed_games: HashSet<String>,
    gap_pending: bool,
    pub stats: Stats,
}

fn game_of(i: &Input) -> Option<&str> {
    match i {
        Input::Quote { event_id, .. }
        | Input::Depth { event_id, .. }
        | Input::MarketStatus { event_id, .. } => Some(event_id),
        Input::Sports { state } => Some(&state.event_id),
        _ => None,
    }
}

fn same_stream(a: &Input, b: &Input) -> bool {
    match (a, b) {
        (
            Input::Quote {
                event_id: ea,
                quote: qa,
            },
            Input::Quote {
                event_id: eb,
                quote: qb,
            },
        ) => ea == eb && qa.side == qb.side,
        (Input::Sports { state: a }, Input::Sports { state: b }) => a.event_id == b.event_id,
        (
            Input::Depth {
                event_id: ea,
                side: sa,
                ..
            },
            Input::Depth {
                event_id: eb,
                side: sb,
                ..
            },
        ) => ea == eb && sa == sb,
        (
            Input::MarketStatus {
                event_id: ea,
                side: sa,
                ..
            },
            Input::MarketStatus {
                event_id: eb,
                side: sb,
                ..
            },
        ) => ea == eb && sa == sb,
        _ => false,
    }
}

impl IngestQueue {
    pub fn new(caps: Caps) -> Self {
        Self {
            q: Default::default(),
            caps,
            exposed_games: HashSet::new(),
            gap_pending: false,
            stats: Stats::default(),
        }
    }

    /// Games with a position or live order. Their market data outranks flat-game data.
    pub fn set_exposed(&mut self, games: impl IntoIterator<Item = String>) {
        self.exposed_games = games.into_iter().collect();
    }

    pub fn classify(&self, i: &Input) -> Class {
        match i {
            Input::Order { .. } | Input::Incident { .. } | Input::ResolveIncident { .. } => {
                Class::Critical
            }
            Input::Account { .. } | Input::Resize { .. } | Input::Complete { .. } => Class::Risk,
            Input::Quote { .. }
            | Input::Sports { .. }
            | Input::Depth { .. }
            | Input::MarketStatus { .. }
                if game_of(i).is_some_and(|g| self.exposed_games.contains(g)) =>
            {
                Class::Exposed
            }
            _ => Class::Market,
        }
    }

    pub fn len(&self) -> usize {
        self.q.iter().map(VecDeque::len).sum()
    }

    pub fn depth(&self, c: Class) -> usize {
        self.q[c as usize].len()
    }

    fn cap(&self, c: Class) -> usize {
        match c {
            Class::Critical => self.caps.critical,
            Class::Risk => self.caps.risk,
            Class::Exposed => self.caps.exposed,
            Class::Market => self.caps.market,
        }
    }

    fn note_depth(&mut self) {
        self.stats.max_depth = self.stats.max_depth.max(self.len());
    }

    pub fn push(&mut self, input: Input, recv: Instant) -> Result<Push, Overflow> {
        let class = self.classify(&input);
        let cap = self.cap(class);
        let qi = class as usize;
        if self.q[qi].len() < cap {
            self.q[qi].push_back((input, recv));
            self.stats.accepted += 1;
            self.note_depth();
            return Ok(Push::Accepted);
        }
        match class {
            Class::Critical => Err(Overflow::CriticalCapacity(cap)),
            // Account/risk snapshots supersede each other; the newest wins. Nothing is skipped
            // that a later snapshot does not restate.
            Class::Risk => {
                if matches!(input, Input::Account { .. }) {
                    if let Some(pos) = self.q[qi]
                        .iter()
                        .position(|(i, _)| matches!(i, Input::Account { .. }))
                    {
                        self.q[qi].remove(pos);
                        self.q[qi].push_back((input, recv));
                        self.stats.coalesced += 1;
                        return Ok(Push::Coalesced);
                    }
                }
                // Completions and resizes carry economics: refuse rather than drop.
                Err(Overflow::CriticalCapacity(cap))
            }
            Class::Exposed | Class::Market => {
                if !self.gap_pending {
                    self.gap_pending = true;
                    self.stats.gaps_injected += 1;
                }
                if let Some(pos) = self.q[qi].iter().position(|(i, _)| same_stream(i, &input)) {
                    self.q[qi].remove(pos);
                    self.q[qi].push_back((input, recv));
                    self.stats.coalesced += 1;
                    Ok(Push::Coalesced)
                } else {
                    self.stats.dropped += 1;
                    Ok(Push::Dropped)
                }
            }
        }
    }

    /// Highest-priority input. A pending Gap is delivered ahead of Market/Exposed data so the
    /// engine learns history is uncertain before it sees any later quote.
    pub fn pop(&mut self) -> Option<(Input, Instant)> {
        for c in [Class::Critical, Class::Risk] {
            if let Some(x) = self.q[c as usize].pop_front() {
                return Some(x);
            }
        }
        if self.gap_pending {
            self.gap_pending = false;
            return Some((
                Input::Gap {
                    reason: "INGEST_COALESCE_OR_DROP".into(),
                },
                Instant::now(),
            ));
        }
        for c in [Class::Exposed, Class::Market] {
            if let Some(x) = self.q[c as usize].pop_front() {
                return Some(x);
            }
        }
        None
    }

    pub fn pressure(&self) -> bool {
        self.depth(Class::Market) * 10 >= self.caps.market * 9
            || self.depth(Class::Exposed) * 10 >= self.caps.exposed * 9
            || self.depth(Class::Critical) * 10 >= self.caps.critical * 9
    }
}

/// Dashboards, models and other observers. Drop-oldest, never blocks, never feeds the engine.
pub struct TelemetryQueue {
    q: VecDeque<serde_json::Value>,
    cap: usize,
    pub dropped: u64,
}

impl TelemetryQueue {
    pub fn new(cap: usize) -> Self {
        Self {
            q: VecDeque::new(),
            cap,
            dropped: 0,
        }
    }
    pub fn push(&mut self, v: serde_json::Value) {
        if self.q.len() >= self.cap {
            self.q.pop_front();
            self.dropped += 1;
        }
        self.q.push_back(v);
    }
    pub fn len(&self) -> usize {
        self.q.len()
    }
    pub fn drain_some(&mut self, n: usize) -> Vec<serde_json::Value> {
        (0..n).filter_map(|_| self.q.pop_front()).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::OrderEvent;
    use momento_strategy_nba::live_v1::{Quote, SportsState};

    fn quote(game: &str, side: usize, bid: u16) -> Input {
        Input::Quote {
            event_id: game.into(),
            quote: Quote {
                side,
                bid,
                ask: bid + 2,
                receive_ms: 0,
                exchange_ms: None,
            },
        }
    }
    fn sports(game: &str) -> Input {
        Input::Sports {
            state: SportsState {
                event_id: game.into(),
                status: "in".into(),
                period: 3,
                clock_seconds: 600,
                scores: [0, 0],
                received_ms: 0,
                provider_ms: None,
            },
        }
    }
    fn fill(i: u32) -> Input {
        Input::Order {
            event_id: "g".into(),
            client_order_id: format!("c{i}"),
            evidence: OrderEvent::CancelSent,
        }
    }
    fn small() -> Caps {
        Caps {
            critical: 10_000,
            risk: 8,
            exposed: 50,
            market: 100,
        }
    }

    #[test]
    fn quote_burst_is_bounded_and_every_overflow_injects_a_gap() {
        let mut q = IngestQueue::new(small());
        let now = Instant::now();
        for i in 0..200_000u32 {
            q.push(
                quote(
                    &format!("g{}", i % 500),
                    (i % 2) as usize,
                    20 + (i % 50) as u16,
                ),
                now,
            )
            .unwrap();
        }
        assert!(
            q.depth(Class::Market) <= 100,
            "bounded: {}",
            q.depth(Class::Market)
        );
        assert!(q.stats.max_depth <= 100);
        assert!(q.stats.coalesced + q.stats.dropped > 0);
        // The very next pop is the Gap, before any quote that followed a skipped one.
        let (first, _) = q.pop().unwrap();
        assert!(matches!(first, Input::Gap { .. }));
    }

    #[test]
    fn fills_are_never_dropped_and_keep_their_order_under_a_quote_flood() {
        let mut q = IngestQueue::new(small());
        let now = Instant::now();
        for i in 0..50_000u32 {
            q.push(quote("flat", 0, 30), now).unwrap();
            if i % 5 == 0 {
                q.push(fill(i), now).unwrap();
            }
        }
        let mut seen = Vec::new();
        while let Some((i, _)) = q.pop() {
            if let Input::Order {
                client_order_id, ..
            } = i
            {
                seen.push(client_order_id);
            }
        }
        let want: Vec<String> = (0..50_000u32)
            .filter(|i| i % 5 == 0)
            .map(|i| format!("c{i}"))
            .collect();
        assert_eq!(seen, want, "all 10000 fills present, in arrival order");
    }

    #[test]
    fn risk_reduction_is_served_before_new_entry_traffic() {
        let mut q = IngestQueue::new(small());
        q.set_exposed(["held".to_string()]);
        let now = Instant::now();
        for i in 0..5_000u32 {
            q.push(quote(&format!("flat{}", i % 40), 0, 30), now)
                .unwrap();
        }
        q.push(quote("held", 1, 40), now).unwrap(); // opponent quote that triggers the hedge
        q.push(fill(1), now).unwrap();
        // fill first; the Gap notice precedes market data; then the exposed game's quote
        // outranks all 5000 flat-game quotes.
        assert!(matches!(q.pop().unwrap().0, Input::Order { .. }));
        let first_quote = std::iter::from_fn(|| q.pop())
            .map(|(i, _)| i)
            .find(|i| matches!(i, Input::Quote { .. }))
            .unwrap();
        assert!(
            matches!(&first_quote, Input::Quote { event_id, .. } if event_id == "held"),
            "exposed quote outranks flat quotes: {first_quote:?}"
        );
    }

    #[test]
    fn critical_overflow_is_an_error_never_a_silent_drop() {
        let mut q = IngestQueue::new(Caps {
            critical: 3,
            ..small()
        });
        let now = Instant::now();
        for i in 0..3 {
            q.push(fill(i), now).unwrap();
        }
        assert_eq!(q.push(fill(9), now), Err(Overflow::CriticalCapacity(3)));
        assert_eq!(q.depth(Class::Critical), 3);
    }

    #[test]
    fn account_snapshots_coalesce_but_completions_are_refused_not_dropped() {
        let mut q = IngestQueue::new(Caps { risk: 2, ..small() });
        let now = Instant::now();
        let acct = |n: i64| Input::Account {
            clean: true,
            cash_centicents: n,
            equity_cents: 1,
            snapshot_id: format!("s{n}"),
            observed_ms: n,
        };
        q.push(acct(1), now).unwrap();
        q.push(acct(2), now).unwrap();
        assert_eq!(q.push(acct(3), now), Ok(Push::Coalesced));
        assert_eq!(q.depth(Class::Risk), 2);
        let done = Input::Complete {
            event_id: "g".into(),
            net_pnl_centicents: 0,
            initial_contracts: 1,
            reconciliation_id: "r".into(),
        };
        assert!(q.push(done, now).is_err());
    }

    #[test]
    fn sports_updates_coalesce_per_game_and_stay_bounded() {
        let mut q = IngestQueue::new(small());
        let now = Instant::now();
        for i in 0..10_000u32 {
            q.push(sports(&format!("g{}", i % 300)), now).unwrap();
        }
        assert!(q.depth(Class::Market) <= 100);
    }

    #[test]
    fn a_stalled_dashboard_cannot_delay_the_engine_or_grow_without_bound() {
        let mut t = TelemetryQueue::new(64);
        let mut q = IngestQueue::new(small());
        let now = Instant::now();
        for i in 0..100_000 {
            t.push(serde_json::json!({"i": i})); // nobody drains: the dashboard is down
        }
        q.push(fill(7), now).unwrap();
        let t0 = Instant::now();
        assert!(matches!(q.pop().unwrap().0, Input::Order { .. }));
        assert!(
            t0.elapsed().as_millis() < 50,
            "engine path does not touch telemetry"
        );
        assert_eq!(t.len(), 64);
        assert_eq!(t.dropped, 100_000 - 64);
    }
}
