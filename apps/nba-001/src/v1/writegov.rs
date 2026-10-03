//! One write-side rate governor for every mutating Kalshi call (create, cancel).
//!
//! Kalshi meters writes in a token bucket (account tier, per-endpoint cost). Entry traffic must
//! never be able to delay risk reduction, so every write carries a priority and the bucket keeps a
//! reserve that only more urgent classes may spend:
//!
//! | class | what | may spend down to |
//! |---|---|---|
//! | P0 | emergency direct exit (residual liquidation) | always granted (may overdraw) |
//! | P1 | hedge actions; cancels that prevent over-fill / over-hedge | an overdraft of 75% of capacity |
//! | P2 | recovery write for an UNKNOWN economic order | zero |
//! | P3 | new entry placement | 30% of capacity left over |
//! | P4 | entry maker improvement (reprice) | 50% of capacity left over |
//!
//! Nothing here ever sends an order or decides one; it only answers "may this write go now".
//! A refused write stays where it is (a staged order, or a cancel the engine will re-emit), so a
//! deferral can never create a duplicate economic order. Unknown limits fail conservative for
//! entries (P3/P4 refused) while risk-management writes keep their capability.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde_json::Value;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Priority {
    P0 = 0,
    P1 = 1,
    P2 = 2,
    P3 = 3,
    P4 = 4,
}

impl Priority {
    pub const ALL: [Priority; 5] = [
        Priority::P0,
        Priority::P1,
        Priority::P2,
        Priority::P3,
        Priority::P4,
    ];

    pub fn name(self) -> &'static str {
        ["P0", "P1", "P2", "P3", "P4"][self as usize]
    }

    /// Share of the bucket capacity that must remain after the spend (negative = overdraft).
    fn keep_fraction(self) -> f64 {
        match self {
            Priority::P0 => f64::NEG_INFINITY,
            Priority::P1 => -0.75,
            Priority::P2 => 0.0,
            Priority::P3 => 0.30,
            Priority::P4 => 0.50,
        }
    }

    pub fn is_risk(self) -> bool {
        self <= Priority::P2
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Grant {
    Granted,
    /// Not now. The caller leaves the work where it is and asks again.
    Deferred,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LimitSource {
    /// Read from `GET /account/limits`.
    Account,
    /// Not known: entries are refused, risk writes use an assumed minimum.
    Unknown,
}

pub struct WriteGovernor {
    pub source: LimitSource,
    refill_per_s: f64,
    capacity: f64,
    tokens: f64,
    last: Instant,
    /// (method, path pattern, cost); `*` and `:param` segments match any single segment.
    costs: Vec<(String, String, f64)>,
    default_cost: f64,
    backoff_until: Option<Instant>,
    pub granted: [u64; 5],
    pub deferred: [u64; 5],
    pub http_429: u64,
    pub entry_deferred_for_risk: u64,
    pub risk_rate_limited: u64,
    /// First time each waiting item was deferred (by key), for queue age.
    waiting: VecDeque<(String, Priority, Instant)>,
    pub queue_age_ms: Vec<u64>,
}

/// Assumed limits when the account's own are unreadable (the lowest published tier's write bucket).
const ASSUMED_REFILL: f64 = 100.0;
const ASSUMED_CAPACITY: f64 = 100.0;
const QUEUE_CAP: usize = 512;

fn pattern_matches(pattern: &str, path: &str) -> bool {
    let p: Vec<&str> = pattern.trim_matches('/').split('/').collect();
    let q: Vec<&str> = path
        .split('?')
        .next()
        .unwrap_or(path)
        .trim_matches('/')
        .split('/')
        .collect();
    if let Some(i) = p.iter().position(|s| s.starts_with('*')) {
        return q.len() >= i
            && p[..i]
                .iter()
                .zip(&q)
                .all(|(a, b)| a == b || a.starts_with(':'));
    }
    p.len() == q.len() && p.iter().zip(&q).all(|(a, b)| a == b || a.starts_with(':'))
}

impl WriteGovernor {
    pub fn new(
        refill_per_s: f64,
        capacity: f64,
        costs: Vec<(String, String, f64)>,
        default_cost: f64,
        source: LimitSource,
        now: Instant,
    ) -> Self {
        Self {
            source,
            refill_per_s,
            capacity,
            tokens: capacity,
            last: now,
            costs,
            default_cost: default_cost.max(1.0),
            backoff_until: None,
            granted: [0; 5],
            deferred: [0; 5],
            http_429: 0,
            entry_deferred_for_risk: 0,
            risk_rate_limited: 0,
            waiting: VecDeque::new(),
            queue_age_ms: Vec::new(),
        }
    }

    /// Limits unknown: assumed minimum, entries refused.
    pub fn unknown(now: Instant) -> Self {
        Self::new(
            ASSUMED_REFILL,
            ASSUMED_CAPACITY,
            Vec::new(),
            10.0,
            LimitSource::Unknown,
            now,
        )
    }

    /// From the account's `GET /account/limits` and `GET /account/endpoint_costs` documents.
    pub fn from_account(limits: &Value, costs: Option<&Value>, now: Instant) -> Self {
        let write = limits.get("write");
        let refill = write
            .and_then(|w| w.get("refill_rate"))
            .and_then(Value::as_f64);
        let cap = write
            .and_then(|w| w.get("bucket_capacity"))
            .and_then(Value::as_f64);
        let default_cost = costs
            .and_then(|c| c.get("default_cost"))
            .and_then(Value::as_f64)
            .unwrap_or(10.0);
        let list: Vec<(String, String, f64)> = costs
            .and_then(|c| c.get("endpoint_costs"))
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|e| {
                        Some((
                            e.get("method")?.as_str()?.to_ascii_uppercase(),
                            e.get("path")?.as_str()?.to_string(),
                            e.get("cost")?.as_f64()?,
                        ))
                    })
                    .collect()
            })
            .unwrap_or_default();
        match (refill, cap) {
            (Some(r), Some(c)) if r > 0.0 && c > 0.0 => {
                Self::new(r, c, list, default_cost, LimitSource::Account, now)
            }
            _ => Self::unknown(now),
        }
    }

    /// Effectively unlimited (tests and shadow builds that never write).
    pub fn unlimited(now: Instant) -> Self {
        Self::new(1.0e9, 1.0e9, Vec::new(), 1.0, LimitSource::Account, now)
    }

    pub fn cost_of(&self, method: &str, path: &str) -> f64 {
        self.costs
            .iter()
            .find(|(m, p, _)| m.eq_ignore_ascii_case(method) && pattern_matches(p, path))
            .map_or(self.default_cost, |c| c.2)
    }

    fn refill(&mut self, now: Instant) {
        let dt = now.saturating_duration_since(self.last).as_secs_f64();
        self.last = now;
        self.tokens = (self.tokens + dt * self.refill_per_s).min(self.capacity);
    }

    pub fn tokens_available(&mut self, now: Instant) -> f64 {
        self.refill(now);
        self.tokens
    }

    /// May a write of class `prio` costing `cost` tokens go now? Charges the bucket when granted.
    pub fn try_acquire(&mut self, now: Instant, prio: Priority, cost: f64) -> Grant {
        self.refill(now);
        // Unknown limits: never place or improve an entry, but never block risk reduction.
        if self.source == LimitSource::Unknown && !prio.is_risk() {
            self.deferred[prio as usize] += 1;
            return Grant::Deferred;
        }
        if prio != Priority::P0
            && self.backoff_until.is_some_and(|t| now < t)
            && prio != Priority::P1
        {
            // After a 429 only P0 and P1 may probe; everything else waits out the backoff.
            self.deferred[prio as usize] += 1;
            if !prio.is_risk() {
                self.entry_deferred_for_risk += 1;
            } else {
                self.risk_rate_limited += 1;
            }
            return Grant::Deferred;
        }
        let keep = prio.keep_fraction() * self.capacity;
        if prio == Priority::P0 || self.tokens - cost >= keep {
            self.tokens -= cost;
            self.granted[prio as usize] += 1;
            Grant::Granted
        } else {
            self.deferred[prio as usize] += 1;
            if prio.is_risk() {
                self.risk_rate_limited += 1;
            } else if self.tokens - cost >= Priority::P2.keep_fraction() * self.capacity {
                // It would have fit if the reserve for risk traffic did not exist.
                self.entry_deferred_for_risk += 1;
            }
            Grant::Deferred
        }
    }

    /// The exchange said 429: the bucket is empty whatever we thought. Bounded exponential backoff.
    pub fn note_429(&mut self, now: Instant) {
        self.http_429 += 1;
        self.tokens = -self.capacity * 0.5;
        let n = self.http_429.min(6) as u32;
        self.backoff_until =
            Some(now + Duration::from_millis(250u64 << n.min(5)).min(Duration::from_secs(8)));
    }

    /// Track that `key` is waiting (first call starts its clock). Bounded.
    pub fn note_waiting(&mut self, key: &str, prio: Priority, now: Instant) {
        if self.waiting.iter().any(|(k, _, _)| k == key) {
            return;
        }
        if self.waiting.len() >= QUEUE_CAP {
            self.waiting.pop_front();
        }
        self.waiting.push_back((key.to_string(), prio, now));
    }

    /// The waiting item went out (or was dropped): record how long it waited.
    pub fn note_sent(&mut self, key: &str, now: Instant) {
        if let Some(i) = self.waiting.iter().position(|(k, _, _)| k == key) {
            let (_, _, t0) = self.waiting.remove(i).expect("position is valid");
            self.queue_age_ms
                .push(now.saturating_duration_since(t0).as_millis() as u64);
            if self.queue_age_ms.len() > 1024 {
                self.queue_age_ms.remove(0);
            }
        }
    }

    pub fn waiting_age_ms(&self, key: &str, now: Instant) -> Option<u64> {
        self.waiting
            .iter()
            .find(|(k, _, _)| k == key)
            .map(|(_, _, t)| now.saturating_duration_since(*t).as_millis() as u64)
    }

    pub fn snapshot(&mut self, now: Instant) -> Value {
        self.refill(now);
        let mut ages = self.queue_age_ms.clone();
        ages.sort_unstable();
        let p = |f: f64| {
            ages.get(((ages.len().max(1) - 1) as f64 * f).round() as usize)
                .copied()
        };
        let depth: Vec<usize> = Priority::ALL
            .iter()
            .map(|pr| self.waiting.iter().filter(|(_, q, _)| q == pr).count())
            .collect();
        let oldest = self
            .waiting
            .iter()
            .map(|(_, _, t)| now.saturating_duration_since(*t).as_millis() as u64)
            .max();
        serde_json::json!({
            "WRITE_LIMIT_SOURCE": match self.source { LimitSource::Account => "ACCOUNT_LIMITS_ENDPOINT", LimitSource::Unknown => "UNKNOWN_ASSUMED_MINIMUM_ENTRIES_REFUSED" },
            "WRITE_LIMIT_TOKENS_PER_SEC": self.refill_per_s,
            "WRITE_BUCKET_CAPACITY": self.capacity,
            "WRITE_TOKENS_AVAILABLE": self.tokens,
            "WRITE_QUEUE_P0": depth[0], "WRITE_QUEUE_P1": depth[1], "WRITE_QUEUE_P2": depth[2], "WRITE_QUEUE_P3": depth[3], "WRITE_QUEUE_P4": depth[4],
            "WRITE_QUEUE_OLDEST_MS": oldest,
            "WRITE_QUEUE_AGE_P50_MS": p(0.5), "WRITE_QUEUE_AGE_P95_MS": p(0.95), "WRITE_QUEUE_AGE_MAX_MS": ages.last().copied(),
            "WRITE_429": self.http_429,
            "ENTRY_ACTIONS_DEFERRED_FOR_RISK": self.entry_deferred_for_risk,
            "RISK_ACTIONS_RATE_LIMITED": self.risk_rate_limited,
            "granted_by_priority": self.granted, "deferred_by_priority": self.deferred,
            "default_cost_tokens": self.default_cost,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn gov(now: Instant) -> WriteGovernor {
        WriteGovernor::new(
            100.0,
            100.0,
            vec![(
                "DELETE".into(),
                "/trade-api/v2/portfolio/events/orders/:order_id".into(),
                2.0,
            )],
            10.0,
            LimitSource::Account,
            now,
        )
    }

    #[test]
    fn costs_come_from_the_endpoint_table_with_a_default() {
        let g = gov(Instant::now());
        assert_eq!(
            g.cost_of("DELETE", "/trade-api/v2/portfolio/events/orders/abc123"),
            2.0
        );
        assert_eq!(
            g.cost_of("POST", "/trade-api/v2/portfolio/events/orders"),
            10.0
        );
        let doc = serde_json::json!({"default_cost": 10, "endpoint_costs": [{"cost": 2, "method": "DELETE", "path": "/trade-api/v2/portfolio/events/orders/:order_id"}, {"cost": 50, "method": "GET", "path": "/trade-api/v2/cfbenchmarks/*endpoint"}]});
        let lim = serde_json::json!({"write": {"bucket_capacity": 100, "refill_rate": 100}});
        let g = WriteGovernor::from_account(&lim, Some(&doc), Instant::now());
        assert_eq!(g.source, LimitSource::Account);
        assert_eq!(g.cost_of("GET", "/trade-api/v2/cfbenchmarks/x/y"), 50.0);
        assert_eq!(
            g.cost_of("delete", "/trade-api/v2/portfolio/events/orders/zz?x=1"),
            2.0
        );
    }

    #[test]
    fn entries_yield_a_reserve_to_risk_traffic() {
        let t0 = Instant::now();
        let mut g = gov(t0);
        // P4 may only spend down to 50% (5 creates), P3 down to 30%
        let p4: usize = (0..20)
            .filter(|_| g.try_acquire(t0, Priority::P4, 10.0) == Grant::Granted)
            .count();
        assert_eq!(p4, 5);
        let p3: usize = (0..20)
            .filter(|_| g.try_acquire(t0, Priority::P3, 10.0) == Grant::Granted)
            .count();
        assert_eq!(p3, 2);
        // the reserve is still there for hedges, recovery and emergencies, in that order of headroom
        let p2: usize = (0..20)
            .filter(|_| g.try_acquire(t0, Priority::P2, 10.0) == Grant::Granted)
            .count();
        assert_eq!(p2, 3);
        assert_eq!(
            g.try_acquire(t0, Priority::P1, 10.0),
            Grant::Granted,
            "small overdraft for P1"
        );
        assert_eq!(g.try_acquire(t0, Priority::P0, 10.0), Grant::Granted);
        assert_eq!(
            g.try_acquire(t0, Priority::P0, 10.0),
            Grant::Granted,
            "an emergency is never refused"
        );
        assert!(g.entry_deferred_for_risk > 0);
    }

    #[test]
    fn unknown_limits_refuse_entries_and_keep_risk_alive() {
        let t0 = Instant::now();
        let mut g = WriteGovernor::unknown(t0);
        assert_eq!(g.try_acquire(t0, Priority::P3, 10.0), Grant::Deferred);
        assert_eq!(g.try_acquire(t0, Priority::P4, 10.0), Grant::Deferred);
        assert_eq!(g.try_acquire(t0, Priority::P1, 10.0), Grant::Granted);
        assert_eq!(g.try_acquire(t0, Priority::P0, 10.0), Grant::Granted);
        let doc = g.snapshot(t0);
        assert_eq!(
            doc["WRITE_LIMIT_SOURCE"],
            "UNKNOWN_ASSUMED_MINIMUM_ENTRIES_REFUSED"
        );
    }

    #[test]
    fn a_429_drains_the_bucket_and_only_risk_probes_during_the_backoff() {
        let t0 = Instant::now();
        let mut g = gov(t0);
        g.note_429(t0);
        assert_eq!(g.http_429, 1);
        assert_eq!(g.try_acquire(t0, Priority::P3, 10.0), Grant::Deferred);
        assert_eq!(g.try_acquire(t0, Priority::P4, 10.0), Grant::Deferred);
        assert_eq!(g.try_acquire(t0, Priority::P0, 10.0), Grant::Granted);
        assert_eq!(
            g.try_acquire(t0, Priority::P1, 10.0),
            Grant::Granted,
            "P1 may probe during backoff"
        );
        // time heals it: refill plus the end of the backoff
        let later = t0 + Duration::from_secs(10);
        assert_eq!(g.try_acquire(later, Priority::P3, 10.0), Grant::Granted);
    }

    /// Entry traffic cannot starve P0/P1: under a continuous stream of P3/P4 requests, every P0/P1
    /// request in the same window is still granted, and a bucket that is empty refills for them.
    #[test]
    fn property_entry_bursts_never_starve_risk_actions() {
        let mut seed = 0x9E37_79B9_7F4A_7C15u64;
        let mut next = || {
            seed ^= seed >> 12;
            seed ^= seed << 25;
            seed ^= seed >> 27;
            seed.wrapping_mul(0x2545_F491_4F6C_DD1D)
        };
        for round in 0..200 {
            let t0 = Instant::now();
            let mut g = gov(t0);
            let mut now = t0;
            let mut p01_total = 0u32;
            let mut p01_granted = 0u32;
            for _ in 0..400 {
                now += Duration::from_millis(next() % 40);
                // 8 entry reprices and 8 new entries arrive in a burst
                for _ in 0..(next() % 16) {
                    let pr = if next() % 2 == 0 {
                        Priority::P3
                    } else {
                        Priority::P4
                    };
                    let _ = g.try_acquire(now, pr, 10.0);
                }
                if next() % 7 == 0 {
                    g.note_429(now);
                }
                match next() % 4 {
                    0 => {
                        p01_total += 1;
                        if g.try_acquire(now, Priority::P0, 10.0) == Grant::Granted {
                            p01_granted += 1;
                        }
                    }
                    1 => {
                        p01_total += 1;
                        // P1 may be told to wait for a refill, but never starves: retry within a second
                        let mut at = now;
                        let mut ok = false;
                        for _ in 0..25 {
                            if g.try_acquire(at, Priority::P1, 2.0) == Grant::Granted {
                                ok = true;
                                break;
                            }
                            at += Duration::from_millis(40);
                        }
                        if ok {
                            p01_granted += 1;
                        }
                    }
                    _ => {}
                }
            }
            assert_eq!(
                p01_granted, p01_total,
                "round {round}: a risk action was starved"
            );
        }
    }

    #[test]
    fn the_wait_queue_is_bounded_and_ages_are_recorded() {
        let t0 = Instant::now();
        let mut g = gov(t0);
        for i in 0..(QUEUE_CAP + 50) {
            g.note_waiting(&format!("k{i}"), Priority::P4, t0);
        }
        let snap = g.snapshot(t0 + Duration::from_millis(30));
        assert!(snap["WRITE_QUEUE_P4"].as_u64().unwrap() <= QUEUE_CAP as u64);
        g.note_sent(
            &format!("k{}", QUEUE_CAP + 49),
            t0 + Duration::from_millis(80),
        );
        assert_eq!(g.queue_age_ms.last().copied(), Some(80));
    }
}
