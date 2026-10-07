//! Pure, deterministic collector state machine: no sockets, no clocks, no disk. It is fed
//! [`Event`]s with explicit [`Stamp`]s and returns [`Action`]s.
//!
//! The core never decides what is archived: the caller stores EVERY frame verbatim. The core
//! only decides what to ask the venue for, when to reconnect, and which QUALITY / WS_CTL
//! records to emit. Per-connection state is keyed by `(conn_gen, sid, market)`.
//!
//! Sequence rules follow `schemas/replay_v1.md`: per `(conn_gen, sid)` the first sequenced
//! frame sets the baseline, `last+1` is in order, `== last` is a DUPLICATE (not applied),
//! `< last` a REORDER (not applied, sid uncertain), `> last+1` a GAP (every market seen on
//! that sid is uncertain until its next snapshot).
//!
//! Recovery ladder (per affected market, one grouped command per sid and rung):
//! `get_snapshot` -> `resubscribe` (delete_markets + add_markets) -> full reconnect, each rung
//! waiting `rung_timeout` for a snapshot frame before escalating. The start rung is
//! configurable; the default is reconnect-only until the venue has been probed.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Map, Value, json};

use crate::book::{ApplyError, Book, parse_price, parse_qty};
use crate::protocol::{Channel, Command, UpdateAction};

const NS: u64 = 1_000_000_000;
const MS: u64 = 1_000_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Rung {
    GetSnapshot,
    Resubscribe,
    Reconnect,
}

impl Rung {
    pub fn as_str(self) -> &'static str {
        match self {
            Rung::GetSnapshot => "get_snapshot",
            Rung::Resubscribe => "resubscribe",
            Rung::Reconnect => "reconnect",
        }
    }

    pub fn parse(s: &str) -> Option<Rung> {
        match s {
            "get_snapshot" => Some(Rung::GetSnapshot),
            "resubscribe" => Some(Rung::Resubscribe),
            "reconnect" => Some(Rung::Reconnect),
            _ => None,
        }
    }

    fn next(self) -> Rung {
        match self {
            Rung::GetSnapshot => Rung::Resubscribe,
            Rung::Resubscribe | Rung::Reconnect => Rung::Reconnect,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SubscriptionMode {
    /// One subscribe per channel for every desired market; add/delete_markets for changes.
    Shared,
    /// One orderbook_delta subscribe per game (trade/ticker stay shared).
    PerGame,
}

impl SubscriptionMode {
    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "shared" => Some(Self::Shared),
            "per_game" => Some(Self::PerGame),
            _ => None,
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Shared => "shared",
            Self::PerGame => "per_game",
        }
    }
}

#[derive(Clone, Debug)]
pub struct CoreConfig {
    pub mode: SubscriptionMode,
    pub recovery_start: Rung,
    /// Time to see a snapshot frame for an affected market before escalating a rung.
    pub rung_timeout_ns: u64,
    pub ack_deadline_ns: u64,
    pub idle_dead_ns: u64,
    pub backoff_min_ns: u64,
    pub backoff_max_ns: u64,
    /// A connection that stayed up this long resets the reconnect backoff.
    pub stable_after_ns: u64,
    pub sleep_gap_ns: u64,
    /// Time a freshly subscribed market has to produce its first snapshot.
    pub initial_snapshot_ns: u64,
    /// Minimum spacing of reconnects caused only by markets that never produced a snapshot.
    pub initial_reconnect_holdoff_ns: u64,
    pub channels: BTreeSet<Channel>,
    pub seed: u64,
    /// Kalshi documents a per-subscription market cap (error 26) without stating its value, so no
    /// single command carries more than this many tickers: the initial subscribe takes the first
    /// batch and the rest follow as `add_markets` commands (and `delete_markets` likewise).
    pub max_markets_per_command: usize,
}

impl Default for CoreConfig {
    fn default() -> Self {
        Self {
            mode: SubscriptionMode::Shared,
            recovery_start: Rung::Reconnect,
            rung_timeout_ns: 5 * NS,
            ack_deadline_ns: 10 * NS,
            idle_dead_ns: 45 * NS,
            backoff_min_ns: NS,
            backoff_max_ns: 30 * NS,
            stable_after_ns: 60 * NS,
            sleep_gap_ns: 5 * NS,
            initial_snapshot_ns: 10 * NS,
            initial_reconnect_holdoff_ns: 300 * NS,
            channels: [
                Channel::OrderbookDelta,
                Channel::Trade,
                Channel::Ticker,
                Channel::MarketLifecycleV2,
            ]
            .into_iter()
            .collect(),
            seed: 0x9E37_79B9_7F4A_7C15,
            max_markets_per_command: 100,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Stamp {
    pub wall_ns: i64,
    pub mono_ns: u64,
}

/// Desired markets grouped by game (the registry's `game_key`).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Desired {
    pub games: BTreeMap<String, BTreeSet<String>>,
}

impl Desired {
    pub fn from_tickers<I: IntoIterator<Item = S>, S: Into<String>>(tickers: I) -> Self {
        let mut games = BTreeMap::new();
        let set: BTreeSet<String> = tickers.into_iter().map(Into::into).collect();
        if !set.is_empty() {
            games.insert("*".to_string(), set);
        }
        Self { games }
    }

    pub fn tickers(&self) -> BTreeSet<String> {
        self.games.values().flatten().cloned().collect()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FrameType {
    OrderbookSnapshot,
    OrderbookDelta,
    Trade,
    Ticker,
    Lifecycle,
    Subscribed,
    Ok,
    Error,
    Unsubscribed,
    Other,
    Invalid,
}

#[derive(Debug, Clone)]
pub struct Classified {
    pub ty: FrameType,
    pub id: Option<u64>,
    pub sid: Option<u64>,
    pub seq: Option<u64>,
    /// `msg.market_ticker` (else `msg.ticker`): the seal-index market of this frame.
    pub market: Option<String>,
    pub value: Option<Value>,
}

/// Parse a frame once. Never fails: unparseable text is `FrameType::Invalid`.
pub fn classify(text: &str) -> Classified {
    let Ok(v) = serde_json::from_str::<Value>(text) else {
        return Classified {
            ty: FrameType::Invalid,
            id: None,
            sid: None,
            seq: None,
            market: None,
            value: None,
        };
    };
    let ty = match v.get("type").and_then(Value::as_str) {
        Some("orderbook_snapshot") => FrameType::OrderbookSnapshot,
        Some("orderbook_delta") => FrameType::OrderbookDelta,
        Some("trade") => FrameType::Trade,
        Some("ticker") => FrameType::Ticker,
        Some(t) if t.starts_with("market_lifecycle") => FrameType::Lifecycle,
        Some("subscribed") => FrameType::Subscribed,
        Some("ok") => FrameType::Ok,
        Some("error") => FrameType::Error,
        Some("unsubscribed") => FrameType::Unsubscribed,
        _ => FrameType::Other,
    };
    let top = |k: &str| v.get(k).and_then(Value::as_u64);
    let sid = top("sid").or_else(|| {
        v.get("msg")
            .and_then(|m| m.get("sid"))
            .and_then(Value::as_u64)
    });
    let seq = top("seq");
    let id = top("id");
    let market = crate::tape::market_of_value(&v);
    Classified {
        ty,
        id,
        sid,
        seq,
        market,
        value: Some(v),
    }
}

#[derive(Debug)]
pub enum Event<'a> {
    Tick,
    Desired(Desired),
    /// Socket + handshake succeeded. The core assigns the next `conn_gen`.
    Connected,
    ConnectFailed(&'a str),
    /// The socket died on its own (read/write error, close frame).
    Disconnected(&'a str),
    /// Non-text WebSocket traffic (ping/pong): proof of life.
    Activity,
    Frame(&'a str),
    FrameClassified(&'a Classified),
    /// Diagnostic only (`--probe-get-snapshot-after-s`, demo environment): ask for an in-place
    /// snapshot of up to two markets of the first orderbook subscription and record how the venue answers.
    ProbeSnapshot,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Action {
    /// Open a connection now (blocking); report `Connected` or `ConnectFailed`.
    Connect,
    Send(Command),
    /// Close the socket now. The core already considers the connection down.
    CloseSocket {
        reason: String,
    },
    /// A QUALITY tape record (`{"ev": ...}`).
    Quality(Value),
    /// A WS_CTL tape record.
    Ctl(Value),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Trust {
    /// No snapshot yet on this connection.
    Unsynced,
    Trusted,
    /// Gap / reorder on the sid: unknown until the next snapshot.
    Uncertain,
    /// This market alone saw corruption.
    Quarantined,
}

#[derive(Debug, Clone, Default)]
pub struct Counters {
    pub frames: u64,
    pub snapshots: u64,
    pub deltas: u64,
    pub duplicates: u64,
    pub reorders: u64,
    pub gaps: u64,
    pub malformed: u64,
    pub quarantines: u64,
    pub unknown_market_frames: u64,
    pub unattributed_frames: u64,
    pub reconnects: u64,
    pub resyncs_completed: u64,
}

#[derive(Debug, Clone, Default)]
pub struct Summary {
    pub conn_gen: u32,
    pub connected: bool,
    pub desired_markets: usize,
    pub subscribed_markets: usize,
    pub healthy: usize,
    pub degraded: usize,
    pub recovering: usize,
}

#[derive(Debug)]
struct Recovery {
    rung: Rung,
    deadline: u64,
}

#[derive(Debug)]
struct Market {
    trust: Trust,
    book: Option<Book>,
    ever_synced: bool,
    recovery: Option<Recovery>,
    reason: &'static str,
    expect_by: Option<u64>,
    suppressed: u64,
    recovery_started: u64,
}

impl Market {
    fn unsynced(expect_by: u64) -> Self {
        Self {
            trust: Trust::Unsynced,
            book: None,
            ever_synced: false,
            recovery: None,
            reason: "",
            expect_by: Some(expect_by),
            suppressed: 0,
            recovery_started: 0,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum SubState {
    Pending,
    Active,
}

#[derive(Debug)]
struct Sub {
    channel: Channel,
    tickers: BTreeSet<String>,
    sid: Option<u64>,
    state: SubState,
    dirty: bool,
}

type SubKey = (Channel, String);

#[derive(Debug)]
enum PendingKind {
    Subscribe(SubKey),
    Unsubscribe,
    Update {
        action: UpdateAction,
        markets: Vec<String>,
        sid: u64,
        rung: Option<Rung>,
    },
}

#[derive(Debug)]
struct Pending {
    kind: PendingKind,
    sent_mono: u64,
}

#[derive(Debug, Default)]
struct SeqTrack {
    last: u64,
    seen: bool,
}

enum SeqOutcome {
    InOrder,
    Duplicate,
    Reorder { last: u64 },
    Gap { expected: u64, got: u64 },
}

#[derive(Debug, Default)]
struct RateWindow {
    start: u64,
    emitted: u32,
    suppressed: u64,
}

const RATE_LIMITED: [&str; 5] = [
    "DUPLICATE_FRAME",
    "SEQ_REORDER",
    "MALFORMED_FRAME",
    "DELTA_BEFORE_SNAPSHOT",
    "NEGATIVE_QTY",
];
const RATE_WINDOW_NS: u64 = 10 * NS;
const RATE_BURST: u32 = 20;

pub struct Core {
    cfg: CoreConfig,
    desired: Desired,
    up: bool,
    conn_gen: u32,
    next_cmd_id: u64,
    subs: BTreeMap<SubKey, Sub>,
    pending: BTreeMap<u64, Pending>,
    seq: BTreeMap<(u32, u64), SeqTrack>,
    markets: BTreeMap<(u32, u64, String), Market>,
    last_stamp: Option<Stamp>,
    last_rx: u64,
    connected_at: u64,
    next_attempt: u64,
    backoff: u64,
    connect_in_flight: bool,
    ever_connected: bool,
    rng: u64,
    last_initial_reconnect: Option<u64>,
    next_timer: u64,
    batch: Vec<((u32, u64, String), Rung)>,
    out: Vec<Action>,
    rate: BTreeMap<&'static str, RateWindow>,
    pub counters: Counters,
}

fn ev(name: &str, fields: Value) -> Value {
    let mut m = match fields {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    m.insert("ev".into(), Value::String(name.to_string()));
    Value::Object(m)
}

impl Core {
    /// `start_conn_gen` is the highest generation already on the tape (the first connection
    /// of this process becomes `start_conn_gen + 1`).
    pub fn new(cfg: CoreConfig, start_conn_gen: u32) -> Self {
        let backoff = cfg.backoff_min_ns;
        let rng = cfg.seed | 1;
        Self {
            cfg,
            desired: Desired::default(),
            up: false,
            conn_gen: start_conn_gen,
            next_cmd_id: 1,
            subs: BTreeMap::new(),
            pending: BTreeMap::new(),
            seq: BTreeMap::new(),
            markets: BTreeMap::new(),
            last_stamp: None,
            last_rx: 0,
            connected_at: 0,
            next_attempt: 0,
            backoff,
            connect_in_flight: false,
            ever_connected: false,
            rng,
            last_initial_reconnect: None,
            next_timer: 0,
            batch: Vec::new(),
            out: Vec::new(),
            rate: BTreeMap::new(),
            counters: Counters::default(),
        }
    }

    pub fn conn_gen(&self) -> u32 {
        self.conn_gen
    }
    pub fn is_up(&self) -> bool {
        self.up
    }
    pub fn desired(&self) -> &Desired {
        &self.desired
    }

    pub fn market_trust(&self, ticker: &str) -> Option<Trust> {
        self.markets
            .iter()
            .find(|(k, _)| k.0 == self.conn_gen && k.2 == ticker)
            .map(|(_, m)| m.trust)
    }

    /// Best (bid, ask) in price_e4 of a market's minimal book, for health only.
    pub fn best_of(&self, ticker: &str) -> Option<(Option<i64>, Option<i64>)> {
        self.markets
            .iter()
            .find(|(k, _)| k.0 == self.conn_gen && k.2 == ticker)
            .and_then(|(_, m)| m.book.as_ref())
            .map(|b| (b.best_bid(), b.best_ask()))
    }

    pub fn sid_of_channel(&self, ch: Channel, scope: &str) -> Option<u64> {
        self.subs.get(&(ch, scope.to_string())).and_then(|s| s.sid)
    }

    pub fn summary(&self) -> Summary {
        let want = self.desired.tickers();
        let mut subscribed = 0;
        let mut healthy = 0;
        for t in &want {
            if let Some(m) = self
                .markets
                .iter()
                .find(|(k, _)| k.0 == self.conn_gen && &k.2 == t)
                .map(|(_, m)| m)
                && self.up
            {
                subscribed += 1;
                if m.trust == Trust::Trusted {
                    healthy += 1;
                }
            }
        }
        Summary {
            conn_gen: self.conn_gen,
            connected: self.up,
            desired_markets: want.len(),
            subscribed_markets: subscribed,
            healthy,
            degraded: want.len() - healthy,
            recovering: self
                .markets
                .values()
                .filter(|m| m.recovery.is_some())
                .count(),
        }
    }

    // ------------------------------------------------------------------ entry point

    pub fn on_event(&mut self, now: Stamp, event: Event<'_>) -> Vec<Action> {
        self.check_clock(now);
        let timers = matches!(event, Event::Tick) || now.mono_ns >= self.next_timer;
        match event {
            Event::Tick => {}
            Event::Desired(d) => self.on_desired(now, d),
            Event::Connected => self.on_connected(now),
            Event::ConnectFailed(why) => self.on_connect_failed(now, why),
            Event::Disconnected(why) => {
                if self.up {
                    self.go_down(now, why, false, true);
                }
            }
            Event::Activity => {
                if self.up {
                    self.last_rx = now.mono_ns;
                }
            }
            Event::Frame(text) => {
                let c = classify(text);
                self.on_frame(now, &c);
            }
            Event::FrameClassified(c) => self.on_frame(now, c),
            Event::ProbeSnapshot => self.on_probe_snapshot(now),
        }
        if timers {
            self.next_timer = now.mono_ns + 100 * MS;
            self.run_timers(now);
        }
        self.flush_batch(now);
        self.last_stamp = Some(now);
        std::mem::take(&mut self.out)
    }

    // ------------------------------------------------------------------ helpers

    fn jitter(&mut self, bound: u64) -> u64 {
        // xorshift64
        let mut x = self.rng;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.rng = x;
        if bound == 0 { 0 } else { x % bound }
    }

    fn quality(&mut self, now: Stamp, name: &'static str, fields: Value) {
        let mut v = ev(name, fields);
        if RATE_LIMITED.contains(&name) {
            let w = self.rate.entry(name).or_default();
            if now.mono_ns.saturating_sub(w.start) >= RATE_WINDOW_NS {
                if w.suppressed > 0
                    && let Some(o) = v.as_object_mut()
                {
                    o.insert("suppressed_before".into(), json!(w.suppressed));
                }
                *w = RateWindow {
                    start: now.mono_ns,
                    emitted: 0,
                    suppressed: 0,
                };
            }
            if w.emitted >= RATE_BURST {
                w.suppressed += 1;
                return;
            }
            w.emitted += 1;
        }
        self.out.push(Action::Quality(v));
    }

    fn ctl(&mut self, name: &str, fields: Value) {
        self.out.push(Action::Ctl(ev(name, fields)));
    }

    fn check_clock(&mut self, now: Stamp) {
        let Some(prev) = self.last_stamp else { return };
        let dw = now.wall_ns - prev.wall_ns;
        let dm = (now.mono_ns as i64) - (prev.mono_ns as i64);
        let skew = dw - dm;
        let limit = self.cfg.sleep_gap_ns as i64;
        if skew > limit {
            self.quality(
                now,
                "HOST_SLEEP_GAP",
                json!({"wall_advanced_ns": dw, "mono_advanced_ns": dm, "gap_ns": skew}),
            );
            if self.up {
                self.go_down(now, "HOST_SLEEP_GAP", true, false);
            }
        } else if skew < -limit {
            self.quality(
                now,
                "CLOCK_STEP",
                json!({"wall_advanced_ns": dw, "mono_advanced_ns": dm, "step_ns": skew}),
            );
        }
    }

    // ------------------------------------------------------------------ connection

    fn on_connected(&mut self, now: Stamp) {
        self.connect_in_flight = false;
        self.conn_gen += 1;
        self.up = true;
        self.connected_at = now.mono_ns;
        self.last_rx = now.mono_ns;
        self.subs.clear();
        self.pending.clear();
        self.seq.retain(|k, _| k.0 == self.conn_gen);
        self.markets.clear();
        self.batch.clear();
        if self.ever_connected {
            self.counters.reconnects += 1;
            let gen_now = self.conn_gen;
            self.quality(now, "WS_RECONNECT", json!({"conn_gen": gen_now}));
        }
        self.ever_connected = true;
        let gen_now = self.conn_gen;
        self.ctl("connect", json!({"conn_gen": gen_now}));
        self.reconcile(now);
    }

    fn on_connect_failed(&mut self, now: Stamp, why: &str) {
        self.connect_in_flight = false;
        self.up = false;
        let wait = self.schedule_retry(now, false);
        self.ctl(
            "connect_failed",
            json!({"error": why, "retry_in_ms": wait / MS}),
        );
    }

    /// Close the connection (if `close`), record why, and schedule the retry.
    fn go_down(&mut self, now: Stamp, reason: &str, close: bool, from_socket: bool) {
        if !self.up {
            return;
        }
        let up_for = now.mono_ns.saturating_sub(self.connected_at);
        if close {
            self.out.push(Action::CloseSocket {
                reason: reason.to_string(),
            });
        }
        self.up = false;
        let g = self.conn_gen;
        self.quality(
            now,
            "WS_DISCONNECT",
            json!({"reason": reason, "conn_gen": g, "up_ms": up_for / MS, "socket_closed_by_peer": from_socket}),
        );
        self.ctl("disconnect", json!({"reason": reason, "conn_gen": g}));
        self.subs.clear();
        self.pending.clear();
        self.markets.clear();
        self.batch.clear();
        if self.desired.tickers().is_empty() {
            self.next_attempt = now.mono_ns;
        } else {
            let stable = up_for >= self.cfg.stable_after_ns;
            self.schedule_retry(now, stable);
        }
    }

    fn schedule_retry(&mut self, now: Stamp, stable: bool) -> u64 {
        if stable {
            self.backoff = self.cfg.backoff_min_ns;
        }
        let jit = self.jitter((self.backoff / 4).max(1));
        let wait = self.backoff + jit;
        self.next_attempt = now.mono_ns + wait;
        self.backoff = (self.backoff * 2).min(self.cfg.backoff_max_ns);
        wait
    }

    // ------------------------------------------------------------------ desired set

    fn on_desired(&mut self, now: Stamp, d: Desired) {
        if d == self.desired {
            return;
        }
        self.desired = d;
        if !self.up {
            return;
        }
        if self.desired.tickers().is_empty() {
            // Nothing to record: drop the connection (no retry until markets appear).
            self.go_down(now, "NO_DESIRED_MARKETS", true, false);
            return;
        }
        self.reconcile(now);
    }

    fn wanted_subs(&self) -> BTreeMap<SubKey, BTreeSet<String>> {
        let mut wanted: BTreeMap<SubKey, BTreeSet<String>> = BTreeMap::new();
        if self.cfg.channels.contains(&Channel::MarketLifecycleV2) {
            wanted.insert((Channel::MarketLifecycleV2, "*".into()), BTreeSet::new());
        }
        let all = self.desired.tickers();
        for ch in [Channel::OrderbookDelta, Channel::Trade, Channel::Ticker] {
            if !self.cfg.channels.contains(&ch) {
                continue;
            }
            if ch == Channel::OrderbookDelta && self.cfg.mode == SubscriptionMode::PerGame {
                for (g, ts) in &self.desired.games {
                    if !ts.is_empty() {
                        wanted.insert((ch, g.clone()), ts.clone());
                    }
                }
            } else if !all.is_empty() {
                wanted.insert((ch, "*".into()), all.clone());
            }
        }
        wanted
    }

    fn new_cmd_id(&mut self) -> u64 {
        let id = self.next_cmd_id;
        self.next_cmd_id += 1;
        id
    }

    /// Diff the desired state against the live subscriptions and send what is needed.
    fn reconcile(&mut self, now: Stamp) {
        if !self.up {
            return;
        }
        let wanted = self.wanted_subs();
        // drop subscriptions that are no longer wanted
        let stale: Vec<SubKey> = self
            .subs
            .keys()
            .filter(|k| !wanted.contains_key(*k))
            .cloned()
            .collect();
        for key in stale {
            self.drop_sub(now, &key);
        }
        for (key, want) in wanted {
            match self.subs.get(&key) {
                None => self.send_subscribe(now, key, want),
                Some(s) if s.state == SubState::Pending => {
                    if let Some(s) = self.subs.get_mut(&key)
                        && s.tickers != want
                    {
                        s.dirty = true;
                    }
                }
                Some(_) => self.diff_sub(now, &key, want),
            }
        }
    }

    fn send_subscribe(&mut self, now: Stamp, key: SubKey, want: BTreeSet<String>) {
        let id = self.new_cmd_id();
        let cap = self.cfg.max_markets_per_command.max(1);
        let first: BTreeSet<String> = if key.0.market_filtered() {
            want.iter().take(cap).cloned().collect()
        } else {
            want.clone()
        };
        let more = first.len() < want.len();
        let cmd = Command::Subscribe {
            id,
            channel: key.0,
            market_tickers: first.iter().cloned().collect(),
        };
        self.subs.insert(
            key.clone(),
            Sub {
                channel: key.0,
                tickers: first,
                sid: None,
                state: SubState::Pending,
                // the remaining markets are added by the reconcile that runs when this is acked
                dirty: more,
            },
        );
        self.pending.insert(
            id,
            Pending {
                kind: PendingKind::Subscribe(key),
                sent_mono: now.mono_ns,
            },
        );
        self.out.push(Action::Send(cmd));
    }

    fn drop_sub(&mut self, now: Stamp, key: &SubKey) {
        let Some(sub) = self.subs.remove(key) else {
            return;
        };
        if let Some(sid) = sub.sid {
            let id = self.new_cmd_id();
            self.pending.insert(
                id,
                Pending {
                    kind: PendingKind::Unsubscribe,
                    sent_mono: now.mono_ns,
                },
            );
            self.out.push(Action::Send(Command::Unsubscribe {
                id,
                sids: vec![sid],
            }));
            let gen_now = self.conn_gen;
            self.markets.retain(|k, _| !(k.0 == gen_now && k.1 == sid));
        }
    }

    fn diff_sub(&mut self, now: Stamp, key: &SubKey, want: BTreeSet<String>) {
        let (sid, added, removed) = {
            let Some(sub) = self.subs.get_mut(key) else {
                return;
            };
            let added: Vec<String> = want.difference(&sub.tickers).cloned().collect();
            let removed: Vec<String> = sub.tickers.difference(&want).cloned().collect();
            if added.is_empty() && removed.is_empty() {
                return;
            }
            if !key.0.market_filtered() {
                return;
            }
            let Some(sid) = sub.sid else {
                sub.dirty = true;
                return;
            };
            sub.tickers = want;
            (sid, added, removed)
        };
        let gen_now = self.conn_gen;
        let cap = self.cfg.max_markets_per_command.max(1);
        for chunk in removed.chunks(cap) {
            let removed = chunk.to_vec();
            let id = self.new_cmd_id();
            self.pending.insert(
                id,
                Pending {
                    kind: PendingKind::Update {
                        action: UpdateAction::DeleteMarkets,
                        markets: removed.clone(),
                        sid,
                        rung: None,
                    },
                    sent_mono: now.mono_ns,
                },
            );
            self.out.push(Action::Send(Command::Update {
                id,
                sid,
                action: UpdateAction::DeleteMarkets,
                market_tickers: removed.clone(),
            }));
            if key.0 == Channel::OrderbookDelta {
                for t in &removed {
                    self.markets.remove(&(gen_now, sid, t.clone()));
                }
            }
        }
        for chunk in added.chunks(cap) {
            let added = chunk.to_vec();
            let id = self.new_cmd_id();
            self.pending.insert(
                id,
                Pending {
                    kind: PendingKind::Update {
                        action: UpdateAction::AddMarkets,
                        markets: added.clone(),
                        sid,
                        rung: None,
                    },
                    sent_mono: now.mono_ns,
                },
            );
            self.out.push(Action::Send(Command::Update {
                id,
                sid,
                action: UpdateAction::AddMarkets,
                market_tickers: added.clone(),
            }));
            if key.0 == Channel::OrderbookDelta {
                let by = now.mono_ns + self.cfg.ack_deadline_ns + self.cfg.initial_snapshot_ns;
                for t in added {
                    self.markets
                        .entry((gen_now, sid, t))
                        .or_insert_with(|| Market::unsynced(by));
                }
            }
        }
    }

    fn create_markets_for_sub(&mut self, now: Stamp, key: &SubKey) {
        let Some(sub) = self.subs.get(key) else {
            return;
        };
        if sub.channel != Channel::OrderbookDelta {
            return;
        }
        let Some(sid) = sub.sid else { return };
        let by = now.mono_ns + self.cfg.initial_snapshot_ns;
        let gen_now = self.conn_gen;
        let tickers: Vec<String> = sub.tickers.iter().cloned().collect();
        for t in tickers {
            self.markets
                .entry((gen_now, sid, t))
                .or_insert_with(|| Market::unsynced(by));
        }
    }

    // ------------------------------------------------------------------ frames

    fn on_frame(&mut self, now: Stamp, c: &Classified) {
        if !self.up {
            return;
        }
        self.last_rx = now.mono_ns;
        self.counters.frames += 1;
        match c.ty {
            FrameType::Invalid => {
                self.counters.malformed += 1;
                self.quality(now, "MALFORMED_FRAME", json!({"reason": "NOT_JSON"}));
            }
            FrameType::OrderbookSnapshot | FrameType::OrderbookDelta => {
                self.resolve_snapshot_reply(c);
                self.on_orderbook(now, c);
            }
            FrameType::Trade | FrameType::Ticker | FrameType::Lifecycle => {
                self.on_other_data(now, c)
            }
            FrameType::Subscribed | FrameType::Ok | FrameType::Error | FrameType::Unsubscribed => {
                self.on_response(now, c)
            }
            FrameType::Other => {}
        }
    }

    fn observe_seq(&mut self, sid: u64, seq: u64) -> SeqOutcome {
        let t = self.seq.entry((self.conn_gen, sid)).or_default();
        if !t.seen {
            t.seen = true;
            t.last = seq;
            return SeqOutcome::InOrder;
        }
        if seq == t.last + 1 {
            t.last = seq;
            SeqOutcome::InOrder
        } else if seq == t.last {
            SeqOutcome::Duplicate
        } else if seq < t.last {
            SeqOutcome::Reorder { last: t.last }
        } else {
            let expected = t.last + 1;
            t.last = seq;
            SeqOutcome::Gap { expected, got: seq }
        }
    }

    /// An `ok` reply to `update_subscription` (add/delete markets, get_snapshot) carries the sid's
    /// `sid` + `seq`, and **consumes a sequence number** on that subscription (verified against the
    /// Kalshi demo exchange: an `ok` with seq 1 was followed by snapshots at seq 2, 3, ...). It is
    /// not data, but it must take part in continuity, otherwise every such acknowledgement would look
    /// like a one-frame gap on the very next delta.
    /// The venue answers `update_subscription get_snapshot` with `orderbook_snapshot` frames that carry
    /// the command's `id` and NO `ok` (verified on the Kalshi demo exchange). Such a snapshot is the
    /// reply, so it resolves the pending command; otherwise the ack deadline would later misread the
    /// missing `ok` as a dead connection and reconnect, defeating the in-place recovery.
    fn resolve_snapshot_reply(&mut self, c: &Classified) {
        if c.ty != FrameType::OrderbookSnapshot {
            return;
        }
        let Some(id) = c.id else { return };
        let is_get_snapshot = self.pending.get(&id).is_some_and(|p| {
            matches!(
                p.kind,
                PendingKind::Update {
                    action: UpdateAction::GetSnapshot,
                    ..
                }
            )
        });
        if is_get_snapshot {
            self.pending.remove(&id);
            self.ctl(
                "ack",
                json!({"id": id, "type": "orderbook_snapshot", "matched": true, "via": "snapshot_reply"}),
            );
        }
    }

    fn on_probe_snapshot(&mut self, now: Stamp) {
        if !self.up {
            return;
        }
        let found = self
            .subs
            .iter()
            .find(|(k, s)| k.0 == Channel::OrderbookDelta && s.sid.is_some())
            .and_then(|(_, s)| {
                s.sid
                    .map(|sid| (sid, s.tickers.iter().take(2).cloned().collect::<Vec<_>>()))
            });
        let Some((sid, markets)) = found else { return };
        if markets.is_empty() {
            return;
        }
        let id = self.new_cmd_id();
        self.pending.insert(
            id,
            Pending {
                kind: PendingKind::Update {
                    action: UpdateAction::GetSnapshot,
                    markets: markets.clone(),
                    sid,
                    rung: None,
                },
                sent_mono: now.mono_ns,
            },
        );
        self.ctl(
            "probe_get_snapshot",
            json!({"id": id, "sid": sid, "markets": markets}),
        );
        self.out.push(Action::Send(Command::Update {
            id,
            sid,
            action: UpdateAction::GetSnapshot,
            market_tickers: markets,
        }));
    }

    fn on_ok_seq(&mut self, now: Stamp, c: &Classified) {
        let (Some(sid), Some(seq)) = (c.sid, c.seq) else {
            return;
        };
        let is_orderbook = self
            .subs
            .values()
            .any(|s| s.channel == Channel::OrderbookDelta && s.sid == Some(sid));
        match self.observe_seq(sid, seq) {
            SeqOutcome::InOrder => {}
            SeqOutcome::Duplicate => {
                self.counters.duplicates += 1;
                self.quality(
                    now,
                    "DUPLICATE_FRAME",
                    json!({"channel": "ok", "sid": sid, "seq": seq}),
                );
            }
            SeqOutcome::Reorder { last } => {
                self.counters.reorders += 1;
                let affected = if is_orderbook {
                    self.mark_sid_uncertain(now, sid, "SEQ_REORDER")
                } else {
                    Vec::new()
                };
                self.quality(
                    now,
                    "SEQ_REORDER",
                    json!({"channel": "ok", "sid": sid, "seq": seq, "last": last, "markets": affected}),
                );
            }
            SeqOutcome::Gap { expected, got } => {
                self.counters.gaps += 1;
                let affected = if is_orderbook {
                    self.mark_sid_uncertain(now, sid, "SEQ_GAP")
                } else {
                    Vec::new()
                };
                self.quality(
                    now,
                    "SEQ_GAP",
                    json!({"channel": "ok", "sid": sid, "expected": expected, "got": got, "markets": affected}),
                );
            }
        }
    }

    fn on_other_data(&mut self, now: Stamp, c: &Classified) {
        let (Some(sid), Some(seq)) = (c.sid, c.seq) else {
            return;
        };
        let channel = match c.ty {
            FrameType::Trade => "trade",
            FrameType::Ticker => "ticker",
            _ => "market_lifecycle_v2",
        };
        match self.observe_seq(sid, seq) {
            SeqOutcome::InOrder => {}
            SeqOutcome::Duplicate => {
                self.counters.duplicates += 1;
                self.quality(
                    now,
                    "DUPLICATE_FRAME",
                    json!({"channel": channel, "sid": sid, "seq": seq}),
                );
            }
            SeqOutcome::Reorder { last } => {
                self.counters.reorders += 1;
                self.quality(
                    now,
                    "SEQ_REORDER",
                    json!({"channel": channel, "sid": sid, "seq": seq, "last": last}),
                );
            }
            SeqOutcome::Gap { expected, got } => {
                self.counters.gaps += 1;
                self.quality(
                    now,
                    "SEQ_GAP",
                    json!({"channel": channel, "sid": sid, "expected": expected, "got": got, "markets": []}),
                );
            }
        }
    }

    fn markets_on_sid(&self, sid: u64) -> Vec<String> {
        let g = self.conn_gen;
        self.markets
            .range((g, sid, String::new())..)
            .take_while(|(k, _)| k.0 == g && k.1 == sid)
            .map(|(k, _)| k.2.clone())
            .collect()
    }

    fn find_market_key(&self, ticker: &str) -> Option<(u32, u64, String)> {
        let g = self.conn_gen;
        self.markets
            .keys()
            .find(|k| k.0 == g && k.2 == ticker)
            .cloned()
    }

    /// An orderbook subscription whose ack lacked a sid learns it from the first data frame.
    fn infer_sid(&mut self, now: Stamp, sid: u64, ticker: Option<&str>) {
        let known = self.subs.values().any(|s| s.sid == Some(sid));
        if known {
            return;
        }
        let Some(t) = ticker else { return };
        let key = self
            .subs
            .iter()
            .find(|(_, s)| {
                s.channel == Channel::OrderbookDelta && s.sid.is_none() && s.tickers.contains(t)
            })
            .map(|(k, _)| k.clone());
        if let Some(key) = key {
            if let Some(s) = self.subs.get_mut(&key) {
                s.sid = Some(sid);
                s.state = SubState::Active;
            }
            self.ctl(
                "sid_inferred",
                json!({"sid": sid, "channel": "orderbook_delta", "market": t}),
            );
            self.create_markets_for_sub(now, &key);
        }
    }

    fn on_orderbook(&mut self, now: Stamp, c: &Classified) {
        let is_snapshot = c.ty == FrameType::OrderbookSnapshot;
        let ty_name = if is_snapshot {
            "orderbook_snapshot"
        } else {
            "orderbook_delta"
        };
        let ticker = c
            .value
            .as_ref()
            .and_then(|v| v.get("msg"))
            .and_then(|m| m.get("market_ticker"))
            .and_then(Value::as_str)
            .map(str::to_string);
        let (Some(sid), Some(seq)) = (c.sid, c.seq) else {
            self.counters.malformed += 1;
            self.quality(
                now,
                "MALFORMED_FRAME",
                json!({"reason": "MISSING_SID_OR_SEQ", "type": ty_name, "market": ticker}),
            );
            if let Some(t) = &ticker
                && let Some(key) = self.find_market_key(t)
            {
                self.quarantine(now, key, "MISSING_SID_OR_SEQ");
            }
            return;
        };
        self.infer_sid(now, sid, ticker.as_deref());
        let mut gapped = false;
        match self.observe_seq(sid, seq) {
            SeqOutcome::InOrder => {}
            SeqOutcome::Duplicate => {
                self.counters.duplicates += 1;
                self.quality(
                    now,
                    "DUPLICATE_FRAME",
                    json!({"channel": "orderbook_delta", "sid": sid, "seq": seq, "market": ticker}),
                );
                return;
            }
            SeqOutcome::Reorder { last } => {
                self.counters.reorders += 1;
                let affected = self.mark_sid_uncertain(now, sid, "SEQ_REORDER");
                self.quality(
                    now,
                    "SEQ_REORDER",
                    json!({"channel": "orderbook_delta", "sid": sid, "seq": seq, "last": last, "markets": affected}),
                );
                return;
            }
            SeqOutcome::Gap { expected, got } => {
                self.counters.gaps += 1;
                gapped = true;
                let affected = self.mark_sid_uncertain(now, sid, "SEQ_GAP");
                self.quality(
                    now,
                    "SEQ_GAP",
                    json!({"channel": "orderbook_delta", "sid": sid, "expected": expected, "got": got,
                           "markets": affected}),
                );
            }
        }
        let Some(ticker) = ticker else {
            self.counters.malformed += 1;
            self.quality(
                now,
                "MALFORMED_FRAME",
                json!({"reason": "MISSING_MARKET_TICKER", "type": ty_name, "sid": sid, "seq": seq}),
            );
            if !gapped {
                let affected = self.mark_sid_uncertain(now, sid, "UNATTRIBUTABLE_FRAME");
                self.quality(
                    now,
                    "BOOK_CORRUPTION",
                    json!({"reason": "UNATTRIBUTABLE_FRAME", "scope": "sid", "sid": sid, "markets": affected}),
                );
            }
            return;
        };
        let key = (self.conn_gen, sid, ticker.clone());
        if !self.markets.contains_key(&key) {
            // A frame for a market we hold no state for. Only adopt it when it is one we want
            // on a sid we know to be an orderbook subscription.
            let sid_known = self
                .subs
                .values()
                .any(|s| s.channel == Channel::OrderbookDelta && s.sid == Some(sid));
            if sid_known && self.desired.tickers().contains(&ticker) {
                let by = now.mono_ns + self.cfg.initial_snapshot_ns;
                self.markets.insert(key.clone(), Market::unsynced(by));
            } else {
                self.counters.unknown_market_frames += 1;
                return;
            }
        }
        if is_snapshot {
            self.apply_snapshot(now, key, c, seq);
        } else if !gapped {
            self.apply_delta(now, key, c, seq);
        } else if let Some(m) = self.markets.get_mut(&key) {
            m.suppressed += 1;
        }
    }

    /// Every market seen on the sid becomes UNCERTAIN (until its next snapshot) and enters
    /// the recovery ladder. Returns the affected tickers.
    fn mark_sid_uncertain(&mut self, now: Stamp, sid: u64, reason: &'static str) -> Vec<String> {
        let g = self.conn_gen;
        let tickers = self.markets_on_sid(sid);
        let mut affected = Vec::new();
        for t in tickers {
            let key = (g, sid, t.clone());
            let Some(m) = self.markets.get_mut(&key) else {
                continue;
            };
            if matches!(m.trust, Trust::Uncertain | Trust::Quarantined) {
                continue;
            }
            m.trust = Trust::Uncertain;
            m.reason = reason;
            m.expect_by = None;
            affected.push(t);
            self.begin_recovery(now, key);
        }
        affected
    }

    fn quarantine(&mut self, now: Stamp, key: (u32, u64, String), reason: &'static str) {
        let Some(m) = self.markets.get_mut(&key) else {
            return;
        };
        if m.trust == Trust::Quarantined {
            m.suppressed += 1;
            return;
        }
        m.trust = Trust::Quarantined;
        m.reason = reason;
        self.counters.quarantines += 1;
        self.quality(
            now,
            "MARKET_QUARANTINE",
            json!({"market": key.2, "sid": key.1, "reason": reason}),
        );
        self.begin_recovery(now, key);
    }

    fn begin_recovery(&mut self, now: Stamp, key: (u32, u64, String)) {
        let Some(m) = self.markets.get_mut(&key) else {
            return;
        };
        if m.recovery.is_some() {
            return;
        }
        let rung = self.cfg.recovery_start;
        m.recovery = Some(Recovery {
            rung,
            deadline: now.mono_ns + self.cfg.rung_timeout_ns,
        });
        m.recovery_started = now.mono_ns;
        self.batch.push((key, rung));
    }

    fn apply_snapshot(&mut self, now: Stamp, key: (u32, u64, String), c: &Classified, seq: u64) {
        let msg = c.value.as_ref().and_then(|v| v.get("msg"));
        let parsed = parse_levels(msg, "yes_dollars_fp")
            .and_then(|y| parse_levels(msg, "no_dollars_fp").map(|n| (y, n)));
        let (yes, no) = match parsed {
            Ok(x) => x,
            Err(e) => {
                self.counters.malformed += 1;
                self.quality(
                    now,
                    "MALFORMED_FRAME",
                    json!({"reason": "MALFORMED_SNAPSHOT", "detail": e, "market": key.2, "sid": key.1, "seq": seq}),
                );
                self.quarantine(now, key, "MALFORMED_SNAPSHOT");
                return;
            }
        };
        let fresh = match Book::from_snapshot(&yes, &no) {
            Ok(b) => b,
            Err(ApplyError::NegativeQty {
                price_e4, delta_h, ..
            }) => {
                self.quality(
                    now,
                    "NEGATIVE_QTY",
                    json!({"market": key.2, "sid": key.1, "seq": seq, "price_e4": price_e4, "qty_h": delta_h,
                           "in": "snapshot"}),
                );
                self.quarantine(now, key, "NEGATIVE_QTY");
                return;
            }
        };
        let Some(m) = self.markets.get_mut(&key) else {
            return;
        };
        let prev = m.trust;
        let requested = m.recovery.is_some();
        let mismatch = prev == Trust::Trusted
            && !requested
            && m.book.as_ref().is_some_and(|old| *old != fresh);
        let rung = m.recovery.as_ref().map(|r| r.rung);
        let started = m.recovery_started;
        let suppressed = m.suppressed;
        m.book = Some(fresh);
        m.trust = Trust::Trusted;
        m.ever_synced = true;
        m.recovery = None;
        m.expect_by = None;
        m.suppressed = 0;
        self.counters.snapshots += 1;
        if mismatch {
            self.quality(
                now,
                "BOOK_CORRUPTION",
                json!({"reason": "SNAPSHOT_MISMATCH", "market": key.2, "sid": key.1, "seq": seq}),
            );
        }
        if matches!(prev, Trust::Uncertain | Trust::Quarantined) {
            self.counters.resyncs_completed += 1;
            let via = rung.map(Rung::as_str).unwrap_or("natural_snapshot");
            self.quality(
                now,
                "RESYNC_COMPLETE",
                json!({"market": key.2, "sid": key.1, "via": via,
                       "elapsed_ms": now.mono_ns.saturating_sub(started) / MS, "suppressed_frames": suppressed}),
            );
            if prev == Trust::Quarantined {
                self.quality(
                    now,
                    "MARKET_RELEASED",
                    json!({"market": key.2, "sid": key.1}),
                );
            }
        }
    }

    fn apply_delta(&mut self, now: Stamp, key: (u32, u64, String), c: &Classified, seq: u64) {
        let trust = match self.markets.get(&key) {
            Some(m) => m.trust,
            None => return,
        };
        match trust {
            Trust::Uncertain | Trust::Quarantined => {
                if let Some(m) = self.markets.get_mut(&key) {
                    m.suppressed += 1;
                }
            }
            Trust::Unsynced => {
                self.quality(
                    now,
                    "DELTA_BEFORE_SNAPSHOT",
                    json!({"market": key.2, "sid": key.1, "seq": seq}),
                );
                // No snapshot to apply it to. Recovery waits for the initial-snapshot deadline:
                // the snapshot may simply still be in flight.
                if let Some(m) = self.markets.get_mut(&key) {
                    m.trust = Trust::Quarantined;
                    m.reason = "DELTA_BEFORE_SNAPSHOT";
                }
                self.counters.quarantines += 1;
            }
            Trust::Trusted => {
                let msg = c.value.as_ref().and_then(|v| v.get("msg"));
                let price = msg
                    .and_then(|m| m.get("price_dollars"))
                    .and_then(Value::as_str)
                    .map(parse_price);
                let delta = msg
                    .and_then(|m| m.get("delta_fp"))
                    .and_then(Value::as_str)
                    .map(parse_qty);
                let side = msg.and_then(|m| m.get("side")).and_then(Value::as_str);
                let (price, delta, yes) = match (price, delta, side) {
                    (Some(Ok(p)), Some(Ok(d)), Some("yes")) => (p, d, true),
                    (Some(Ok(p)), Some(Ok(d)), Some("no")) => (p, d, false),
                    _ => {
                        self.counters.malformed += 1;
                        self.quality(
                            now,
                            "MALFORMED_FRAME",
                            json!({"reason": "MALFORMED_DELTA", "market": key.2, "sid": key.1, "seq": seq}),
                        );
                        self.quarantine(now, key, "MALFORMED_DELTA");
                        return;
                    }
                };
                let result = match self.markets.get_mut(&key).and_then(|m| m.book.as_mut()) {
                    Some(b) => b.apply_delta(yes, price, delta),
                    None => return,
                };
                match result {
                    Ok(()) => self.counters.deltas += 1,
                    Err(ApplyError::NegativeQty {
                        price_e4,
                        delta_h,
                        resting_h,
                    }) => {
                        self.quality(
                            now,
                            "NEGATIVE_QTY",
                            json!({"market": key.2, "sid": key.1, "seq": seq, "price_e4": price_e4,
                                   "delta_h": delta_h, "resting_h": resting_h}),
                        );
                        self.quarantine(now, key, "NEGATIVE_QTY");
                    }
                }
            }
        }
    }

    // ------------------------------------------------------------------ responses

    fn on_response(&mut self, now: Stamp, c: &Classified) {
        let msg = c.value.as_ref().and_then(|v| v.get("msg"));
        match c.ty {
            FrameType::Subscribed => {
                let channel = msg
                    .and_then(|m| m.get("channel"))
                    .and_then(Value::as_str)
                    .and_then(Channel::parse);
                let pend = c.id.and_then(|id| self.pending.remove(&id));
                let key = match pend.map(|p| p.kind) {
                    Some(PendingKind::Subscribe(k)) => Some(k),
                    _ => channel.and_then(|ch| {
                        self.subs
                            .iter()
                            .find(|(k, s)| k.0 == ch && s.state == SubState::Pending)
                            .map(|(k, _)| k.clone())
                    }),
                };
                let Some(key) = key else {
                    self.ctl(
                        "ack",
                        json!({"id": c.id, "type": "subscribed", "matched": false}),
                    );
                    return;
                };
                if !self.subs.contains_key(&key) {
                    return;
                }
                if let Some(s) = self.subs.get_mut(&key) {
                    s.state = SubState::Active;
                    s.sid = c.sid;
                }
                self.ctl(
                    "ack",
                    json!({"id": c.id, "type": "subscribed", "channel": key.0.as_str(),
                           "scope": key.1, "sid": c.sid}),
                );
                if c.sid.is_none() {
                    self.counters.malformed += 1;
                    self.quality(
                        now,
                        "MALFORMED_FRAME",
                        json!({"reason": "SUBSCRIBED_WITHOUT_SID", "channel": key.0.as_str(), "id": c.id}),
                    );
                }
                self.create_markets_for_sub(now, &key);
                let dirty = self.subs.get(&key).is_some_and(|s| s.dirty);
                if dirty {
                    if let Some(s) = self.subs.get_mut(&key) {
                        s.dirty = false;
                    }
                    self.reconcile(now);
                }
            }
            FrameType::Ok | FrameType::Unsubscribed => {
                if c.ty == FrameType::Ok {
                    self.on_ok_seq(now, c);
                }
                let kind = c.id.and_then(|id| self.pending.remove(&id)).map(|p| p.kind);
                self.ctl(
                    "ack",
                    json!({"id": c.id, "type": if c.ty == FrameType::Ok { "ok" } else { "unsubscribed" },
                           "sid": c.sid, "matched": kind.is_some()}),
                );
            }
            FrameType::Error => {
                let kind = c.id.and_then(|id| self.pending.remove(&id)).map(|p| p.kind);
                let detail = msg.cloned().unwrap_or(Value::Null);
                self.quality(
                    now,
                    "WS_ERROR",
                    json!({"id": c.id, "detail": detail, "matched": kind.is_some()}),
                );
                match kind {
                    Some(PendingKind::Subscribe(_)) => {
                        self.go_down(now, "SUBSCRIBE_ERROR", true, false)
                    }
                    Some(PendingKind::Update {
                        rung: Some(r),
                        markets,
                        sid,
                        ..
                    }) => {
                        // The venue refused this rung: escalate the affected markets now.
                        for t in markets {
                            let key = (self.conn_gen, sid, t);
                            self.escalate_if_at(now, key, r);
                        }
                    }
                    Some(PendingKind::Update { .. }) => {
                        self.go_down(now, "UPDATE_SUBSCRIPTION_ERROR", true, false)
                    }
                    Some(PendingKind::Unsubscribe) | None => {}
                }
            }
            _ => {}
        }
    }

    // ------------------------------------------------------------------ timers + ladder

    fn run_timers(&mut self, now: Stamp) {
        if !self.up {
            if !self.connect_in_flight
                && !self.desired.tickers().is_empty()
                && now.mono_ns >= self.next_attempt
            {
                self.connect_in_flight = true;
                self.out.push(Action::Connect);
            }
            return;
        }
        // idle-dead
        let idle = now.mono_ns.saturating_sub(self.last_rx);
        if idle > self.cfg.idle_dead_ns {
            self.quality(now, "STALE_FEED", json!({"idle_ms": idle / MS}));
            self.go_down(now, "IDLE_DEAD", true, false);
            return;
        }
        // acknowledgement deadlines (rung commands have their own timer)
        let expired = self.pending.iter().find(|(_, p)| {
            !matches!(p.kind, PendingKind::Update { rung: Some(_), .. })
                && now.mono_ns.saturating_sub(p.sent_mono) > self.cfg.ack_deadline_ns
        });
        if let Some((id, p)) = expired {
            let what = match &p.kind {
                PendingKind::Subscribe(k) => format!("subscribe:{}", k.0.as_str()),
                PendingKind::Unsubscribe => "unsubscribe".to_string(),
                PendingKind::Update { action, .. } => action.as_str().to_string(),
            };
            let id = *id;
            self.ctl("ack_timeout", json!({"id": id, "cmd": what}));
            self.go_down(now, "ACK_TIMEOUT", true, false);
            return;
        }
        // initial-snapshot deadlines: markets that never produced a snapshot
        let g = self.conn_gen;
        let overdue: Vec<(u32, u64, String)> = self
            .markets
            .iter()
            .filter(|(k, m)| {
                k.0 == g
                    && m.recovery.is_none()
                    && matches!(m.trust, Trust::Unsynced | Trust::Quarantined)
                    && m.expect_by.is_some_and(|d| d <= now.mono_ns)
                    && !m.ever_synced
            })
            .map(|(k, _)| k.clone())
            .collect();
        for key in overdue {
            if let Some(m) = self.markets.get_mut(&key)
                && m.trust == Trust::Unsynced
            {
                m.trust = Trust::Quarantined;
                m.reason = "NO_INITIAL_SNAPSHOT";
                self.counters.quarantines += 1;
                self.quality(
                    now,
                    "MARKET_QUARANTINE",
                    json!({"market": key.2, "sid": key.1, "reason": "NO_INITIAL_SNAPSHOT"}),
                );
            }
            self.begin_recovery(now, key);
        }
        // ladder deadlines
        let due: Vec<((u32, u64, String), Rung)> = self
            .markets
            .iter()
            .filter(|(k, _)| k.0 == g)
            .filter_map(|(k, m)| {
                m.recovery
                    .as_ref()
                    .filter(|r| r.deadline <= now.mono_ns)
                    .map(|r| (k.clone(), r.rung))
            })
            .collect();
        for (key, rung) in due {
            self.escalate_if_at(now, key, rung);
        }
    }

    fn escalate_if_at(&mut self, now: Stamp, key: (u32, u64, String), rung: Rung) {
        let Some(m) = self.markets.get_mut(&key) else {
            return;
        };
        let Some(r) = m.recovery.as_mut() else { return };
        if r.rung != rung {
            return;
        }
        let next = rung.next();
        r.rung = next;
        r.deadline = now.mono_ns + self.cfg.rung_timeout_ns;
        self.batch.push((key, next));
    }

    /// Turn the rungs queued during this event into commands (one per sid and rung).
    fn flush_batch(&mut self, now: Stamp) {
        if self.batch.is_empty() {
            return;
        }
        let batch = std::mem::take(&mut self.batch);
        let mut groups: BTreeMap<(u64, Rung), Vec<String>> = BTreeMap::new();
        for (key, rung) in batch {
            // A snapshot may already have resolved this market within the same event.
            let live = self
                .markets
                .get(&key)
                .and_then(|m| m.recovery.as_ref())
                .is_some_and(|r| r.rung == rung);
            if live {
                groups.entry((key.1, rung)).or_default().push(key.2);
            }
        }
        let mut reconnect: Vec<String> = Vec::new();
        for ((sid, rung), tickers) in groups {
            match rung {
                Rung::Reconnect => reconnect.extend(tickers),
                Rung::GetSnapshot => {
                    self.send_update(
                        now,
                        sid,
                        UpdateAction::GetSnapshot,
                        tickers.clone(),
                        Some(rung),
                    );
                    self.quality(
                        now,
                        "RESYNC_REQUESTED",
                        json!({"rung": rung.as_str(), "sid": sid, "markets": tickers}),
                    );
                }
                Rung::Resubscribe => {
                    self.send_update(
                        now,
                        sid,
                        UpdateAction::DeleteMarkets,
                        tickers.clone(),
                        Some(rung),
                    );
                    self.send_update(
                        now,
                        sid,
                        UpdateAction::AddMarkets,
                        tickers.clone(),
                        Some(rung),
                    );
                    self.quality(
                        now,
                        "RESYNC_REQUESTED",
                        json!({"rung": rung.as_str(), "sid": sid, "markets": tickers}),
                    );
                }
            }
        }
        if reconnect.is_empty() || !self.up {
            return;
        }
        let g = self.conn_gen;
        let only_never_synced = reconnect.iter().all(|t| {
            self.markets
                .iter()
                .find(|(k, _)| k.0 == g && &k.2 == t)
                .is_some_and(|(_, m)| !m.ever_synced)
        });
        if only_never_synced
            && let Some(last) = self.last_initial_reconnect
            && now.mono_ns.saturating_sub(last) < self.cfg.initial_reconnect_holdoff_ns
        {
            // A market that never produced a snapshot (bad ticker?) must not cause a
            // reconnect storm: stay quarantined and retry after the hold-off.
            let hold = now.mono_ns + self.cfg.initial_reconnect_holdoff_ns;
            for m in self.markets.values_mut().filter(|m| !m.ever_synced) {
                if let Some(r) = m.recovery.as_mut() {
                    r.deadline = hold;
                }
            }
            self.quality(
                now,
                "STALE_FEED",
                json!({"reason": "RECONNECT_SUPPRESSED_NO_INITIAL_SNAPSHOT", "markets": reconnect}),
            );
            return;
        }
        if only_never_synced {
            self.last_initial_reconnect = Some(now.mono_ns);
        }
        self.quality(
            now,
            "RESYNC_REQUESTED",
            json!({"rung": "reconnect", "markets": reconnect}),
        );
        self.go_down(now, "RECOVERY_LADDER_RECONNECT", true, false);
    }

    fn send_update(
        &mut self,
        now: Stamp,
        sid: u64,
        action: UpdateAction,
        tickers: Vec<String>,
        rung: Option<Rung>,
    ) {
        let id = self.new_cmd_id();
        self.pending.insert(
            id,
            Pending {
                kind: PendingKind::Update {
                    action,
                    markets: tickers.clone(),
                    sid,
                    rung,
                },
                sent_mono: now.mono_ns,
            },
        );
        self.out.push(Action::Send(Command::Update {
            id,
            sid,
            action,
            market_tickers: tickers,
        }));
    }
}

fn parse_levels(msg: Option<&Value>, key: &str) -> Result<Vec<(i64, i64)>, String> {
    let Some(arr) = msg.and_then(|m| m.get(key)) else {
        return Ok(Vec::new());
    };
    let arr = arr
        .as_array()
        .ok_or_else(|| format!("{key} not an array"))?;
    arr.iter()
        .map(|lv| {
            let p = lv
                .get(0)
                .and_then(Value::as_str)
                .ok_or_else(|| format!("{key}: level price"))?;
            let q = lv
                .get(1)
                .and_then(Value::as_str)
                .ok_or_else(|| format!("{key}: level qty"))?;
            Ok((
                parse_price(p).map_err(|e| format!("{key}: price {p}: {e}"))?,
                parse_qty(q).map_err(|e| format!("{key}: qty {q}: {e}"))?,
            ))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const A: &str = "KXNBAGAME-26OCT06MIATOR-MIA";
    const B: &str = "KXNBAGAME-26OCT06MIATOR-TOR";
    const C: &str = "KXNBAGAME-26OCT07BOSNYK-BOS";
    const D: &str = "KXNBAGAME-26OCT07BOSNYK-NYK";

    struct H {
        core: Core,
        now: Stamp,
    }

    fn ladder() -> CoreConfig {
        CoreConfig {
            recovery_start: Rung::GetSnapshot,
            ..CoreConfig::default()
        }
    }

    fn snap(sid: u64, seq: u64, t: &str, yes: &[(&str, &str)], no: &[(&str, &str)]) -> String {
        json!({"type": "orderbook_snapshot", "sid": sid, "seq": seq,
               "msg": {"market_ticker": t, "yes_dollars_fp": yes, "no_dollars_fp": no}})
        .to_string()
    }

    fn delta(sid: u64, seq: u64, t: &str, price: &str, d: &str, side: &str) -> String {
        json!({"type": "orderbook_delta", "sid": sid, "seq": seq,
               "msg": {"market_ticker": t, "price_dollars": price, "delta_fp": d, "side": side}})
        .to_string()
    }

    fn subscribed(id: u64, ch: &str, sid: u64) -> String {
        json!({"id": id, "type": "subscribed", "msg": {"channel": ch, "sid": sid}}).to_string()
    }

    fn qualities(acts: &[Action]) -> Vec<Value> {
        acts.iter()
            .filter_map(|a| match a {
                Action::Quality(v) => Some(v.clone()),
                _ => None,
            })
            .collect()
    }

    fn evs(acts: &[Action]) -> Vec<String> {
        qualities(acts)
            .iter()
            .map(|v| v["ev"].as_str().unwrap().to_string())
            .collect()
    }

    fn sends(acts: &[Action]) -> Vec<Command> {
        acts.iter()
            .filter_map(|a| match a {
                Action::Send(c) => Some(c.clone()),
                _ => None,
            })
            .collect()
    }

    fn closes(acts: &[Action]) -> Vec<String> {
        acts.iter()
            .filter_map(|a| match a {
                Action::CloseSocket { reason } => Some(reason.clone()),
                _ => None,
            })
            .collect()
    }

    fn updates(acts: &[Action]) -> Vec<(UpdateAction, u64, Vec<String>)> {
        sends(acts)
            .into_iter()
            .filter_map(|c| match c {
                Command::Update {
                    sid,
                    action,
                    market_tickers,
                    ..
                } => Some((action, sid, market_tickers)),
                _ => None,
            })
            .collect()
    }

    impl H {
        fn new(cfg: CoreConfig) -> Self {
            Self {
                core: Core::new(cfg, 0),
                now: Stamp {
                    wall_ns: 1_790_000_000_000_000_000,
                    mono_ns: 10 * NS,
                },
            }
        }

        fn advance(&mut self, ms: u64) {
            self.now.wall_ns += (ms * MS) as i64;
            self.now.mono_ns += ms * MS;
        }

        fn ev(&mut self, e: Event<'_>) -> Vec<Action> {
            self.core.on_event(self.now, e)
        }

        fn frame(&mut self, text: &str) -> Vec<Action> {
            self.advance(1);
            self.core.on_event(self.now, Event::Frame(text))
        }

        fn tick(&mut self, ms: u64) -> Vec<Action> {
            self.advance(ms);
            self.ev(Event::Tick)
        }

        /// Desired -> Connect requested -> Connected. Returns the actions of `Connected`.
        fn connect(&mut self, d: Desired) -> Vec<Action> {
            let mut a = self.ev(Event::Desired(d));
            a.extend(self.tick(1));
            assert!(a.contains(&Action::Connect), "{a:?}");
            self.ev(Event::Connected)
        }

        /// Drive desired -> connect -> acks. Returns channel -> sid.
        fn up(&mut self, d: Desired) -> BTreeMap<String, u64> {
            let acts = self.connect(d);
            let mut sids = BTreeMap::new();
            for c in sends(&acts) {
                if let Command::Subscribe { id, channel, .. } = c {
                    let sid = 100 + id;
                    sids.insert(channel.as_str().to_string(), sid);
                    self.frame(&subscribed(id, channel.as_str(), sid));
                }
            }
            sids
        }
    }

    fn two() -> Desired {
        Desired::from_tickers([A, B])
    }

    /// Clean start: snapshots for both markets on the orderbook sid.
    fn synced(h: &mut H) -> u64 {
        let sids = h.up(two());
        let sid = sids["orderbook_delta"];
        h.frame(&snap(
            sid,
            1,
            A,
            &[("0.6000", "10.00")],
            &[("0.3900", "5.00")],
        ));
        h.frame(&snap(
            sid,
            2,
            B,
            &[("0.4000", "10.00")],
            &[("0.5900", "5.00")],
        ));
        sid
    }

    fn ok_frame(id: u64, sid: u64, seq: u64) -> String {
        json!({"id": id, "sid": sid, "seq": seq, "type": "ok", "msg": {"market_tickers": [A, B]}})
            .to_string()
    }

    #[test]
    fn an_ok_reply_consumes_a_sequence_number_so_it_is_not_a_phantom_gap() {
        // Real-venue behaviour: ok(seq 1) then snapshots at seq 2, 3 ... and, mid-stream, an ok
        // acknowledgement takes a seq number between two deltas.
        let mut h = H::new(CoreConfig::default());
        let sids = h.up(two());
        let sid = sids["orderbook_delta"];
        let mut acts = h.frame(&ok_frame(900, sid, 1));
        acts.extend(h.frame(&snap(
            sid,
            2,
            A,
            &[("0.6000", "10.00")],
            &[("0.3900", "5.00")],
        )));
        acts.extend(h.frame(&snap(
            sid,
            3,
            B,
            &[("0.4000", "10.00")],
            &[("0.5900", "5.00")],
        )));
        acts.extend(h.frame(&delta(sid, 4, A, "0.6000", "1.00", "yes")));
        acts.extend(h.frame(&ok_frame(901, sid, 5)));
        acts.extend(h.frame(&delta(sid, 6, A, "0.6000", "1.00", "yes")));
        assert!(
            qualities(&acts).iter().all(|q| q["ev"] != "SEQ_GAP"),
            "{:?}",
            qualities(&acts)
        );
        // ...whereas an ok that SKIPS a number is a real gap on the sid
        let acts = h.frame(&ok_frame(902, sid, 8));
        let q = qualities(&acts);
        assert!(
            q.iter()
                .any(|q| q["ev"] == "SEQ_GAP" && q["channel"] == "ok"),
            "{q:?}"
        );
    }

    #[test]
    fn a_missing_ok_seq_is_a_gap_on_the_next_delta() {
        let mut h = H::new(CoreConfig::default());
        let sid = synced(&mut h);
        // the venue consumed seq 3 for an ok we never saw, so the delta at seq 4 follows a gap
        let acts = h.frame(&delta(sid, 4, A, "0.6000", "1.00", "yes"));
        assert!(
            qualities(&acts).iter().any(|q| q["ev"] == "SEQ_GAP"),
            "{:?}",
            qualities(&acts)
        );
    }

    #[test]
    fn a_get_snapshot_reply_is_the_snapshot_itself_so_no_ack_timeout_follows() {
        // Real venue: get_snapshot is answered by orderbook_snapshot frames carrying the command id, with
        // no `ok`. The pending command must resolve on the snapshot, not time out and force a reconnect.
        let mut h = H::new(CoreConfig::default());
        let sid = synced(&mut h);
        let acts = h.ev(Event::ProbeSnapshot);
        let cmds = sends(&acts);
        assert_eq!(cmds.len(), 1, "{cmds:?}");
        let id = match &cmds[0] {
            Command::Update { id, action, .. } => {
                assert_eq!(*action, UpdateAction::GetSnapshot);
                *id
            }
            other => panic!("expected get_snapshot, got {other:?}"),
        };
        let snap_with_id = |seq: u64, t: &str| {
            let mut v: Value = serde_json::from_str(&snap(
                sid,
                seq,
                t,
                &[("0.6000", "10.00")],
                &[("0.3900", "5.00")],
            ))
            .unwrap();
            v["id"] = json!(id);
            v.to_string()
        };
        h.frame(&snap_with_id(3, A));
        h.frame(&snap_with_id(4, B));
        // far past every deadline: the pending get_snapshot must not have become an ACK_TIMEOUT
        let mut all = Vec::new();
        for _ in 0..40 {
            all.extend(h.tick(1_000));
        }
        assert!(closes(&all).is_empty(), "{:?}", closes(&all));
        assert!(
            qualities(&all).iter().all(|q| q["ev"] != "WS_DISCONNECT"),
            "{:?}",
            qualities(&all)
        );
    }

    #[test]
    fn large_market_sets_are_subscribed_in_capped_batches() {
        // Kalshi has an undocumented per-subscription market cap, so no command may carry more than
        // `max_markets_per_command` tickers: first batch in the subscribe, the rest as add_markets.
        let cfg = CoreConfig {
            max_markets_per_command: 2,
            channels: [Channel::OrderbookDelta].into_iter().collect(),
            ..CoreConfig::default()
        };
        let tickers: Vec<String> = (0..5)
            .map(|i| format!("KXNBAGAME-26OCT07G{i}AAABBB-AAA"))
            .collect();
        let mut h = H::new(cfg);
        let acts = h.connect(Desired::from_tickers(tickers.iter().map(|s| s.as_str())));
        let cmds = sends(&acts);
        assert_eq!(cmds.len(), 1, "{cmds:?}");
        let (id, first) = match &cmds[0] {
            Command::Subscribe {
                id, market_tickers, ..
            } => (*id, market_tickers.clone()),
            other => panic!("expected subscribe, got {other:?}"),
        };
        assert_eq!(first.len(), 2);
        // ack the subscribe: the remaining 3 markets follow as add_markets, 2 + 1
        let acts = h.frame(&subscribed(id, "orderbook_delta", 7));
        let adds: Vec<Vec<String>> = sends(&acts)
            .into_iter()
            .map(|c| match c {
                Command::Update {
                    action,
                    market_tickers,
                    sid,
                    ..
                } => {
                    assert_eq!(action, UpdateAction::AddMarkets);
                    assert_eq!(sid, 7);
                    market_tickers
                }
                other => panic!("expected add_markets, got {other:?}"),
            })
            .collect();
        assert_eq!(adds.iter().map(|a| a.len()).collect::<Vec<_>>(), vec![2, 1]);
        let mut all: Vec<String> = first.clone();
        all.extend(adds.into_iter().flatten());
        all.sort();
        let mut want = tickers.clone();
        want.sort();
        assert_eq!(all, want, "every desired market is subscribed exactly once");
        for c in sends(&acts) {
            crate::protocol::check_allowed(&c.to_text()).unwrap();
        }
    }

    #[test]
    fn clean_subscribe_snapshot_and_deltas_emit_no_quality_events() {
        let mut h = H::new(CoreConfig::default());
        let acts = h.connect(two());
        let cmds = sends(&acts);
        assert_eq!(cmds.len(), 4, "{cmds:?}");
        let chans: Vec<&str> = cmds
            .iter()
            .map(|c| match c {
                Command::Subscribe { channel, .. } => channel.as_str(),
                _ => "?",
            })
            .collect();
        assert_eq!(
            chans,
            ["orderbook_delta", "trade", "ticker", "market_lifecycle_v2"]
        );
        for c in &cmds {
            crate::protocol::check_allowed(&c.to_text()).unwrap();
        }
        if let Command::Subscribe { market_tickers, .. } = &cmds[0] {
            assert_eq!(market_tickers, &vec![A.to_string(), B.to_string()]);
        }
        let mut all = Vec::new();
        for c in &cmds {
            all.extend(h.frame(&subscribed(c.id(), "x", 100 + c.id())));
        }
        // the generic "x" channel falls back to the pending id, so every ack matched
        let sid = 101;
        all.extend(h.frame(&snap(
            sid,
            1,
            A,
            &[("0.6000", "10.00")],
            &[("0.3900", "5.00")],
        )));
        all.extend(h.frame(&snap(
            sid,
            2,
            B,
            &[("0.4000", "10.00")],
            &[("0.5900", "5.00")],
        )));
        all.extend(h.frame(&delta(sid, 3, A, "0.6000", "-4.00", "yes")));
        all.extend(h.frame(&delta(sid, 4, B, "0.5900", "1.50", "no")));
        assert!(qualities(&all).is_empty(), "{:?}", qualities(&all));
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        assert_eq!(h.core.market_trust(B), Some(Trust::Trusted));
        let s = h.core.summary();
        assert_eq!((s.healthy, s.degraded, s.subscribed_markets), (2, 0, 2));
        assert_eq!(h.core.best_of(A), Some((Some(6000), Some(6100))));
        assert_eq!(h.core.conn_gen(), 1);
        assert_eq!(h.core.counters.deltas, 2);
    }

    #[test]
    fn duplicate_frame_is_recorded_and_not_applied() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "-4.00", "yes"));
        let acts = h.frame(&delta(sid, 3, A, "0.6000", "-4.00", "yes"));
        assert_eq!(evs(&acts), ["DUPLICATE_FRAME"]);
        // applying it twice would have driven the level negative
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        let acts = h.frame(&delta(sid, 4, A, "0.6000", "1.00", "yes"));
        assert!(qualities(&acts).is_empty());
        assert_eq!(h.core.counters.duplicates, 1);
    }

    #[test]
    fn reorder_marks_the_whole_sid_uncertain() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        h.frame(&delta(sid, 4, A, "0.6000", "1.00", "yes"));
        let acts = h.frame(&delta(sid, 2, A, "0.6000", "1.00", "yes"));
        assert_eq!(evs(&acts), ["SEQ_REORDER", "RESYNC_REQUESTED"]);
        assert_eq!(h.core.market_trust(A), Some(Trust::Uncertain));
        assert_eq!(h.core.market_trust(B), Some(Trust::Uncertain));
        let q = qualities(&acts);
        assert_eq!(q[0]["markets"], json!([A, B]));
    }

    #[test]
    fn gap_makes_whole_sid_uncertain_and_walks_the_ladder_then_reconnects() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        // seq 4 lost
        let acts = h.frame(&delta(sid, 5, A, "0.6000", "1.00", "yes"));
        assert_eq!(evs(&acts), ["SEQ_GAP", "RESYNC_REQUESTED"]);
        let gap = &qualities(&acts)[0];
        assert_eq!(
            (gap["expected"].as_u64(), gap["got"].as_u64()),
            (Some(4), Some(5))
        );
        assert_eq!(h.core.market_trust(A), Some(Trust::Uncertain));
        assert_eq!(h.core.market_trust(B), Some(Trust::Uncertain));
        // rung 1: get_snapshot on the sid for both affected markets, in ONE command
        assert_eq!(
            updates(&acts),
            vec![(
                UpdateAction::GetSnapshot,
                sid,
                vec![A.to_string(), B.to_string()]
            )]
        );
        // deltas for uncertain markets are not applied
        h.frame(&delta(sid, 6, B, "0.4000", "1.00", "yes"));
        assert_eq!(h.core.market_trust(B), Some(Trust::Uncertain));
        // a snapshot for A resolves A only
        let acts = h.frame(&snap(sid, 7, A, &[("0.6000", "9.00")], &[]));
        assert_eq!(evs(&acts), ["RESYNC_COMPLETE"]);
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        // 5 s without a snapshot for B -> rung 2 (resubscribe) for B alone
        let acts = h.tick(5_000);
        assert_eq!(
            updates(&acts),
            vec![
                (UpdateAction::DeleteMarkets, sid, vec![B.to_string()]),
                (UpdateAction::AddMarkets, sid, vec![B.to_string()]),
            ]
        );
        assert_eq!(evs(&acts), ["RESYNC_REQUESTED"]);
        // another 5 s -> rung 3: full reconnect
        let acts = h.tick(5_000);
        assert_eq!(closes(&acts), ["RECOVERY_LADDER_RECONNECT"]);
        assert!(evs(&acts).contains(&"WS_DISCONNECT".to_string()));
        assert!(!h.core.is_up());
        // reconnect: new conn_gen and a full resubscribe
        let acts = h.tick(3_000);
        assert!(acts.contains(&Action::Connect));
        let acts = h.ev(Event::Connected);
        assert_eq!(h.core.conn_gen(), 2);
        assert!(evs(&acts).contains(&"WS_RECONNECT".to_string()));
        assert_eq!(sends(&acts).len(), 4);
        assert_eq!(h.core.market_trust(A), None);
    }

    #[test]
    fn default_recovery_start_is_reconnect_only() {
        let mut h = H::new(CoreConfig::default());
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        let acts = h.frame(&delta(sid, 9, A, "0.6000", "1.00", "yes"));
        assert!(
            updates(&acts).is_empty(),
            "no in-place commands before the venue is probed"
        );
        assert_eq!(closes(&acts), ["RECOVERY_LADDER_RECONNECT"]);
    }

    #[test]
    fn ladder_can_start_at_resubscribe() {
        let mut h = H::new(CoreConfig {
            recovery_start: Rung::Resubscribe,
            ..CoreConfig::default()
        });
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        let acts = h.frame(&delta(sid, 9, A, "0.6000", "1.00", "yes"));
        let kinds: Vec<UpdateAction> = updates(&acts).iter().map(|u| u.0).collect();
        assert_eq!(
            kinds,
            [UpdateAction::DeleteMarkets, UpdateAction::AddMarkets]
        );
    }

    #[test]
    fn negative_qty_quarantines_only_that_market() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        let acts = h.frame(&delta(sid, 3, A, "0.6000", "-11.00", "yes"));
        assert_eq!(
            evs(&acts),
            ["NEGATIVE_QTY", "MARKET_QUARANTINE", "RESYNC_REQUESTED"]
        );
        assert_eq!(h.core.market_trust(A), Some(Trust::Quarantined));
        assert_eq!(h.core.market_trust(B), Some(Trust::Trusted));
        // snapshot request names ONLY the corrupted market
        assert_eq!(
            updates(&acts),
            vec![(UpdateAction::GetSnapshot, sid, vec![A.to_string()])]
        );
        // the other market on the same sid keeps being applied and stays trusted
        let acts = h.frame(&delta(sid, 4, B, "0.4000", "-1.00", "yes"));
        assert!(qualities(&acts).is_empty());
        assert_eq!(h.core.market_trust(B), Some(Trust::Trusted));
        // deltas for the quarantined market are ignored
        h.frame(&delta(sid, 5, A, "0.6000", "1.00", "yes"));
        assert_eq!(h.core.market_trust(A), Some(Trust::Quarantined));
        // a fresh snapshot releases it
        let acts = h.frame(&snap(sid, 6, A, &[("0.6000", "10.00")], &[]));
        assert_eq!(evs(&acts), ["RESYNC_COMPLETE", "MARKET_RELEASED"]);
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        assert!(h.core.is_up());
    }

    #[test]
    fn malformed_delta_quarantines_only_that_market() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        let acts = h.frame(&delta(sid, 3, A, "0.60001", "1.00", "yes"));
        assert_eq!(
            evs(&acts),
            ["MALFORMED_FRAME", "MARKET_QUARANTINE", "RESYNC_REQUESTED"]
        );
        assert_eq!(h.core.market_trust(A), Some(Trust::Quarantined));
        assert_eq!(h.core.market_trust(B), Some(Trust::Trusted));
        let bad_side = h.frame(&delta(sid, 4, B, "0.4000", "1.00", "maybe"));
        assert_eq!(
            evs(&bad_side),
            ["MALFORMED_FRAME", "MARKET_QUARANTINE", "RESYNC_REQUESTED"]
        );
        // seq continuity is still tracked through corrupt frames: no phantom gap
        let ok = h.frame(&delta(sid, 5, B, "0.4000", "1.00", "yes"));
        assert!(!evs(&ok).contains(&"SEQ_GAP".to_string()));
    }

    #[test]
    fn delta_before_snapshot_waits_for_the_snapshot_then_recovers() {
        let mut h = H::new(ladder());
        let sids = h.up(two());
        let sid = sids["orderbook_delta"];
        let acts = h.frame(&delta(sid, 1, A, "0.6000", "1.00", "yes"));
        assert_eq!(evs(&acts), ["DELTA_BEFORE_SNAPSHOT"]);
        assert!(
            updates(&acts).is_empty(),
            "the snapshot may still be in flight"
        );
        assert_eq!(h.core.market_trust(A), Some(Trust::Quarantined));
        // snapshot arrives in time: market is trusted again, nothing escalated
        let acts = h.frame(&snap(sid, 2, A, &[("0.6000", "10.00")], &[]));
        assert!(evs(&acts).contains(&"RESYNC_COMPLETE".to_string()));
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        // B never gets its snapshot -> after the deadline it enters the ladder
        let acts = h.tick(11_000);
        assert!(evs(&acts).contains(&"MARKET_QUARANTINE".to_string()));
        assert_eq!(
            updates(&acts),
            vec![(UpdateAction::GetSnapshot, sid, vec![B.to_string()])]
        );
    }

    #[test]
    fn never_synced_market_cannot_cause_a_reconnect_storm() {
        let mut h = H::new(CoreConfig::default()); // start rung = reconnect
        let sids = h.up(two());
        let sid = sids["orderbook_delta"];
        h.frame(&snap(sid, 1, A, &[("0.6000", "10.00")], &[]));
        // B (a bad ticker) never produces a snapshot: first time we reconnect once...
        let acts = h.tick(11_000);
        let acts2 = if closes(&acts).is_empty() {
            h.tick(5_100)
        } else {
            acts
        };
        assert_eq!(closes(&acts2), ["RECOVERY_LADDER_RECONNECT"]);
        h.tick(3_000);
        let acts = h.ev(Event::Connected);
        for c in sends(&acts) {
            if let Command::Subscribe { id, channel, .. } = c {
                let sid = if channel == Channel::OrderbookDelta {
                    77
                } else {
                    500 + id
                };
                h.frame(&subscribed(id, channel.as_str(), sid));
            }
        }
        h.frame(&snap(77, 1, A, &[("0.6000", "10.00")], &[]));
        // ...but the second time inside the hold-off it is suppressed, not repeated
        let acts = h.tick(11_000);
        let acts = if evs(&acts).contains(&"STALE_FEED".to_string()) {
            acts
        } else {
            h.tick(5_100)
        };
        assert!(closes(&acts).is_empty(), "{acts:?}");
        assert!(evs(&acts).contains(&"STALE_FEED".to_string()));
        assert!(h.core.is_up());
    }

    #[test]
    fn disconnect_then_reconnect_increments_conn_gen_and_resubscribes() {
        let mut h = H::new(CoreConfig::default());
        let _ = synced(&mut h);
        assert_eq!(h.core.conn_gen(), 1);
        let acts = h.ev(Event::Disconnected("read error"));
        assert_eq!(evs(&acts), ["WS_DISCONNECT"]);
        assert!(closes(&acts).is_empty(), "socket already dead");
        assert!(!h.core.is_up());
        assert_eq!(h.core.summary().healthy, 0);
        // backoff: not before ~1 s
        assert!(!h.tick(500).contains(&Action::Connect));
        let acts = h.tick(1_500);
        assert!(acts.contains(&Action::Connect));
        // while the connect is in flight no second attempt is requested
        assert!(!h.tick(100).contains(&Action::Connect));
        let acts = h.ev(Event::Connected);
        assert_eq!(h.core.conn_gen(), 2);
        let q = qualities(&acts);
        assert_eq!(q[0]["ev"], "WS_RECONNECT");
        assert_eq!(q[0]["conn_gen"], 2);
        assert_eq!(sends(&acts).len(), 4);
    }

    #[test]
    fn connect_failures_back_off_exponentially_up_to_the_cap() {
        let mut h = H::new(CoreConfig::default());
        let first = h.ev(Event::Desired(two()));
        assert!(first.contains(&Action::Connect));
        let mut waits = Vec::new();
        for _ in 0..8 {
            h.ev(Event::ConnectFailed("refused"));
            let mut t0 = 0;
            loop {
                let acts = h.tick(100);
                t0 += 100;
                if acts.contains(&Action::Connect) {
                    break;
                }
                assert!(t0 < 60_000);
            }
            waits.push(t0);
        }
        assert!(waits[1] > waits[0] && waits[2] > waits[1], "{waits:?}");
        assert!(*waits.last().unwrap() <= 30_000 + 7_500 + 200, "{waits:?}");
        assert!(waits[7] >= 30_000, "{waits:?}");
        // a stable connection resets the backoff
        h.ev(Event::Connected);
        h.advance(61_000);
        h.ev(Event::Activity);
        h.ev(Event::Disconnected("x"));
        let acts = h.tick(2_000);
        assert!(
            acts.contains(&Action::Connect),
            "backoff reset after a stable connection"
        );
    }

    #[test]
    fn unacknowledged_subscribe_times_out() {
        let mut h = H::new(CoreConfig::default());
        h.ev(Event::Desired(two()));
        h.tick(1);
        h.ev(Event::Connected);
        // pings keep the connection alive but there is no ack
        for _ in 0..9 {
            h.advance(1_000);
            h.ev(Event::Activity);
            assert!(closes(&h.ev(Event::Tick)).is_empty());
        }
        let acts = h.tick(1_500);
        assert_eq!(closes(&acts), ["ACK_TIMEOUT"]);
        assert!(evs(&acts).contains(&"WS_DISCONNECT".to_string()));
    }

    #[test]
    fn idle_dead_after_45_seconds_without_any_frame() {
        let mut h = H::new(CoreConfig::default());
        let _ = synced(&mut h);
        for _ in 0..4 {
            h.advance(10_000);
            h.ev(Event::Activity); // server ping
            assert!(closes(&h.ev(Event::Tick)).is_empty());
        }
        let acts = h.tick(46_000);
        assert_eq!(closes(&acts), ["IDLE_DEAD"]);
        assert_eq!(evs(&acts)[0], "STALE_FEED");
    }

    #[test]
    fn sleep_gap_forces_a_reconnect() {
        let mut h = H::new(CoreConfig::default());
        let _ = synced(&mut h);
        // the host slept for 10 minutes: wall advances, the monotonic clock does not
        h.now.wall_ns += 600 * NS as i64;
        h.now.mono_ns += NS / 2;
        let acts = h.ev(Event::Tick);
        assert_eq!(closes(&acts), ["HOST_SLEEP_GAP"]);
        let q = qualities(&acts);
        assert_eq!(q[0]["ev"], "HOST_SLEEP_GAP");
        assert!(q[0]["gap_ns"].as_i64().unwrap() > 599 * NS as i64);
        assert!(!h.core.is_up());
    }

    #[test]
    fn wall_clock_step_back_is_recorded_without_reconnect() {
        let mut h = H::new(CoreConfig::default());
        let _ = synced(&mut h);
        h.now.wall_ns -= 3_600 * NS as i64;
        h.now.mono_ns += 10 * MS;
        let acts = h.ev(Event::Tick);
        assert_eq!(evs(&acts), ["CLOCK_STEP"]);
        assert!(h.core.is_up());
    }

    #[test]
    fn registry_add_and_remove_markets_in_shared_mode() {
        let mut h = H::new(CoreConfig::default());
        let sids = h.up(Desired::from_tickers([A]));
        let ob = sids["orderbook_delta"];
        h.frame(&snap(ob, 1, A, &[("0.6000", "1.00")], &[]));
        // add B
        let acts = h.ev(Event::Desired(Desired::from_tickers([A, B])));
        let u = updates(&acts);
        assert_eq!(
            u.len(),
            3,
            "orderbook, trade and ticker are all extended: {u:?}"
        );
        assert!(
            u.iter()
                .all(|(a, _, t)| *a == UpdateAction::AddMarkets && t == &vec![B.to_string()])
        );
        assert!(u.iter().any(|(_, sid, _)| *sid == ob));
        // the new market starts unsynced until its snapshot arrives
        assert_eq!(h.core.market_trust(B), Some(Trust::Unsynced));
        h.frame(&snap(ob, 2, B, &[("0.4000", "1.00")], &[]));
        assert_eq!(h.core.market_trust(B), Some(Trust::Trusted));
        // remove A
        let acts = h.ev(Event::Desired(Desired::from_tickers([B])));
        let u = updates(&acts);
        assert!(
            u.iter()
                .all(|(a, _, t)| *a == UpdateAction::DeleteMarkets && t == &vec![A.to_string()])
        );
        assert_eq!(u.len(), 3);
        assert_eq!(h.core.market_trust(A), None);
        // frames for the removed market are ignored, not corruption
        let acts = h.frame(&delta(ob, 3, A, "0.6000", "1.00", "yes"));
        assert!(qualities(&acts).is_empty());
        assert_eq!(h.core.counters.unknown_market_frames, 1);
        // nothing desired at all -> the connection is dropped (no retry until markets appear)
        let acts = h.ev(Event::Desired(Desired::default()));
        assert_eq!(closes(&acts), ["NO_DESIRED_MARKETS"]);
        assert!(!h.tick(60_000).contains(&Action::Connect));
        // markets appear again: connect immediately (no backoff was scheduled)
        h.ev(Event::Desired(Desired::from_tickers([C])));
        assert!(h.tick(10).contains(&Action::Connect));
    }

    #[test]
    fn per_game_mode_subscribes_each_game_separately() {
        let mut h = H::new(CoreConfig {
            mode: SubscriptionMode::PerGame,
            recovery_start: Rung::GetSnapshot,
            ..CoreConfig::default()
        });
        let mut d = Desired::default();
        d.games.insert(
            "g1".into(),
            [A.to_string(), B.to_string()].into_iter().collect(),
        );
        d.games.insert(
            "g2".into(),
            [C.to_string(), D.to_string()].into_iter().collect(),
        );
        let acts = h.connect(d.clone());
        let subs: Vec<(Channel, Vec<String>)> = sends(&acts)
            .into_iter()
            .filter_map(|c| match c {
                Command::Subscribe {
                    channel,
                    market_tickers,
                    ..
                } => Some((channel, market_tickers)),
                _ => None,
            })
            .collect();
        let ob: Vec<&Vec<String>> = subs
            .iter()
            .filter(|s| s.0 == Channel::OrderbookDelta)
            .map(|s| &s.1)
            .collect();
        assert_eq!(ob.len(), 2);
        assert!(ob.contains(&&vec![A.to_string(), B.to_string()]));
        assert!(ob.contains(&&vec![C.to_string(), D.to_string()]));
        // trade + ticker remain shared across all four markets, plus the global lifecycle
        let trade: Vec<_> = subs.iter().filter(|s| s.0 == Channel::Trade).collect();
        assert_eq!(trade.len(), 1);
        assert_eq!(trade[0].1.len(), 4);
        assert_eq!(
            subs.iter()
                .filter(|s| s.0 == Channel::MarketLifecycleV2)
                .count(),
            1
        );
        // ack the per-game subscriptions with distinct sids
        let mut g_sids = Vec::new();
        for c in sends(&acts) {
            if let Command::Subscribe { id, channel, .. } = c {
                let sid = 200 + id;
                if channel == Channel::OrderbookDelta {
                    g_sids.push(sid);
                }
                h.frame(&subscribed(id, channel.as_str(), sid));
            }
        }
        assert_eq!(g_sids.len(), 2);
        h.frame(&snap(g_sids[0], 1, A, &[("0.6000", "1.00")], &[]));
        h.frame(&snap(g_sids[1], 1, C, &[("0.6000", "1.00")], &[]));
        // a gap on game 1's sid does not touch game 2's markets (physical isolation)
        let acts = h.frame(&delta(g_sids[0], 5, A, "0.6000", "1.00", "yes"));
        assert!(evs(&acts).contains(&"SEQ_GAP".to_string()));
        assert_eq!(h.core.market_trust(C), Some(Trust::Trusted));
        assert_eq!(h.core.market_trust(A), Some(Trust::Uncertain));
    }

    #[test]
    fn per_game_removal_sends_unsubscribe_for_that_game_only() {
        let mut h = H::new(CoreConfig {
            mode: SubscriptionMode::PerGame,
            ..CoreConfig::default()
        });
        let mut d = Desired::default();
        d.games.insert(
            "g1".into(),
            [A.to_string(), B.to_string()].into_iter().collect(),
        );
        d.games.insert(
            "g2".into(),
            [C.to_string(), D.to_string()].into_iter().collect(),
        );
        let acts = h.connect(d.clone());
        let mut g2_sid = 0;
        for c in sends(&acts) {
            if let Command::Subscribe {
                id,
                channel,
                market_tickers,
            } = c
            {
                let sid = 300 + id;
                if channel == Channel::OrderbookDelta && market_tickers.contains(&C.to_string()) {
                    g2_sid = sid;
                }
                h.frame(&subscribed(id, channel.as_str(), sid));
            }
        }
        d.games.remove("g2");
        let acts = h.ev(Event::Desired(d));
        let unsub: Vec<Command> = sends(&acts)
            .into_iter()
            .filter(|c| matches!(c, Command::Unsubscribe { .. }))
            .collect();
        assert_eq!(unsub.len(), 1);
        if let Command::Unsubscribe { sids, .. } = &unsub[0] {
            assert_eq!(sids, &vec![g2_sid]);
        }
        // trade/ticker (shared) lose the removed game's two markets
        let u = updates(&acts);
        assert_eq!(u.len(), 2);
        assert!(
            u.iter()
                .all(|(a, _, t)| *a == UpdateAction::DeleteMarkets && t.len() == 2)
        );
    }

    #[test]
    fn error_response_to_a_rung_escalates_immediately() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        let acts = h.frame(&delta(sid, 3, A, "0.6000", "-99.00", "yes"));
        let id = sends(&acts)[0].id();
        let err = json!({"id": id, "type": "error", "msg": {"code": 7, "msg": "unsupported"}})
            .to_string();
        let acts = h.frame(&err);
        assert_eq!(evs(&acts)[0], "WS_ERROR");
        let kinds: Vec<UpdateAction> = updates(&acts).iter().map(|u| u.0).collect();
        assert_eq!(
            kinds,
            [UpdateAction::DeleteMarkets, UpdateAction::AddMarkets]
        );
    }

    #[test]
    fn subscribe_error_rebuilds_the_connection() {
        let mut h = H::new(CoreConfig::default());
        let acts = h.connect(two());
        let id = sends(&acts)[0].id();
        let err =
            json!({"id": id, "type": "error", "msg": {"code": 6, "msg": "bad ticker"}}).to_string();
        let acts = h.frame(&err);
        assert_eq!(closes(&acts), ["SUBSCRIBE_ERROR"]);
    }

    #[test]
    fn subscribed_without_sid_is_recorded_and_the_sid_is_inferred() {
        let mut h = H::new(ladder());
        let acts = h.connect(two());
        let ob = sends(&acts)[0].id();
        let acts = h.frame(
            &json!({"id": ob, "type": "subscribed", "msg": {"channel": "orderbook_delta"}})
                .to_string(),
        );
        assert_eq!(evs(&acts), ["MALFORMED_FRAME"]);
        assert_eq!(h.core.sid_of_channel(Channel::OrderbookDelta, "*"), None);
        let acts = h.frame(&snap(42, 1, A, &[("0.6000", "1.00")], &[]));
        assert!(
            acts.iter()
                .any(|a| matches!(a, Action::Ctl(v) if v["ev"] == "sid_inferred"))
        );
        assert_eq!(
            h.core.sid_of_channel(Channel::OrderbookDelta, "*"),
            Some(42)
        );
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        assert_eq!(h.core.market_trust(B), Some(Trust::Unsynced));
    }

    #[test]
    fn trade_channel_gap_is_recorded_without_touching_books() {
        let mut h = H::new(ladder());
        let sids = h.up(two());
        let ob = sids["orderbook_delta"];
        let tr = sids["trade"];
        h.frame(&snap(ob, 1, A, &[("0.6000", "1.00")], &[]));
        let t = |seq: u64| {
            json!({"type": "trade", "sid": tr, "seq": seq, "msg": {"market_ticker": A, "count_fp": "1.00"}}).to_string()
        };
        assert!(qualities(&h.frame(&t(1))).is_empty());
        let acts = h.frame(&t(3));
        assert_eq!(evs(&acts), ["SEQ_GAP"]);
        assert!(updates(&acts).is_empty());
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        // frames without sid/seq (trade has none in some venues' schemas) are simply passed
        let acts = h.frame(&json!({"type": "trade", "msg": {"market_ticker": A}}).to_string());
        assert!(qualities(&acts).is_empty());
    }

    #[test]
    fn high_volume_quality_events_are_rate_limited_with_a_count() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        let mut emitted = 0;
        for _ in 0..200 {
            emitted += evs(&h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"))).len();
        }
        assert_eq!(emitted, RATE_BURST as usize);
        assert_eq!(h.core.counters.duplicates, 200);
        h.advance(11_000);
        let acts = h.frame(&delta(sid, 3, A, "0.6000", "1.00", "yes"));
        assert_eq!(
            qualities(&acts)[0]["suppressed_before"],
            200 - RATE_BURST as u64
        );
    }

    #[test]
    fn invalid_json_is_malformed_but_does_not_reset_anything() {
        let mut h = H::new(ladder());
        let _ = synced(&mut h);
        let acts = h.frame("{not json");
        assert_eq!(evs(&acts), ["MALFORMED_FRAME"]);
        assert!(h.core.is_up());
        assert_eq!(h.core.summary().healthy, 2);
    }

    #[test]
    fn mismatching_unsolicited_snapshot_is_flagged_but_applied() {
        let mut h = H::new(ladder());
        let sid = synced(&mut h);
        let acts = h.frame(&snap(sid, 3, A, &[("0.5500", "7.00")], &[]));
        assert_eq!(evs(&acts), ["BOOK_CORRUPTION"]);
        assert_eq!(qualities(&acts)[0]["reason"], "SNAPSHOT_MISMATCH");
        assert_eq!(h.core.market_trust(A), Some(Trust::Trusted));
        assert_eq!(h.core.best_of(A), Some((Some(5500), None)));
    }

    #[test]
    fn state_is_keyed_by_conn_gen_so_old_sequences_never_leak() {
        let mut h = H::new(CoreConfig::default());
        let sid = synced(&mut h);
        for s in 3..10 {
            h.frame(&delta(sid, s, A, "0.6000", "1.00", "yes"));
        }
        h.ev(Event::Disconnected("x"));
        h.tick(2_000);
        let acts = h.ev(Event::Connected);
        // the new connection reuses sid 101 and restarts seq at 1: no duplicate/reorder
        let ob = sends(&acts)[0].id();
        h.frame(&subscribed(ob, "orderbook_delta", sid));
        let acts = h.frame(&snap(sid, 1, A, &[("0.6000", "1.00")], &[]));
        assert!(qualities(&acts).is_empty(), "{:?}", qualities(&acts));
        assert_eq!(h.core.conn_gen(), 2);
    }

    #[test]
    fn core_is_deterministic() {
        fn run() -> Vec<String> {
            let mut h = H::new(ladder());
            let sid = synced(&mut h);
            let mut log = Vec::new();
            for (i, f) in [
                delta(sid, 3, A, "0.6000", "1.00", "yes"),
                delta(sid, 9, B, "0.4000", "1.00", "yes"),
                delta(sid, 10, A, "0.6000", "-99.00", "yes"),
            ]
            .iter()
            .enumerate()
            {
                for a in h.frame(f) {
                    log.push(format!("{i}:{a:?}"));
                }
            }
            for _ in 0..4 {
                for a in h.tick(5_000) {
                    log.push(format!("t:{a:?}"));
                }
            }
            log
        }
        assert_eq!(run(), run());
    }
}
