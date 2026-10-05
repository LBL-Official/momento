//! Market-data trust and account trust are independent: a price-feed problem never marks the account
//! dirty; account/order/position uncertainty does; existing exposure is always managed.
include!("f79/common.rs");

fn account_clean(e: &Engine) -> bool {
    e.account_clean
}

#[test]
fn a_global_market_data_gap_never_marks_the_account_dirty() {
    let mut e = engine();
    pregame(&mut e, "A", Sport::NBA, T0);
    assert!(account_clean(&e));
    e.apply(
        T0 + 10,
        Input::Gap {
            reason: "WS_GAP".into(),
        },
    )
    .unwrap();
    assert!(
        account_clean(&e),
        "a sequence gap is market-data evidence only"
    );
    // a game that was still pregame re-establishes history and can trade: no account pause
    e.apply(T0 + 20, sp("A", "pre", 0, 0, T0 + 20)).unwrap();
    e.apply(T0 + 20, qt("A", 0, 50, 52, T0 + 20)).unwrap();
    e.apply(T0 + 20, qt("A", 1, 48, 50, T0 + 20)).unwrap();
    e.apply(T0 + 21, sp("A", "pre", 0, 0, T0 + 21)).unwrap();
    let a = touch(&mut e, "A", 3, 600, T0 + 30, 78, 80);
    assert!(
        submit_of(&a, OrderRole::Entry).is_some(),
        "{:?}",
        e.games["A"].blocker
    );
}

#[test]
fn one_markets_history_uncertainty_blocks_that_game_only_and_leaves_the_account_clean() {
    let mut e = engine();
    pregame(&mut e, "A", Sport::NBA, T0);
    pregame(&mut e, "B", Sport::NBA, T0);
    e.apply(
        T0 + 5,
        Input::GameHistoryUncertain {
            event_id: "A".into(),
            reason: "WS_LOCAL_BOOK_CORRUPTION".into(),
        },
    )
    .unwrap();
    assert!(account_clean(&e));
    let a = touch(&mut e, "A", 3, 600, T0 + 10, 78, 80);
    assert!(submit_of(&a, OrderRole::Entry).is_none(), "A is blocked");
    let b = touch(&mut e, "B", 3, 600, T0 + 11, 78, 80);
    assert!(
        submit_of(&b, OrderRole::Entry).is_some(),
        "an unrelated game still admits"
    );
}

#[test]
fn account_reconciliation_failure_blocks_new_entries_but_never_management() {
    let mut e = engine();
    pregame(&mut e, "P", Sport::NBA, T0);
    let a = touch(&mut e, "P", 3, 600, T0 + 1, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 2, "P", &o);
    fill(&mut e, T0 + 3, "P", &o.client_order_id, 10, 79, "f1");
    // the account read fails: account trust is lost
    e.apply(
        T0 + 100,
        Input::Account {
            clean: false,
            cash_centicents: 1_000_000_000,
            equity_cents: EQUITY,
            snapshot_id: "bad".into(),
            observed_ms: T0 + 100,
        },
    )
    .unwrap();
    assert!(!account_clean(&e));
    // a NEW game cannot be admitted ...
    pregame(&mut e, "N", Sport::NBA, T0 + 110);
    let n = touch(&mut e, "N", 3, 600, T0 + 120, 78, 80);
    assert!(submit_of(&n, OrderRole::Entry).is_none());
    assert_eq!(
        e.games["N"].first_touch.as_ref().unwrap().reason.as_deref(),
        Some("ACCOUNT_UNRECONCILED")
    );
    // ... but the open position keeps being managed: the stop still triggers and hedges
    let acts = book_b(&mut e, "P", T0 + 200, 32, 34);
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    assert!(trade(&e, "P").stop_high.is_some());
    let acts = cancel(&mut e, T0 + 210, "P", &o.client_order_id, o.count - 10);
    assert!(
        submit_of(&acts, OrderRole::Hedge).is_some(),
        "management continues without account trust"
    );
}

#[test]
fn a_gap_with_existing_exposure_keeps_the_books_and_the_account_clean() {
    let mut e = engine();
    pregame(&mut e, "P", Sport::NBA, T0);
    let a = touch(&mut e, "P", 3, 600, T0 + 1, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 2, "P", &o);
    fill(&mut e, T0 + 3, "P", &o.client_order_id, 10, 80, "f1");
    e.apply(
        T0 + 50,
        Input::Gap {
            reason: "WS_DISCONNECT".into(),
        },
    )
    .unwrap();
    assert!(account_clean(&e));
    assert!(
        e.games["P"].quotes[0].is_some() && e.games["P"].quotes[1].is_some(),
        "live books kept"
    );
    // REST fallback delivers the stop observation: it triggers from the fallback feed
    let acts = book_b(&mut e, "P", T0 + 100, 33, 35);
    assert!(trade(&e, "P").stop_high.is_some());
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
}
