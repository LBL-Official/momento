//! Connection-level timeouts (loopback only): a server that accepts TCP and never answers the
//! upgrade must not hang the collector, and a closed port must fail fast.

use std::io::Write;
use std::net::TcpListener;
use std::thread;
use std::time::{Duration, Instant};

use momento_tape::ws::{Auth, Connector, RealConnector, Timeouts};

fn connector(port: u16, handshake_ms: u64) -> RealConnector {
    RealConnector {
        url: format!("ws://127.0.0.1:{port}/trade-api/ws/v2"),
        auth: Auth::None,
        timeouts: Timeouts {
            tcp_connect: Duration::from_secs(1),
            handshake: Duration::from_millis(handshake_ms),
            read_poll: Duration::from_millis(100),
            write: Duration::from_secs(1),
        },
    }
}

#[test]
fn server_that_accepts_and_never_answers_times_out() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let holder = thread::spawn(move || {
        let (s, _) = listener.accept().unwrap();
        thread::sleep(Duration::from_secs(4)); // never reads, never writes
        drop(s);
    });
    let t0 = Instant::now();
    let err = connector(port, 300)
        .connect()
        .err()
        .expect("must not connect");
    let took = t0.elapsed();
    assert!(err.contains("timeout"), "{err}");
    assert!(
        took >= Duration::from_millis(250) && took < Duration::from_secs(2),
        "{took:?}"
    );
    holder.join().unwrap();
}

#[test]
fn slow_drip_server_cannot_stretch_the_overall_deadline() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let holder = thread::spawn(move || {
        let (mut s, _) = listener.accept().unwrap();
        // one byte of an HTTP response every 40 ms, forever (never completes the upgrade)
        for b in b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            .iter()
            .cycle()
            .take(400)
        {
            if s.write_all(&[*b]).is_err() {
                return;
            }
            thread::sleep(Duration::from_millis(40));
        }
    });
    let t0 = Instant::now();
    let err = connector(port, 500)
        .connect()
        .err()
        .expect("must not connect");
    assert!(
        t0.elapsed() < Duration::from_secs(3),
        "{:?} {err}",
        t0.elapsed()
    );
    drop(holder);
}

#[test]
fn closed_port_fails_fast() {
    let port = {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        l.local_addr().unwrap().port()
    }; // listener dropped: nothing listens here any more
    let t0 = Instant::now();
    let err = connector(port, 500)
        .connect()
        .err()
        .expect("must not connect");
    assert!(t0.elapsed() < Duration::from_secs(2), "{err}");
}
