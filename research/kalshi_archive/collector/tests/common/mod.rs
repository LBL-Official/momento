//! Shared helpers for integration tests: a local scripted WebSocket server on 127.0.0.1 and
//! scratch directories under `target/`. No test here ever talks to anything but loopback.
#![allow(dead_code)]

use std::fs;
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tungstenite::{Message, WebSocket};

static N: AtomicU64 = AtomicU64::new(0);

pub fn scratch(tag: &str) -> PathBuf {
    let d = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join("test-tmp")
        .join(format!(
            "it-{tag}-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
    let _ = fs::remove_dir_all(&d);
    fs::create_dir_all(&d).unwrap();
    d
}

pub fn wait_until(what: &str, timeout: Duration, mut f: impl FnMut() -> bool) {
    let end = Instant::now() + timeout;
    while Instant::now() < end {
        if f() {
            return;
        }
        thread::sleep(Duration::from_millis(25));
    }
    panic!("timed out waiting for: {what}");
}

#[derive(Clone, Debug)]
pub enum S {
    /// Send a text frame (recorded in `sent`).
    Send(String),
    SleepMs(u64),
    /// Block until the client has sent a text containing this substring on THIS connection.
    WaitCmd(&'static str),
    /// Orderly WebSocket close.
    Close,
    /// Drop the TCP connection without a close frame.
    Drop,
    /// Keep the connection open until the client goes away or the server is stopped.
    Hold,
    /// Mark progress (tests wait for `MockServer::marks`).
    Mark,
}

pub struct MockServer {
    pub port: u16,
    /// `(connection index starting at 1, text)` the server sent.
    pub sent: Arc<Mutex<Vec<(usize, String)>>>,
    /// `(connection index, text)` the client sent.
    pub received: Arc<Mutex<Vec<(usize, String)>>>,
    pub marks: Arc<AtomicUsize>,
    pub accepted: Arc<AtomicUsize>,
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

impl MockServer {
    pub fn url(&self) -> String {
        format!("ws://127.0.0.1:{}/trade-api/ws/v2", self.port)
    }

    pub fn spawn(scripts: Vec<Vec<S>>) -> MockServer {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let port = listener.local_addr().unwrap().port();
        let sent = Arc::new(Mutex::new(Vec::new()));
        let received = Arc::new(Mutex::new(Vec::new()));
        let marks = Arc::new(AtomicUsize::new(0));
        let accepted = Arc::new(AtomicUsize::new(0));
        let stop = Arc::new(AtomicBool::new(false));
        let (s2, r2, m2, a2, st2) = (
            sent.clone(),
            received.clone(),
            marks.clone(),
            accepted.clone(),
            stop.clone(),
        );
        let handle = thread::spawn(move || {
            for (idx, script) in scripts.into_iter().enumerate() {
                let conn_no = idx + 1;
                let stream = loop {
                    if st2.load(Ordering::Relaxed) {
                        return;
                    }
                    match listener.accept() {
                        Ok((s, _)) => break s,
                        Err(_) => thread::sleep(Duration::from_millis(5)),
                    }
                };
                a2.fetch_add(1, Ordering::Relaxed);
                run_session(stream, conn_no, script, &s2, &r2, &m2, &st2);
            }
            // keep the listener alive (refuse nothing) until stopped so late connects do not error
            while !st2.load(Ordering::Relaxed) {
                thread::sleep(Duration::from_millis(20));
            }
        });
        MockServer {
            port,
            sent,
            received,
            marks,
            accepted,
            stop,
            handle: Some(handle),
        }
    }

    pub fn shutdown(mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}

impl Drop for MockServer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

fn poll_client(
    ws: &mut WebSocket<TcpStream>,
    conn_no: usize,
    received: &Mutex<Vec<(usize, String)>>,
) -> bool {
    match ws.read() {
        Ok(Message::Text(t)) => {
            received.lock().unwrap().push((conn_no, t.to_string()));
            true
        }
        Ok(Message::Close(_)) => false,
        Ok(_) => true,
        Err(tungstenite::Error::Io(e))
            if matches!(
                e.kind(),
                std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
            ) =>
        {
            true
        }
        Err(_) => false,
    }
}

fn run_session(
    stream: TcpStream,
    conn_no: usize,
    script: Vec<S>,
    sent: &Mutex<Vec<(usize, String)>>,
    received: &Mutex<Vec<(usize, String)>>,
    marks: &AtomicUsize,
    stop: &AtomicBool,
) {
    stream.set_nonblocking(false).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_millis(500)))
        .unwrap();
    let Ok(mut ws) = tungstenite::accept(stream) else {
        return;
    };
    let _ = ws
        .get_mut()
        .set_read_timeout(Some(Duration::from_millis(15)));
    for step in script {
        match step {
            S::Send(t) => {
                sent.lock().unwrap().push((conn_no, t.clone()));
                if ws.send(Message::Text(t.into())).is_err() {
                    return;
                }
            }
            S::SleepMs(ms) => {
                let end = Instant::now() + Duration::from_millis(ms);
                while Instant::now() < end {
                    if !poll_client(&mut ws, conn_no, received) {
                        return;
                    }
                }
            }
            S::WaitCmd(needle) => {
                let end = Instant::now() + Duration::from_secs(15);
                loop {
                    if received
                        .lock()
                        .unwrap()
                        .iter()
                        .any(|(c, t)| *c == conn_no && t.contains(needle))
                    {
                        break;
                    }
                    if Instant::now() > end
                        || stop.load(Ordering::Relaxed)
                        || !poll_client(&mut ws, conn_no, received)
                    {
                        return;
                    }
                }
            }
            S::Close => {
                let _ = ws.close(None);
                let _ = ws.flush();
                return;
            }
            S::Drop => return,
            S::Mark => {
                marks.fetch_add(1, Ordering::Relaxed);
            }
            S::Hold => {
                while !stop.load(Ordering::Relaxed) {
                    if !poll_client(&mut ws, conn_no, received) {
                        return;
                    }
                }
                return;
            }
        }
    }
}

// ------------------------------------------------------------------ frame builders

pub const MIA: &str = "KXNBAGAME-26OCT06MIATOR-MIA";
pub const TOR: &str = "KXNBAGAME-26OCT06MIATOR-TOR";

pub fn subscribed(id: u64, channel: &str, sid: u64) -> S {
    S::Send(
        json!({"id": id, "type": "subscribed", "msg": {"channel": channel, "sid": sid}})
            .to_string(),
    )
}

pub fn snapshot(sid: u64, seq: u64, t: &str) -> S {
    S::Send(
        json!({"type": "orderbook_snapshot", "sid": sid, "seq": seq, "msg": {
            "market_ticker": t, "market_id": "m", "yes_dollars_fp": [["0.6000", "10.00"], ["0.5900", "5.00"]],
            "no_dollars_fp": [["0.3900", "7.00"]]}})
        .to_string(),
    )
}

pub fn delta(sid: u64, seq: u64, t: &str, price: &str, d: &str, side: &str) -> S {
    S::Send(
        json!({"type": "orderbook_delta", "sid": sid, "seq": seq, "msg": {
            "market_ticker": t, "price_dollars": price, "delta_fp": d, "side": side}})
        .to_string(),
    )
}

/// The four acks of a fresh connection (ids are assigned by the core in channel order).
pub fn acks(ob_sid: u64) -> Vec<S> {
    vec![
        subscribed(1, "orderbook_delta", ob_sid),
        subscribed(2, "trade", ob_sid + 1),
        subscribed(3, "ticker", ob_sid + 2),
        subscribed(4, "market_lifecycle_v2", ob_sid + 3),
    ]
}

/// A registry file whose single game is subscribable right now.
pub fn write_registry(root: &std::path::Path, tickers: &[&str]) {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64;
    let fmt = |s: i64| momento_tape::timeutil::format_rfc3339(s);
    let day = &fmt(now)[..10];
    let v: Value = json!({
        "registry_version": 1, "generation": 1, "schedule_date": day,
        "games": [{
            "game_key": "KXNBAGAME-26OCT06MIATOR", "tickers": tickers,
            "subscribe_from_utc": fmt(now - 3600), "subscribe_until_utc": fmt(now + 3600), "state": "live",
        }],
    });
    let dir = root.join("registry").join("games");
    fs::create_dir_all(&dir).unwrap();
    fs::write(dir.join(format!("{day}.json")), v.to_string()).unwrap();
}
