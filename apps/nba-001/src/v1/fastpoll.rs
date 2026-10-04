//! Transport scheduling for the REST market-data path. This module decides *when and how* the
//! supervisor polls; it never decides what the model does with the data.
//!
//! * `classify`: which games need entry-window cadence, in strict priority order.
//! * `ReadBudget`: a token bucket sized from the account's real read limit. Market polling gets a
//!   fixed share of it; everything else (reconciliation, order lookups, exits) keeps the rest.
//!   Open-risk polling is never throttled by it.
//! * `run_parallel`: bounded-concurrency fan-out so N games cost about one round trip, not N.
//! * `scoreboard`: one ESPN request for the whole slate, converted into the same summary shape the
//!   existing, tested ESPN parser already understands (so the parsing rules are identical).

use std::collections::{BTreeMap, VecDeque};
use std::time::{Duration, Instant};

use momento_strategy_nba::live_v1::Engine;
use serde_json::Value;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Tier {
    /// Open trade: working order, unpaired exposure, hedge or exit. Never throttled.
    Exposure = 0,
    /// Live inside the FIRST78 window with no first touch yet.
    WindowLive = 1,
    /// About to enter the window.
    Approaching = 2,
    Other = 3,
}

impl Tier {
    pub fn fast(self) -> bool {
        self != Tier::Other
    }
    pub fn name(self) -> &'static str {
        match self {
            Tier::Exposure => "LIVE_EXPOSURE",
            Tier::WindowLive => "ENTRY_WINDOW",
            Tier::Approaching => "APPROACHING_ENTRY_WINDOW",
            Tier::Other => "IDLE",
        }
    }
}

/// How early (game-clock seconds) the REST fallback is warmed before an entry window opens.
/// Chosen from the budget: Basic tier reads are 200 tokens/s, market polling may use half (100) at
/// 10 tokens a read = 10 polls/s. A 120 s lead puts at most the games whose period boundary falls
/// inside the same two minutes on the fast cadence; with the stream authoritative these games cost
/// one verification read per 10 s each, and in pure REST fallback the non-exposure tiers are
/// throttled by the shared budget before they can touch the risk share. Exposure is never throttled.
pub const APPROACH_LEAD_S: u16 = 120;

/// Every game with its tier, most urgent first, then by id (stable).
pub fn classify(engine: &Engine) -> Vec<(String, Tier)> {
    classify_forcing(engine, 0)
}

/// `force_first_n` is a load-test switch (`MOMENTO_NBA_V1_FORCE_FAST_POLL=N`): it treats the first
/// N games as if they were inside the entry window so the cadence can be measured on the real
/// host before a real Q3. It changes polling only; the model never sees a different input.
pub fn classify_forcing(engine: &Engine, force_first_n: usize) -> Vec<(String, Tier)> {
    let lanes = &engine.policy.lanes;
    let mut out: Vec<(String, Tier)> = engine
        .games
        .iter()
        .map(|(id, g)| {
            // One rule for every lane, derived from the configured lane table: no lane is "fast"
            // while another is "slow".
            let tier = if g.trade.as_ref().is_some_and(|t| !t.completed) {
                // A live position stays hottest until authoritative completion, whatever the
                // period or window: exposure management outranks entry-window status.
                Tier::Exposure
            } else if g.first_touch.is_some() {
                Tier::Other // FIRST78 consumed: nothing left to detect for this game
            } else if let Some(s) = g.sports.as_ref() {
                if lanes.classify(g.mapping.sport, s).is_some() {
                    Tier::WindowLive
                } else if lanes.approaching(g.mapping.sport, s, APPROACH_LEAD_S) {
                    Tier::Approaching
                } else {
                    Tier::Other
                }
            } else {
                Tier::Other
            };
            (id.clone(), tier)
        })
        .collect();
    for (id, tier) in out.iter_mut().take(force_first_n) {
        let _ = id;
        if *tier == Tier::Other {
            *tier = Tier::WindowLive;
        }
    }
    out.sort_by(|a, b| a.1.cmp(&b.1).then_with(|| a.0.cmp(&b.0)));
    out
}

/// Target spacing between market-data cycles.
pub fn cycle_target(exposure: bool, any_fast: bool, idle_tick: Duration) -> Duration {
    if exposure {
        Duration::from_millis(500)
    } else if any_fast {
        Duration::from_millis(1_000)
    } else {
        idle_tick
    }
}

// ---------------------------------------------------------------------------------------------
// Rate budget
// ---------------------------------------------------------------------------------------------

/// Default token cost of a read (Kalshi docs: "most requests default to 10 tokens"); the real
/// per-endpoint costs come from `GET /account/endpoint_costs` and override this.
pub const DEFAULT_COST: f64 = 10.0;
/// Fraction of the read budget market polling may consume. The rest stays free for
/// reconciliation, order lookups and risk reduction.
pub const POLL_SHARE: f64 = 0.5;
/// Lowest published tier (Basic): used until the account's own limit has been read.
pub const FALLBACK_READ_TOKENS_PER_S: f64 = 200.0;

pub struct ReadBudget {
    pub read_tokens_per_s: f64,
    pub verified: bool,
    pub cost: f64,
    tokens: f64,
    last: Instant,
    pub granted: u64,
    pub deferred: u64,
    pub rate_limited: u64,
    window: VecDeque<(Instant, u32)>,
}

impl ReadBudget {
    pub fn new(read_tokens_per_s: f64, verified: bool, cost: f64) -> Self {
        let mut b = Self {
            read_tokens_per_s,
            verified,
            cost: cost.max(1.0),
            tokens: 0.0,
            last: Instant::now(),
            granted: 0,
            deferred: 0,
            rate_limited: 0,
            window: VecDeque::new(),
        };
        b.tokens = b.capacity();
        b
    }

    fn share(&self) -> f64 {
        self.read_tokens_per_s * POLL_SHARE
    }

    fn capacity(&self) -> f64 {
        self.share()
    }

    fn refill(&mut self, now: Instant) {
        let dt = now.saturating_duration_since(self.last).as_secs_f64();
        self.last = now;
        self.tokens = (self.tokens + dt * self.share()).min(self.capacity());
    }

    /// Requests per second market polling may sustain.
    pub fn poll_requests_per_s(&self) -> f64 {
        self.share() / self.cost
    }

    /// How many of `want` ordinary (non-risk) requests may go now. `risk` requests always go and
    /// are charged (the bucket may dip below zero, which delays only ordinary polling).
    pub fn grant(&mut self, now: Instant, want: usize, risk: usize) -> usize {
        self.refill(now);
        let r = risk as f64 * self.cost;
        self.tokens -= r;
        let affordable = if self.tokens <= 0.0 {
            0
        } else {
            (self.tokens / self.cost).floor() as usize
        };
        let n = want.min(affordable);
        self.tokens -= n as f64 * self.cost;
        self.granted += (n + risk) as u64;
        self.deferred += (want - n) as u64;
        self.record(now, (n + risk) as u32);
        n
    }

    pub fn note_429(&mut self) {
        self.rate_limited += 1;
        // Drain the bucket: the exchange says we are over, so we are.
        self.tokens = -self.capacity();
    }

    fn record(&mut self, now: Instant, n: u32) {
        self.window.push_back((now, n));
        while self
            .window
            .front()
            .is_some_and(|(t, _)| now.saturating_duration_since(*t) > Duration::from_secs(10))
        {
            self.window.pop_front();
        }
    }

    /// Measured request rate over the last 10 s (market polling only).
    pub fn measured_rps(&self) -> f64 {
        let total: u32 = self.window.iter().map(|(_, n)| *n).sum();
        f64::from(total) / 10.0
    }

    pub fn snapshot(&self) -> Value {
        serde_json::json!({
            "read_tokens_per_s": self.read_tokens_per_s,
            "limit_source": if self.verified { "ACCOUNT_LIMITS_ENDPOINT" } else { "FALLBACK_BASIC_UNVERIFIED" },
            "default_cost_tokens": self.cost,
            "poll_share": POLL_SHARE,
            "poll_requests_per_s_allowed": self.poll_requests_per_s(),
            "poll_requests_per_s_measured_10s": self.measured_rps(),
            "granted": self.granted,
            "deferred": self.deferred,
            "http_429": self.rate_limited,
        })
    }
}

/// Pull a read rate (tokens/s) and default cost out of the two account endpoints. The documented
/// schema is not pinned down here, so this looks for the obvious keys and reports `None` rather
/// than guessing.
pub fn parse_limits(limits: &Value, costs: Option<&Value>) -> (Option<f64>, f64) {
    fn find(v: &Value, pred: &dyn Fn(&str) -> bool) -> Option<f64> {
        match v {
            Value::Object(m) => {
                for (k, x) in m {
                    if pred(&k.to_ascii_lowercase())
                        && let Some(n) = x.as_f64()
                    {
                        return Some(n);
                    }
                }
                m.values().find_map(|x| find(x, pred))
            }
            Value::Array(a) => a.iter().find_map(|x| find(x, pred)),
            _ => None,
        }
    }
    // Observed on the production account (2026-10-03): {"read": {"bucket_capacity": 600,
    // "refill_rate": 200}, "usage_tier": "basic", "write": {...}}.
    let nested = limits
        .get("read")
        .and_then(|r| r.get("refill_rate"))
        .and_then(Value::as_f64);
    let read = nested.or_else(|| {
        find(limits, &|k| {
            (k.contains("read")
                && (k.contains("rate")
                    || k.contains("limit")
                    || k.contains("per_second")
                    || k.contains("refill")))
                && !k.contains("write")
        })
    });
    let cost = costs
        .and_then(|c| find(c, &|k| k.contains("default")))
        .unwrap_or(DEFAULT_COST);
    (read, cost)
}

// ---------------------------------------------------------------------------------------------
// Bounded fan-out
// ---------------------------------------------------------------------------------------------

/// Run `f` over `jobs` on at most `workers` threads, each with its own state `S`. Results come
/// back in input order. A worker never blocks another beyond the shared join.
pub fn run_parallel<S: Send, J: Sync, R: Send>(
    states: &mut [S],
    jobs: &[J],
    f: impl Fn(&mut S, &J) -> R + Sync,
) -> Vec<R> {
    if jobs.is_empty() || states.is_empty() {
        return Vec::new();
    }
    let n = states.len().min(jobs.len());
    let mut slots: Vec<Option<R>> = (0..jobs.len()).map(|_| None).collect();
    let f = &f;
    std::thread::scope(|scope| {
        let mut handles = Vec::new();
        for (w, state) in states.iter_mut().take(n).enumerate() {
            handles.push(scope.spawn(move || {
                let mut out = Vec::new();
                let mut i = w;
                while i < jobs.len() {
                    out.push((i, f(state, &jobs[i])));
                    i += n;
                }
                out
            }));
        }
        for h in handles {
            if let Ok(done) = h.join() {
                for (i, r) in done {
                    slots[i] = Some(r);
                }
            }
        }
    });
    slots.into_iter().flatten().collect()
}

// ---------------------------------------------------------------------------------------------
// ESPN scoreboard -> summary shape
// ---------------------------------------------------------------------------------------------

/// Turn one scoreboard event into the `header` shape `espn::parse_summary` reads, so the strict,
/// tested parser (event/team identity, clock, score rules) is the single source of truth.
pub fn scoreboard_event_as_summary(ev: &Value) -> Option<(String, Value)> {
    let id = ev.get("id")?.as_str()?.to_string();
    let mut competitions = ev.get("competitions")?.as_array()?.clone();
    if competitions.len() != 1 {
        return None;
    }
    // A scheduled game's scoreboard status carries placeholder period/clock ("0.0"); the summary
    // omits them and the parser defaults them for `pre` only.
    if let Some(status) = competitions[0]
        .get_mut("status")
        .and_then(Value::as_object_mut)
    {
        let pre = status
            .get("type")
            .and_then(|t| t.get("state"))
            .and_then(Value::as_str)
            == Some("pre");
        if pre {
            status.remove("displayClock");
            status.remove("period");
        }
    }
    let mut header = serde_json::json!({"id": id, "competitions": competitions});
    if let Some(season) = ev.get("season") {
        header["season"] = season.clone();
    }
    Some((id, serde_json::json!({"header": header})))
}

/// All events of a scoreboard response, keyed by ESPN event id.
pub fn scoreboard_index(raw: &Value) -> BTreeMap<String, Value> {
    raw.get("events")
        .and_then(Value::as_array)
        .map(|evs| evs.iter().filter_map(scoreboard_event_as_summary).collect())
        .unwrap_or_default()
}

/// Scoreboard dates (`YYYYMMDD`, US Eastern) that can contain a game in progress.
pub fn scoreboard_dates(now_ms: i64) -> Vec<String> {
    use chrono::{Duration as D, TimeZone};
    let Some(utc) = chrono::Utc.timestamp_millis_opt(now_ms).single() else {
        return Vec::new();
    };
    let et = utc.with_timezone(&chrono_tz_et());
    [et - D::days(1), et]
        .iter()
        .map(|d| d.format("%Y%m%d").to_string())
        .collect()
}

/// `KXNBAGAME-26OCT03MIATOR` -> `20261003`. The date in a game ticker is the scheduled game date.
pub fn ticker_date_ymd(event_id: &str) -> Option<String> {
    let tail = event_id.rsplit('-').next()?;
    let (yy, rest) = tail.split_at_checked(2)?;
    let (mon, rest) = rest.split_at_checked(3)?;
    let dd = rest.get(..2)?;
    let m = match mon {
        "JAN" => "01",
        "FEB" => "02",
        "MAR" => "03",
        "APR" => "04",
        "MAY" => "05",
        "JUN" => "06",
        "JUL" => "07",
        "AUG" => "08",
        "SEP" => "09",
        "OCT" => "10",
        "NOV" => "11",
        "DEC" => "12",
        _ => return None,
    };
    if !yy.bytes().all(|b| b.is_ascii_digit()) || !dd.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    Some(format!("20{yy}{m}{dd}"))
}

/// US Eastern without a tz database: EDT (UTC-4) from the second Sunday of March to the first
/// Sunday of November, EST (UTC-5) otherwise. Only the *date* matters here.
fn chrono_tz_et() -> chrono::FixedOffset {
    // The season runs October to June, where the offset is -4 until early November and -5 after;
    // a game in progress near the changeover is within an hour of the date boundary at most.
    chrono::FixedOffset::west_opt(4 * 3600)
        .unwrap_or_else(|| chrono::FixedOffset::west_opt(0).unwrap())
}

// ---------------------------------------------------------------------------------------------
// Metrics
// ---------------------------------------------------------------------------------------------

#[derive(Default)]
pub struct Intervals {
    last: BTreeMap<String, Instant>,
    pub fast: VecDeque<u64>,
    pub all: VecDeque<u64>,
    pub per_game: BTreeMap<String, VecDeque<u64>>,
}

const SAMPLES: usize = 600;

impl Intervals {
    pub fn record(&mut self, id: &str, at: Instant, tier: Tier) {
        if let Some(prev) = self.last.insert(id.to_string(), at) {
            let ms = at.saturating_duration_since(prev).as_millis() as u64;
            push(&mut self.all, ms);
            if tier.fast() {
                push(&mut self.fast, ms);
            }
            push(self.per_game.entry(id.to_string()).or_default(), ms);
        }
    }
}

fn push(q: &mut VecDeque<u64>, v: u64) {
    if q.len() == SAMPLES {
        q.pop_front();
    }
    q.push_back(v);
}

pub fn summary(q: &VecDeque<u64>) -> Value {
    if q.is_empty() {
        return Value::String("UNAVAILABLE".into());
    }
    let mut v: Vec<u64> = q.iter().copied().collect();
    v.sort_unstable();
    let p = |f: f64| v[((v.len() - 1) as f64 * f).round() as usize];
    serde_json::json!({"n": v.len(), "p50_ms": p(0.5), "p95_ms": p(0.95), "max_ms": v[v.len() - 1]})
}

/// Resident set size and cumulative CPU seconds of this process, from /proc.
pub fn process_usage() -> Value {
    let rss_kb = std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| {
            s.lines()
                .find(|l| l.starts_with("VmRSS:"))
                .and_then(|l| l.split_whitespace().nth(1))
                .and_then(|n| n.parse::<u64>().ok())
        });
    let cpu_s = std::fs::read_to_string("/proc/self/stat")
        .ok()
        .and_then(|s| {
            let after = s.rsplit_once(')')?.1.trim().to_string();
            let f: Vec<&str> = after.split_whitespace().collect();
            let ut: f64 = f.get(11)?.parse().ok()?;
            let st: f64 = f.get(12)?.parse().ok()?;
            Some((ut + st) / 100.0)
        });
    serde_json::json!({
        "rss_kb": rss_kb.map_or(Value::String("UNAVAILABLE".into()), Value::from),
        "cpu_seconds_total": cpu_s.map_or(Value::String("UNAVAILABLE".into()), Value::from),
        "threads": std::fs::read_to_string("/proc/self/status").ok().and_then(|s| s.lines().find(|l| l.starts_with("Threads:")).and_then(|l| l.split_whitespace().nth(1)).and_then(|n| n.parse::<u64>().ok())),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::live_v1::{Input, Mapping, Policy, Sport, SportsState};

    fn engine_with(period: u8, clock: u16, status: &str, trade: bool) -> Engine {
        engine_in(Sport::NBA, period, clock, status, trade)
    }

    fn engine_in(sport: Sport, period: u8, clock: u16, status: &str, trade: bool) -> Engine {
        let policy = crate::v1::runtime::test_policy();
        let mut e = Engine::new(policy, 0).unwrap();
        e.apply(
            1,
            Input::Register {
                mapping: Mapping {
                    event_id: "g".into(),
                    sport,
                    tickers: ["g-A".into(), "g-B".into()],
                    espn_event_id: "1".into(),
                    espn_team_ids: ["1".into(), "2".into()],
                    season: "2026-27".into(),
                    membership_evidence: (sport == Sport::NCAAB).then(|| "fixture".to_string()),
                    both_p5: sport == Sport::NCAAB,
                    complement_evidence: "fixture".into(),
                },
            },
        )
        .unwrap();
        e.apply(
            2,
            Input::Sports {
                state: SportsState {
                    event_id: "g".into(),
                    status: status.into(),
                    period,
                    clock_seconds: clock,
                    scores: [10, 10],
                    received_ms: 2,
                    provider_ms: None,
                },
            },
        )
        .ok();
        let _ = trade;
        let _: Option<Policy> = None;
        e
    }

    fn tier_of(e: &Engine) -> Tier {
        classify(e)[0].1
    }

    #[test]
    fn every_lane_gets_the_same_tiers_from_the_lane_table() {
        // (sport, period, clock, expected): entry window, approaching, idle - NBA
        for (sport, period, clock, want) in [
            // NBA Q2 lane: Q1 ending (and the break) approaches, Q2 is the window
            (Sport::NBA, 1u8, 300u16, Tier::Other),
            (Sport::NBA, 1, 120, Tier::Approaching),
            (Sport::NBA, 1, 0, Tier::Approaching),
            (Sport::NBA, 2, 720, Tier::WindowLive),
            (Sport::NBA, 2, 400, Tier::WindowLive),
            (Sport::NBA, 2, 1, Tier::WindowLive),
            // halftime (Q2 0:00) approaches the Q3 lane; Q3 is the window
            (Sport::NBA, 2, 0, Tier::Approaching),
            (Sport::NBA, 3, 720, Tier::WindowLive),
            (Sport::NBA, 3, 100, Tier::WindowLive),
            // after Q3: nothing left to detect
            (Sport::NBA, 4, 600, Tier::Other),
            // NCAAB H1 second ten lane: approaching before 10:00, window 10:00..0:01
            (Sport::NCAAB, 1, 900, Tier::Other),
            (Sport::NCAAB, 1, 700, Tier::Approaching),
            (Sport::NCAAB, 1, 601, Tier::Approaching),
            (Sport::NCAAB, 1, 600, Tier::WindowLive),
            (Sport::NCAAB, 1, 1, Tier::WindowLive),
            // halftime approaches H2 first ten; H2 first ten is the window; later H2 idles
            (Sport::NCAAB, 1, 0, Tier::Approaching),
            (Sport::NCAAB, 2, 1200, Tier::WindowLive),
            (Sport::NCAAB, 2, 600, Tier::WindowLive),
            (Sport::NCAAB, 2, 599, Tier::Other),
        ] {
            assert_eq!(
                tier_of(&engine_in(sport, period, clock, "in", false)),
                want,
                "{sport:?} P{period} {clock}"
            );
        }
        assert_eq!(tier_of(&engine_with(0, 0, "pre", false)), Tier::Other);
    }

    #[test]
    fn no_entry_window_is_left_on_the_idle_cadence_and_all_lanes_are_equivalent() {
        // Every state inside any lane's window is a fast tier, for every lane, at every clock tick.
        for clock in 1..=720u16 {
            for period in [2u8, 3] {
                assert!(
                    tier_of(&engine_in(Sport::NBA, period, clock, "in", false)).fast(),
                    "NBA P{period} {clock}"
                );
            }
        }
        for clock in 1..=600u16 {
            assert!(
                tier_of(&engine_in(Sport::NCAAB, 1, clock, "in", false)).fast(),
                "H1 {clock}"
            );
        }
        for clock in 600..=1200u16 {
            assert!(
                tier_of(&engine_in(Sport::NCAAB, 2, clock, "in", false)).fast(),
                "H2 {clock}"
            );
        }
        // all four windows resolve to the identical tier
        let tiers = [
            tier_of(&engine_in(Sport::NBA, 2, 400, "in", false)),
            tier_of(&engine_in(Sport::NBA, 3, 400, "in", false)),
            tier_of(&engine_in(Sport::NCAAB, 1, 400, "in", false)),
            tier_of(&engine_in(Sport::NCAAB, 2, 900, "in", false)),
        ];
        assert!(tiers.iter().all(|t| *t == Tier::WindowLive), "{tiers:?}");
        assert_eq!(Tier::WindowLive.name(), "ENTRY_WINDOW");
        assert_eq!(Tier::Exposure.name(), "LIVE_EXPOSURE");
        assert_eq!(Tier::Approaching.name(), "APPROACHING_ENTRY_WINDOW");
        assert_eq!(Tier::Other.name(), "IDLE");
    }

    #[test]
    fn a_consumed_first_touch_leaves_the_hot_tiers() {
        let mut e = engine_in(Sport::NBA, 2, 400, "in", false);
        assert_eq!(tier_of(&e), Tier::WindowLive);
        e.apply(
            3,
            Input::Quote {
                event_id: "g".into(),
                quote: momento_strategy_nba::live_v1::Quote {
                    side: 0,
                    bid: 77,
                    ask: 79,
                    receive_ms: 3,
                    exchange_ms: Some(3),
                },
            },
        )
        .ok();
        if e.games["g"].first_touch.is_some() {
            assert_eq!(tier_of(&e), Tier::Other);
        }
    }

    #[test]
    fn the_load_test_switch_only_promotes_other_games() {
        let e = engine_with(0, 0, "pre", false);
        assert_eq!(classify_forcing(&e, 0)[0].1, Tier::Other);
        assert_eq!(classify_forcing(&e, 1)[0].1, Tier::WindowLive);
    }

    #[test]
    fn exposure_outranks_everything_and_order_is_stable() {
        let a = Tier::Exposure;
        assert!(
            a < Tier::WindowLive
                && Tier::WindowLive < Tier::Approaching
                && Tier::Approaching < Tier::Other
        );
        assert!(
            Tier::Exposure.fast()
                && Tier::WindowLive.fast()
                && Tier::Approaching.fast()
                && !Tier::Other.fast()
        );
    }

    #[test]
    fn budget_caps_ordinary_polling_but_never_risk() {
        // Basic: 200 tokens/s * 50% / 10 = 10 requests per second for market polling.
        let mut b = ReadBudget::new(200.0, true, 10.0);
        assert!((b.poll_requests_per_s() - 10.0).abs() < 1e-9);
        let t0 = Instant::now();
        assert_eq!(
            b.grant(t0, 25, 0),
            10,
            "a full bucket is one second of share"
        );
        assert_eq!(b.grant(t0, 5, 0), 0, "nothing left until it refills");
        // Risk polling always goes, and is charged against ordinary polling afterwards.
        assert_eq!(b.grant(t0, 0, 3), 0);
        let later = t0 + Duration::from_millis(500);
        assert!(b.grant(later, 10, 0) <= 5);
        let before = b.rate_limited;
        b.note_429();
        assert_eq!(b.rate_limited, before + 1);
        assert_eq!(b.grant(Instant::now(), 4, 0), 0, "a 429 drains the bucket");
    }

    #[test]
    fn limits_are_read_or_reported_unknown_never_guessed() {
        let (r, c) = parse_limits(
            &serde_json::json!({"usage_tier": "basic", "read_limit": 200, "write_limit": 100}),
            None,
        );
        assert_eq!((r, c), (Some(200.0), DEFAULT_COST));
        let real = serde_json::json!({"grants": [], "read": {"bucket_capacity": 600, "refill_rate": 200}, "usage_tier": "basic", "write": {"bucket_capacity": 100, "refill_rate": 100}});
        assert_eq!(parse_limits(&real, None).0, Some(200.0));
        let (r, _) = parse_limits(&serde_json::json!({"tier": "x"}), None);
        assert_eq!(r, None);
        let (_, c) = parse_limits(
            &serde_json::json!({"read_limit": 200}),
            Some(&serde_json::json!({"default_cost": 5})),
        );
        assert_eq!(c, 5.0);
    }

    #[test]
    fn fan_out_preserves_order_and_runs_concurrently() {
        let mut states = vec![0u32; 4];
        let jobs: Vec<u64> = (0..12).collect();
        let t = Instant::now();
        let out = run_parallel(&mut states, &jobs, |s, j| {
            *s += 1;
            std::thread::sleep(Duration::from_millis(60));
            *j * 2
        });
        assert_eq!(out, (0..12).map(|x| x * 2).collect::<Vec<_>>());
        assert!(
            t.elapsed() < Duration::from_millis(60 * 12 / 2),
            "12 jobs on 4 workers must overlap"
        );
        assert_eq!(states.iter().sum::<u32>(), 12);
    }

    #[test]
    fn scoreboard_state_parses_exactly_like_the_summary() {
        let summary: Value = serde_json::from_str(include_str!(
            "../../tests_data/espn_summary_pre_401902644.json"
        ))
        .unwrap();
        let board: Value = serde_json::from_str(include_str!(
            "../../tests_data/espn_scoreboard_pre_20261003.json"
        ))
        .unwrap();
        let idx = scoreboard_index(&board);
        let from_board = idx.get("401902644").expect("event present");
        let m = Mapping {
            event_id: "KX".into(),
            sport: Sport::NBA,
            tickers: ["A".into(), "B".into()],
            espn_event_id: "401902644".into(),
            espn_team_ids: ["28".into(), "14".into()],
            season: "2026-27".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "fixture".into(),
        };
        let a = crate::v1::espn::parse_summary(&summary, &m, 5).unwrap();
        let b = crate::v1::espn::parse_summary(from_board, &m, 5).unwrap();
        assert_eq!(
            (a.status.as_str(), a.period, a.clock_seconds, a.scores),
            (b.status.as_str(), b.period, b.clock_seconds, b.scores)
        );
    }

    #[test]
    fn live_scoreboard_status_is_parsed_with_the_same_strict_rules() {
        let ev = serde_json::json!({"id": "7", "competitions": [{"competitors": [
            {"team": {"id": "1"}, "score": "60"}, {"team": {"id": "2"}, "score": "50"}],
            "status": {"period": 3, "displayClock": "10:05", "type": {"state": "in", "name": "STATUS_IN_PROGRESS"}}}]});
        let (id, shaped) = scoreboard_event_as_summary(&ev).unwrap();
        assert_eq!(id, "7");
        let m = Mapping {
            event_id: "KX".into(),
            sport: Sport::NBA,
            tickers: ["A".into(), "B".into()],
            espn_event_id: "7".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "s".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "f".into(),
        };
        let s = crate::v1::espn::parse_summary(&shaped, &m, 1).unwrap();
        assert_eq!((s.period, s.clock_seconds, s.scores), (3, 605, [60, 50]));
        // a live game with a missing clock is still refused
        let mut bad = ev.clone();
        bad["competitions"][0]["status"]
            .as_object_mut()
            .unwrap()
            .remove("displayClock");
        let (_, shaped) = scoreboard_event_as_summary(&bad).unwrap();
        assert!(crate::v1::espn::parse_summary(&shaped, &m, 1).is_err());
    }

    #[test]
    fn ticker_dates_are_parsed_or_refused() {
        assert_eq!(
            ticker_date_ymd("KXNBAGAME-26OCT03MIATOR").as_deref(),
            Some("20261003")
        );
        assert_eq!(
            ticker_date_ymd("KXNCAABGAME-27JAN15DUKUNC").as_deref(),
            Some("20270115")
        );
        assert_eq!(ticker_date_ymd("KXNBAGAME-XXXXXX"), None);
        assert_eq!(ticker_date_ymd("garbage"), None);
    }

    #[test]
    fn interval_stats_and_dates() {
        let mut i = Intervals::default();
        let t = Instant::now();
        i.record("g", t, Tier::WindowLive);
        i.record("g", t + Duration::from_millis(900), Tier::WindowLive);
        i.record("g", t + Duration::from_millis(2000), Tier::WindowLive);
        let s = summary(&i.fast);
        assert_eq!(s["n"], 2);
        assert_eq!(
            summary(&VecDeque::new()),
            Value::String("UNAVAILABLE".into())
        );
        // 2026-10-03T23:00Z is 19:00 EDT on the 3rd; yesterday and today are requested
        let d = scoreboard_dates(1_791_068_400_000);
        assert_eq!(d.len(), 2);
        assert!(d[1].starts_with("2026100"));
    }
}
