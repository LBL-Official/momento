//! Threads and orchestration: WebSocket reader + state machine, disk writer, registry watcher,
//! health writer. The reader never blocks on disk: frames go through a bounded queue and are
//! dropped (and counted, then recorded as DROPPED_BACKPRESSURE) when the writer falls behind.

use std::collections::VecDeque;
use std::fmt;
use std::fs;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, Sender, TryRecvError, channel};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use serde_json::{Map, Value, json};

use crate::core::{Action, Core, CoreConfig, Desired, Event, Stamp, classify};
use crate::health::{SharedStats, WsSnapshot, disk_free_bytes, read_power, write_health_atomic};
use crate::queue::{Consumer, Item, Producer, Recv, queue};
use crate::registry::RegistryWatcher;
use crate::tape::{
    Append, KIND_QUALITY, KIND_REGISTRY, KIND_WS_CTL, KIND_WS_FRAME, STREAM_KALSHI, SystemClock,
    TapeError, TapeWriter, WriterConfig, hex,
};
use crate::ws::{Auth, Connector, RealConnector, Timeouts, WsConn, WsRead, validate_target};

#[derive(Debug)]
pub enum RunError {
    /// Another collector holds the tape stream.
    Locked(String),
    Config(String),
    Io(String),
}

impl fmt::Display for RunError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RunError::Locked(s) | RunError::Config(s) | RunError::Io(s) => f.write_str(s),
        }
    }
}

impl std::error::Error for RunError {}

#[derive(Clone, Debug)]
pub struct RunConfig {
    pub root: PathBuf,
    pub ws_url: String,
    pub auth: Auth,
    pub timeouts: Timeouts,
    pub core: CoreConfig,
    pub writer: WriterConfig,
    pub registry_poll: Duration,
    pub queue_capacity: usize,
    pub queue_bytes: usize,
    pub health_interval: Duration,
    pub checkpoint_every: Duration,
    pub drop_report_every: Duration,
    pub disk_low_bytes: u64,
    /// Spawn `/usr/bin/caffeinate -is -w <pid>` on macOS (best effort).
    pub caffeinate: bool,
    /// Install SIGTERM/SIGINT handlers that request a clean seal-and-exit (CLI only; a second
    /// signal exits immediately).
    pub handle_signals: bool,
    /// Polled every 250 ms; when it exists the collector seals and exits cleanly.
    pub stop_file: Option<PathBuf>,
    /// Stop draining the queue when the writer holds this many unwritten bytes.
    pub writer_buffer_cap: usize,
    /// Diagnostic: one in-place get_snapshot probe this long after connecting (demo only).
    pub probe_snapshot_after: Option<Duration>,
}

impl RunConfig {
    pub fn new(root: PathBuf) -> Self {
        let stop_file = Some(root.join("health").join("STOP"));
        Self {
            root,
            ws_url: crate::ws::KALSHI_WS_PRODUCTION.to_string(),
            auth: Auth::None,
            timeouts: Timeouts::default(),
            core: CoreConfig::default(),
            writer: WriterConfig::default(),
            registry_poll: Duration::from_secs(30),
            queue_capacity: 200_000,
            queue_bytes: 256 * 1024 * 1024,
            health_interval: Duration::from_secs(5),
            checkpoint_every: Duration::from_secs(5),
            drop_report_every: Duration::from_secs(1),
            disk_low_bytes: 10 * 1024 * 1024 * 1024,
            caffeinate: false,
            handle_signals: false,
            stop_file,
            writer_buffer_cap: 128 * 1024 * 1024,
            probe_snapshot_after: None,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct RunReport {
    pub frames_received: u64,
    pub drops_total: u64,
    pub max_queue_depth: usize,
    pub records_total: u64,
    pub conn_gen: u32,
}

// ---------------------------------------------------------------- ws loop

pub struct WsLoopCtx {
    pub queue: Producer,
    pub stats: Arc<SharedStats>,
    pub stop: Arc<AtomicBool>,
    pub desired_rx: Receiver<Desired>,
    pub clock: SystemClock,
    /// Diagnostic probe (demo only): ask for one in-place get_snapshot this long after connecting.
    pub probe_snapshot_after: Option<Duration>,
}

struct WsLoop<K: Connector> {
    connector: K,
    conn: Option<K::Conn>,
    core: Core,
    ctx: WsLoopCtx,
    last_summary: Instant,
    connected_at: Option<Instant>,
    probed: bool,
}

impl<K: Connector> WsLoop<K> {
    fn stamp(&self) -> Stamp {
        let (wall_ns, mono_ns) = self.ctx.clock.stamp();
        Stamp { wall_ns, mono_ns }
    }

    fn record(&self, kind: u8, at: Stamp, payload: String) {
        self.ctx.queue.push_control(Item {
            kind,
            conn_gen: self.core.conn_gen(),
            wall_ns: at.wall_ns,
            mono_ns: at.mono_ns,
            payload: payload.into_bytes(),
            market: None,
        });
    }

    fn ctl(&self, at: Stamp, v: Value) {
        self.record(KIND_WS_CTL, at, v.to_string());
    }

    /// Feed one event to the core and carry out every resulting action (and their follow-ups).
    fn dispatch(&mut self, at: Stamp, event: Event<'_>) {
        let mut work: VecDeque<(Stamp, Action)> = self
            .core
            .on_event(at, event)
            .into_iter()
            .map(|a| (at, a))
            .collect();
        while let Some((t, action)) = work.pop_front() {
            match action {
                Action::Quality(v) => self.record(KIND_QUALITY, t, v.to_string()),
                Action::Ctl(v) => self.ctl(t, v),
                Action::Send(cmd) => {
                    let text = cmd.to_text();
                    let Some(conn) = self.conn.as_mut() else {
                        continue;
                    };
                    match conn.send_text(&text) {
                        Ok(()) => self.ctl(t, json!({"ev": "sent", "text": text})),
                        Err(e) => {
                            self.ctl(t, json!({"ev": "send_failed", "error": e, "text": text}));
                            self.conn = None;
                            let now = self.stamp();
                            for a in self.core.on_event(now, Event::Disconnected(&e)) {
                                work.push_back((now, a));
                            }
                        }
                    }
                }
                Action::CloseSocket { reason } => {
                    if let Some(mut c) = self.conn.take() {
                        c.close();
                    }
                    self.ctl(t, json!({"ev": "close_socket", "reason": reason}));
                }
                Action::Connect => {
                    let result = self.connector.connect();
                    let now = self.stamp();
                    match result {
                        Ok(c) => {
                            self.conn = Some(c);
                            self.connected_at = Some(Instant::now());
                            for a in self.core.on_event(now, Event::Connected) {
                                work.push_back((now, a));
                            }
                        }
                        Err(e) => {
                            for a in self.core.on_event(now, Event::ConnectFailed(&e)) {
                                work.push_back((now, a));
                            }
                        }
                    }
                }
            }
        }
    }

    fn publish(&mut self) {
        if self.last_summary.elapsed() < Duration::from_secs(1) {
            return;
        }
        self.last_summary = Instant::now();
        if let Ok(mut g) = self.ctx.stats.ws.lock() {
            *g = WsSnapshot {
                summary: self.core.summary(),
                counters: self.core.counters.clone(),
            };
        }
    }

    fn run(&mut self) {
        let mut desired_open = true;
        while !self.ctx.stop.load(Ordering::Relaxed) {
            while desired_open {
                match self.ctx.desired_rx.try_recv() {
                    Ok(d) => {
                        let now = self.stamp();
                        self.dispatch(now, Event::Desired(d));
                    }
                    Err(TryRecvError::Empty) => break,
                    Err(TryRecvError::Disconnected) => desired_open = false,
                }
            }
            if let (Some(after), Some(since), false) = (
                self.ctx.probe_snapshot_after,
                self.connected_at,
                self.probed,
            ) && self.conn.is_some()
                && since.elapsed() >= after
            {
                self.probed = true;
                let at = self.stamp();
                self.dispatch(at, Event::ProbeSnapshot);
            }
            if self.conn.is_some() {
                let read = self.conn.as_mut().map(|c| c.read());
                // Stamp immediately after the read returns: this is the receipt time.
                let at = self.stamp();
                match read {
                    Some(Ok(WsRead::Text(text))) => {
                        let c = classify(&text);
                        self.ctx
                            .stats
                            .frames_received
                            .fetch_add(1, Ordering::Relaxed);
                        self.ctx
                            .stats
                            .last_frame_wall_ns
                            .store(at.wall_ns, Ordering::Relaxed);
                        self.ctx.queue.push_frame(Item {
                            kind: KIND_WS_FRAME,
                            conn_gen: self.core.conn_gen(),
                            wall_ns: at.wall_ns,
                            mono_ns: at.mono_ns,
                            payload: text.into_bytes(),
                            market: c.market.clone(),
                        });
                        self.dispatch(at, Event::FrameClassified(&c));
                    }
                    Some(Ok(WsRead::Ping(n))) => {
                        self.ctl(at, json!({"ev": "ping", "len": n}));
                        self.dispatch(at, Event::Activity);
                    }
                    Some(Ok(WsRead::Pong(n))) => {
                        self.ctl(at, json!({"ev": "pong", "len": n}));
                        self.dispatch(at, Event::Activity);
                    }
                    Some(Ok(WsRead::Binary(n))) => {
                        self.ctl(at, json!({"ev": "binary_frame", "len": n}));
                        self.dispatch(at, Event::Activity);
                    }
                    Some(Ok(WsRead::Idle)) => self.dispatch(at, Event::Tick),
                    Some(Err(e)) => {
                        self.ctl(at, json!({"ev": "read_error", "error": e}));
                        if let Some(mut c) = self.conn.take() {
                            c.close();
                        }
                        self.dispatch(at, Event::Disconnected(&e));
                    }
                    None => {}
                }
            } else {
                let at = self.stamp();
                self.dispatch(at, Event::Tick);
                if self.conn.is_none() {
                    thread::sleep(Duration::from_millis(20));
                }
            }
            self.publish();
        }
        if let Some(mut c) = self.conn.take() {
            c.close();
        }
        let at = self.stamp();
        self.ctl(at, json!({"ev": "ws_loop_stopped"}));
        if let Ok(mut g) = self.ctx.stats.ws.lock() {
            let mut s = self.core.summary();
            s.connected = false;
            *g = WsSnapshot {
                summary: s,
                counters: self.core.counters.clone(),
            };
        }
    }
}

/// Run the reader + state machine until `ctx.stop`. Returns the core for inspection.
pub fn ws_loop<K: Connector>(connector: K, core: Core, ctx: WsLoopCtx) -> Core {
    let mut l = WsLoop {
        connector,
        conn: None,
        core,
        ctx,
        last_summary: Instant::now() - Duration::from_secs(10),
        connected_at: None,
        probed: false,
    };
    l.run();
    l.core
}

// ---------------------------------------------------------------- writer

#[derive(Clone, Debug)]
pub struct WriterOpts {
    pub checkpoint_every: Duration,
    pub drop_report_every: Duration,
    pub buffer_cap: usize,
    pub retry: Duration,
}

fn put(w: &mut TapeWriter<SystemClock>, i: Item) {
    w.append_with(
        i.kind,
        &i.payload,
        Append {
            conn_gen: Some(i.conn_gen),
            stamp: Some((i.wall_ns, i.mono_ns)),
            market: i.market.as_deref(),
        },
    );
}

/// Owns the tape writer. Returns when every producer is gone and the queue is drained, after
/// sealing the segment. IO errors (ENOSPC etc.) never panic: the writer degrades, keeps
/// buffering up to `buffer_cap`, and retries every `retry`.
pub fn writer_loop(
    mut w: TapeWriter<SystemClock>,
    rx: Consumer,
    stats: Arc<SharedStats>,
    opts: WriterOpts,
) -> u64 {
    let mut last_cp = Instant::now();
    let mut last_drop_report = Instant::now();
    let mut next_retry = Instant::now();
    let mut err_since: Option<Instant> = None;
    let mut last_err_text = String::new();
    let mut closed_input = false;
    let mut day_bytes_base: u64 = 0;
    let mut day = crate::timeutil::utc_day(w.clock_now().0);
    while !closed_input {
        if w.buffered_bytes() < opts.buffer_cap {
            match rx.recv_timeout(Duration::from_millis(10)) {
                Recv::Item(i) => {
                    put(&mut w, i);
                    for _ in 0..8192 {
                        if w.buffered_bytes() >= opts.buffer_cap {
                            break;
                        }
                        match rx.try_recv() {
                            Recv::Item(i) => put(&mut w, i),
                            Recv::Timeout => break,
                            Recv::Closed => {
                                closed_input = true;
                                break;
                            }
                        }
                    }
                }
                Recv::Timeout => {}
                Recv::Closed => closed_input = true,
            }
        } else {
            thread::sleep(Duration::from_millis(10));
        }
        let pending = rx.shared.drops_pending.load(Ordering::Relaxed);
        if pending > 0 && (closed_input || last_drop_report.elapsed() >= opts.drop_report_every) {
            let n = rx.shared.drops_pending.swap(0, Ordering::Relaxed);
            last_drop_report = Instant::now();
            let body = json!({
                "ev": "DROPPED_BACKPRESSURE",
                "dropped": n,
                "dropped_total": rx.shared.drops_total.load(Ordering::Relaxed),
                "dropped_bytes_total": rx.shared.drops_bytes.load(Ordering::Relaxed),
                "queue_depth": rx.shared.depth.load(Ordering::Relaxed),
            });
            w.append(KIND_QUALITY, body.to_string().as_bytes());
        }
        if last_cp.elapsed() >= opts.checkpoint_every {
            last_cp = Instant::now();
            let mut extra = Map::new();
            extra.insert(
                "queue_depth".into(),
                json!(rx.shared.depth.load(Ordering::Relaxed)),
            );
            extra.insert(
                "drops_total".into(),
                json!(rx.shared.drops_total.load(Ordering::Relaxed)),
            );
            extra.insert(
                "frames_received".into(),
                json!(stats.frames_received.load(Ordering::Relaxed)),
            );
            extra.insert("buffered_bytes".into(), json!(w.buffered_bytes()));
            extra.insert(
                "degraded".into(),
                json!(stats.degraded.load(Ordering::Relaxed)),
            );
            extra.insert(
                "power".into(),
                stats
                    .power
                    .lock()
                    .ok()
                    .and_then(|g| g.clone())
                    .map(|p| json!({"source": p.source, "percent": p.percent}))
                    .unwrap_or(Value::Null),
            );
            w.checkpoint(extra);
        }
        if Instant::now() >= next_retry {
            match w.tick(false) {
                Ok(()) => {
                    if let Some(since) = err_since.take() {
                        stats.degraded.store(false, Ordering::Relaxed);
                        if let Ok(mut g) = stats.writer_error.lock() {
                            g.clear();
                        }
                        eprintln!(
                            "momento-tape: tape writer recovered after {:?}",
                            since.elapsed()
                        );
                        let (wall, _) = w.clock_now();
                        let body = json!({"ev": "writer_recovered", "degraded_ms": since.elapsed().as_millis() as u64,
                                          "wall_ns": wall});
                        w.append(KIND_WS_CTL, body.to_string().as_bytes());
                    }
                }
                Err(e) => {
                    let text = e.to_string();
                    if err_since.is_none() {
                        err_since = Some(Instant::now());
                        if e.is_no_space() {
                            let body = json!({"ev": "ENOSPC", "error": text});
                            w.append(KIND_QUALITY, body.to_string().as_bytes());
                        }
                    }
                    if text != last_err_text {
                        eprintln!("momento-tape: tape writer error (degraded, retrying): {text}");
                        last_err_text = text.clone();
                    }
                    stats.degraded.store(true, Ordering::Relaxed);
                    if let Ok(mut g) = stats.writer_error.lock() {
                        *g = text;
                    }
                    next_retry = Instant::now() + opts.retry;
                }
            }
        }
        stats
            .records_total
            .store(w.records_total, Ordering::Relaxed);
        stats.segment_seq.store(w.segment_seq(), Ordering::Relaxed);
        stats
            .writer_buffered
            .store(w.buffered_bytes(), Ordering::Relaxed);
        let today = crate::timeutil::utc_day(w.clock_now().0);
        if today != day {
            day = today;
            day_bytes_base = w.bytes_written_total;
        }
        stats.bytes_today.store(
            w.bytes_written_total.saturating_sub(day_bytes_base),
            Ordering::Relaxed,
        );
    }
    // Final flush + seal. If the disk is still failing, leave `.mkt.open` for next-start recovery.
    for attempt in 0..20 {
        match w.close() {
            Ok(()) => break,
            Err(e) => {
                eprintln!(
                    "momento-tape: sealing failed (attempt {}): {e}",
                    attempt + 1
                );
                thread::sleep(Duration::from_millis(500));
            }
        }
    }
    stats
        .records_total
        .store(w.records_total, Ordering::Relaxed);
    w.records_total
}

// ---------------------------------------------------------------- registry + health threads

fn sleep_interruptible(d: Duration, stop: &AtomicBool) {
    let end = Instant::now() + d;
    while Instant::now() < end && !stop.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(50).min(end.saturating_duration_since(Instant::now())));
    }
}

pub fn registry_loop(
    root: PathBuf,
    poll: Duration,
    queue: Producer,
    desired_tx: Sender<Desired>,
    stop: Arc<AtomicBool>,
    clock: SystemClock,
    start_conn_gen: u32,
) {
    let mut watcher = RegistryWatcher::new(&root);
    let mut last_sent: Option<Desired> = None;
    while !stop.load(Ordering::Relaxed) {
        let (wall, mono) = clock.stamp();
        let r = watcher.poll(wall.div_euclid(1_000_000_000));
        let item = |kind: u8, v: Value| Item {
            kind,
            conn_gen: start_conn_gen,
            wall_ns: wall,
            mono_ns: mono,
            payload: v.to_string().into_bytes(),
            market: None,
        };
        for u in r.unreadable {
            queue.push_control(item(KIND_QUALITY, u));
        }
        if let Some(rec) = r.record {
            queue.push_control(item(KIND_REGISTRY, rec));
        }
        if last_sent.as_ref() != Some(&r.desired)
            && !(last_sent.is_none() && r.desired.games.is_empty())
        {
            last_sent = Some(r.desired.clone());
            if desired_tx.send(r.desired).is_err() {
                return;
            }
        }
        sleep_interruptible(poll, &stop);
    }
}

/// Parameters of [`health_loop`].
pub struct HealthParams {
    pub root: PathBuf,
    pub interval: Duration,
    pub disk_low: u64,
    pub clock: SystemClock,
    pub start_conn_gen: u32,
}

pub fn health_loop(
    p: HealthParams,
    stats: Arc<SharedStats>,
    queue: Producer,
    stop: Arc<AtomicBool>,
) {
    let HealthParams {
        root,
        interval,
        disk_low,
        clock,
        start_conn_gen,
    } = p;
    let mut last_power: Option<Instant> = None;
    let mut last_disk: Option<Instant> = None;
    let mut last_low_warn: Option<Instant> = None;
    let mut write_err = String::new();
    loop {
        let stopping = stop.load(Ordering::Relaxed);
        if last_power.is_none_or(|t| t.elapsed() >= Duration::from_secs(60)) {
            last_power = Some(Instant::now());
            if let Ok(mut g) = stats.power.lock() {
                *g = read_power();
            }
        }
        if last_disk.is_none_or(|t| t.elapsed() >= Duration::from_secs(30)) {
            last_disk = Some(Instant::now());
            if let Some(free) = disk_free_bytes(&root) {
                stats.disk_free_bytes.store(free, Ordering::Relaxed);
                if free < disk_low
                    && last_low_warn.is_none_or(|t| t.elapsed() >= Duration::from_secs(600))
                {
                    last_low_warn = Some(Instant::now());
                    let (wall, mono) = clock.stamp();
                    queue.push_control(Item {
                        kind: KIND_QUALITY,
                        conn_gen: start_conn_gen,
                        wall_ns: wall,
                        mono_ns: mono,
                        payload: json!({"ev": "DISK_LOW", "free_bytes": free, "threshold_bytes": disk_low})
                            .to_string()
                            .into_bytes(),
                        market: None,
                    });
                }
            }
        }
        let (wall, _) = clock.stamp();
        if let Err(e) = write_health_atomic(&root, &stats.health_json(wall)) {
            let t = e.to_string();
            if t != write_err {
                eprintln!("momento-tape: health write failed: {t}");
                write_err = t;
            }
        }
        if stopping {
            return;
        }
        sleep_interruptible(interval, &stop);
    }
}

// ---------------------------------------------------------------- orchestration

fn spawn_caffeinate(queue: &Producer, clock: &SystemClock, conn_gen: u32) -> Option<Child> {
    let pid = std::process::id();
    let result = Command::new("/usr/bin/caffeinate")
        .args(["-is", "-w", &pid.to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn();
    let (wall, mono) = clock.stamp();
    let (body, child) = match result {
        Ok(c) => (
            json!({"ev": "caffeinate", "spawned": true, "child_pid": c.id(), "watching_pid": pid, "args": "-is -w"}),
            Some(c),
        ),
        Err(e) => (
            json!({"ev": "caffeinate", "spawned": false, "error": e.to_string()}),
            None,
        ),
    };
    queue.push_control(Item {
        kind: KIND_WS_CTL,
        conn_gen,
        wall_ns: wall,
        mono_ns: mono,
        payload: body.to_string().into_bytes(),
        market: None,
    });
    child
}

async fn wait_any(a: &mut tokio::signal::unix::Signal, b: &mut tokio::signal::unix::Signal) {
    std::future::poll_fn(|cx| {
        let x = a.poll_recv(cx).is_ready();
        let y = b.poll_recv(cx).is_ready();
        if x || y {
            std::task::Poll::Ready(())
        } else {
            std::task::Poll::Pending
        }
    })
    .await
}

/// SIGTERM/SIGINT -> `stop` (safe: tokio's signal driver owns the unsafe part). A second signal
/// while shutting down exits immediately.
fn spawn_signal_thread(stop: Arc<AtomicBool>) {
    let spawned = thread::Builder::new()
        .name("signals".into())
        .spawn(move || {
            use tokio::signal::unix::{SignalKind, signal};
            let rt = match tokio::runtime::Builder::new_current_thread()
                .enable_io()
                .build()
            {
                Ok(rt) => rt,
                Err(e) => {
                    eprintln!("momento-tape: signal runtime unavailable: {e}");
                    return;
                }
            };
            rt.block_on(async {
                let (Ok(mut term), Ok(mut int)) = (
                    signal(SignalKind::terminate()),
                    signal(SignalKind::interrupt()),
                ) else {
                    eprintln!("momento-tape: could not register signal handlers");
                    return;
                };
                wait_any(&mut term, &mut int).await;
                stop.store(true, Ordering::Relaxed);
                eprintln!(
                    "momento-tape: signal received, sealing the tape (signal again to force exit)"
                );
                wait_any(&mut term, &mut int).await;
                eprintln!("momento-tape: second signal, exiting immediately");
                std::process::exit(130);
            });
        });
    if let Err(e) = spawned {
        eprintln!("momento-tape: could not start the signal thread: {e}");
    }
}

/// Run the collector until `stop` is set or the STOP file appears. Blocks.
pub fn run(cfg: RunConfig, stop: Arc<AtomicBool>) -> Result<RunReport, RunError> {
    validate_target(&cfg.ws_url, &cfg.auth).map_err(RunError::Config)?;
    let cred_env = match &cfg.auth {
        Auth::Kalshi { secret_path } => {
            Some((momento_kalshi::KalshiEnvironment::Production, secret_path))
        }
        Auth::KalshiDemo { secret_path } => {
            Some((momento_kalshi::KalshiEnvironment::Demo, secret_path))
        }
        Auth::None => None,
    };
    if let Some((env, secret_path)) = cred_env {
        // Fail fast on unreadable credentials (the error text is redacted by the library).
        momento_kalshi::credentials_from_secret_file(env, secret_path)
            .map_err(|e| RunError::Config(momento_kalshi::redact_secrets(&e.to_string())))?;
    }
    fs::create_dir_all(cfg.root.join("health")).map_err(|e| RunError::Io(e.to_string()))?;
    let clock = SystemClock::new();
    let writer = TapeWriter::open(&cfg.root, STREAM_KALSHI, cfg.writer.clone(), clock).map_err(
        |e| match e {
            TapeError::Locked(s) => RunError::Locked(s),
            other => RunError::Io(other.to_string()),
        },
    )?;
    let start_gen = writer.conn_gen();
    let incarnation = hex(&writer.incarnation_id());
    let (producer, consumer) = queue(cfg.queue_capacity, cfg.queue_bytes);
    let stats = Arc::new(SharedStats::new(
        incarnation.clone(),
        clock.stamp().0,
        cfg.core.recovery_start.as_str(),
        cfg.core.mode.as_str(),
        producer.shared.clone(),
    ));
    let inner_stop = Arc::new(AtomicBool::new(false));
    if cfg.handle_signals {
        spawn_signal_thread(stop.clone());
    }
    let (desired_tx, desired_rx) = channel::<Desired>();

    let (wall, mono) = clock.stamp();
    producer.push_control(Item {
        kind: KIND_WS_CTL,
        conn_gen: start_gen,
        wall_ns: wall,
        mono_ns: mono,
        payload: json!({
            "ev": "collector_start", "version": env!("CARGO_PKG_VERSION"), "incarnation_id": incarnation,
            "ws_url": cfg.ws_url, "auth": !matches!(cfg.auth, Auth::None),
            "environment": match cfg.auth { Auth::Kalshi { .. } => "production", Auth::KalshiDemo { .. } => "demo", Auth::None => "mock" },
            "recovery_start": cfg.core.recovery_start.as_str(), "subscription_mode": cfg.core.mode.as_str(),
        })
        .to_string()
        .into_bytes(),
        market: None,
    });
    let mut caffeinate = if cfg.caffeinate && cfg!(target_os = "macos") {
        spawn_caffeinate(&producer, &clock, start_gen)
    } else {
        None
    };

    let opts = WriterOpts {
        checkpoint_every: cfg.checkpoint_every,
        drop_report_every: cfg.drop_report_every,
        buffer_cap: cfg.writer_buffer_cap,
        retry: Duration::from_secs(5),
    };
    let writer_stats = stats.clone();
    let writer_handle: JoinHandle<u64> = thread::Builder::new()
        .name("tape-writer".into())
        .spawn(move || writer_loop(writer, consumer, writer_stats, opts))
        .map_err(|e| RunError::Io(e.to_string()))?;

    let registry_handle = {
        let (root, q, stop2) = (cfg.root.clone(), producer.clone(), inner_stop.clone());
        let poll = cfg.registry_poll;
        thread::Builder::new()
            .name("registry".into())
            .spawn(move || registry_loop(root, poll, q, desired_tx, stop2, clock, start_gen))
            .map_err(|e| RunError::Io(e.to_string()))?
    };
    let health_handle = {
        let (st, q, stop2) = (stats.clone(), producer.clone(), inner_stop.clone());
        let params = HealthParams {
            root: cfg.root.clone(),
            interval: cfg.health_interval,
            disk_low: cfg.disk_low_bytes,
            clock,
            start_conn_gen: start_gen,
        };
        thread::Builder::new()
            .name("health".into())
            .spawn(move || health_loop(params, st, q, stop2))
            .map_err(|e| RunError::Io(e.to_string()))?
    };
    let ws_handle: JoinHandle<Core> = {
        let connector = RealConnector {
            url: cfg.ws_url.clone(),
            auth: cfg.auth.clone(),
            timeouts: cfg.timeouts.clone(),
        };
        let core = Core::new(cfg.core.clone(), start_gen);
        let ctx = WsLoopCtx {
            queue: producer.clone(),
            stats: stats.clone(),
            stop: inner_stop.clone(),
            desired_rx,
            clock,
            probe_snapshot_after: cfg.probe_snapshot_after,
        };
        thread::Builder::new()
            .name("ws".into())
            .spawn(move || ws_loop(connector, core, ctx))
            .map_err(|e| RunError::Io(e.to_string()))?
    };

    // Main thread: wait for a stop request.
    let stop_file = cfg.stop_file.clone();
    loop {
        if stop.load(Ordering::Relaxed) || stop_file.as_ref().is_some_and(|p| p.exists()) {
            break;
        }
        if ws_handle.is_finished() || writer_handle.is_finished() {
            break;
        }
        thread::sleep(Duration::from_millis(100));
    }
    inner_stop.store(true, Ordering::Relaxed);
    let core = ws_handle.join().ok();
    let _ = registry_handle.join();
    let _ = health_handle.join();
    let max_depth = producer.shared.max_depth.load(Ordering::Relaxed);
    let drops = producer.shared.drops_total.load(Ordering::Relaxed);
    drop(producer);
    let records = writer_handle.join().unwrap_or(0);
    if let Some(c) = caffeinate.as_mut() {
        let _ = c.kill();
        let _ = c.wait();
    }
    if let Some(p) = &stop_file {
        let _ = fs::remove_file(p);
    }
    Ok(RunReport {
        frames_received: stats.frames_received.load(Ordering::Relaxed),
        drops_total: drops,
        max_queue_depth: max_depth,
        records_total: records,
        conn_gen: core.map(|c| c.conn_gen()).unwrap_or(0),
    })
}

/// Shared handle type used by tests that run the collector on a thread.
pub type SharedStop = Arc<AtomicBool>;
