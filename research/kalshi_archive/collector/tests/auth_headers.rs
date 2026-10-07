//! The authenticated handshake path, exercised offline with a THROWAWAY key generated for the
//! test (never real credentials): the secret file loads, the request carries exactly the three
//! signed headers, and the production-only guards hold.

mod common;

use std::fs;
use std::process::Command;

use common::scratch;
use momento_tape::ws::{Auth, add_auth_headers, validate_target};
use tungstenite::client::IntoClientRequest;

fn throwaway_key() -> Option<String> {
    let out = Command::new("openssl")
        .args(["genrsa", "2048"])
        .output()
        .ok()?;
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).to_string())
}

#[test]
fn signed_handshake_headers_are_added_from_a_secret_file() {
    let Some(pem) = throwaway_key() else {
        eprintln!("openssl not available; skipping");
        return;
    };
    let dir = scratch("auth");
    let secret = dir.join("archiver.json");
    fs::write(
        &secret,
        serde_json::json!({"environment": "production", "api_key_id": "TEST-KEY-ID-0000", "private_key_pem": pem})
            .to_string(),
    )
    .unwrap();
    let creds = momento_kalshi::credentials_from_secret_file(
        momento_kalshi::KalshiEnvironment::Production,
        &secret,
    )
    .expect("secret loads");
    let mut req = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
        .into_client_request()
        .unwrap();
    add_auth_headers(&mut req, &creds).unwrap();
    let h = req.headers();
    assert_eq!(h.get("KALSHI-ACCESS-KEY").unwrap(), "TEST-KEY-ID-0000");
    let ts: u128 = h
        .get("KALSHI-ACCESS-TIMESTAMP")
        .unwrap()
        .to_str()
        .unwrap()
        .parse()
        .unwrap();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis();
    assert!(
        now.abs_diff(ts) < 10_000,
        "timestamp is current epoch milliseconds"
    );
    let sig = h.get("KALSHI-ACCESS-SIGNATURE").unwrap().to_str().unwrap();
    assert!(
        sig.len() > 300
            && sig
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || "+/=".contains(c)),
        "base64 RSA-PSS signature"
    );
    // two signatures over the same payload differ (PSS is randomized): no fixed/replayable value
    let mut req2 = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
        .into_client_request()
        .unwrap();
    add_auth_headers(&mut req2, &creds).unwrap();
    assert_ne!(
        req2.headers().get("KALSHI-ACCESS-SIGNATURE"),
        h.get("KALSHI-ACCESS-SIGNATURE")
    );
    // demo-environment credentials are refused for this collector
    fs::write(
        &secret,
        serde_json::json!({"environment": "demo", "api_key_id": "k", "private_key_pem": pem})
            .to_string(),
    )
    .unwrap();
    assert!(
        momento_kalshi::credentials_from_secret_file(
            momento_kalshi::KalshiEnvironment::Production,
            &secret
        )
        .is_err()
    );
    // the authenticated connector only ever targets the production host
    let auth = Auth::Kalshi {
        secret_path: secret,
    };
    assert!(validate_target("wss://external-api-ws.kalshi.com/trade-api/ws/v2", &auth).is_ok());
    assert!(validate_target("wss://demo-api.kalshi.co/trade-api/ws/v2", &auth).is_err());
}
