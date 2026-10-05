//! The WebSocket shadow feed: connection lifecycle around the pure `ws_book::Feed`.
//!
//! One thread owns the socket. It never touches the strategy, the WAL, REST, or the account: it
//! turns exchange messages into canonical-book updates and sends them over a bounded channel.
//! Backpressure never blocks it (a full channel drops and counts), and a dead or confused
//! connection is rebuilt from fresh snapshots, never patched.

use std::collections::BTreeSet;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, TryRecvError};
use std::time::{Duration, Instant};

use momento_kalshi::{WsEnvelope, WsRead};

use super::ws_book::{BookUpdate, Feed, FeedStats, Out, Sync};

pub trait WsConn {
    fn read(&mut self) -> Result<WsRead, String>;
    fn subscribe(&mut self, tickers: &[String]) -> Result<(), String>;
    fn add_markets(&mut self, sid: u64, tickers: &[String]) -> Result<(), String>;
    fn idle_for(&self) -> Duration;
}

pub trait Connector {
    type Conn: WsConn;
    fn connect(&mut self) -> Result<Self::Conn, String>;
}

#[derive(Clone, Debug)]
pub struct Timing {
    pub ack_deadline: Duration,
    pub idle_dead: Duration,
    pub backoff_min: Duration,
    pub backoff_max: Duration,
    pub status_every: Duration,
}

impl Default for Timing {
    fn default() -> Self {
        Self {
            ack_deadline: Duration::from_secs(10),
            idle_dead: Duration::from_secs(45),
            backoff_min: Duration::from_secs(1),
            backoff_max: Duration::from_secs(30),
            status_every: Duration::from_secs(1),
        }
    }
}

#[derive(Clone, Debug)]
pub struct WsStatus {
    pub connected: bool,
    pub subscribed: bool,
    pub expected_tickers: usize,
    pub synced: usize,
    pub uncertain: usize,
    pub generation: u64,
    pub sid: Option<u64>,
    pub last_msg_age_ms: Option<u64>,
    pub connected_for_ms: Option<u64>,
    pub reconnects: u64,
    pub connect_failures: u64,
    pub gaps: u64,
    pub dropped_messages: u64,
    pub stats: FeedStats,
}

#[derive(Clone, Debug)]
pub enum WsEvent {
    Connected {
        generation: u64,
    },
    Disconnected {
        reason: String,
    },
    Subscribed {
        sid: u64,
    },
    Gap {
        sid: u64,
        expected: u64,
        got: u64,
        reason: &'static str,
        tickers: Vec<String>,
    },
    /// `ticker: None` = a frame/protocol fault of the connection. `ticker: Some(..)` = ONE market's
    /// book could not be applied (class `WS_LOCAL_BOOK_CORRUPTION`): that market is quarantined, the
    /// socket is not touched.
    Malformed {
        ticker: Option<String>,
        why: String,
    },
    /// A snapshot replaced a synced book that differed from it: the stream missed something for this
    /// ONE market. The book is now exact again (it IS the snapshot); its history is not.
    BookCorrected {
        ticker: String,
        why: String,
    },
    SubscribeError {
        why: String,
    },
    ConnectFailed {
        why: String,
        retry_in_ms: u64,
    },
}

#[derive(Clone, Debug)]
pub enum WsMsg {
    Update {
        u: BookUpdate,
        /// Wall clock (UTC ms) when the frame was read.
        wall_ms: i64,
        /// Monotonic microseconds: socket receive -> parsed, parsed -> canonical book updated.
        parse_us: u64,
        book_us: u64,
        /// Monotonic instant the frame was read: the start of every latency measurement downstream.
        recv: Instant,
    },
    Event {
        wall_ms: i64,
        event: WsEvent,
    },
    Status(Box<WsStatus>),
}

pub struct Core<K: Connector> {
    connector: K,
    timing: Timing,
    conn: Option<K::Conn>,
    pub feed: Feed,
    desired: BTreeSet<String>,
    sid: Option<u64>,
    subscribe_sent_at: Option<Instant>,
    next_attempt: Instant,
    backoff: Duration,
    connected_at: Option<Instant>,
    last_msg: Option<Instant>,
    last_status: Instant,
    pub reconnects: u64,
    pub connect_failures: u64,
    pub dropped: u64,
    tx: SyncSender<WsMsg>,
    wall: fn() -> i64,
    jitter_ms: fn() -> u64,
    /// Set by the supervisor when REST verification found a book diverged: rebuild from snapshots.
    pub resync_requested: Arc<AtomicBool>,
}

impl<K: Connector> Core<K> {
    pub fn new(
        connector: K,
        timing: Timing,
        tx: SyncSender<WsMsg>,
        wall: fn() -> i64,
        jitter_ms: fn() -> u64,
        now: Instant,
    ) -> Self {
        let backoff = timing.backoff_min;
        Self {
            connector,
            timing,
            conn: None,
            feed: Feed::default(),
            desired: BTreeSet::new(),
            sid: None,
            subscribe_sent_at: None,
            next_attempt: now,
            backoff,
            connected_at: None,
            last_msg: None,
            last_status: now,
            reconnects: 0,
            connect_failures: 0,
            dropped: 0,
            tx,
            wall,
            jitter_ms,
            resync_requested: Arc::new(AtomicBool::new(false)),
        }
    }

    fn send(&mut self, m: WsMsg) {
        if self.tx.try_send(m).is_err() {
            self.dropped += 1;
        }
    }

    fn event(&mut self, e: WsEvent) {
        let wall_ms = (self.wall)();
        self.send(WsMsg::Event { wall_ms, event: e });
    }

    pub fn set_tickers(&mut self, tickers: BTreeSet<String>) {
        if tickers == self.desired {
            return;
        }
        let added: Vec<String> = tickers.difference(&self.desired).cloned().collect();
        self.desired = tickers.clone();
        self.feed.set_expected(tickers);
        if let (Some(conn), Some(sid)) = (self.conn.as_mut(), self.sid)
            && !added.is_empty()
            && let Err(e) = conn.add_markets(sid, &added)
        {
            self.drop_conn(format!("add_markets failed: {e}"));
        }
    }

    /// Tear the connection down. Every book that was in sync is uncertain from this instant.
    fn drop_conn(&mut self, reason: String) {
        if self.conn.take().is_some() {
            self.feed.disconnect();
            self.event(WsEvent::Disconnected { reason });
        }
        self.sid = None;
        self.subscribe_sent_at = None;
        self.connected_at = None;
        self.next_attempt = Instant::now() + self.backoff.min(Duration::from_millis(500));
    }

    /// One non-blocking unit of work. Returns true if a frame was handled.
    pub fn step(&mut self, now: Instant) -> bool {
        if self.resync_requested.swap(false, Ordering::Relaxed) && self.conn.is_some() {
            self.event(WsEvent::Malformed {
                ticker: None,
                why: "book diverged from REST verification".into(),
            });
            self.drop_conn("resync requested: book diverged from REST".into());
        }
        if self.conn.is_none() {
            if now < self.next_attempt || self.desired.is_empty() {
                self.maybe_status(now);
                return false;
            }
            match self.connector.connect() {
                Ok(mut c) => {
                    self.feed.reconnect();
                    self.feed.set_expected(self.desired.clone());
                    let list: Vec<String> = self.desired.iter().cloned().collect();
                    match c.subscribe(&list) {
                        Ok(()) => {
                            self.conn = Some(c);
                            self.connected_at = Some(now);
                            self.last_msg = Some(now);
                            self.subscribe_sent_at = Some(now);
                            self.reconnects += 1;
                            self.backoff = self.timing.backoff_min;
                            let generation = self.feed.generation;
                            self.event(WsEvent::Connected { generation });
                        }
                        Err(e) => self.connect_failed(now, format!("subscribe failed: {e}")),
                    }
                }
                Err(e) => self.connect_failed(now, e),
            }
            self.maybe_status(now);
            return false;
        }
        // subscription acknowledgement deadline
        if let Some(t) = self.subscribe_sent_at
            && self.sid.is_none()
            && now.saturating_duration_since(t) > self.timing.ack_deadline
        {
            self.event(WsEvent::SubscribeError {
                why: "no subscribed acknowledgement".into(),
            });
            self.drop_conn("subscription not acknowledged".into());
            return false;
        }
        let read = self.conn.as_mut().map(|c| c.read());
        let mut handled = false;
        match read {
            Some(Ok(WsRead::Text(raw))) => {
                handled = true;
                self.last_msg = Some(now);
                self.on_frame(&raw);
            }
            Some(Ok(WsRead::Idle)) => {
                if self
                    .conn
                    .as_ref()
                    .is_some_and(|c| c.idle_for() > self.timing.idle_dead)
                {
                    self.drop_conn("connection idle beyond the ping interval".into());
                }
            }
            Some(Err(e)) => self.drop_conn(e),
            None => {}
        }
        self.maybe_status(now);
        handled
    }

    fn connect_failed(&mut self, now: Instant, why: String) {
        self.connect_failures += 1;
        let wait = self.backoff + Duration::from_millis((self.jitter_ms)() % 500);
        self.next_attempt = now + wait;
        self.backoff = (self.backoff * 2).min(self.timing.backoff_max);
        self.event(WsEvent::ConnectFailed {
            why,
            retry_in_ms: wait.as_millis() as u64,
        });
    }

    fn on_frame(&mut self, raw: &str) {
        let t0 = Instant::now();
        let wall_ms = (self.wall)();
        let env: WsEnvelope = match serde_json::from_str(raw) {
            Ok(e) => e,
            Err(e) => {
                self.event(WsEvent::Malformed {
                    ticker: None,
                    why: format!("unparseable frame: {e}"),
                });
                self.drop_conn("malformed frame".into());
                return;
            }
        };
        let parse_us = t0.elapsed().as_micros() as u64;
        let t1 = Instant::now();
        let outs = self.feed.on_message(&env);
        let book_us = t1.elapsed().as_micros() as u64;
        let mut rebuild: Option<String> = None;
        for o in outs {
            match o {
                Out::Update(u) => {
                    if u.mismatch {
                        // One market's book was wrong and the snapshot has just corrected it. Scope:
                        // that market. The connection is healthy; nothing is torn down.
                        self.event(WsEvent::BookCorrected {
                            ticker: u.ticker.clone(),
                            why: "snapshot disagreed with synced book".into(),
                        });
                    }
                    self.send(WsMsg::Update {
                        u,
                        wall_ms,
                        parse_us,
                        book_us,
                        recv: t0,
                    });
                }
                Out::Gap {
                    sid,
                    expected,
                    got,
                    reason,
                    tickers,
                } => {
                    self.event(WsEvent::Gap {
                        sid,
                        expected,
                        got,
                        reason,
                        tickers,
                    });
                    rebuild = Some(format!("{reason}: expected {expected}, got {got}"));
                }
                Out::Malformed { ticker, why } => {
                    // A fault naming a market is contained to that market; only a fault of the
                    // frame/protocol itself (no market) rebuilds the shared connection.
                    if ticker.is_none() {
                        rebuild = Some(format!("malformed: {why}"));
                    }
                    self.event(WsEvent::Malformed { ticker, why });
                }
                Out::UnknownMarket { .. } => {}
                Out::Subscribed { sid, .. } => {
                    self.sid = Some(sid);
                    self.event(WsEvent::Subscribed { sid });
                }
                Out::SubscribeError { why } => {
                    rebuild = Some("subscription error".into());
                    self.event(WsEvent::SubscribeError { why });
                }
            }
        }
        if let Some(reason) = rebuild {
            self.drop_conn(reason);
        }
    }

    fn maybe_status(&mut self, now: Instant) {
        if now.saturating_duration_since(self.last_status) < self.timing.status_every {
            return;
        }
        self.last_status = now;
        let st = WsStatus {
            connected: self.conn.is_some(),
            subscribed: self.sid.is_some(),
            expected_tickers: self.desired.len(),
            synced: self.feed.synced_count(),
            uncertain: self.feed.uncertain_count(),
            generation: self.feed.generation,
            sid: self.sid,
            last_msg_age_ms: self
                .last_msg
                .map(|t| now.saturating_duration_since(t).as_millis() as u64),
            connected_for_ms: self
                .connected_at
                .map(|t| now.saturating_duration_since(t).as_millis() as u64),
            reconnects: self.reconnects,
            connect_failures: self.connect_failures,
            gaps: self.feed.stats.gaps,
            dropped_messages: self.dropped,
            stats: self.feed.stats.clone(),
        };
        self.send(WsMsg::Status(Box::new(st)));
    }
}

/// Run the core on its own thread until `stop` is set. `tickers` carries the desired market set.
pub fn spawn<K: Connector + Send + 'static>(
    connector: K,
    timing: Timing,
    tickers: Receiver<BTreeSet<String>>,
    tx: SyncSender<WsMsg>,
    stop: Arc<AtomicBool>,
    resync: Arc<AtomicBool>,
) -> std::thread::JoinHandle<()>
where
    K::Conn: Send,
{
    std::thread::spawn(move || {
        let mut core = Core::new(
            connector,
            timing,
            tx,
            crate::engine::now_ms,
            || {
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| u64::from(d.subsec_nanos()) / 1_000)
                    .unwrap_or(0)
            },
            Instant::now(),
        );
        core.resync_requested = resync;
        while !stop.load(Ordering::Relaxed) {
            loop {
                match tickers.try_recv() {
                    Ok(set) => core.set_tickers(set),
                    Err(TryRecvError::Empty) => break,
                    Err(TryRecvError::Disconnected) => return,
                }
            }
            let busy = core.step(Instant::now());
            if !busy && core.conn.is_none() {
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    })
}

// ---- real connector -----------------------------------------------------------------------

pub struct KalshiConnector {
    pub secret: std::path::PathBuf,
}

pub struct KalshiConn(momento_kalshi::ProductionWs);

impl WsConn for KalshiConn {
    fn read(&mut self) -> Result<WsRead, String> {
        self.0.read().map_err(|e| e.to_string())
    }
    fn subscribe(&mut self, tickers: &[String]) -> Result<(), String> {
        self.0
            .subscribe_orderbook(tickers)
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    fn add_markets(&mut self, sid: u64, tickers: &[String]) -> Result<(), String> {
        self.0
            .add_markets(sid, tickers)
            .map(|_| ())
            .map_err(|e| e.to_string())
    }
    fn idle_for(&self) -> Duration {
        self.0.idle_for()
    }
}

impl Connector for KalshiConnector {
    type Conn = KalshiConn;
    fn connect(&mut self) -> Result<KalshiConn, String> {
        let creds = momento_kalshi::credentials_from_secret_file(
            momento_kalshi::KalshiEnvironment::Production,
            &self.secret,
        )
        .map_err(|e| momento_kalshi::redact_secrets(&e.to_string()))?;
        momento_kalshi::ProductionWs::connect(&creds)
            .map(KalshiConn)
            .map_err(|e| momento_kalshi::redact_secrets(&e.to_string()))
    }
}

#[allow(dead_code)]
fn _sync_is_used(_: Sync) {}

/// `momento-nba-001 v1-ws-probe SECONDS`: subscribe to every open KXNBAGAME market for a while and
/// report what the stream actually does (sequence behaviour, rates). Read-only market data.
pub fn probe(args: &[String]) -> Result<(), (i32, String)> {
    let secs: u64 = args.first().and_then(|a| a.parse().ok()).unwrap_or(30);
    let secret = std::env::var("MOMENTO_KALSHI_SECRET_FILE")
        .map(std::path::PathBuf::from)
        .map_err(|_| (78, "MOMENTO_KALSHI_SECRET_FILE unset".to_string()))?;
    let mut public = crate::public::Public::production();
    let events = public
        .open_events("KXNBAGAME", crate::engine::now_ms() / 1000)
        .map_err(|e| (78, e))?;
    let tickers: Vec<String> = events
        .iter()
        .flat_map(|e| e.markets.iter().map(|m| m.desc.ticker.clone()))
        .collect();
    let mut k = KalshiConnector { secret };
    let mut conn = k.connect().map_err(|e| (78, e))?;
    conn.subscribe(&tickers).map_err(|e| (78, e))?;
    let mut feed = Feed::new(tickers.clone());
    let start = Instant::now();
    let mut samples: Vec<String> = Vec::new();
    let mut seqs: Vec<(u64, u64, String)> = Vec::new();
    let (mut frames, mut other) = (0u64, 0u64);
    let mut gap_events = Vec::new();
    while start.elapsed() < Duration::from_secs(secs) {
        match conn.read() {
            Ok(WsRead::Text(raw)) => {
                frames += 1;
                if samples.len() < 6 {
                    samples.push(raw.chars().take(260).collect());
                }
                match serde_json::from_str::<WsEnvelope>(&raw) {
                    Ok(env) => {
                        if let (Some(sid), Some(seq)) = (env.sid, env.seq) {
                            seqs.push((sid, seq, env.msg_type.clone()));
                        }
                        for o in feed.on_message(&env) {
                            if let Out::Gap { .. } | Out::Malformed { .. } = &o {
                                gap_events
                                    .push(format!("{o:?}").chars().take(200).collect::<String>());
                            }
                        }
                    }
                    Err(_) => other += 1,
                }
            }
            Ok(WsRead::Idle) => {}
            Err(e) => return Err((1, e)),
        }
    }
    let mut per_sid: std::collections::BTreeMap<u64, Vec<u64>> = std::collections::BTreeMap::new();
    for (sid, seq, _) in &seqs {
        per_sid.entry(*sid).or_default().push(*seq);
    }
    let contiguous = per_sid
        .values()
        .all(|v| v.windows(2).all(|w| w[1] == w[0] + 1));
    println!(
        "{}",
        serde_json::json!({
            "seconds": secs, "tickers": tickers.len(), "frames": frames, "unparseable": other,
            "sids": per_sid.iter().map(|(s, v)| serde_json::json!({"sid": s, "n": v.len(), "first": v.first(), "last": v.last()})).collect::<Vec<_>>(),
            "global_per_sid_contiguous": contiguous,
            "feed_stats": format!("{:?}", feed.stats),
            "synced": feed.synced_count(), "uncertain": feed.uncertain_count(),
            "gap_or_malformed_events": gap_events,
            "samples": samples,
        })
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::collections::VecDeque;
    use std::rc::Rc;
    use std::sync::mpsc::sync_channel;

    #[derive(Default)]
    struct Script {
        /// one queue of frames per connection attempt; `None` = connect refused
        conns: VecDeque<Option<VecDeque<Result<WsRead, String>>>>,
        subscribed: Vec<Vec<String>>,
        added: Vec<(u64, Vec<String>)>,
        connects: u32,
    }

    struct FakeConn {
        s: Rc<RefCell<Script>>,
        frames: VecDeque<Result<WsRead, String>>,
        idle: Duration,
    }

    impl WsConn for FakeConn {
        fn read(&mut self) -> Result<WsRead, String> {
            self.frames.pop_front().unwrap_or(Ok(WsRead::Idle))
        }
        fn subscribe(&mut self, t: &[String]) -> Result<(), String> {
            self.s.borrow_mut().subscribed.push(t.to_vec());
            Ok(())
        }
        fn add_markets(&mut self, sid: u64, t: &[String]) -> Result<(), String> {
            self.s.borrow_mut().added.push((sid, t.to_vec()));
            Ok(())
        }
        fn idle_for(&self) -> Duration {
            self.idle
        }
    }

    struct FakeConnector(Rc<RefCell<Script>>);

    impl Connector for FakeConnector {
        type Conn = FakeConn;
        fn connect(&mut self) -> Result<FakeConn, String> {
            let mut s = self.0.borrow_mut();
            s.connects += 1;
            match s.conns.pop_front() {
                Some(Some(frames)) => Ok(FakeConn {
                    s: self.0.clone(),
                    frames,
                    idle: Duration::ZERO,
                }),
                _ => Err("refused".into()),
            }
        }
    }

    fn text(s: &str) -> Result<WsRead, String> {
        Ok(WsRead::Text(s.into()))
    }

    fn snap(sid: u64, seq: u64, t: &str, yes: &str, no: &str) -> String {
        format!(
            r#"{{"type":"orderbook_snapshot","sid":{sid},"seq":{seq},"msg":{{"market_ticker":"{t}","yes_dollars_fp":[["{yes}","10.00"]],"no_dollars_fp":[["{no}","10.00"]]}}}}"#
        )
    }

    fn delta(sid: u64, seq: u64, t: &str, price: &str, d: &str) -> String {
        format!(
            r#"{{"type":"orderbook_delta","sid":{sid},"seq":{seq},"msg":{{"market_ticker":"{t}","price_dollars":"{price}","delta_fp":"{d}","side":"yes","ts_ms":5}}}}"#
        )
    }

    fn subscribed(sid: u64) -> String {
        format!(
            r#"{{"type":"subscribed","id":1,"msg":{{"channel":"orderbook_delta","sid":{sid}}}}}"#
        )
    }

    fn core(
        script: Script,
    ) -> (
        Core<FakeConnector>,
        Rc<RefCell<Script>>,
        std::sync::mpsc::Receiver<WsMsg>,
    ) {
        let s = Rc::new(RefCell::new(script));
        let (tx, rx) = sync_channel(10_000);
        let mut c = Core::new(
            FakeConnector(s.clone()),
            Timing {
                ack_deadline: Duration::from_millis(50),
                idle_dead: Duration::from_millis(50),
                backoff_min: Duration::from_millis(1),
                backoff_max: Duration::from_millis(8),
                status_every: Duration::from_secs(3600),
            },
            tx,
            || 1_000,
            || 0,
            Instant::now(),
        );
        c.set_tickers(["A".to_string(), "B".to_string()].into_iter().collect());
        (c, s, rx)
    }

    fn pump(c: &mut Core<FakeConnector>, n: usize) {
        for _ in 0..n {
            c.step(Instant::now());
            std::thread::sleep(Duration::from_millis(2));
        }
    }

    fn updates(rx: &std::sync::mpsc::Receiver<WsMsg>) -> Vec<(String, bool, Option<i64>)> {
        rx.try_iter()
            .filter_map(|m| match m {
                WsMsg::Update { u, .. } => Some((u.ticker, u.synced, u.bid_cc)),
                _ => None,
            })
            .collect()
    }

    fn events(rx: &std::sync::mpsc::Receiver<WsMsg>) -> Vec<String> {
        rx.try_iter()
            .filter_map(|m| match m {
                WsMsg::Event { event, .. } => Some(
                    format!("{event:?}")
                        .split(['{', ' ', '('])
                        .next()
                        .unwrap_or("")
                        .to_string(),
                ),
                _ => None,
            })
            .collect()
    }

    #[test]
    fn connects_subscribes_once_and_streams_synced_updates() {
        let frames = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&snap(1, 2, "B", "0.2200", "0.7700")),
            text(&delta(1, 3, "A", "0.7800", "1.00")),
        ]);
        let (mut c, s, rx) = core(Script {
            conns: VecDeque::from([Some(frames)]),
            ..Default::default()
        });
        pump(&mut c, 8);
        assert_eq!(s.borrow().subscribed.len(), 1);
        assert_eq!(
            s.borrow().subscribed[0],
            vec!["A".to_string(), "B".to_string()]
        );
        let u = updates(&rx);
        assert_eq!(u.len(), 3);
        assert!(u.iter().all(|x| x.1));
        assert_eq!(u[2].2, Some(7800));
        assert_eq!(c.feed.synced_count(), 2);
    }

    #[test]
    fn a_sequence_gap_rebuilds_the_connection_from_fresh_snapshots_and_never_publishes_the_gapped_message()
     {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&snap(1, 2, "B", "0.2200", "0.7700")),
            text(&delta(1, 9, "A", "0.8000", "9.00")),
        ]);
        let second = VecDeque::from([
            text(&subscribed(2)),
            text(&snap(2, 1, "A", "0.7900", "0.2000")),
            text(&snap(2, 2, "B", "0.2000", "0.7900")),
        ]);
        let (mut c, s, rx) = core(Script {
            conns: VecDeque::from([Some(first), Some(second)]),
            ..Default::default()
        });
        pump(&mut c, 30);
        assert_eq!(s.borrow().connects, 2, "gap -> reconnect");
        let u = updates(&rx);
        assert!(
            u.iter().all(|x| x.2 != Some(8000)),
            "the gapped 80c message was never published"
        );
        assert_eq!(
            u.last().unwrap().2,
            Some(2000),
            "resynced from the new snapshots"
        );
        assert_eq!(c.feed.generation, 2);
        assert_eq!(c.feed.synced_count(), 2);
        assert!(c.feed.stats.gaps <= 1);
    }

    #[test]
    fn disconnect_marks_books_uncertain_then_a_reconnect_recovers() {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            Err("reset".into()),
        ]);
        let second = VecDeque::from([
            text(&subscribed(3)),
            text(&snap(3, 1, "A", "0.7700", "0.2200")),
            text(&snap(3, 2, "B", "0.2200", "0.7700")),
        ]);
        let (mut c, _s, rx) = core(Script {
            conns: VecDeque::from([Some(first), Some(second)]),
            ..Default::default()
        });
        c.step(Instant::now()); // connect
        c.step(Instant::now()); // subscribed
        c.step(Instant::now()); // snapshot A
        c.step(Instant::now()); // socket dies
        assert_eq!(
            c.feed.sync_of("A"),
            Some(Sync::Uncertain),
            "uncertain the moment the socket dies"
        );
        pump(&mut c, 20);
        assert_eq!(c.feed.sync_of("A"), Some(Sync::Synced));
        assert!(events(&rx).iter().any(|e| e == "Disconnected"));
    }

    #[test]
    fn a_missing_subscription_ack_is_a_failure_not_a_silent_wait() {
        let frames = VecDeque::new(); // connects, never acknowledges
        let ok = VecDeque::from([
            text(&subscribed(2)),
            text(&snap(2, 1, "A", "0.7700", "0.2200")),
        ]);
        let (mut c, s, rx) = core(Script {
            conns: VecDeque::from([Some(frames), Some(ok)]),
            ..Default::default()
        });
        pump(&mut c, 80);
        assert!(s.borrow().connects >= 2);
        assert!(events(&rx).iter().any(|e| e == "SubscribeError"));
        assert_eq!(c.feed.sync_of("A"), Some(Sync::Synced));
    }

    #[test]
    fn connect_failures_back_off_boundedly_and_are_counted() {
        let (mut c, s, _rx) = core(Script {
            conns: VecDeque::from([None, None, None, None, None, None]),
            ..Default::default()
        });
        pump(&mut c, 200);
        assert!(c.connect_failures >= 3);
        assert!(s.borrow().connects < 200, "backoff must space the attempts");
        assert!(c.backoff <= Duration::from_millis(8), "backoff is capped");
    }

    #[test]
    fn a_malformed_frame_or_error_message_rebuilds_the_connection() {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text("not json"),
        ]);
        let second = VecDeque::from([
            text(&subscribed(2)),
            text(&snap(2, 1, "A", "0.7800", "0.2100")),
        ]);
        let (mut c, s, _rx) = core(Script {
            conns: VecDeque::from([Some(first), Some(second)]),
            ..Default::default()
        });
        pump(&mut c, 30);
        assert_eq!(s.borrow().connects, 2);
        assert_eq!(c.feed.book("A").unwrap().best_yes_bid(), Some(7800));
    }

    #[test]
    fn duplicate_frames_do_not_republish_an_update() {
        let d = delta(1, 3, "A", "0.7800", "1.00");
        let frames = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&snap(1, 2, "B", "0.2200", "0.7700")),
            text(&d),
            text(&d),
            text(&d),
        ]);
        let (mut c, _s, rx) = core(Script {
            conns: VecDeque::from([Some(frames)]),
            ..Default::default()
        });
        pump(&mut c, 12);
        assert_eq!(updates(&rx).len(), 3, "snapshot A, snapshot B, delta once");
        assert_eq!(c.feed.stats.duplicates, 2);
    }

    #[test]
    fn a_full_channel_drops_and_counts_instead_of_blocking_the_socket_thread() {
        let s = Rc::new(RefCell::new(Script {
            conns: VecDeque::from([Some(VecDeque::from([
                text(&subscribed(1)),
                text(&snap(1, 1, "A", "0.7700", "0.2200")),
            ]))]),
            ..Default::default()
        }));
        let (tx, _rx) = sync_channel(1);
        let mut c = Core::new(
            FakeConnector(s),
            Timing::default(),
            tx,
            || 1,
            || 0,
            Instant::now(),
        );
        c.set_tickers(["A".to_string()].into_iter().collect());
        pump(&mut c, 6);
        assert!(c.dropped >= 1);
    }

    #[test]
    fn newly_mapped_markets_are_added_to_the_live_subscription() {
        let frames = VecDeque::from([text(&subscribed(4))]);
        let (mut c, s, _rx) = core(Script {
            conns: VecDeque::from([Some(frames)]),
            ..Default::default()
        });
        pump(&mut c, 4);
        c.set_tickers(
            ["A".to_string(), "B".to_string(), "C".to_string()]
                .into_iter()
                .collect(),
        );
        assert_eq!(s.borrow().added, vec![(4, vec!["C".to_string()])]);
    }

    #[test]
    fn one_markets_corrupt_delta_quarantines_that_market_and_never_touches_the_socket() {
        // delta with a negative-going quantity that cannot apply to market A; B is healthy
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&snap(1, 2, "B", "0.2200", "0.7700")),
            text(&delta(1, 3, "A", "0.7700", "-99.00")), // removes more than exists
            text(&delta(1, 4, "A", "0.7800", "5.00")),   // ignored: A is quarantined
            text(&delta(1, 5, "B", "0.2300", "5.00")),   // B keeps streaming
        ]);
        let (mut c, s, rx) = core(Script {
            conns: VecDeque::from([Some(first), None]),
            ..Default::default()
        });
        pump(&mut c, 30);
        assert_eq!(
            s.borrow().connects,
            1,
            "no reconnect for one market's corruption"
        );
        assert_eq!(c.feed.sync_of("A"), Some(Sync::Uncertain), "A quarantined");
        assert_eq!(c.feed.sync_of("B"), Some(Sync::Synced), "B untouched");
        let msgs: Vec<WsMsg> = rx.try_iter().collect();
        assert!(
            msgs.iter().any(|m| matches!(m, WsMsg::Update { u, .. } if u.ticker == "B" && u.synced && u.seq == 5)),
            "B's later delta was delivered"
        );
        let faults = msgs
            .iter()
            .filter(|m| matches!(m, WsMsg::Event { event: WsEvent::Malformed { ticker: Some(t), .. }, .. } if t == "A"))
            .count();
        assert_eq!(
            faults, 1,
            "the quarantined market is reported once, not once per message"
        );
        assert_eq!(c.feed.stats.delta_while_quarantined, 1);
    }

    #[test]
    fn a_quarantined_market_returns_with_its_next_snapshot_without_a_reconnect() {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&delta(1, 2, "A", "0.7700", "-99.00")),
            text(&snap(1, 3, "A", "0.7900", "0.2000")), // fresh snapshot for A only
        ]);
        let (mut c, s, _rx) = core(Script {
            conns: VecDeque::from([Some(first)]),
            ..Default::default()
        });
        pump(&mut c, 20);
        assert_eq!(s.borrow().connects, 1);
        assert_eq!(c.feed.sync_of("A"), Some(Sync::Synced));
        assert_eq!(c.feed.book("A").unwrap().best_yes_bid(), Some(7900));
    }

    #[test]
    fn a_snapshot_that_corrects_one_synced_book_is_reported_for_that_market_only() {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(&snap(1, 2, "B", "0.2200", "0.7700")),
            text(&snap(1, 3, "A", "0.7500", "0.2400")), // differs from the synced book
        ]);
        let (mut c, s, rx) = core(Script {
            conns: VecDeque::from([Some(first)]),
            ..Default::default()
        });
        pump(&mut c, 20);
        assert_eq!(
            s.borrow().connects,
            1,
            "a corrected market does not reconnect the socket"
        );
        assert_eq!(c.feed.book("A").unwrap().best_yes_bid(), Some(7500));
        let corrected = rx
            .try_iter()
            .filter(|m| matches!(m, WsMsg::Event { event: WsEvent::BookCorrected { ticker, .. }, .. } if ticker == "A"))
            .count();
        assert_eq!(corrected, 1);
    }

    #[test]
    fn a_frame_level_protocol_fault_that_names_no_market_still_rebuilds_the_connection() {
        let first = VecDeque::from([
            text(&subscribed(1)),
            text(&snap(1, 1, "A", "0.7700", "0.2200")),
            text(r#"{"type":"orderbook_delta","sid":1,"seq":2,"msg":{"price_dollars":"0.7700"}}"#),
        ]);
        let second = VecDeque::from([
            text(&subscribed(2)),
            text(&snap(2, 1, "A", "0.7800", "0.2100")),
        ]);
        let (mut c, s, _rx) = core(Script {
            conns: VecDeque::from([Some(first), Some(second)]),
            ..Default::default()
        });
        pump(&mut c, 30);
        assert_eq!(s.borrow().connects, 2, "connection-level fault reconnects");
    }
}
