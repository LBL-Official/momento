//! WebSocket vs REST convergence monitor.
//!
//! The stream and the REST read are sampled at different instants, so they legitimately disagree
//! while a market moves. That disagreement is *diagnostic evidence about one market*; it is never a
//! transport or sequence failure, never a reason to reconnect the socket, and never evidence about
//! any other game. Three failure classes are kept apart:
//!
//! 1. `WS_SEQUENCE_GAP`  (real sequencing problem)        -> existing sequence-safe resync path
//! 2. `WS_TRANSPORT_FAILURE` (disconnect / read failure)  -> existing reconnect path
//! 3. `WS_REST_CONVERGENCE_MISMATCH` (this module)        -> per-game health only
//!
//! Thresholds come from the 2026-10-04 production tape (772+ logged disagreements >1c, see
//! `testdata/convergence_2026-10-04.csv`): in live games the largest quiet-window disagreement was 4c
//! (p50 2c, p99 4c); pregame thin markets disagreed structurally by 14-23c (REST's wide book vs the
//! stream's), which says nothing about FIRST78 because a pregame price can never be a touch.

use std::collections::BTreeMap;

/// A quiet-window disagreement counts only above this many cents on either side (live-game max
/// observed 4c; 6c leaves margin above it and is still far below any real divergence).
pub const MISMATCH_CENTS: u32 = 6;
/// Consecutive quiet in-game mismatching samples before a game is declared unhealthy. In-game REST
/// verification runs every 10 s (1 s with exposure), so this is at least ~50 s of persistent,
/// structural disagreement, not asynchronous sampling noise.
pub const QUIET_STREAK_TO_DEGRADE: u32 = 5;

/// A comparison is only a comparison when both observations describe the same instant.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sample {
    /// The REST read failed, was malformed or took too long to describe "now".
    SkippedRestInvalid,
    /// The stream was not trustworthy for the whole interval (reconnect/gap/uncertain book).
    SkippedWsUntrusted,
    /// The market's top of book changed on the stream while the REST read was in flight.
    SkippedMovingMarket,
    /// Quiet window, within tolerance.
    Match,
    /// Quiet window, beyond tolerance, but the game has not started: telemetry only.
    PregameMismatch,
    /// Quiet window, beyond tolerance, in game: counts toward the streak.
    InGameMismatch,
}

/// A REST read slower than this does not describe the instant it returns (the book may have been
/// read at either end of it), so it is never compared.
pub const REST_MAX_COMPARABLE_MS: u64 = 2_000;
/// Consecutive quiet matches that return a degraded market to stream authority for MANAGEMENT.
/// This never restores entry eligibility: history is the engine's, not the monitor's.
pub const RECOVERY_MATCHES: u32 = 10;

/// Per-market trust, with the cause and the time it started.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum MarketTrust {
    Healthy,
    /// Mismatching quiet samples are accumulating; not yet a verdict.
    Suspect {
        streak: u32,
        since_ms: i64,
    },
    /// Off stream authority for this market only (REST feeds it) until `RECOVERY_MATCHES`
    /// consecutive quiet matches.
    WsDegraded {
        reason: &'static str,
        since_ms: i64,
        quiet_matches: u32,
    },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    Healthy,
    /// The streak just reached the limit: this game's stream book is not trustworthy.
    Degraded,
    /// Still degraded.
    StillDegraded,
    /// Enough consecutive quiet matches: stream authority may resume for management.
    Recovered,
}

/// What the supervisor must do about a verdict or a per-market fault. `reconnect_socket` is false for
/// every per-market cause: only a connection-level fault may reconnect the shared socket.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Response {
    /// Take the affected game off stream authority (REST feeds it).
    pub degrade_game: bool,
    /// The game has no position and its first-touch history is no longer provable: block new entry.
    pub block_entry: bool,
    pub reconnect_socket: bool,
}

pub fn respond(verdict: Verdict, game_has_live_position: bool) -> Response {
    match verdict {
        Verdict::Healthy | Verdict::StillDegraded | Verdict::Recovered => Response::default(),
        Verdict::Degraded => Response {
            degrade_game: true,
            // With exposure the position is managed from fast REST; without it, fail closed.
            block_entry: !game_has_live_position,
            reconnect_socket: false,
        },
    }
}

/// One market's book was corrupted or corrected (class `WS_LOCAL_BOOK_CORRUPTION`): events for that
/// market after the fault are unknowable. If the game is in play, has not consumed FIRST78 and has no
/// position, a touch may have been hidden: that game alone is blocked. Never the socket.
pub fn respond_market_fault(
    in_game: bool,
    first_touch_consumed: bool,
    live_position: bool,
) -> Response {
    Response {
        degrade_game: true,
        block_entry: in_game && !first_touch_consumed && !live_position,
        reconnect_socket: false,
    }
}

/// Which feed a game's decisions come from. The fleet-level `ENTRY_FEED_AUTHORITY` is only a summary.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum GameFeedAuthority {
    Ws,
    /// REST feeds this game (stream book absent, quarantined or degraded). Existing exposure is
    /// managed from here; new entry still needs provable first-touch history.
    RestManagementOnly,
    BlockedHistoryUncertain,
    Terminal,
}

impl GameFeedAuthority {
    pub fn name(self) -> &'static str {
        match self {
            Self::Ws => "WS",
            Self::RestManagementOnly => "REST_MANAGEMENT_ONLY",
            Self::BlockedHistoryUncertain => "BLOCKED_HISTORY_UNCERTAIN",
            Self::Terminal => "TERMINAL",
        }
    }
}

pub fn game_feed_authority(
    terminal: bool,
    live_position: bool,
    history_uncertain_without_position: bool,
    ws_ok: bool,
) -> GameFeedAuthority {
    if terminal {
        GameFeedAuthority::Terminal
    } else if live_position {
        // exposure outranks history: it is always managed, from whichever feed is healthy
        if ws_ok {
            GameFeedAuthority::Ws
        } else {
            GameFeedAuthority::RestManagementOnly
        }
    } else if history_uncertain_without_position {
        GameFeedAuthority::BlockedHistoryUncertain
    } else if ws_ok {
        GameFeedAuthority::Ws
    } else {
        GameFeedAuthority::RestManagementOnly
    }
}

#[derive(Clone, Debug)]
struct GameHealth {
    trust: MarketTrust,
}

impl Default for GameHealth {
    fn default() -> Self {
        Self {
            trust: MarketTrust::Healthy,
        }
    }
}

#[derive(Clone, Debug, Default)]
pub struct Convergence {
    games: BTreeMap<String, GameHealth>,
    pub compared: u64,
    pub matched: u64,
    pub skipped_moving: u64,
    pub skipped_ws_untrusted: u64,
    pub skipped_rest_invalid: u64,
    pub pregame_mismatch: u64,
    pub in_game_mismatch: u64,
    pub degraded_total: u64,
    pub recovered_total: u64,
}

impl Convergence {
    #[allow(clippy::too_many_arguments)]
    pub fn classify(
        in_game: bool,
        top_gen_before: u64,
        top_gen_after: u64,
        ws_trusted: bool,
        rest_ok: bool,
        ws: (u16, u16),
        rest: (u16, u16),
    ) -> Sample {
        if !rest_ok {
            return Sample::SkippedRestInvalid;
        }
        if !ws_trusted {
            return Sample::SkippedWsUntrusted;
        }
        if top_gen_before != top_gen_after {
            return Sample::SkippedMovingMarket;
        }
        let diff = u32::from(ws.0.abs_diff(rest.0)).max(u32::from(ws.1.abs_diff(rest.1)));
        if diff <= MISMATCH_CENTS {
            Sample::Match
        } else if in_game {
            Sample::InGameMismatch
        } else {
            Sample::PregameMismatch
        }
    }

    /// Record one comparison for `game` and return its health verdict.
    pub fn observe(&mut self, game: &str, sample: Sample, now_ms: i64) -> Verdict {
        self.compared += 1;
        let h = self.games.entry(game.to_string()).or_default();
        match sample {
            // A skipped comparison is neither evidence for nor against: no penalty, no reset.
            Sample::SkippedMovingMarket => {
                self.skipped_moving += 1;
                return Self::standing(&h.trust);
            }
            Sample::SkippedWsUntrusted => {
                self.skipped_ws_untrusted += 1;
                return Self::standing(&h.trust);
            }
            Sample::SkippedRestInvalid => {
                self.skipped_rest_invalid += 1;
                return Self::standing(&h.trust);
            }
            // Pregame disagreement is telemetry; it cannot affect a game that has not started.
            Sample::PregameMismatch => {
                self.pregame_mismatch += 1;
                return Self::standing(&h.trust);
            }
            Sample::Match => self.matched += 1,
            Sample::InGameMismatch => self.in_game_mismatch += 1,
        }
        let matched = sample == Sample::Match;
        match &mut h.trust {
            MarketTrust::Healthy => {
                if !matched {
                    h.trust = MarketTrust::Suspect {
                        streak: 1,
                        since_ms: now_ms,
                    };
                }
            }
            MarketTrust::Suspect { streak, since_ms } => {
                if matched {
                    h.trust = MarketTrust::Healthy;
                } else {
                    *streak += 1;
                    if *streak >= QUIET_STREAK_TO_DEGRADE {
                        let _ = since_ms;
                        h.trust = MarketTrust::WsDegraded {
                            reason: "WS_REST_CONVERGENCE_MISMATCH",
                            since_ms: now_ms,
                            quiet_matches: 0,
                        };
                        self.degraded_total += 1;
                        return Verdict::Degraded;
                    }
                }
            }
            MarketTrust::WsDegraded { quiet_matches, .. } => {
                if matched {
                    *quiet_matches += 1;
                    if *quiet_matches >= RECOVERY_MATCHES {
                        h.trust = MarketTrust::Healthy;
                        self.recovered_total += 1;
                        return Verdict::Recovered;
                    }
                } else {
                    *quiet_matches = 0;
                }
                return Verdict::StillDegraded;
            }
        }
        Verdict::Healthy
    }

    fn standing(t: &MarketTrust) -> Verdict {
        if matches!(t, MarketTrust::WsDegraded { .. }) {
            Verdict::StillDegraded
        } else {
            Verdict::Healthy
        }
    }

    pub fn trust(&self, game: &str) -> MarketTrust {
        self.games
            .get(game)
            .map_or(MarketTrust::Healthy, |h| h.trust.clone())
    }

    pub fn trust_json(&self, game: &str) -> serde_json::Value {
        match self.trust(game) {
            MarketTrust::Healthy => serde_json::json!("HEALTHY"),
            MarketTrust::Suspect { streak, since_ms } => {
                serde_json::json!({"state": "SUSPECT", "streak": streak, "since_ms": since_ms})
            }
            MarketTrust::WsDegraded {
                reason,
                since_ms,
                quiet_matches,
            } => {
                serde_json::json!({"state": "WS_DEGRADED", "reason": reason, "since_ms": since_ms, "quiet_matches": quiet_matches})
            }
        }
    }

    pub fn is_degraded(&self, game: &str) -> bool {
        matches!(self.trust(game), MarketTrust::WsDegraded { .. })
    }

    pub fn summary(&self) -> serde_json::Value {
        let state = |t: &MarketTrust| match t {
            MarketTrust::Healthy => serde_json::json!("HEALTHY"),
            MarketTrust::Suspect { streak, since_ms } => {
                serde_json::json!({"state": "SUSPECT", "streak": streak, "since_ms": since_ms})
            }
            MarketTrust::WsDegraded {
                reason,
                since_ms,
                quiet_matches,
            } => serde_json::json!({
                "state": "WS_DEGRADED", "reason": reason, "since_ms": since_ms,
                "recovery_requirement": format!("{RECOVERY_MATCHES} consecutive quiet matches (management only; entry stays blocked)"),
                "quiet_matches": quiet_matches,
            }),
        };
        serde_json::json!({
            "class": "WS_REST_CONVERGENCE_MISMATCH",
            "diagnostic_only_never_reconnects": true,
            "mismatch_cents": MISMATCH_CENTS,
            "quiet_streak_to_degrade": QUIET_STREAK_TO_DEGRADE,
            "recovery_matches": RECOVERY_MATCHES,
            "rest_max_comparable_ms": REST_MAX_COMPARABLE_MS,
            "compared": self.compared,
            "matched": self.matched,
            "skipped_moving_market": self.skipped_moving,
            "skipped_ws_untrusted": self.skipped_ws_untrusted,
            "skipped_rest_invalid": self.skipped_rest_invalid,
            "pregame_mismatch_telemetry": self.pregame_mismatch,
            "in_game_quiet_mismatch": self.in_game_mismatch,
            "degraded_total": self.degraded_total,
            "recovered_total": self.recovered_total,
            "markets_not_healthy": self.games.iter().filter(|(_, h)| h.trust != MarketTrust::Healthy)
                .map(|(g, h)| (g.clone(), state(&h.trust))).collect::<BTreeMap<_, _>>(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WS: (u16, u16) = (53, 54);

    fn cls(in_game: bool, rest: (u16, u16)) -> Sample {
        Convergence::classify(in_game, 7, 7, true, true, WS, rest)
    }

    fn quiet(c: &mut Convergence, g: &str, in_game: bool, rest: (u16, u16)) -> Verdict {
        c.observe(g, cls(in_game, rest), 1_000)
    }

    #[test]
    fn a_moving_market_is_skipped_without_penalty() {
        let mut c = Convergence::default();
        for _ in 0..50 {
            // top of book changed during the REST read, however far apart the numbers are
            let s = Convergence::classify(true, 7, 8, true, true, WS, (30, 60));
            assert_eq!(s, Sample::SkippedMovingMarket);
            assert_eq!(c.observe("G", s, 1), Verdict::Healthy);
        }
        assert_eq!(c.skipped_moving, 50);
        assert_eq!(c.trust("G"), MarketTrust::Healthy);
    }

    #[test]
    fn a_late_or_failed_rest_read_and_an_untrusted_stream_are_skipped_not_mismatches() {
        let mut c = Convergence::default();
        for _ in 0..40 {
            // REST stalled / errored / too slow to describe "now"
            let a = Convergence::classify(true, 1, 1, true, false, WS, (10, 90));
            // the stream itself was not trustworthy during the interval
            let b = Convergence::classify(true, 1, 1, false, true, WS, (10, 90));
            assert_eq!(a, Sample::SkippedRestInvalid);
            assert_eq!(b, Sample::SkippedWsUntrusted);
            assert_eq!(c.observe("G", a, 1), Verdict::Healthy);
            assert_eq!(c.observe("G", b, 1), Verdict::Healthy);
        }
        assert_eq!(c.trust("G"), MarketTrust::Healthy);
        assert_eq!(c.in_game_mismatch, 0);
    }

    #[test]
    fn ordinary_asynchronous_disagreement_is_not_a_mismatch() {
        // 0..=6c either side: the observed live-game envelope is <=4c
        for d in 0..=6u16 {
            assert_eq!(cls(true, (WS.0 - d, WS.1 + d)), Sample::Match, "{d}c");
        }
        assert_eq!(cls(true, (WS.0 - 7, WS.1)), Sample::InGameMismatch);
        // a wide REST book against a tight stream book, quiet, in game: counted (a real disagreement)
        assert_eq!(cls(true, (47, 78)), Sample::InGameMismatch);
    }

    #[test]
    fn one_quiet_3c_mismatch_and_a_few_bad_ones_never_degrade_and_never_reconnect() {
        let mut c = Convergence::default();
        assert_eq!(quiet(&mut c, "G", true, (50, 57)), Verdict::Healthy);
        assert_eq!(c.trust("G"), MarketTrust::Healthy, "3c is within tolerance");
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            let v = quiet(&mut c, "G", true, (40, 70));
            assert_eq!(v, Verdict::Healthy);
            assert_eq!(respond(v, false), Response::default());
        }
        assert!(matches!(c.trust("G"), MarketTrust::Suspect { .. }));
    }

    #[test]
    fn a_quiet_match_clears_suspicion() {
        let mut c = Convergence::default();
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            quiet(&mut c, "G", true, (40, 70));
        }
        quiet(&mut c, "G", true, (53, 55)); // converged
        assert_eq!(c.trust("G"), MarketTrust::Healthy);
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            assert_eq!(quiet(&mut c, "G", true, (40, 70)), Verdict::Healthy);
        }
    }

    #[test]
    fn repeated_quiet_in_game_mismatch_degrades_only_that_market() {
        let mut c = Convergence::default();
        let mut last = Verdict::Healthy;
        for _ in 0..QUIET_STREAK_TO_DEGRADE {
            last = quiet(&mut c, "BAD", true, (40, 70));
            quiet(&mut c, "GOOD", true, (53, 55));
        }
        assert_eq!(last, Verdict::Degraded);
        assert!(c.is_degraded("BAD"));
        assert_eq!(c.trust("GOOD"), MarketTrust::Healthy);
        assert_eq!(
            respond(last, false),
            Response {
                degrade_game: true,
                block_entry: true,
                reconnect_socket: false
            }
        );
    }

    #[test]
    fn with_exposure_the_game_is_degraded_but_not_blocked_and_managed_via_rest() {
        let r = respond(Verdict::Degraded, true);
        assert!(r.degrade_game && !r.block_entry && !r.reconnect_socket);
    }

    #[test]
    fn a_degraded_market_recovers_for_management_only_after_consecutive_quiet_matches() {
        let mut c = Convergence::default();
        for _ in 0..QUIET_STREAK_TO_DEGRADE {
            quiet(&mut c, "G", true, (40, 70));
        }
        assert!(c.is_degraded("G"));
        // one or a few matches do not restore it, and a mismatch resets the count
        for _ in 0..(RECOVERY_MATCHES - 1) {
            assert_eq!(quiet(&mut c, "G", true, (53, 54)), Verdict::StillDegraded);
        }
        assert_eq!(quiet(&mut c, "G", true, (40, 70)), Verdict::StillDegraded);
        for _ in 0..(RECOVERY_MATCHES - 1) {
            assert_eq!(quiet(&mut c, "G", true, (53, 54)), Verdict::StillDegraded);
        }
        assert!(c.is_degraded("G"));
        // skipped samples are neutral
        let skipped = Convergence::classify(true, 1, 2, true, true, WS, (10, 90));
        assert_eq!(c.observe("G", skipped, 1), Verdict::StillDegraded);
        assert_eq!(quiet(&mut c, "G", true, (53, 54)), Verdict::Recovered);
        assert_eq!(c.trust("G"), MarketTrust::Healthy);
        assert_eq!((c.degraded_total, c.recovered_total), (1, 1));
        // the verdict carries no entry consequence at all: history belongs to the engine
        assert_eq!(respond(Verdict::Recovered, false), Response::default());
    }

    #[test]
    fn pregame_disagreement_is_telemetry_only() {
        let mut c = Convergence::default();
        for _ in 0..200 {
            assert_eq!(quiet(&mut c, "G", false, (30, 60)), Verdict::Healthy);
        }
        assert_eq!(c.pregame_mismatch, 200);
        assert_eq!(c.trust("G"), MarketTrust::Healthy);
    }

    #[test]
    fn no_per_market_cause_ever_asks_for_a_socket_reconnect() {
        for v in [
            Verdict::Healthy,
            Verdict::Degraded,
            Verdict::StillDegraded,
            Verdict::Recovered,
        ] {
            for pos in [false, true] {
                assert!(!respond(v, pos).reconnect_socket);
            }
        }
        for in_game in [false, true] {
            for consumed in [false, true] {
                for pos in [false, true] {
                    assert!(!respond_market_fault(in_game, consumed, pos).reconnect_socket);
                }
            }
        }
    }

    #[test]
    fn a_book_fault_blocks_entry_only_when_a_touch_could_have_been_hidden() {
        // in play, FIRST78 not consumed, no position: blocked
        assert!(respond_market_fault(true, false, false).block_entry);
        // pregame: nothing can have been missed yet
        assert!(!respond_market_fault(false, false, false).block_entry);
        // FIRST78 already consumed: the touch is history
        assert!(!respond_market_fault(true, true, false).block_entry);
        // exposure: managed from REST, never blocked/blinded
        let r = respond_market_fault(true, false, true);
        assert!(r.degrade_game && !r.block_entry);
    }

    #[test]
    fn per_game_authority_names_the_real_reason() {
        use GameFeedAuthority::*;
        assert_eq!(game_feed_authority(true, false, false, true), Terminal);
        assert_eq!(game_feed_authority(false, true, false, true), Ws);
        assert_eq!(
            game_feed_authority(false, true, true, false),
            RestManagementOnly
        );
        assert_eq!(
            game_feed_authority(false, true, true, true),
            Ws,
            "exposure outranks history"
        );
        assert_eq!(
            game_feed_authority(false, false, true, true),
            BlockedHistoryUncertain
        );
        assert_eq!(game_feed_authority(false, false, false, true), Ws);
        assert_eq!(
            game_feed_authority(false, false, false, false),
            RestManagementOnly
        );
    }

    /// Replay of the 2026-10-04 production disagreement tape (GSW@LAC, UTA@DEN live; every other
    /// row a pregame thin market). The old rule (>1c, two in a row) forced 84 socket reconnects.
    #[test]
    fn production_tape_of_2026_10_04_causes_no_reconnect_and_no_degradation() {
        let csv = include_str!("testdata/convergence_2026-10-04.csv");
        let mut c = Convergence::default();
        let (mut rows, mut reconnects, mut degrades, mut in_game_rows) = (0, 0, 0, 0);
        let mut old_rule_trips = 0;
        let mut old_streak: BTreeMap<String, u32> = BTreeMap::new();
        for line in csv.lines().filter(|l| !l.is_empty()) {
            // t,game,side,wb,wa,rb,ra,k_ms,moved,ingame
            let f: Vec<&str> = line.split(',').collect();
            let (game, wb, wa, rb, ra) = (f[1], f[3], f[4], f[5], f[6]);
            let (moved, ingame) = (f[8] == "1", f[9] == "1");
            let p = |s: &str| s.parse::<u16>().unwrap();
            let s = Convergence::classify(
                ingame,
                0,
                u64::from(moved),
                true,
                true,
                (p(wb), p(wa)),
                (p(rb), p(ra)),
            );
            let v = c.observe(game, s, rows);
            let r = respond(v, false);
            reconnects += usize::from(r.reconnect_socket);
            degrades += usize::from(r.degrade_game);
            rows += 1;
            in_game_rows += usize::from(ingame);
            // the rule that shipped: any >1c difference, twice in a row on the same game
            let e = old_streak.entry(game.to_string()).or_default();
            *e += 1;
            if *e >= 2 {
                old_rule_trips += 1;
                *e = 0;
            }
        }
        assert!(
            rows > 700 && in_game_rows >= 60,
            "fixture shape {rows}/{in_game_rows}"
        );
        assert_eq!(reconnects, 0);
        assert_eq!(degrades, 0, "live games differed by <=4c: they are healthy");
        assert!(
            old_rule_trips > 100,
            "the replaced rule would have tripped {old_rule_trips} times"
        );
        assert!(c.pregame_mismatch > 100, "{}", c.pregame_mismatch);
        assert_eq!(c.degraded_total, 0);
    }
}
