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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sample {
    /// The market's top of book changed on the stream while the REST read was in flight.
    SkippedMovingMarket,
    /// Quiet window, within tolerance.
    Match,
    /// Quiet window, beyond tolerance, but the game has not started: telemetry only.
    PregameMismatch,
    /// Quiet window, beyond tolerance, in game: counts toward the streak.
    InGameMismatch,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    Healthy,
    /// The streak just reached the limit: this game's stream book is not trustworthy.
    Degraded,
    /// Already degraded earlier (latched for the rest of the game).
    StillDegraded,
}

/// What the supervisor must do about a verdict. `reconnect_socket` is false for every verdict: a
/// convergence mismatch is never a socket fault.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Response {
    /// Take the affected game off stream authority (REST feeds it).
    pub degrade_game: bool,
    /// The game has no position: its first-touch history is no longer provable, block new entry.
    pub block_entry: bool,
    pub reconnect_socket: bool,
}

pub fn respond(verdict: Verdict, game_has_live_position: bool) -> Response {
    match verdict {
        Verdict::Healthy | Verdict::StillDegraded => Response::default(),
        Verdict::Degraded => Response {
            degrade_game: true,
            // With exposure the position is managed from fast REST; without it, fail closed.
            block_entry: !game_has_live_position,
            reconnect_socket: false,
        },
    }
}

#[derive(Clone, Debug, Default)]
struct GameHealth {
    streak: u32,
    degraded: bool,
}

#[derive(Clone, Debug, Default)]
pub struct Convergence {
    games: BTreeMap<String, GameHealth>,
    pub compared: u64,
    pub matched: u64,
    pub skipped_moving: u64,
    pub pregame_mismatch: u64,
    pub in_game_mismatch: u64,
    pub degraded_games: u64,
}

impl Convergence {
    pub fn classify(
        in_game: bool,
        top_gen_before: u64,
        top_gen_after: u64,
        ws: (u16, u16),
        rest: (u16, u16),
    ) -> Sample {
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
    pub fn observe(&mut self, game: &str, sample: Sample) -> Verdict {
        self.compared += 1;
        let h = self.games.entry(game.to_string()).or_default();
        match sample {
            // A moving market is neither evidence for nor against: no penalty, no reset.
            Sample::SkippedMovingMarket => self.skipped_moving += 1,
            Sample::Match => {
                self.matched += 1;
                h.streak = 0;
            }
            // Pregame disagreement is telemetry; it cannot affect a game that has not started.
            Sample::PregameMismatch => self.pregame_mismatch += 1,
            Sample::InGameMismatch => {
                self.in_game_mismatch += 1;
                h.streak += 1;
            }
        }
        if h.degraded {
            return Verdict::StillDegraded;
        }
        if h.streak >= QUIET_STREAK_TO_DEGRADE {
            h.degraded = true;
            self.degraded_games += 1;
            return Verdict::Degraded;
        }
        Verdict::Healthy
    }

    /// Latched: a game degraded mid-game is never healed back into stream authority.
    pub fn is_degraded(&self, game: &str) -> bool {
        self.games.get(game).is_some_and(|h| h.degraded)
    }

    pub fn summary(&self) -> serde_json::Value {
        serde_json::json!({
            "class": "WS_REST_CONVERGENCE_MISMATCH",
            "diagnostic_only_never_reconnects": true,
            "mismatch_cents": MISMATCH_CENTS,
            "quiet_streak_to_degrade": QUIET_STREAK_TO_DEGRADE,
            "compared": self.compared,
            "matched": self.matched,
            "skipped_moving_market": self.skipped_moving,
            "pregame_mismatch_telemetry": self.pregame_mismatch,
            "in_game_quiet_mismatch": self.in_game_mismatch,
            "degraded_games": self.games.iter().filter(|(_, h)| h.degraded).map(|(g, _)| g.clone()).collect::<Vec<_>>(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const WS: (u16, u16) = (53, 54);

    fn quiet(c: &mut Convergence, g: &str, in_game: bool, rest: (u16, u16)) -> Verdict {
        let s = Convergence::classify(in_game, 7, 7, WS, rest);
        c.observe(g, s)
    }

    #[test]
    fn a_moving_market_is_skipped_without_penalty() {
        let mut c = Convergence::default();
        for _ in 0..50 {
            // top of book changed during the REST read, however far apart the numbers are
            let s = Convergence::classify(true, 7, 8, WS, (30, 60));
            assert_eq!(s, Sample::SkippedMovingMarket);
            assert_eq!(c.observe("G", s), Verdict::Healthy);
        }
        assert_eq!(c.skipped_moving, 50);
        assert!(!c.is_degraded("G"));
    }

    #[test]
    fn ordinary_asynchronous_disagreement_is_not_a_mismatch() {
        // 1..=6c either side: the observed live-game envelope is <=4c
        for d in 0..=6u16 {
            assert_eq!(
                Convergence::classify(true, 1, 1, WS, (WS.0 - d, WS.1 + d)),
                Sample::Match,
                "{d}c"
            );
        }
        assert_eq!(
            Convergence::classify(true, 1, 1, WS, (WS.0 - 7, WS.1)),
            Sample::InGameMismatch
        );
    }

    #[test]
    fn a_few_mismatches_never_degrade_and_no_response_reconnects() {
        let mut c = Convergence::default();
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            let v = quiet(&mut c, "G", true, (40, 70));
            assert_eq!(v, Verdict::Healthy);
            assert_eq!(respond(v, false), Response::default());
        }
    }

    #[test]
    fn a_quiet_match_resets_the_streak() {
        let mut c = Convergence::default();
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            quiet(&mut c, "G", true, (40, 70));
        }
        quiet(&mut c, "G", true, (53, 55)); // converged
        for _ in 0..(QUIET_STREAK_TO_DEGRADE - 1) {
            assert_eq!(quiet(&mut c, "G", true, (40, 70)), Verdict::Healthy);
        }
    }

    #[test]
    fn persistent_in_game_quiet_mismatch_degrades_only_that_game() {
        let mut c = Convergence::default();
        let mut last = Verdict::Healthy;
        for _ in 0..QUIET_STREAK_TO_DEGRADE {
            last = quiet(&mut c, "BAD", true, (40, 70));
            quiet(&mut c, "GOOD", true, (53, 55));
        }
        assert_eq!(last, Verdict::Degraded);
        assert!(c.is_degraded("BAD"));
        assert!(!c.is_degraded("GOOD"));
        let r = respond(last, false);
        assert_eq!(
            r,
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
        assert!(r.degrade_game);
        assert!(!r.block_entry);
        assert!(!r.reconnect_socket);
    }

    #[test]
    fn degradation_is_latched_and_a_later_match_does_not_heal_it() {
        let mut c = Convergence::default();
        for _ in 0..QUIET_STREAK_TO_DEGRADE {
            quiet(&mut c, "G", true, (40, 70));
        }
        for _ in 0..20 {
            assert_eq!(quiet(&mut c, "G", true, (53, 54)), Verdict::StillDegraded);
        }
        assert!(c.is_degraded("G"));
        assert_eq!(c.degraded_games, 1);
    }

    #[test]
    fn pregame_disagreement_is_telemetry_only() {
        let mut c = Convergence::default();
        for _ in 0..200 {
            assert_eq!(quiet(&mut c, "G", false, (30, 60)), Verdict::Healthy);
        }
        assert_eq!(c.pregame_mismatch, 200);
        assert!(!c.is_degraded("G"));
    }

    #[test]
    fn no_verdict_ever_asks_for_a_socket_reconnect() {
        for v in [Verdict::Healthy, Verdict::Degraded, Verdict::StillDegraded] {
            for pos in [false, true] {
                assert!(!respond(v, pos).reconnect_socket);
            }
        }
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
            let s =
                Convergence::classify(ingame, 0, u64::from(moved), (p(wb), p(wa)), (p(rb), p(ra)));
            let v = c.observe(game, s);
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
        // pregame structural disagreement was recorded as telemetry only
        assert!(c.pregame_mismatch > 100, "{}", c.pregame_mismatch);
    }
}
