//! Eligible-window availability accounting (the 99.99% SLO is an OPERATIONAL TARGET, never a
//! guarantee). For every game, time inside its FIRST79 eligible span (still hunting a signal, or an
//! open trade being managed) is "eligible"; any interval in which a trusted decision path was missing
//! is "unavailable". Overlapping causes are never double counted: availability is
//! `1 - union(unavailable) / eligible`, per game and summed. Each cause is also reported on its own so
//! a miss can be attributed. Pure bookkeeping; it never feeds a decision.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum Cause {
    /// The process was not running (gap between the last persisted heartbeat and the restart).
    Service,
    /// No trusted price source for the game: stream not authoritative AND no fresh REST book.
    MarketData,
    /// Sports state (period/clock) missing or stale while the game is expected in play.
    Espn,
    /// Account trust missing or stale: new entries paused.
    AccountTrust,
    /// WAL/outbox/disk fault.
    Storage,
    /// Authorization missing, expired or not bound to this binary.
    Auth,
}

impl Cause {
    pub const ALL: [Cause; 6] = [
        Cause::Service,
        Cause::MarketData,
        Cause::Espn,
        Cause::AccountTrust,
        Cause::Storage,
        Cause::Auth,
    ];
    pub fn name(self) -> &'static str {
        match self {
            Cause::Service => "UNAVAILABLE_SERVICE_MS",
            Cause::MarketData => "UNAVAILABLE_MARKET_DATA_MS",
            Cause::Espn => "UNAVAILABLE_ESPN_MS",
            Cause::AccountTrust => "UNAVAILABLE_ACCOUNT_TRUST_MS",
            Cause::Storage => "UNAVAILABLE_STORAGE_MS",
            Cause::Auth => "UNAVAILABLE_AUTH_MS",
        }
    }
}

/// What one game looked like during a tick.
#[derive(Clone, Debug, Default)]
pub struct GameSample {
    pub eligible: bool,
    pub causes: Vec<Cause>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Availability {
    pub eligible_ms: i64,
    pub unavailable_union_ms: i64,
    pub per_cause_ms: BTreeMap<Cause, i64>,
    /// Longest single continuous unavailable stretch for any game (ms).
    pub worst_gap_ms: i64,
    #[serde(skip)]
    last_ms: Option<i64>,
    #[serde(skip)]
    open_gap: BTreeMap<String, i64>,
}

/// Minimum eligible game-seconds before any 99.99% statement is more than a guess: with zero
/// failures, the one-sided 95% bound on the unavailable fraction is about 3/N, so N must be at least
/// 30,000 s for the bound to reach 1e-4.
pub const MIN_EVIDENCE_ELIGIBLE_MS: i64 = 30_000_000;
pub const SLO: f64 = 0.9999;

impl Availability {
    /// Account `now - last` for every game in its state during that interval. `dt` is capped so a
    /// stalled supervisor cannot fabricate hours of "available" time.
    pub fn tick(&mut self, now_ms: i64, games: &BTreeMap<String, GameSample>) {
        let Some(last) = self.last_ms.replace(now_ms) else {
            return;
        };
        let dt = (now_ms - last).clamp(0, 5_000);
        if dt == 0 {
            return;
        }
        for (id, g) in games {
            if !g.eligible {
                self.open_gap.remove(id);
                continue;
            }
            self.eligible_ms += dt;
            if g.causes.is_empty() {
                self.open_gap.remove(id);
                continue;
            }
            self.unavailable_union_ms += dt;
            for c in &g.causes {
                *self.per_cause_ms.entry(*c).or_insert(0) += dt;
            }
            let gap = self.open_gap.entry(id.clone()).or_insert(0);
            *gap += dt;
            self.worst_gap_ms = self.worst_gap_ms.max(*gap);
        }
    }

    /// A restart gap: eligible games at the last persisted heartbeat were unserved until now.
    pub fn service_gap(&mut self, eligible_games: usize, gap_ms: i64) {
        if gap_ms <= 0 || eligible_games == 0 {
            return;
        }
        let ms = gap_ms * i64::try_from(eligible_games).unwrap_or(0);
        self.eligible_ms += ms;
        self.unavailable_union_ms += ms;
        *self.per_cause_ms.entry(Cause::Service).or_insert(0) += ms;
        self.worst_gap_ms = self.worst_gap_ms.max(gap_ms);
    }

    pub fn availability(&self) -> Option<f64> {
        (self.eligible_ms > 0)
            .then(|| 1.0 - self.unavailable_union_ms as f64 / self.eligible_ms as f64)
    }

    pub fn slo_verdict(&self) -> &'static str {
        match self.availability() {
            None => "INSUFFICIENT_EVIDENCE",
            Some(_) if self.eligible_ms < MIN_EVIDENCE_ELIGIBLE_MS => "INSUFFICIENT_EVIDENCE",
            Some(a) if a >= SLO => "MET",
            Some(_) => "NOT_MET",
        }
    }

    pub fn report(&self) -> serde_json::Value {
        let mut causes = serde_json::Map::new();
        for c in Cause::ALL {
            causes.insert(
                c.name().to_string(),
                serde_json::json!(self.per_cause_ms.get(&c).copied().unwrap_or(0)),
            );
        }
        serde_json::json!({
            "TOTAL_ELIGIBLE_WINDOW_MS": self.eligible_ms,
            "TOTAL_UNAVAILABLE_MS": self.unavailable_union_ms,
            "per_cause_ms_overlaps_counted_in_each": causes,
            "OBSERVED_AVAILABILITY": self.availability(),
            "worst_continuous_gap_ms": self.worst_gap_ms,
            "SLO_TARGET": SLO,
            "min_evidence_eligible_ms": MIN_EVIDENCE_ELIGIBLE_MS,
            "SLO_99_99": self.slo_verdict(),
            "note": "operational target, not a guarantee; 'MET' needs >= 30,000 eligible game-seconds",
        })
    }
}

/// Classify one game for this tick. `account_ok`: account trust current; `armed`: authorization valid
/// for this binary; `storage_ok`: the WAL (and outbox) are healthy.
pub fn sample(
    g: &momento_strategy_nba::live_v1::Game,
    policy: &momento_strategy_nba::live_v1::Policy,
    now_ms: i64,
    account_ok: bool,
    armed: bool,
    storage_ok: bool,
) -> GameSample {
    use momento_strategy_nba::live_v1::LaneId;
    let live_trade = g.trade.as_ref().is_some_and(|t| !t.completed);
    let in_play = g.sports.as_ref().is_some_and(|s| s.status == "in");
    // hunting: no signal yet and the game is inside some lane's eligible span
    let hunting = g.first_touch.is_none()
        && g.sports.as_ref().is_some_and(|s| {
            LaneId::ALL
                .into_iter()
                .any(|l| l.sport() == g.mapping.sport && l.window().entry_open(s))
        });
    let eligible = live_trade || hunting;
    if !eligible {
        return GameSample::default();
    }
    let mut causes = Vec::new();
    let sports_fresh = g.sports.as_ref().is_some_and(|s| {
        now_ms >= s.received_ms && now_ms - s.received_ms <= policy.sports_max_age_ms
    });
    if !sports_fresh && (in_play || g.sports.is_none()) {
        causes.push(Cause::Espn);
    }
    let books_ok = g.quotes.iter().all(|q| {
        q.as_ref()
            .is_some_and(|q| q.valid(now_ms, policy.quote_max_age_ms))
    });
    let history_blocked = g.first_touch.is_none()
        && g.blocker
            .as_deref()
            .is_some_and(|b| b.starts_with("FIRST79_HISTORY_UNCERTAIN"));
    if !books_ok || history_blocked {
        causes.push(Cause::MarketData);
    }
    if !account_ok {
        causes.push(Cause::AccountTrust);
    }
    if !storage_ok {
        causes.push(Cause::Storage);
    }
    if !armed {
        causes.push(Cause::Auth);
    }
    GameSample {
        eligible: true,
        causes,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn g(eligible: bool, causes: &[Cause]) -> GameSample {
        GameSample {
            eligible,
            causes: causes.to_vec(),
        }
    }

    #[test]
    fn overlapping_causes_are_a_union_not_a_sum() {
        let mut a = Availability::default();
        let mut m = BTreeMap::new();
        m.insert("G".to_string(), g(true, &[Cause::MarketData, Cause::Espn]));
        a.tick(0, &m);
        a.tick(1_000, &m);
        assert_eq!(a.eligible_ms, 1_000);
        assert_eq!(a.unavailable_union_ms, 1_000, "one second down, two causes");
        assert_eq!(a.per_cause_ms[&Cause::MarketData], 1_000);
        assert_eq!(a.per_cause_ms[&Cause::Espn], 1_000);
        assert_eq!(a.availability(), Some(0.0));
    }

    #[test]
    fn only_eligible_games_count_and_clean_time_is_available() {
        let mut a = Availability::default();
        let mut m = BTreeMap::new();
        m.insert("A".to_string(), g(true, &[]));
        m.insert("B".to_string(), g(false, &[Cause::MarketData]));
        a.tick(0, &m);
        for k in 1..=10 {
            a.tick(k * 1_000, &m);
        }
        assert_eq!(a.eligible_ms, 10_000, "B is not eligible and costs nothing");
        assert_eq!(a.unavailable_union_ms, 0);
        assert_eq!(a.availability(), Some(1.0));
    }

    #[test]
    fn a_stalled_supervisor_cannot_fabricate_available_time() {
        let mut a = Availability::default();
        let mut m = BTreeMap::new();
        m.insert("A".to_string(), g(true, &[]));
        a.tick(0, &m);
        a.tick(3_600_000, &m); // an hour with no tick: capped at 5 s
        assert_eq!(a.eligible_ms, 5_000);
    }

    #[test]
    fn restart_gaps_are_service_unavailability_for_every_eligible_game() {
        let mut a = Availability::default();
        a.service_gap(3, 12_000);
        assert_eq!(a.unavailable_union_ms, 36_000);
        assert_eq!(a.per_cause_ms[&Cause::Service], 36_000);
        assert_eq!(a.worst_gap_ms, 12_000);
    }

    #[test]
    fn the_slo_is_never_called_met_without_enough_evidence() {
        let mut a = Availability {
            eligible_ms: 1_000_000,
            ..Default::default()
        };
        assert_eq!(a.slo_verdict(), "INSUFFICIENT_EVIDENCE");
        a.eligible_ms = MIN_EVIDENCE_ELIGIBLE_MS;
        assert_eq!(a.slo_verdict(), "MET");
        a.unavailable_union_ms = a.eligible_ms / 1_000;
        assert_eq!(a.slo_verdict(), "NOT_MET");
    }

    #[test]
    fn worst_gap_tracks_one_continuous_stretch() {
        let mut a = Availability::default();
        let mut down = BTreeMap::new();
        down.insert("A".to_string(), g(true, &[Cause::Espn]));
        let mut up = BTreeMap::new();
        up.insert("A".to_string(), g(true, &[]));
        a.tick(0, &down);
        a.tick(1_000, &down);
        a.tick(2_000, &down);
        a.tick(3_000, &up);
        a.tick(4_000, &down);
        assert_eq!(a.worst_gap_ms, 2_000);
    }
}
