//! WebSocket production authority: stream state, WS -> REST failover timing and per-class latency.
//!
//! Pure bookkeeping, no I/O. The supervisor feeds it facts (stream status, events, REST results)
//! and reads decisions back, so the rules are unit-testable without a socket.
//!
//! Authority rule (entry AND hedge, every lane): only `WsState::Synced` lets a WebSocket book
//! become a production decision. Anything else hands the decision to the fast REST fallback at once.

use serde::Serialize;

use crate::v1::pipeline::Hist;
use crate::v1::ws_shadow::WsStatus;

/// A status heartbeat older than this means the stream thread itself is not reporting.
pub const STATUS_STALE_MS: u64 = 5_000;
/// No frame at all for this long on a subscribed stream is stale (books can be quiet, but the
/// supervisor re-feeds synced books on a schedule and the socket pings; 30 s is far beyond both).
pub const MSG_STALE_MS: u64 = 30_000;
/// After a malformed frame / snapshot mismatch the stream is untrustworthy for this long.
pub const UNTRUSTWORTHY_HOLD_MS: i64 = 10_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum WsState {
    /// Snapshot initialised, sequence trustworthy, every subscribed book in sync.
    Synced,
    /// The stream is up but silent / not reporting.
    Stale,
    /// A sequence gap was just detected; books are being rebuilt.
    SequenceGap,
    /// Disconnected or reconnecting.
    Reconnecting,
    /// Connected, rebuilding snapshots (subscription pending or books out of sync).
    Resyncing,
    /// Malformed frames or snapshot disagreement: the feed cannot be trusted right now.
    Untrustworthy,
}

impl WsState {
    pub fn name(self) -> &'static str {
        match self {
            WsState::Synced => "WS_SYNCED",
            WsState::Stale => "WS_STALE",
            WsState::SequenceGap => "WS_SEQUENCE_GAP",
            WsState::Reconnecting => "WS_RECONNECTING",
            WsState::Resyncing => "WS_RESYNCING",
            WsState::Untrustworthy => "WS_UNTRUSTWORTHY",
        }
    }

    /// Only a synchronized stream may serve as production decision authority.
    pub fn authoritative(self) -> bool {
        self == WsState::Synced
    }
}

/// What the supervisor knows about the stream right now.
#[derive(Clone, Debug)]
pub struct StreamView {
    pub status: Option<WsStatus>,
    /// Age of the last status message (supervisor-side clock), `None` = never received.
    pub status_age_ms: Option<u64>,
    /// Wall ms of the last gap event, if any.
    pub last_gap_ms: Option<i64>,
    /// Wall ms of the last malformed frame / mismatch event, if any.
    pub last_untrusted_ms: Option<i64>,
    pub now_ms: i64,
}

/// Window after a gap during which the state reads `SequenceGap` (then `Resyncing` until in sync).
pub const GAP_HOLD_MS: i64 = 5_000;

pub fn classify(v: &StreamView) -> WsState {
    let Some(st) = v.status.as_ref() else {
        return WsState::Reconnecting;
    };
    if v.status_age_ms.is_none_or(|a| a > STATUS_STALE_MS) {
        return WsState::Stale;
    }
    if !st.connected {
        return WsState::Reconnecting;
    }
    if v.last_untrusted_ms
        .is_some_and(|t| v.now_ms - t < UNTRUSTWORTHY_HOLD_MS)
    {
        return WsState::Untrustworthy;
    }
    if !st.subscribed {
        return WsState::Resyncing;
    }
    // Stream-level trust only. A single book that is still rebuilding is handled per game
    // (`ws_game_ok`: both of a game's books must be synced), so one bad market never takes the
    // whole fleet off the stream.
    let gap_recent = v.last_gap_ms.is_some_and(|t| v.now_ms - t < GAP_HOLD_MS);
    if gap_recent && st.uncertain > 0 {
        return WsState::SequenceGap;
    }
    if st.expected_tickers > 0 && st.synced == 0 {
        return WsState::Resyncing;
    }
    if st.last_msg_age_ms.is_some_and(|a| a > MSG_STALE_MS) {
        return WsState::Stale;
    }
    WsState::Synced
}

/// WS -> REST failover timing. Times are wall ms from the supervisor clock.
#[derive(Clone, Debug, Default, Serialize)]
pub struct Failover {
    pub count: u64,
    pub recoveries: u64,
    /// The instant the stream stopped being authoritative (event arrival or status evaluation).
    pub failure_detected_ms: Option<i64>,
    /// First housekeeping/poll cycle that ran with REST as the decision authority.
    pub rest_activated_ms: Option<i64>,
    /// First market book the REST fallback delivered after the failure.
    pub first_rest_book_ms: Option<i64>,
    pub last_ws_to_rest_activation_ms: Option<i64>,
    pub last_ws_to_first_rest_book_ms: Option<i64>,
    pub reason: Option<String>,
    #[serde(skip)]
    pub active: bool,
}

impl Failover {
    /// Authority was lost (state left `Synced`, or a failure event arrived).
    pub fn on_failure(&mut self, now_ms: i64, reason: &str) {
        if self.active {
            return;
        }
        self.active = true;
        self.count += 1;
        self.failure_detected_ms = Some(now_ms);
        self.rest_activated_ms = None;
        self.first_rest_book_ms = None;
        self.reason = Some(reason.chars().take(80).collect());
    }

    /// A poll cycle is now running with REST as the authority.
    pub fn on_rest_active(&mut self, now_ms: i64) {
        if self.active && self.rest_activated_ms.is_none() {
            self.rest_activated_ms = Some(now_ms);
            self.last_ws_to_rest_activation_ms = self.failure_detected_ms.map(|f| now_ms - f);
        }
    }

    /// The fallback delivered a book.
    pub fn on_rest_book(&mut self, now_ms: i64) {
        if self.active && self.first_rest_book_ms.is_none() {
            self.first_rest_book_ms = Some(now_ms);
            self.last_ws_to_first_rest_book_ms = self.failure_detected_ms.map(|f| now_ms - f);
        }
    }

    /// The stream is authoritative again.
    pub fn on_recovered(&mut self) {
        if self.active {
            self.active = false;
            self.recoveries += 1;
        }
    }
}

/// Latency histograms for one economic class (entry or hedge). Production ACK latency stays
/// `PENDING` (count 0) until a real order has been acknowledged: no zero is ever displayed.
#[derive(Clone, Default)]
pub struct ClassLatency {
    /// Frame read (or REST result handled) -> reducer decision.
    pub receive_to_decision: Hist,
    /// Reducer decision -> intent durable (fsync).
    pub decision_to_durable: Hist,
    /// Frame read -> order handed to the venue boundary (includes durable + governor).
    pub receive_to_send: Hist,
    /// Venue boundary call -> acknowledgement (real sends only).
    pub send_to_ack: Hist,
}

impl ClassLatency {
    pub fn summary(&self) -> serde_json::Value {
        let h = |x: &Hist| {
            if x.count == 0 {
                serde_json::json!("PENDING")
            } else {
                x.summary()
            }
        };
        serde_json::json!({
            "receive_to_decision": h(&self.receive_to_decision),
            "decision_to_durable": h(&self.decision_to_durable),
            "receive_to_send": h(&self.receive_to_send),
            "send_to_ack": h(&self.send_to_ack),
        })
    }
}

/// Whole-cent quote for the reducer from exact centicent prices. A sub-cent level is rounded
/// against us (bid down, ask up) and flagged, so the reducer never sees a better price than exists.
pub(crate) fn cents_conservative(bid_cc: i64, ask_cc: i64) -> Option<(u16, u16, bool)> {
    let bid = u16::try_from(bid_cc.div_euclid(100)).ok()?;
    let ask = u16::try_from((ask_cc + 99).div_euclid(100)).ok()?;
    let sub = bid_cc.rem_euclid(100) != 0 || ask_cc.rem_euclid(100) != 0;
    (bid >= 1 && ask <= 100 && bid <= ask).then_some((bid, ask, sub))
}

/// The strategy input for one synchronized top-of-book change on the stream. The same function is
/// used by the supervisor and the tests, so the path a frame takes into the reducer is one path.
pub fn ws_quote_input(
    event_id: &str,
    side: usize,
    bid_c: u16,
    ask_c: u16,
    wall_ms: i64,
    at_ms: i64,
) -> momento_strategy_nba::live_v1::Input {
    momento_strategy_nba::live_v1::Input::Quote {
        event_id: event_id.into(),
        quote: momento_strategy_nba::live_v1::Quote {
            side,
            bid: bid_c,
            ask: ask_c,
            receive_ms: wall_ms.min(at_ms),
            exchange_ms: None,
        },
    }
}

/// Short display name of a market event (`KXNBAGAME-26OCT03MIATOR` -> `26OCT03MIATOR`). Works for
/// every series: the text before the first `-` is the series.
pub fn short_event(event_id: &str) -> String {
    event_id
        .split_once('-')
        .map_or_else(|| event_id.to_string(), |(_, rest)| rest.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v1::ws_book::FeedStats;

    fn status(
        connected: bool,
        subscribed: bool,
        expected: usize,
        synced: usize,
        uncertain: usize,
    ) -> WsStatus {
        WsStatus {
            connected,
            subscribed,
            expected_tickers: expected,
            synced,
            uncertain,
            generation: 1,
            sid: Some(1),
            last_msg_age_ms: Some(100),
            connected_for_ms: Some(60_000),
            reconnects: 0,
            connect_failures: 0,
            gaps: 0,
            dropped_messages: 0,
            stats: FeedStats::default(),
        }
    }

    fn view(st: Option<WsStatus>, age: Option<u64>) -> StreamView {
        StreamView {
            status: st,
            status_age_ms: age,
            last_gap_ms: None,
            last_untrusted_ms: None,
            now_ms: 100_000,
        }
    }

    #[test]
    fn only_a_fully_synchronized_stream_is_authoritative() {
        let ok = view(Some(status(true, true, 4, 4, 0)), Some(300));
        assert_eq!(classify(&ok), WsState::Synced);
        // one book still rebuilding does not take the stream off authority (per-game gating does)
        let partial = view(Some(status(true, true, 4, 3, 1)), Some(300));
        assert_eq!(classify(&partial), WsState::Synced);
        assert!(classify(&ok).authoritative());
        let cases = [
            (view(None, None), WsState::Reconnecting),
            (
                view(Some(status(true, true, 4, 4, 0)), Some(6_000)),
                WsState::Stale,
            ),
            (
                view(Some(status(true, true, 4, 4, 0)), None),
                WsState::Stale,
            ),
            (
                view(Some(status(false, false, 4, 0, 0)), Some(100)),
                WsState::Reconnecting,
            ),
            (
                view(Some(status(true, false, 4, 0, 0)), Some(100)),
                WsState::Resyncing,
            ),
            (
                view(Some(status(true, true, 4, 0, 4)), Some(100)),
                WsState::Resyncing,
            ),
        ];
        for (v, want) in cases {
            assert_eq!(classify(&v), want);
            assert!(!classify(&v).authoritative());
        }
        let mut quiet = status(true, true, 4, 4, 0);
        quiet.last_msg_age_ms = Some(MSG_STALE_MS + 1);
        assert_eq!(classify(&view(Some(quiet), Some(100))), WsState::Stale);
    }

    #[test]
    fn a_fresh_gap_reads_sequence_gap_then_resyncing_and_malformed_frames_are_untrustworthy() {
        let mut v = view(Some(status(true, true, 4, 2, 2)), Some(100));
        v.last_gap_ms = Some(v.now_ms - 1_000);
        assert_eq!(classify(&v), WsState::SequenceGap);
        v.last_gap_ms = Some(v.now_ms - 20_000);
        assert_eq!(
            classify(&v),
            WsState::Synced,
            "partially rebuilt books are gated per game"
        );
        let mut none = view(Some(status(true, true, 4, 0, 4)), Some(100));
        none.last_gap_ms = Some(none.now_ms - 20_000);
        assert_eq!(classify(&none), WsState::Resyncing, "nothing in sync yet");
        let mut m = view(Some(status(true, true, 4, 4, 0)), Some(100));
        m.last_untrusted_ms = Some(m.now_ms - 2_000);
        assert_eq!(classify(&m), WsState::Untrustworthy);
        m.last_untrusted_ms = Some(m.now_ms - UNTRUSTWORTHY_HOLD_MS - 1);
        assert_eq!(classify(&m), WsState::Synced, "the hold expires");
    }

    #[test]
    fn failover_measures_activation_and_first_book_once_per_incident() {
        let mut f = Failover::default();
        f.on_rest_book(5); // not active: ignored
        assert_eq!(f.last_ws_to_first_rest_book_ms, None);
        f.on_failure(1_000, "WS_DISCONNECT");
        f.on_failure(1_050, "WS_GAP"); // the same incident
        assert_eq!(f.count, 1);
        f.on_rest_active(1_040);
        f.on_rest_active(1_900);
        f.on_rest_book(1_120);
        f.on_rest_book(1_500);
        assert_eq!(f.last_ws_to_rest_activation_ms, Some(40));
        assert_eq!(f.last_ws_to_first_rest_book_ms, Some(120));
        f.on_recovered();
        assert_eq!((f.active, f.recoveries), (false, 1));
        f.on_failure(9_000, "WS_GAP");
        assert_eq!(f.count, 2);
        assert_eq!(f.first_rest_book_ms, None, "a new incident starts clean");
    }

    #[test]
    fn class_latency_reports_pending_never_zero_for_unobserved_acks() {
        let mut c = ClassLatency::default();
        assert_eq!(c.summary()["send_to_ack"], "PENDING");
        c.receive_to_decision
            .record(std::time::Duration::from_micros(40));
        assert_eq!(c.summary()["receive_to_decision"]["n"], 1);
        assert_eq!(c.summary()["send_to_ack"], "PENDING");
    }

    #[test]
    fn short_event_names_work_for_every_series() {
        assert_eq!(short_event("KXNBAGAME-26OCT03MIATOR"), "26OCT03MIATOR");
        assert_eq!(short_event("KXNCAAMBGAME-26NOV10DUKUNC"), "26NOV10DUKUNC");
        assert_eq!(short_event("nodash"), "nodash");
    }
}
