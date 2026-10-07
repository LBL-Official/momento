//! WebSocket client built on tungstenite, plus the `Connector` seam used by the run loop and
//! by scripted tests.
//!
//! Real connections: TCP connect timeout, stream timeouts set BEFORE the handshake, an overall
//! handshake deadline (TLS + HTTP upgrade), then a short read timeout so the loop can poll.
//! Production URLs are authenticated with the signed handshake headers of
//! `KalshiCredentials::sign("GET", "/trade-api/ws/v2")` from the momento-kalshi crate. `--no-auth` mode only
//! ever connects to loopback `ws://` URLs (mock servers).
//!
//! Every outgoing text frame passes `protocol::check_allowed` immediately before the send.

use std::collections::VecDeque;
use std::net::{TcpStream, ToSocketAddrs};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tungstenite::client::IntoClientRequest;
use tungstenite::http::{HeaderName, HeaderValue};
use tungstenite::stream::MaybeTlsStream;
use tungstenite::{HandshakeError, Message, WebSocket};

use crate::protocol::check_allowed;

#[derive(Debug, PartialEq, Eq, Clone)]
pub enum WsRead {
    /// Nothing within the poll interval.
    Idle,
    Text(String),
    Ping(usize),
    Pong(usize),
    Binary(usize),
}

pub trait WsConn {
    /// `Err` means the connection is gone (close frame, reset, protocol error).
    fn read(&mut self) -> Result<WsRead, String>;
    fn send_text(&mut self, text: &str) -> Result<(), String>;
    fn close(&mut self);
}

pub trait Connector {
    type Conn: WsConn;
    fn connect(&mut self) -> Result<Self::Conn, String>;
}

#[derive(Clone, Debug)]
pub struct Timeouts {
    pub tcp_connect: Duration,
    /// Overall TLS + HTTP-upgrade deadline.
    pub handshake: Duration,
    /// Read timeout of the polling loop.
    pub read_poll: Duration,
    pub write: Duration,
}

impl Default for Timeouts {
    fn default() -> Self {
        Self {
            tcp_connect: Duration::from_secs(10),
            handshake: Duration::from_secs(10),
            read_poll: Duration::from_millis(250),
            write: Duration::from_secs(10),
        }
    }
}

#[derive(Clone, Debug)]
pub enum Auth {
    /// Loopback mock servers only.
    None,
    /// Production Kalshi: credentials JSON (`{environment, api_key_id, private_key_pem}`).
    Kalshi { secret_path: PathBuf },
    /// Kalshi DEMO environment (explicit opt-in, `--demo`): demo credentials and a demo host only.
    /// Used to verify venue protocol behaviour without touching production limits.
    KalshiDemo { secret_path: PathBuf },
}

pub const KALSHI_WS_PRODUCTION: &str = "wss://external-api-ws.kalshi.com/trade-api/ws/v2";
pub const KALSHI_WS_DEMO: &str = momento_kalshi::WS_DEMO;

fn redact(s: &str) -> String {
    momento_kalshi::redact_secrets(s)
}

/// Refuse any URL/auth combination that could reach an unintended host.
pub fn validate_target(url: &str, auth: &Auth) -> Result<(), String> {
    let req = url
        .into_client_request()
        .map_err(|e| format!("bad ws url: {}", redact(&e.to_string())))?;
    let uri = req.uri();
    let scheme = uri.scheme_str().unwrap_or("");
    let host = uri
        .host()
        .unwrap_or("")
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_string();
    match auth {
        Auth::None => {
            let loopback = matches!(host.as_str(), "127.0.0.1" | "localhost" | "::1");
            if scheme != "ws" || !loopback {
                return Err(
                    "--no-auth is only allowed for ws:// URLs on 127.0.0.1/localhost/::1".into(),
                );
            }
            Ok(())
        }
        Auth::Kalshi { .. } => {
            if scheme != "wss" {
                return Err("authenticated connections require wss://".into());
            }
            momento_kalshi::refuse_if_demo(url).map_err(|e| e.to_string())?;
            Ok(())
        }
        Auth::KalshiDemo { .. } => {
            if scheme != "wss" {
                return Err("authenticated connections require wss://".into());
            }
            momento_kalshi::refuse_if_production(url).map_err(|e| e.to_string())?;
            Ok(())
        }
    }
}

/// Sign `GET /trade-api/ws/v2` and add the three handshake headers.
pub fn add_auth_headers(
    request: &mut tungstenite::handshake::client::Request,
    creds: &momento_kalshi::KalshiCredentials,
) -> Result<(), String> {
    let signed = creds
        .sign("GET", momento_kalshi::WS_SIGN_PATH)
        .map_err(|e| redact(&e.to_string()))?;
    let headers = request.headers_mut();
    for (name, value) in [
        ("KALSHI-ACCESS-KEY", signed.key_id.as_str()),
        ("KALSHI-ACCESS-TIMESTAMP", signed.timestamp_ms.as_str()),
        ("KALSHI-ACCESS-SIGNATURE", signed.signature.as_str()),
    ] {
        headers.insert(
            HeaderName::from_bytes(name.as_bytes()).map_err(|e| e.to_string())?,
            HeaderValue::from_str(value).map_err(|e| e.to_string())?,
        );
    }
    Ok(())
}

pub struct RealConnector {
    pub url: String,
    pub auth: Auth,
    pub timeouts: Timeouts,
}

pub struct RealConn {
    socket: WebSocket<MaybeTlsStream<TcpStream>>,
}

fn io_timeout(e: &std::io::Error) -> bool {
    matches!(
        e.kind(),
        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
    )
}

fn set_read_timeout(stream: &mut MaybeTlsStream<TcpStream>, d: Duration) -> Result<(), String> {
    let tcp = match stream {
        MaybeTlsStream::Plain(s) => s,
        MaybeTlsStream::Rustls(s) => s.get_mut(),
        _ => return Err("unexpected websocket stream type".into()),
    };
    tcp.set_read_timeout(Some(d)).map_err(|e| e.to_string())
}

impl Connector for RealConnector {
    type Conn = RealConn;

    fn connect(&mut self) -> Result<RealConn, String> {
        validate_target(&self.url, &self.auth)?;
        let mut request = self
            .url
            .as_str()
            .into_client_request()
            .map_err(|e| redact(&e.to_string()))?;
        let creds_of = match &self.auth {
            Auth::Kalshi { secret_path } => {
                Some((momento_kalshi::KalshiEnvironment::Production, secret_path))
            }
            Auth::KalshiDemo { secret_path } => {
                Some((momento_kalshi::KalshiEnvironment::Demo, secret_path))
            }
            Auth::None => None,
        };
        if let Some((env, secret_path)) = creds_of {
            let creds = momento_kalshi::credentials_from_secret_file(env, secret_path)
                .map_err(|e| redact(&e.to_string()))?;
            add_auth_headers(&mut request, &creds)?;
        }
        let uri = request.uri().clone();
        let host = uri
            .host()
            .ok_or("url has no host")?
            .trim_start_matches('[')
            .trim_end_matches(']')
            .to_string();
        let port = uri
            .port_u16()
            .unwrap_or(if uri.scheme_str() == Some("wss") {
                443
            } else {
                80
            });
        let t = &self.timeouts;
        let addrs: Vec<_> = (host.as_str(), port)
            .to_socket_addrs()
            .map_err(|e| format!("resolve {host}: {e}"))?
            .collect();
        let mut stream = None;
        let mut last_err = String::from("no addresses");
        for a in addrs {
            match TcpStream::connect_timeout(&a, t.tcp_connect) {
                Ok(s) => {
                    stream = Some(s);
                    break;
                }
                Err(e) => last_err = format!("tcp connect {a}: {e}"),
            }
        }
        let stream = stream.ok_or(last_err)?;
        let _ = stream.set_nodelay(true);
        // Timeouts BEFORE the handshake: a server that accepts and never answers cannot hang us.
        let quantum = t.read_poll.min(t.handshake).max(Duration::from_millis(10));
        stream
            .set_read_timeout(Some(quantum))
            .map_err(|e| e.to_string())?;
        stream
            .set_write_timeout(Some(t.write))
            .map_err(|e| e.to_string())?;
        let deadline = Instant::now() + t.handshake;
        let mut attempt = tungstenite::client_tls_with_config(request, stream, None, None);
        let mut socket = loop {
            match attempt {
                Ok((ws, _resp)) => break ws,
                Err(HandshakeError::Interrupted(mid)) => {
                    if Instant::now() >= deadline {
                        return Err(format!("handshake timeout after {:?}", t.handshake));
                    }
                    attempt = mid.handshake();
                }
                Err(HandshakeError::Failure(e)) => {
                    return Err(format!("handshake failed: {}", redact(&e.to_string())));
                }
            }
        };
        set_read_timeout(socket.get_mut(), t.read_poll)?;
        Ok(RealConn { socket })
    }
}

impl WsConn for RealConn {
    fn read(&mut self) -> Result<WsRead, String> {
        match self.socket.read() {
            Ok(Message::Text(t)) => Ok(WsRead::Text(t.as_str().to_string())),
            Ok(Message::Binary(b)) => Ok(WsRead::Binary(b.len())),
            Ok(Message::Ping(p)) => {
                // tungstenite queued the pong; push it out now.
                let _ = self.socket.flush();
                Ok(WsRead::Ping(p.len()))
            }
            Ok(Message::Pong(p)) => Ok(WsRead::Pong(p.len())),
            Ok(Message::Frame(_)) => Ok(WsRead::Idle),
            Ok(Message::Close(f)) => Err(match f {
                Some(f) => format!("close frame {} {}", u16::from(f.code), f.reason),
                None => "close frame".to_string(),
            }),
            Err(tungstenite::Error::Io(e)) if io_timeout(&e) => Ok(WsRead::Idle),
            Err(tungstenite::Error::ConnectionClosed | tungstenite::Error::AlreadyClosed) => {
                Err("connection closed".into())
            }
            Err(e) => Err(redact(&e.to_string())),
        }
    }

    fn send_text(&mut self, text: &str) -> Result<(), String> {
        check_allowed(text).map_err(|e| format!("refused by command allowlist: {e}"))?;
        self.socket
            .send(Message::Text(text.into()))
            .map_err(|e| redact(&e.to_string()))
    }

    fn close(&mut self) {
        let _ = self.socket.close(None);
        let _ = self.socket.flush();
    }
}

// ---------------------------------------------------------------- scripted fake

#[derive(Clone, Debug)]
pub enum Step {
    Text(String),
    Idle,
    Ping(usize),
    /// The connection dies with this error.
    Fail(String),
}

#[derive(Default)]
pub struct Sent {
    /// `(session index, text)` in send order.
    pub log: Vec<(usize, String)>,
}

pub struct FakeConn {
    script: VecDeque<Step>,
    session: usize,
    sent: Arc<Mutex<Sent>>,
}

pub struct FakeConnector {
    sessions: VecDeque<Result<Vec<Step>, String>>,
    started: usize,
    pub sent: Arc<Mutex<Sent>>,
}

impl FakeConnector {
    /// Each element scripts one connection attempt: `Ok(steps)` connects, `Err(e)` fails.
    pub fn new(sessions: Vec<Result<Vec<Step>, String>>) -> Self {
        Self {
            sessions: sessions.into(),
            started: 0,
            sent: Arc::new(Mutex::new(Sent::default())),
        }
    }
}

impl Connector for FakeConnector {
    type Conn = FakeConn;

    fn connect(&mut self) -> Result<FakeConn, String> {
        match self.sessions.pop_front() {
            Some(Ok(steps)) => {
                self.started += 1;
                Ok(FakeConn {
                    script: steps.into(),
                    session: self.started,
                    sent: self.sent.clone(),
                })
            }
            Some(Err(e)) => Err(e),
            None => Err("no more scripted sessions".into()),
        }
    }
}

impl WsConn for FakeConn {
    fn read(&mut self) -> Result<WsRead, String> {
        match self.script.pop_front() {
            Some(Step::Text(t)) => Ok(WsRead::Text(t)),
            Some(Step::Ping(n)) => Ok(WsRead::Ping(n)),
            Some(Step::Fail(e)) => Err(e),
            Some(Step::Idle) | None => {
                std::thread::sleep(Duration::from_millis(2));
                Ok(WsRead::Idle)
            }
        }
    }

    fn send_text(&mut self, text: &str) -> Result<(), String> {
        check_allowed(text).map_err(|e| format!("refused by command allowlist: {e}"))?;
        if let Ok(mut s) = self.sent.lock() {
            s.log.push((self.session, text.to_string()));
        }
        Ok(())
    }

    fn close(&mut self) {}
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn target_validation_keeps_unauthenticated_mode_on_loopback() {
        let none = Auth::None;
        assert!(validate_target("ws://127.0.0.1:9999/trade-api/ws/v2", &none).is_ok());
        assert!(validate_target("ws://localhost:1/x", &none).is_ok());
        assert!(validate_target("ws://[::1]:1/x", &none).is_ok());
        assert!(validate_target(KALSHI_WS_PRODUCTION, &none).is_err());
        assert!(validate_target("ws://example.com/x", &none).is_err());
        assert!(validate_target("wss://127.0.0.1:1/x", &none).is_err());
        let k = Auth::Kalshi {
            secret_path: PathBuf::from("/nonexistent"),
        };
        assert!(validate_target(KALSHI_WS_PRODUCTION, &k).is_ok());
        assert!(
            validate_target("wss://external-api-ws.demo.kalshi.co/trade-api/ws/v2", &k).is_err()
        );
        assert!(validate_target("ws://127.0.0.1:1/x", &k).is_err());
        assert!(validate_target("wss://evil.example.com/x", &k).is_err());
    }

    #[test]
    fn fake_connector_scripts_and_enforces_the_allowlist() {
        let mut c = FakeConnector::new(vec![
            Ok(vec![Step::Text("a".into()), Step::Fail("boom".into())]),
            Err("down".into()),
        ]);
        let mut conn = c.connect().unwrap();
        assert_eq!(conn.read().unwrap(), WsRead::Text("a".into()));
        assert_eq!(conn.read().unwrap_err(), "boom");
        assert!(
            conn.send_text(r#"{"id":1,"cmd":"subscribe","params":{"channels":["trade"]}}"#)
                .is_ok()
        );
        assert!(
            conn.send_text(r#"{"id":2,"cmd":"subscribe","params":{"channels":["bogus_channel"]}}"#)
                .is_err()
        );
        assert_eq!(c.sent.lock().unwrap().log.len(), 1);
        assert!(c.connect().is_err());
    }

    #[test]
    fn demo_auth_accepts_only_the_demo_host_and_production_auth_never_the_demo_host() {
        let demo = Auth::KalshiDemo {
            secret_path: PathBuf::from("/nonexistent"),
        };
        let prod = Auth::Kalshi {
            secret_path: PathBuf::from("/nonexistent"),
        };
        assert!(validate_target(KALSHI_WS_DEMO, &demo).is_ok());
        assert!(validate_target(KALSHI_WS_PRODUCTION, &demo).is_err());
        assert!(validate_target(KALSHI_WS_DEMO, &prod).is_err());
        assert!(validate_target("ws://127.0.0.1:1/x", &demo).is_err());
        assert!(validate_target("wss://example.com/x", &demo).is_err());
    }
}
