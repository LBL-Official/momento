//! The command allowlist refuses everything that is not subscribe/unsubscribe/update on the
//! four market-data channels. (The negative vectors live here, outside `src/`, so the
//! no-order-code grep over `src/` stays strict.)

use momento_tape::protocol::{ALLOWED_ACTIONS, ALLOWED_CHANNELS, ALLOWED_COMMANDS, check_allowed};
use momento_tape::ws::{Connector, FakeConnector, Step, WsConn};

#[test]
fn everything_outside_the_allowlist_is_refused() {
    let bad = [
        r#"{"id":1,"cmd":"create_order","params":{"ticker":"X","count":1}}"#,
        r#"{"id":1,"cmd":"cancel_order","params":{}}"#,
        r#"{"id":1,"cmd":"batch_create_orders","params":{}}"#,
        r#"{"id":1,"cmd":"amend_order","params":{}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["fill"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["fills"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["orderbook_delta","user_orders"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["order_group_updates"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["communications"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["orderbook_delta"],"side":"yes"}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":[]}}"#,
        r#"{"id":1,"cmd":"update_subscription","params":{"sids":[1],"market_tickers":["A"],"action":"cancel_all"}}"#,
        r#"{"id":1,"cmd":"update_subscription","params":{"sids":[1],"action":"get_snapshot"}}"#,
        r#"{"id":1,"cmd":"unsubscribe","params":{"sids":[]}}"#,
        r#"{"id":1,"cmd":"unsubscribe","params":{"sids":["x"]}}"#,
        r#"{"cmd":"subscribe","params":{"channels":["trade"]}}"#,
        r#"{"id":1,"cmd":"subscribe","params":{"channels":["trade"]},"extra":1}"#,
        r#"{"id":-1,"cmd":"subscribe","params":{"channels":["trade"]}}"#,
        r#"[1,2,3]"#,
        "not json",
        "",
    ];
    for b in bad {
        assert!(check_allowed(b).is_err(), "should refuse: {b}");
    }
}

#[test]
fn the_allowed_surface_is_exactly_the_documented_one() {
    assert_eq!(
        ALLOWED_COMMANDS,
        ["subscribe", "unsubscribe", "update_subscription"]
    );
    assert_eq!(
        ALLOWED_CHANNELS,
        ["orderbook_delta", "trade", "ticker", "market_lifecycle_v2"]
    );
    assert_eq!(
        ALLOWED_ACTIONS,
        ["add_markets", "delete_markets", "get_snapshot"]
    );
    assert!(
        check_allowed(
            r#"{"id":1,"cmd":"subscribe","params":{"channels":["market_lifecycle_v2"]}}"#
        )
        .is_ok()
    );
    assert!(check_allowed(
        r#"{"id":2,"cmd":"update_subscription","params":{"sids":[3],"market_tickers":["A"],"action":"get_snapshot"}}"#
    )
    .is_ok());
}

#[test]
fn a_connection_refuses_to_send_a_disallowed_command_even_if_asked() {
    let mut c = FakeConnector::new(vec![Ok(vec![Step::Idle])]);
    let mut conn = c.connect().unwrap();
    let evil = r#"{"id":9,"cmd":"create_order","params":{"ticker":"X"}}"#;
    assert!(conn.send_text(evil).is_err());
    assert!(
        c.sent.lock().unwrap().log.is_empty(),
        "nothing may reach the wire"
    );
}
