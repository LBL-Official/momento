//! Static guard: the collector's own source must contain no order-capable code, no REST
//! client, and may use only a handful of `momento_kalshi` symbols (credentials, signing,
//! redaction and the demo-host guard).

use std::fs;
use std::path::{Path, PathBuf};

fn rs_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).unwrap().flatten() {
        let p = e.path();
        if p.is_dir() {
            rs_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "rs") {
            out.push(p);
        }
    }
}

fn src_files() -> Vec<(PathBuf, String)> {
    let mut v = Vec::new();
    rs_files(&Path::new(env!("CARGO_MANIFEST_DIR")).join("src"), &mut v);
    assert!(
        v.len() >= 10,
        "expected the crate sources, found {}",
        v.len()
    );
    v.into_iter()
        .map(|p| {
            let s = fs::read_to_string(&p).unwrap();
            (p, s)
        })
        .collect()
}

#[test]
fn src_contains_no_forbidden_order_strings() {
    let forbidden = [
        "portfolio/orders",
        "create_order",
        "batched",
        "order_group",
        "\"fill\"",
        "\"fills\"",
        "user_orders",
        "place_order",
        "cancel_order",
        "amend_order",
        "decrease_order",
        "/orders",
        "ProductionTradingTransport",
        "ProductionReadOnlyTransport",
        "KalshiVenue",
        "ReduceOnly",
        "reduce_only",
        "SandboxHttpTransport",
        "PublicMarketClient",
        "ureq",
        "reqwest",
    ];
    for (path, text) in src_files() {
        for f in forbidden {
            assert!(
                !text.contains(f),
                "{} contains forbidden string {f:?}",
                path.display()
            );
        }
    }
}

#[test]
fn only_credential_signing_and_guard_symbols_are_used_from_momento_kalshi() {
    let allowed = [
        "credentials_from_secret_file",
        "KalshiCredentials",
        "KalshiEnvironment",
        "redact_secrets",
        "refuse_if_demo",
        "refuse_if_production",
        "WS_DEMO",
        "WS_SIGN_PATH",
    ];
    let mut seen = std::collections::BTreeSet::new();
    for (path, text) in src_files() {
        let mut rest = text.as_str();
        while let Some(i) = rest.find("momento_kalshi::") {
            let after = &rest[i + "momento_kalshi::".len()..];
            let ident: String = after
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_')
                .collect();
            assert!(
                allowed.contains(&ident.as_str()),
                "{} uses momento_kalshi::{ident}, which is not on the allowlist",
                path.display()
            );
            seen.insert(ident);
            rest = after;
        }
    }
    assert!(seen.contains("credentials_from_secret_file"));
}

#[test]
fn manifest_has_no_rest_or_trading_dependencies() {
    let toml =
        fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml")).unwrap();
    let deps = toml.split("[dependencies]").nth(1).unwrap();
    let deps = deps.split("\n[").next().unwrap();
    for banned in [
        "ureq",
        "reqwest",
        "hyper",
        "momento-execution",
        "momento-risk",
        "momento-positions",
        "momento-nba",
    ] {
        assert!(!deps.contains(banned), "dependency {banned} is not allowed");
    }
    assert!(deps.contains("momento-kalshi"));
}

#[test]
fn the_only_outgoing_wire_writes_go_through_the_allowlist() {
    // Every `send(` on a socket lives in ws.rs and is preceded by the allowlist check.
    let ws = fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("src/ws.rs")).unwrap();
    let real = ws.split("impl WsConn for RealConn").nth(1).unwrap();
    let send_fn = real.split("fn send_text").nth(1).unwrap();
    let body = send_fn.split("fn close").next().unwrap();
    let check = body
        .find("check_allowed")
        .expect("RealConn::send_text must call check_allowed");
    let send = body.find("socket").expect("send");
    assert!(
        check < send,
        "allowlist check must precede the socket write"
    );
    for (path, text) in src_files() {
        if !path.ends_with("ws.rs") {
            assert!(
                !text.contains("Message::Text"),
                "{} writes websocket frames directly",
                path.display()
            );
        }
    }
}
