//! REST-vs-WebSocket FIRST79 comparison. Pure bookkeeping: it never feeds the strategy, takes a
//! trade slot, or touches P&L. A quote seen only on the WebSocket is market-data evidence, never a
//! fill.
//!
//! The FIRST79 condition mirrors the live reducer exactly: the first quote in which either side's
//! midpoint is at least 79 cents (`mid2 >= 158`) while the game is in progress. Whether that touch
//! fell inside the entry window is recorded separately, because a touch outside the window is a
//! blocker, not an opportunity.
//!
//! The WebSocket tape is only a yardstick when it is trustworthy. A game whose WS history has a
//! gap, reconnect, resync or an unsynced start is classified `HISTORY_UNCERTAIN` and excluded from
//! every claim about REST accuracy.

use std::collections::{BTreeMap, VecDeque};

use serde::{Deserialize, Serialize};

pub const FIRST79_MID2: i64 = 158;
/// The earliest stop trigger: opponent BEST BID >= 32c (HIGH bucket; LOW is 34c).
pub const STOP_BID_CENTS: i64 = 32;
/// REST is "effectively on time" within this many milliseconds of the WebSocket touch.
pub const ON_TIME_TOLERANCE_MS: i64 = 1_500;
pub const ABANDON_MID2: i64 = 173; // ask > 86 shows as mid2 >= 173 only roughly; diagnostic only

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub enum Source {
    #[serde(rename = "KALSHI_WS")]
    Ws,
    #[serde(rename = "REST_OBSERVED")]
    Rest,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Touch {
    pub t_ms: i64,
    pub side: usize,
    pub bid_cc: i64,
    pub ask_cc: i64,
    pub mid2: i64,
    pub period: u8,
    pub clock: u16,
    pub in_window: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Class {
    /// REST observed the qualifying state within the tolerance, at the same price level.
    Exact,
    /// REST eventually saw >= 78 but materially after the WebSocket did.
    RestLate,
    /// REST's first qualifying observation was already at a worse price level (79/80/81/82/>=85).
    RestPriceLate,
    /// The touch came and went before REST sampled it.
    RestMissedTouch,
    /// REST attributed "first" to a later or different touch than the WebSocket proves.
    RestFalseFirst,
    /// The WebSocket tape itself is unreliable here; excluded from accuracy claims.
    HistoryUncertain,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Classification {
    pub game: String,
    pub class: Class,
    pub ws_first: Touch,
    pub rest_first: Option<Touch>,
    pub rest_detection_delay_ms: Option<i64>,
    pub ws_trusted: bool,
    /// WS book at the moment REST detected (or at classification when REST never did).
    pub ws_bid_cc_at_detection: Option<i64>,
    pub ws_ask_cc_at_detection: Option<i64>,
    pub ws_mid2_at_detection: Option<i64>,
    pub rest_first_price_level_cents: Option<i64>,
    pub maker_78_still_realistic: Option<bool>,
    pub reached_79: Option<bool>,
    pub reached_80: Option<bool>,
    pub reached_81: Option<bool>,
    pub reached_82: Option<bool>,
    pub at_or_past_abandon_85: Option<bool>,
    pub q3_ended_at_detection: Option<bool>,
    pub delay_changed_entry_eligibility: Option<bool>,
    pub q3_clock_bucket: String,
    pub live_games: usize,
    pub rest_interval_ms: Option<u64>,
    pub ws_updates_prior_60s: u64,
    pub classified_at_ms: i64,
}

#[derive(Clone, Debug, Serialize)]
pub struct TapeRow {
    pub t: i64,
    pub src: Source,
    pub game: String,
    pub side: usize,
    pub bid_cc: Option<i64>,
    pub ask_cc: Option<i64>,
    pub mid2: Option<i64>,
    pub seq: Option<u64>,
    pub synced: bool,
    pub period: Option<u8>,
    pub clock: Option<u16>,
    pub status: Option<String>,
    /// COMPLETE / UNCERTAIN for the *engine's* history flag at the time (REST rows).
    pub history: Option<&'static str>,
}

fn bucket(period: u8, clock: u16) -> &'static str {
    if period != 3 {
        return "OUTSIDE_Q3";
    }
    match clock {
        541..=720 => "Q3_12:00-9:00",
        361..=540 => "Q3_9:00-6:00",
        181..=360 => "Q3_6:00-3:00",
        _ => "Q3_3:00-0:00",
    }
}

#[derive(Clone, Copy, Debug)]
pub struct WindowRule {
    pub nba: bool,
}

impl WindowRule {
    /// Inside ANY lane's entry window for this sport (Q2 or Q3; H1 second ten or H2 first ten).
    fn in_window(&self, status: &str, period: u8, clock: u16) -> bool {
        use momento_strategy_nba::live_v1::{LaneTable, Sport, SportsState};
        let s = SportsState {
            event_id: String::new(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: 0,
            provider_ms: None,
        };
        let sport = if self.nba { Sport::NBA } else { Sport::NCAAB };
        LaneTable::default().classify(sport, &s).is_some()
    }

    fn ended(&self, status: &str, period: u8, clock: u16) -> bool {
        status == "post"
            || if self.nba {
                period > 3 || (period == 3 && clock == 0)
            } else {
                period > 2 || (period == 2 && clock < 600)
            }
    }
}

#[derive(Default)]
struct Sports {
    status: String,
    period: u8,
    clock: u16,
    seen_pre: bool,
}

pub struct GameCmp {
    pub game: String,
    rule: WindowRule,
    sports: Option<Sports>,
    in_game: bool,
    ws: [Option<(i64, i64)>; 2],
    ws_synced: [bool; 2],
    /// Set when WS evidence became unreliable while the game was (or was about to be) in progress.
    trust_broken: Option<&'static str>,
    ws_first: Option<Touch>,
    /// First opponent-of-the-first-touch BEST BID >= 32c (the earliest stop trigger) seen after the touch.
    ws_stop_b_ms: Option<i64>,
    rest_stop_b_ms: Option<i64>,
    ws_first_trusted: bool,
    ws_touch_ended_ms: Option<i64>,
    rest_first: Option<Touch>,
    rest_samples: VecDeque<i64>,
    ws_update_times: VecDeque<i64>,
    pub classified: Option<Classification>,
}

impl GameCmp {
    pub fn new(game: &str, nba: bool) -> Self {
        Self {
            game: game.into(),
            rule: WindowRule { nba },
            sports: None,
            in_game: false,
            ws: [None, None],
            ws_synced: [false, false],
            trust_broken: None,
            ws_first: None,
            ws_stop_b_ms: None,
            rest_stop_b_ms: None,
            ws_first_trusted: false,
            ws_touch_ended_ms: None,
            rest_first: None,
            rest_samples: VecDeque::new(),
            ws_update_times: VecDeque::new(),
            classified: None,
        }
    }

    fn status(&self) -> (&str, u8, u16) {
        self.sports
            .as_ref()
            .map(|s| (s.status.as_str(), s.period, s.clock))
            .unwrap_or(("", 0, 0))
    }

    pub fn on_sports(&mut self, status: &str, period: u8, clock: u16) {
        let first = self.sports.is_none();
        let s = self.sports.get_or_insert_with(Sports::default);
        let was_in = self.in_game;
        if status == "pre" {
            s.seen_pre = true;
        }
        s.status = status.into();
        s.period = period;
        s.clock = clock;
        self.in_game = status == "in";
        if self.in_game && !was_in && self.ws_first.is_none() && self.trust_broken.is_none() {
            // The game just started: WS history is only knowable if we watched it start, with
            // both books in sync at that moment.
            let seen_pre = self.sports.as_ref().is_some_and(|s| s.seen_pre);
            if !seen_pre || first {
                self.trust_broken = Some("GAME_FIRST_OBSERVED_IN_PROGRESS");
            } else if !(self.ws_synced[0] && self.ws_synced[1]) {
                self.trust_broken = Some("WS_NOT_SYNCED_AT_GAME_START");
            }
        }
    }

    /// The WebSocket stopped being trustworthy (gap, disconnect, resync, malformed, mismatch).
    pub fn on_ws_uncertain(&mut self, reason: &'static str) {
        self.ws_synced = [false, false];
        if self.ws_first.is_none()
            && (self.in_game
                || self
                    .sports
                    .as_ref()
                    .is_some_and(|s| s.seen_pre && s.status == "pre"))
        {
            // An outage in the pre-game hours is harmless if both books are back in sync by the
            // time the game starts (checked at start); inside the game it is not recoverable.
            if self.in_game {
                self.trust_broken = Some(reason);
            }
        }
    }

    pub fn on_ws_synced(&mut self, side: usize) {
        self.ws_synced[side] = true;
    }

    pub fn on_ws(
        &mut self,
        t_ms: i64,
        side: usize,
        bid_cc: Option<i64>,
        ask_cc: Option<i64>,
        synced: bool,
    ) {
        self.ws_synced[side] = synced;
        self.ws_update_times.push_back(t_ms);
        while self
            .ws_update_times
            .front()
            .is_some_and(|x| t_ms - *x > 60_000)
        {
            self.ws_update_times.pop_front();
        }
        self.ws[side] = match (bid_cc, ask_cc) {
            (Some(b), Some(a)) => Some((b, a)),
            _ => None,
        };
        let Some((b, a)) = self.ws[side] else { return };
        let mid2 = (b + a) / 100;
        let (status, period, clock) = {
            let (a, b, c) = self.status();
            (a.to_string(), b, c)
        };
        let status = status.as_str();
        if let Some(f) = &self.ws_first
            && f.side != side
            && synced
            && b >= STOP_BID_CENTS * 100
            && self.ws_stop_b_ms.is_none()
        {
            self.ws_stop_b_ms = Some(t_ms);
        }
        if self.ws_first.is_some() {
            if mid2 < FIRST79_MID2
                && self.ws_touch_ended_ms.is_none()
                && self.ws_first.as_ref().is_some_and(|f| f.side == side)
            {
                self.ws_touch_ended_ms = Some(t_ms);
            }
            return;
        }
        if synced && self.in_game && mid2 >= FIRST79_MID2 {
            let trusted = self.trust_broken.is_none();
            self.ws_first_trusted = trusted;
            self.ws_first = Some(Touch {
                t_ms,
                side,
                bid_cc: b,
                ask_cc: a,
                mid2,
                period,
                clock,
                in_window: self.rule.in_window(status, period, clock),
            });
        }
    }

    pub fn on_rest(&mut self, t_ms: i64, side: usize, bid_c: i64, ask_c: i64) {
        self.rest_samples.push_back(t_ms);
        while self.rest_samples.len() > 400 {
            self.rest_samples.pop_front();
        }
        if let Some(f) = &self.ws_first
            && f.side != side
            && bid_c >= STOP_BID_CENTS
            && self.rest_stop_b_ms.is_none()
            && t_ms >= f.t_ms
        {
            self.rest_stop_b_ms = Some(t_ms);
        }
        if self.rest_first.is_some() || !self.in_game {
            return;
        }
        let mid2 = bid_c + ask_c;
        if mid2 >= FIRST79_MID2 {
            let (status, period, clock) = {
                let (a, b, c) = self.status();
                (a.to_string(), b, c)
            };
            let status = status.as_str();
            self.rest_first = Some(Touch {
                t_ms,
                side,
                bid_cc: bid_c * 100,
                ask_cc: ask_c * 100,
                mid2,
                period,
                clock,
                in_window: self.rule.in_window(status, period, clock),
            });
        }
    }

    /// First WS / REST observation of the opponent best bid >= 32c (the earliest stop trigger) after the first touch.
    pub fn first_ws_stop_b_ms(&self) -> Option<i64> {
        self.ws_stop_b_ms
    }

    pub fn first_rest_stop_b_ms(&self) -> Option<i64> {
        self.rest_stop_b_ms
    }

    pub fn ws_trust(&self) -> Option<&'static str> {
        self.trust_broken
    }

    pub fn ws_first(&self) -> Option<&Touch> {
        self.ws_first.as_ref()
    }

    pub fn rest_first(&self) -> Option<&Touch> {
        self.rest_first.as_ref()
    }

    /// Decide the classification as soon as it is decidable. `live_games` and `rest_interval_ms`
    /// are context only.
    pub fn poll(
        &mut self,
        now_ms: i64,
        live_games: usize,
        rest_interval_ms: Option<u64>,
    ) -> Option<Classification> {
        if self.classified.is_some() {
            return None;
        }
        let ws_first = self.ws_first.clone()?;
        let trusted = self.ws_first_trusted && self.trust_broken.is_none();
        let (status, period, clock) = {
            let (a, b, c) = self.status();
            (a.to_string(), b, c)
        };
        let ended = self.rule.ended(&status, period, clock);
        let (class, rest_first, detect_t): (Class, Option<Touch>, i64);
        if !self.ws_first_trusted {
            class = Class::HistoryUncertain;
            rest_first = self.rest_first.clone();
            detect_t = now_ms;
        } else if let Some(r) = self.rest_first.clone() {
            let delay = r.t_ms - ws_first.t_ms;
            let level = |m: i64| m / 2;
            class = if r.side != ws_first.side || r.in_window != ws_first.in_window {
                Class::RestFalseFirst
            } else if level(r.mid2) > level(ws_first.mid2) {
                Class::RestPriceLate
            } else if delay > ON_TIME_TOLERANCE_MS {
                Class::RestLate
            } else {
                Class::Exact
            };
            detect_t = r.t_ms;
            rest_first = Some(r);
        } else if let Some(end) = self.ws_touch_ended_ms
            && self.rest_samples.iter().any(|t| *t > end)
        {
            // The touch ended and REST has since sampled the market without ever seeing it.
            class = Class::RestMissedTouch;
            rest_first = None;
            detect_t = now_ms;
        } else if ended {
            class = Class::RestMissedTouch;
            rest_first = None;
            detect_t = now_ms;
        } else {
            return None;
        }
        let ws_now = self.ws[ws_first.side];
        let mid2_now = ws_now.map(|(b, a)| (b + a) / 100);
        let c = Classification {
            game: self.game.clone(),
            class,
            rest_detection_delay_ms: rest_first.as_ref().map(|r| r.t_ms - ws_first.t_ms),
            rest_first_price_level_cents: rest_first.as_ref().map(|r| r.mid2 / 2),
            ws_first: ws_first.clone(),
            rest_first,
            ws_trusted: trusted || self.ws_first_trusted,
            ws_bid_cc_at_detection: ws_now.map(|x| x.0),
            ws_ask_cc_at_detection: ws_now.map(|x| x.1),
            ws_mid2_at_detection: mid2_now,
            maker_78_still_realistic: ws_now.map(|(b, a)| b <= 7_800 && a > 7_800),
            reached_79: mid2_now.map(|m| m >= 158),
            reached_80: mid2_now.map(|m| m >= 160),
            reached_81: mid2_now.map(|m| m >= 162),
            reached_82: mid2_now.map(|m| m >= 164),
            at_or_past_abandon_85: mid2_now.map(|m| m >= ABANDON_MID2),
            q3_ended_at_detection: Some(ended),
            delay_changed_entry_eligibility: mid2_now
                .map(|m| m >= ABANDON_MID2 || ended || m >= 164 && class != Class::Exact),
            q3_clock_bucket: bucket(ws_first.period, ws_first.clock).to_string(),
            live_games,
            rest_interval_ms,
            ws_updates_prior_60s: self.ws_update_times.len() as u64,
            classified_at_ms: detect_t.max(now_ms),
        };
        self.classified = Some(c.clone());
        Some(c)
    }
}

// ---------------------------------------------------------------------------------------------
// Aggregates and reports
// ---------------------------------------------------------------------------------------------

#[derive(Default, Clone, Debug, Serialize)]
pub struct Counters {
    pub ws_first79: u64,
    pub rest_first79: u64,
    pub exact: u64,
    pub late: u64,
    pub price_late: u64,
    pub missed: u64,
    pub false_first: u64,
    pub uncertain: u64,
    pub delays_ms: Vec<i64>,
}

impl Counters {
    pub fn add(&mut self, c: &Classification) {
        self.ws_first79 += 1;
        if c.rest_first.is_some() {
            self.rest_first79 += 1;
        }
        match c.class {
            Class::Exact => self.exact += 1,
            Class::RestLate => self.late += 1,
            Class::RestPriceLate => self.price_late += 1,
            Class::RestMissedTouch => self.missed += 1,
            Class::RestFalseFirst => self.false_first += 1,
            Class::HistoryUncertain => self.uncertain += 1,
        }
        if c.class != Class::HistoryUncertain
            && let Some(d) = c.rest_detection_delay_ms
        {
            self.delays_ms.push(d);
        }
    }

    pub fn trusted(&self) -> u64 {
        self.ws_first79 - self.uncertain
    }

    pub fn delay_pct(&self, p: f64) -> Option<i64> {
        if self.delays_ms.is_empty() {
            return None;
        }
        let mut v = self.delays_ms.clone();
        v.sort_unstable();
        Some(v[((v.len() - 1) as f64 * p).round() as usize])
    }
}

/// One simulated sampling cadence over the recorded WebSocket path of one game.
#[derive(Clone, Debug, Serialize)]
pub struct CadenceResult {
    pub cadence_ms: i64,
    pub detected: bool,
    pub delay_ms: Option<i64>,
    pub observed_mid2: Option<i64>,
    pub same_side: Option<bool>,
    pub at_or_past_85: Option<bool>,
    pub maker_78_available: Option<bool>,
}

/// A step function of one side's best bid/ask over time.
#[derive(Clone, Debug)]
pub struct SidePath {
    pub points: Vec<(i64, i64, i64)>, // (t_ms, bid_cc, ask_cc), ascending in t
}

impl SidePath {
    pub fn at(&self, t: i64) -> Option<(i64, i64)> {
        let i = self.points.partition_point(|p| p.0 <= t);
        if i == 0 {
            None
        } else {
            Some((self.points[i - 1].1, self.points[i - 1].2))
        }
    }
}

/// Replay what a sampler with period `cadence_ms` would have observed, against the same path.
/// `from_ms`..`to_ms` bounds the in-game span; the sampling grid is anchored at `from_ms`.
pub fn simulate_cadence(
    sides: &[SidePath; 2],
    from_ms: i64,
    to_ms: i64,
    cadence_ms: i64,
    ws_first: &Touch,
) -> CadenceResult {
    let mut r = CadenceResult {
        cadence_ms,
        detected: false,
        delay_ms: None,
        observed_mid2: None,
        same_side: None,
        at_or_past_85: None,
        maker_78_available: None,
    };
    if cadence_ms <= 0 {
        // event-driven: sees every change, exactly at the touch
        r.detected = true;
        r.delay_ms = Some(0);
        r.observed_mid2 = Some(ws_first.mid2);
        r.same_side = Some(true);
        r.at_or_past_85 = Some(ws_first.mid2 >= ABANDON_MID2);
        r.maker_78_available = Some(ws_first.bid_cc <= 7_800 && ws_first.ask_cc > 7_800);
        return r;
    }
    let mut t = from_ms + ((ws_first.t_ms - from_ms).max(0) / cadence_ms) * cadence_ms;
    while t <= to_ms {
        if t >= ws_first.t_ms - cadence_ms {
            for (side, path) in sides.iter().enumerate() {
                if let Some((b, a)) = path.at(t) {
                    let mid2 = (b + a) / 100;
                    if t >= ws_first.t_ms && mid2 >= FIRST79_MID2 {
                        r.detected = true;
                        r.delay_ms = Some(t - ws_first.t_ms);
                        r.observed_mid2 = Some(mid2);
                        r.same_side = Some(side == ws_first.side);
                        r.at_or_past_85 = Some(mid2 >= ABANDON_MID2);
                        r.maker_78_available = Some(b <= 7_800 && a > 7_800);
                        return r;
                    }
                }
            }
        }
        t += cadence_ms;
    }
    r
}

pub fn report_markdown(
    day: &str,
    c: &Counters,
    rows: &[Classification],
    cadence: &BTreeMap<i64, Vec<CadenceResult>>,
    games_monitored: usize,
    games_trusted: usize,
) -> String {
    let pct = |n: u64, d: u64| {
        if d == 0 {
            "UNAVAILABLE".to_string()
        } else {
            format!("{:.1}%", n as f64 * 100.0 / d as f64)
        }
    };
    let trusted = c.trusted();
    let level = |lv: i64| {
        rows.iter()
            .filter(|r| {
                r.class != Class::HistoryUncertain && r.rest_first_price_level_cents == Some(lv)
            })
            .count()
    };
    let ge85 = rows
        .iter()
        .filter(|r| {
            r.class != Class::HistoryUncertain
                && r.rest_first
                    .as_ref()
                    .is_some_and(|x| x.mid2 >= ABANDON_MID2)
        })
        .count();
    let changed = rows
        .iter()
        .filter(|r| {
            r.class != Class::HistoryUncertain && r.delay_changed_entry_eligibility == Some(true)
        })
        .count();
    let mut s = String::new();
    s.push_str(&format!("# WS vs REST FIRST79 report {day}\n\n"));
    s.push_str("Research telemetry only: WebSocket quotes are market-data evidence, never fills. Games whose WebSocket history is uncertain are excluded from every accuracy claim.\n\n");
    s.push_str("## Coverage\n\n");
    s.push_str(&format!("| games monitored | games with trustworthy complete WS history | FIRST79 events (WS) | trustworthy | history uncertain |\n|---|---|---|---|---|\n| {games_monitored} | {games_trusted} | {} | {trusted} | {} |\n\n", c.ws_first79, c.uncertain));
    s.push_str("## REST accuracy (trustworthy events only)\n\n");
    s.push_str(&format!("| REST detected | effectively on time | REST_LATE | REST_PRICE_LATE | REST_MISSED_TOUCH | REST_FALSE_FIRST |\n|---|---|---|---|---|---|\n| {} | {} ({}) | {} | {} | {} ({}) | {} |\n\n", c.rest_first79, c.exact, pct(c.exact, trusted), c.late, c.price_late, c.missed, pct(c.missed, trusted), c.false_first));
    s.push_str(&format!(
        "Detection delay (ms): median {} · p95 {} · max {}\n\n",
        c.delay_pct(0.5)
            .map_or("UNAVAILABLE".into(), |x| x.to_string()),
        c.delay_pct(0.95)
            .map_or("UNAVAILABLE".into(), |x| x.to_string()),
        c.delay_pct(1.0)
            .map_or("UNAVAILABLE".into(), |x| x.to_string())
    ));
    s.push_str("## First REST-observed price level\n\n| 78 | 79 | 80 | 81 | 82 | >=85 |\n|---|---|---|---|---|---|\n");
    s.push_str(&format!(
        "| {} | {} | {} | {} | {} | {} |\n\n",
        level(78),
        level(79),
        level(80),
        level(81),
        level(82),
        ge85
    ));
    s.push_str(&format!(
        "Opportunities where REST delay changed theoretical entry eligibility: {changed}\n\n"
    ));
    s.push_str("## Simulated sampling cadence on the recorded WebSocket path\n\n| cadence | games | detected | missed | median delay ms | already >=85 | 78c maker available |\n|---|---|---|---|---|---|---|\n");
    for (cad, v) in cadence {
        let det: Vec<&CadenceResult> = v.iter().filter(|x| x.detected).collect();
        let mut d: Vec<i64> = det.iter().filter_map(|x| x.delay_ms).collect();
        d.sort_unstable();
        let med = d
            .get(d.len() / 2)
            .map_or("UNAVAILABLE".to_string(), |x| x.to_string());
        let past = det.iter().filter(|x| x.at_or_past_85 == Some(true)).count();
        let maker = det
            .iter()
            .filter(|x| x.maker_78_available == Some(true))
            .count();
        let label = if *cad <= 0 {
            "event-driven WS".to_string()
        } else {
            format!("{} s REST", *cad as f64 / 1000.0)
        };
        s.push_str(&format!(
            "| {label} | {} | {} | {} | {med} | {past} | {maker} |\n",
            v.len(),
            det.len(),
            v.len() - det.len()
        ));
    }
    s.push_str("\n## Events\n\n| game | class | ws touch | rest touch | delay ms | ws mid2 | rest mid2 | clock bucket | live games |\n|---|---|---|---|---|---|---|---|---|\n");
    for r in rows {
        s.push_str(&format!(
            "| {} | {:?} | {} | {} | {} | {} | {} | {} | {} |\n",
            r.game,
            r.class,
            r.ws_first.t_ms,
            r.rest_first
                .as_ref()
                .map_or("—".into(), |x| x.t_ms.to_string()),
            r.rest_detection_delay_ms
                .map_or("—".into(), |x| x.to_string()),
            r.ws_first.mid2,
            r.rest_first
                .as_ref()
                .map_or("—".into(), |x| x.mid2.to_string()),
            r.q3_clock_bucket,
            r.live_games
        ));
    }
    s
}

pub fn report_csv(rows: &[Classification]) -> String {
    let mut s = String::from(
        "game,class,ws_first_ms,ws_side,ws_mid2,rest_first_ms,rest_side,rest_mid2,delay_ms,trusted,ws_bid_cc_at_detection,ws_mid2_at_detection,maker_78_realistic,reached_79,reached_80,reached_81,reached_82,past_85,q3_ended,eligibility_changed,clock_bucket,live_games,rest_interval_ms,ws_updates_prior_60s\n",
    );
    let o = |b: Option<bool>| b.map_or(String::new(), |x| x.to_string());
    let n = |v: Option<i64>| v.map_or(String::new(), |x| x.to_string());
    for r in rows {
        s.push_str(&format!(
            "{},{:?},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}\n",
            r.game,
            r.class,
            r.ws_first.t_ms,
            r.ws_first.side,
            r.ws_first.mid2,
            n(r.rest_first.as_ref().map(|x| x.t_ms)),
            n(r.rest_first.as_ref().map(|x| x.side as i64)),
            n(r.rest_first.as_ref().map(|x| x.mid2)),
            n(r.rest_detection_delay_ms),
            r.ws_trusted,
            n(r.ws_bid_cc_at_detection),
            n(r.ws_mid2_at_detection),
            o(r.maker_78_still_realistic),
            o(r.reached_79),
            o(r.reached_80),
            o(r.reached_81),
            o(r.reached_82),
            o(r.at_or_past_abandon_85),
            o(r.q3_ended_at_detection),
            o(r.delay_changed_entry_eligibility),
            r.q3_clock_bucket,
            r.live_games,
            r.rest_interval_ms.map_or(String::new(), |x| x.to_string()),
            r.ws_updates_prior_60s
        ));
    }
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A game that starts being watched pre-game with both WS books synced.
    fn game() -> GameCmp {
        let mut g = GameCmp::new("G", true);
        g.on_sports("pre", 0, 0);
        g.on_ws(1_000, 0, Some(5_000), Some(5_200), true);
        g.on_ws(1_000, 1, Some(4_800), Some(5_000), true);
        g.on_sports("in", 3, 600);
        g
    }

    /// cents-level helper: both sources in the same units where needed
    fn ws(g: &mut GameCmp, t: i64, side: usize, bid_c: i64, ask_c: i64) {
        g.on_ws(t, side, Some(bid_c * 100), Some(ask_c * 100), true);
    }

    #[test]
    fn exact_when_rest_sees_the_touch_within_tolerance_at_the_same_price() {
        let mut g = game();
        ws(&mut g, 10_000, 0, 78, 80); // mid2 156 = 78c
        assert!(g.ws_first().is_some());
        g.on_rest(10_700, 0, 78, 80);
        let c = g.poll(10_700, 3, Some(1_000)).unwrap();
        assert_eq!(c.class, Class::Exact);
        assert_eq!(c.rest_detection_delay_ms, Some(700));
        assert!(c.ws_first.in_window);
    }

    #[test]
    fn rest_late_when_it_sees_the_same_level_but_much_later() {
        let mut g = game();
        ws(&mut g, 10_000, 0, 78, 80);
        ws(&mut g, 14_000, 0, 78, 80);
        g.on_rest(18_000, 0, 78, 80);
        let c = g.poll(18_000, 1, Some(10_000)).unwrap();
        assert_eq!(c.class, Class::RestLate);
        assert_eq!(c.rest_detection_delay_ms, Some(8_000));
    }

    #[test]
    fn price_late_when_rest_first_sees_80_after_the_ws_touched_78() {
        let mut g = game();
        ws(&mut g, 10_000, 0, 78, 80);
        ws(&mut g, 12_000, 0, 79, 81);
        g.on_rest(12_500, 0, 79, 81); // mid2 160 = 80c
        let c = g.poll(12_500, 1, None).unwrap();
        assert_eq!(c.class, Class::RestPriceLate);
        assert_eq!(c.rest_first_price_level_cents, Some(80));
        assert_eq!(c.reached_80, Some(true));
        assert_eq!(
            c.maker_78_still_realistic,
            Some(false),
            "bid already above 78"
        );
    }

    #[test]
    fn a_touch_that_reverses_before_rest_samples_is_a_missed_touch() {
        let mut g = game();
        ws(&mut g, 10_000, 0, 78, 80);
        ws(&mut g, 10_900, 0, 74, 76); // back below 78
        assert!(
            g.poll(11_000, 1, None).is_none(),
            "undecidable until REST has sampled afterwards"
        );
        g.on_rest(11_500, 0, 74, 76);
        let c = g.poll(11_500, 1, None).unwrap();
        assert_eq!(c.class, Class::RestMissedTouch);
        assert!(c.rest_first.is_none());
    }

    #[test]
    fn false_first_when_rest_attributes_first_to_the_other_side_or_to_a_later_window() {
        let mut g = game();
        ws(&mut g, 10_000, 0, 78, 80);
        ws(&mut g, 10_500, 1, 21, 23);
        g.on_rest(11_000, 1, 78, 80); // REST sees the *other* team at 78 first
        let c = g.poll(11_000, 1, None).unwrap();
        assert_eq!(c.class, Class::RestFalseFirst);
        // an earlier touch outside the entry window that REST never saw
        let mut h = GameCmp::new("H", true);
        h.on_sports("pre", 0, 0);
        h.on_ws(1_000, 0, Some(5_000), Some(5_200), true);
        h.on_ws(1_000, 1, Some(4_800), Some(5_000), true);
        h.on_sports("in", 1, 300);
        ws(&mut h, 20_000, 0, 78, 80); // Q1: outside every lane window
        assert!(!h.ws_first().unwrap().in_window);
        h.on_sports("in", 3, 500);
        h.on_rest(60_000, 0, 78, 80); // REST's first is now in Q3
        let c = h.poll(60_000, 1, None).unwrap();
        assert_eq!(c.class, Class::RestFalseFirst);
    }

    #[test]
    fn a_ws_gap_during_the_game_makes_the_history_uncertain_and_excludes_it() {
        let mut g = game();
        g.on_ws_uncertain("WS_GAP");
        ws(&mut g, 10_000, 0, 78, 80);
        g.on_ws_synced(1);
        g.on_rest(10_200, 0, 78, 80);
        let c = g.poll(10_200, 1, None).unwrap();
        assert_eq!(c.class, Class::HistoryUncertain);
        let mut k = Counters::default();
        k.add(&c);
        assert_eq!(
            (k.ws_first79, k.uncertain, k.trusted(), k.delays_ms.len()),
            (1, 1, 0, 0),
            "no accuracy claim from uncertain history"
        );
    }

    #[test]
    fn a_game_first_seen_in_progress_or_unsynced_at_the_start_is_untrusted() {
        let mut g = GameCmp::new("G", true);
        g.on_sports("in", 3, 600); // attached late
        assert_eq!(g.ws_trust(), Some("GAME_FIRST_OBSERVED_IN_PROGRESS"));
        let mut h = GameCmp::new("H", true);
        h.on_sports("pre", 0, 0);
        h.on_ws(1, 0, Some(5_000), Some(5_200), true);
        // side 1 never synced
        h.on_sports("in", 1, 700);
        assert_eq!(h.ws_trust(), Some("WS_NOT_SYNCED_AT_GAME_START"));
    }

    #[test]
    fn a_pregame_outage_that_resyncs_before_the_start_does_not_poison_the_game() {
        let mut g = GameCmp::new("G", true);
        g.on_sports("pre", 0, 0);
        g.on_ws(1, 0, Some(5_000), Some(5_200), true);
        g.on_ws(1, 1, Some(4_800), Some(5_000), true);
        g.on_ws_uncertain("WS_RECONNECT");
        g.on_ws(2, 0, Some(5_000), Some(5_200), true);
        g.on_ws(2, 1, Some(4_800), Some(5_000), true);
        g.on_sports("in", 1, 700);
        assert_eq!(g.ws_trust(), None);
    }

    #[test]
    fn a_reconnect_resync_snapshot_cannot_manufacture_a_first_touch_after_a_gap() {
        let mut g = game();
        g.on_ws_uncertain("WS_GAP");
        // after the resync the snapshot already shows 80c
        g.on_ws(30_000, 0, Some(7_900), Some(8_100), true);
        let f = g.ws_first().cloned();
        let c = f.and_then(|_| g.poll(30_000, 1, None));
        // whatever was recorded is flagged uncertain: never a trusted opportunity
        assert!(c.is_none() || c.unwrap().class == Class::HistoryUncertain);
        assert!(g.ws_trust().is_some());
    }

    #[test]
    fn the_cadence_simulation_quantifies_what_slower_sampling_would_have_seen() {
        // path: side 0 sits at 70c, touches 78c at t=10.0s for 0.8 s, falls to 70c, then 80c for good at t=40s
        let mk = |pts: &[(i64, i64, i64)]| SidePath {
            points: pts.to_vec(),
        };
        let a = mk(&[
            (0, 6_900, 7_100),
            (10_000, 7_700, 7_900),
            (10_800, 6_900, 7_100),
            (40_000, 7_900, 8_100),
        ]);
        let b = mk(&[(0, 2_800, 3_100)]);
        let first = Touch {
            t_ms: 10_000,
            side: 0,
            bid_cc: 7_700,
            ask_cc: 7_900,
            mid2: 156,
            period: 3,
            clock: 600,
            in_window: true,
        };
        let e = simulate_cadence(&[a.clone(), b.clone()], 0, 100_000, 0, &first);
        assert!(e.detected && e.delay_ms == Some(0));
        let one = simulate_cadence(&[a.clone(), b.clone()], 0, 100_000, 1_000, &first);
        assert!(!one.detected || one.delay_ms.unwrap() >= 0);
        // 1 s sampling anchored at 0 samples 10.0 s exactly (touch visible), 10 s sampling too; 7 s grid misses it
        let seven = simulate_cadence(&[a.clone(), b.clone()], 0, 100_000, 7_000, &first);
        assert!(seven.detected, "it later sees 80c at the 42 s sample");
        assert_eq!(seven.delay_ms, Some(32_000));
        assert_eq!(seven.observed_mid2, Some(160));
        assert_eq!(seven.maker_78_available, Some(false));
    }

    #[test]
    fn reports_never_divide_by_zero_and_mark_unavailable() {
        let c = Counters::default();
        let md = report_markdown("20261003", &c, &[], &BTreeMap::new(), 0, 0);
        assert!(md.contains("UNAVAILABLE"));
        assert!(report_csv(&[]).starts_with("game,class"));
    }

    #[test]
    fn the_stop_bid_trigger_is_compared_after_the_first_touch_on_the_opposite_side() {
        let mut g = GameCmp::new("B", true);
        g.on_sports("pre", 0, 0);
        g.on_ws(1_000, 0, Some(5_000), Some(5_200), true);
        g.on_ws(1_000, 1, Some(4_800), Some(5_000), true);
        g.on_sports("in", 2, 400); // Q2 lane window
        ws(&mut g, 20_000, 0, 78, 80); // first touch on side 0
        assert!(g.ws_first().unwrap().in_window);
        // the OPPONENT (side 1) best bid reaches 32c+ on the stream at t=30_000, on REST a second later
        g.on_ws(30_000, 1, Some(3_500), Some(3_700), true);
        g.on_rest(31_000, 1, 35, 37);
        assert_eq!(
            (g.first_ws_stop_b_ms(), g.first_rest_stop_b_ms()),
            (Some(30_000), Some(31_000))
        );
        // same side or sub-32 bids never count
        let mut h = GameCmp::new("H", true);
        h.on_sports("pre", 0, 0);
        h.on_ws(1_000, 0, Some(5_000), Some(5_200), true);
        h.on_ws(1_000, 1, Some(4_800), Some(5_000), true);
        h.on_sports("in", 3, 500);
        ws(&mut h, 20_000, 0, 78, 80);
        h.on_ws(21_000, 1, Some(3_100), Some(3_700), true); // bid 31 < 32
        h.on_ws(22_000, 0, Some(7_800), Some(8_000), true); // the touched side itself
        assert_eq!(h.first_ws_stop_b_ms(), None);
    }
}
