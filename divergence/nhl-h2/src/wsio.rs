//! Socket thread for the Kalshi market-data WebSocket (observation only). Reconnects with backoff, re-subscribes, resyncs on sequence gaps.
//! Credentials: DEMO uses the demo key (verification); PROD observation uses a dedicated key at ~/.kalshi/ws-observe.{pem,id} that the owner provides
//! (a read-only key is strongly advised: this process signs the WebSocket handshake with it and sends NO order commands; the ws module has none).
use crate::ws::{subscribe_cmd, update_cmd, Feed, WsEvent};
use base64::Engine;
use ed25519_dalek::{pkcs8::DecodePrivateKey, Signer, SigningKey};
use rsa::pkcs1::DecodeRsaPrivateKey;
use rsa::signature::{RandomizedSigner, SignatureEncoding};
use std::path::Path;
use std::sync::mpsc::{Receiver, Sender, TryRecvError};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tungstenite::client::IntoClientRequest;
use tungstenite::stream::MaybeTlsStream;
use tungstenite::{connect, Message};

pub const WS_DEMO: &str = "wss://demo-api.kalshi.co/trade-api/ws/v2";
pub const WS_PROD: &str = "wss://external-api-ws.kalshi.com/trade-api/ws/v2";
const SIGN_PATH: &str = "/trade-api/ws/v2";

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Env { Demo, Prod }

enum Key { Ed(SigningKey), Rsa(Box<rsa::pss::SigningKey<sha2::Sha256>>) }
pub struct Creds { pub id: String, key: Key, pub env: Env }

impl Creds {
    /// handshake signature over `timestamp + "GET" + path` (Ed25519, or RSA-PSS/SHA-256 with salt = digest length, as Kalshi requires)
    fn sign(&self, msg: &[u8]) -> String {
        let bytes = match &self.key { Key::Ed(k) => k.sign(msg).to_bytes().to_vec(), Key::Rsa(k) => k.sign_with_rng(&mut rand::thread_rng(), msg).to_vec() };
        base64::engine::general_purpose::STANDARD.encode(bytes)
    }
}

fn parse_key(pem: &str) -> Result<Key, String> {
    if pem.contains("BEGIN RSA PRIVATE KEY") {
        let k = rsa::RsaPrivateKey::from_pkcs1_pem(pem).map_err(|e| format!("rsa pkcs1: {e}"))?;
        Ok(Key::Rsa(Box::new(rsa::pss::SigningKey::<sha2::Sha256>::new(k))))
    } else {
        SigningKey::from_pkcs8_pem(pem).map(Key::Ed).map_err(|e| format!("key (Ed25519 PKCS8 or RSA PKCS1 expected): {e}"))
    }
}

/// `NHL_WS_SECRET=/path/to/secret.json` ({"api_key_id", "private_key_pem"}, the same format the archive collector uses) overrides the default key files.
pub fn load_creds(home: &Path, env: Env) -> Result<Creds, String> {
    if let Ok(p) = std::env::var("NHL_WS_SECRET") {
        let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&p).map_err(|e| format!("{p}: {e}"))?).map_err(|e| e.to_string())?;
        let declared = v["environment"].as_str().unwrap_or("");
        if (env == Env::Prod) != (declared == "production") { return Err(format!("secret file environment '{declared}' does not match the requested WebSocket environment")); }
        let id = v["api_key_id"].as_str().ok_or("no api_key_id")?.to_string();
        return Ok(Creds { id, key: parse_key(v["private_key_pem"].as_str().ok_or("no private_key_pem")?)?, env });
    }
    let stem = if env == Env::Demo { "demo-nhl" } else { "ws-observe" };
    let pem = std::fs::read_to_string(home.join(format!(".kalshi/{stem}.pem"))).map_err(|e| format!("{stem}.pem: {e}"))?;
    let id = std::fs::read_to_string(home.join(format!(".kalshi/{stem}.id"))).map_err(|e| format!("{stem}.id: {e}"))?.trim().to_string();
    Ok(Creds { id, key: parse_key(&pem)?, env })
}

fn now() -> f64 { SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64() }

/// What the socket thread hands to the engine. `recv` is the local wall clock at receipt; `mono` the local monotonic clock.
#[derive(Debug)]
pub enum Out { Ws { ev: WsEvent, recv: f64, mono: Instant }, Conn(String) }

fn set_timeout(ws: &mut tungstenite::WebSocket<MaybeTlsStream<std::net::TcpStream>>, d: Duration) {
    match ws.get_mut() {
        MaybeTlsStream::Plain(s) => { let _ = s.set_read_timeout(Some(d)); }
        MaybeTlsStream::Rustls(s) => { let _ = s.get_mut().set_read_timeout(Some(d)); }
        _ => {}
    }
}

pub fn spawn(c: Creds, tickers_rx: Receiver<Vec<String>>, tx: Sender<Out>) {
    std::thread::spawn(move || {
        let url = if c.env == Env::Demo { WS_DEMO } else { WS_PROD };
        let mut desired: Vec<String> = vec![];
        let mut backoff = 1.0f64;
        loop {
            while let Ok(t) = tickers_rx.try_recv() { desired = t; }
            if desired.is_empty() { std::thread::sleep(Duration::from_millis(500)); continue; }
            let ts = format!("{}", (now() * 1000.0) as u64);
            let sig = c.sign(format!("{ts}GET{SIGN_PATH}").as_bytes());
            let mut req = match url.into_client_request() { Ok(r) => r, Err(e) => { let _ = tx.send(Out::Conn(format!("request: {e}"))); return } };
            let h = req.headers_mut();
            h.insert("KALSHI-ACCESS-KEY", c.id.parse().unwrap());
            h.insert("KALSHI-ACCESS-TIMESTAMP", ts.parse().unwrap());
            h.insert("KALSHI-ACCESS-SIGNATURE", sig.parse().unwrap());
            let mut ws = match connect(req) {
                Ok((ws, _)) => ws,
                Err(e) => { let _ = tx.send(Out::Conn(format!("connect failed: {e}"))); std::thread::sleep(Duration::from_secs_f64(backoff)); backoff = (backoff * 2.0).min(30.0); continue; }
            };
            backoff = 1.0;
            set_timeout(&mut ws, Duration::from_millis(400));
            let _ = tx.send(Out::Conn("connected".into()));
            let mut feed = Feed::default();
            let mut id = 1u64;
            let mut have: Vec<String> = desired.clone();
            let _ = ws.send(Message::text(subscribe_cmd(id, "orderbook_delta", &have))); id += 1;
            let _ = ws.send(Message::text(subscribe_cmd(id, "trade", &have))); id += 1;
            let mut last_frame = Instant::now();
            'conn: loop {
                match tickers_rx.try_recv() {
                    Ok(t) => {
                        let add: Vec<String> = t.iter().filter(|x| !have.contains(x)).cloned().collect();
                        desired = t;
                        if !add.is_empty() {
                            for ch in ["orderbook_delta", "trade"] {
                                if let Some(sid) = feed.sid(ch) { let _ = ws.send(Message::text(update_cmd(id, sid, "add_markets", &add))); id += 1; }
                            }
                            have.extend(add);
                        }
                    }
                    Err(TryRecvError::Disconnected) => return,
                    Err(TryRecvError::Empty) => {}
                }
                match ws.read() {
                    Ok(Message::Text(s)) => {
                        last_frame = Instant::now();
                        let (recv, mono) = (now(), Instant::now());
                        for ev in feed.frame(&s) {
                            match &ev {
                                WsEvent::Gap { sid, .. } => { let _ = ws.send(Message::text(update_cmd(id, *sid, "get_snapshot", &have))); id += 1; }
                                WsEvent::Corrupt { ticker, .. } => { if let Some(sid) = feed.sid("orderbook_delta") { let _ = ws.send(Message::text(update_cmd(id, sid, "get_snapshot", &[ticker.clone()]))); id += 1; } }
                                _ => {}
                            }
                            if tx.send(Out::Ws { ev, recv, mono }).is_err() { return; }
                        }
                    }
                    Ok(Message::Ping(p)) => { last_frame = Instant::now(); let _ = ws.send(Message::Pong(p)); }
                    Ok(Message::Close(_)) => { let _ = tx.send(Out::Conn("closed by venue".into())); break 'conn; }
                    Ok(_) => { last_frame = Instant::now(); }
                    Err(tungstenite::Error::Io(e)) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
                    Err(e) => { let _ = tx.send(Out::Conn(format!("read error: {e}"))); break 'conn; }
                }
                if last_frame.elapsed() > Duration::from_secs(45) { let _ = tx.send(Out::Conn("silent 45 s: reconnecting".into())); break 'conn; }
            }
            let _ = tx.send(Out::Conn("disconnected".into()));   // engine marks every book stale
            std::thread::sleep(Duration::from_secs_f64(backoff));
        }
    });
}
