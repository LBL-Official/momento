//! FIRST79_LIVE_V2: stop buckets from actual A fills, immediate sticky stop, B follow, B75 -> A25.
//! Evidence class: FIXTURE / SIMULATED_FILL.
include!("f79/common.rs");

/// A Q3 signal with one entry order that rests and then fills `fills` = (count, price) in order.
/// The remainder of the entry order is left RESTING (so the stop's A-cancel is observable).
fn position(fills: &[(u32, u32)]) -> (Engine, OrderSpec) {
    let mut e = engine();
    pregame(&mut e, "G", Sport::NBA, T0);
    let a = touch(&mut e, "G", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).expect("entry");
    rest(&mut e, T0 + 1, "G", &o);
    for (k, (n, px)) in fills.iter().enumerate() {
        fill(
            &mut e,
            T0 + 2 + k as i64,
            "G",
            &o.client_order_id,
            *n,
            *px,
            &format!("f{k}"),
        );
    }
    (e, o)
}

fn t(e: &Engine) -> &Trade {
    trade(e, "G")
}

fn hedge_orders(e: &Engine) -> Vec<&OrderRecord> {
    orders_of(t(e), OrderRole::Hedge)
}

/// Cancel the working entry (reconciling its fills) and return the actions of the final ack.
fn settle_entry(e: &mut Engine, at: i64, o: &OrderSpec) -> Vec<Action> {
    let rec = t(e).book.order(&o.client_order_id).unwrap();
    let remaining = o.count - rec.confirmed_filled();
    cancel(e, at, "G", &o.client_order_id, remaining)
}

// ------------------------------------------------------------------- buckets: actual fills

#[test]
fn every_actual_fill_price_maps_to_its_bucket_77_78_low_79_to_83_high() {
    for (px, low) in [
        (77u32, true),
        (78, true),
        (79, false),
        (80, false),
        (81, false),
        (82, false),
        (83, false),
    ] {
        let (e, _) = position(&[(3, px)]);
        let (l, h) = bucket_a_qty(t(&e));
        assert_eq!((l, h), if low { (3, 0) } else { (0, 3) }, "fill at {px}");
    }
}

#[test]
fn buckets_use_each_fill_never_the_vwap_the_signal_or_the_limit() {
    // 10 @ 77 and 10 @ 80: VWAP 78.5 would classify the whole thing one way; the fills do not
    let (e, o) = position(&[(10, 77), (10, 80)]);
    assert_eq!(bucket_a_qty(t(&e)), (10, 10));
    assert_eq!(
        o.price_cents, 78,
        "the working limit and the signal price are irrelevant"
    );
    // 30 @ 78 and 20 @ 80
    let (e, _) = position(&[(30, 78), (20, 80)]);
    assert_eq!(bucket_a_qty(t(&e)), (30, 20));
}

// ------------------------------------------------------------------------------- triggers

#[test]
fn high_bucket_triggers_at_b_bid_32_not_31_and_low_at_34_not_33() {
    // HIGH only
    let (mut e, _) = position(&[(10, 80)]);
    book_b(&mut e, "G", T0 + 100, 31, 33);
    assert!(
        t(&e).stop_high.is_none() && t(&e).hedge_trigger_ms.is_none(),
        "B31 does not trigger"
    );
    book_b(&mut e, "G", T0 + 200, 32, 34);
    assert!(t(&e).stop_high.is_some(), "B32 triggers immediately");
    assert!(t(&e).stop_low.is_none());
    assert_eq!(t(&e).stop_high.as_ref().unwrap().b_best_bid, 32);
    // LOW only
    let (mut e, _) = position(&[(10, 78)]);
    book_b(&mut e, "G", T0 + 100, 33, 35);
    assert!(
        t(&e).stop_low.is_none() && t(&e).hedge_trigger_ms.is_none(),
        "B33 does not trigger"
    );
    book_b(&mut e, "G", T0 + 200, 34, 36);
    assert!(t(&e).stop_low.is_some(), "B34 triggers immediately");
    assert!(t(&e).stop_high.is_none());
}

#[test]
fn the_stop_uses_the_best_bid_not_the_midpoint() {
    // B 30/36: midpoint 33 but best bid 30: no HIGH trigger; B 32/60: mid 46, bid 32: trigger
    let (mut e, _) = position(&[(10, 80)]);
    book_b(&mut e, "G", T0 + 100, 30, 36);
    assert!(t(&e).stop_high.is_none());
    book_b(&mut e, "G", T0 + 200, 32, 60);
    assert!(t(&e).stop_high.is_some());
}

#[test]
fn mixed_buckets_trigger_separately_and_the_hedge_covers_only_triggered_exposure() {
    let (mut e, o) = position(&[(10, 77), (10, 80)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    assert!(t(&e).stop_high.is_some() && t(&e).stop_low.is_none());
    let e_x = t(&e).book.exposure();
    assert_eq!(
        hedge_need(t(&e), &e_x),
        10,
        "only the HIGH bucket is triggered"
    );
    book_b(&mut e, "G", T0 + 300, 34, 36);
    assert!(t(&e).stop_low.is_some());
    let e_x = t(&e).book.exposure();
    assert_eq!(hedge_need(t(&e), &e_x), 20, "both buckets triggered");
    let _ = o;
}

#[test]
fn the_stop_is_sticky_when_b_falls() {
    let (mut e, _) = position(&[(10, 80)]);
    book_b(&mut e, "G", T0 + 100, 40, 42);
    let first = t(&e).stop_high.clone();
    assert!(first.is_some());
    for (k, bid) in [30u16, 20, 10, 5].into_iter().enumerate() {
        book_b(&mut e, "G", T0 + 200 + 100 * k as i64, bid, bid + 2);
        assert_eq!(
            t(&e).stop_high,
            first,
            "B {bid}: never un-triggered, never re-armed"
        );
    }
}

// ----------------------------------------------------------------- immediate response

#[test]
fn the_first_trigger_ends_new_a_acquisition_in_the_same_decision_and_cancels_the_working_a() {
    let (mut e, o) = position(&[(10, 79)]);
    let acts = book_b(&mut e, "G", T0 + 100, 32, 34);
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { client_order_id, .. } if *client_order_id == o.client_order_id)), "{acts:?}");
    let tr = t(&e);
    assert!(tr.entry_closed);
    assert_eq!(tr.entry_end_reason.as_deref(), Some("STOP_TRIGGER"));
    // no new A is ever staged while the stop is active, whatever A does
    for k in 0..5 {
        let a = e
            .apply(T0 + 500 + k * 400, qt("G", 0, 80, 82, T0 + 500 + k * 400))
            .unwrap();
        assert!(submit_of(&a, OrderRole::Entry).is_none());
    }
}

#[test]
fn the_hedge_joins_the_current_b_bid_after_the_a_cancel_is_reconciled() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    // B moves before A is reconciled: the hedge must use the CURRENT book, not 32
    book_b(&mut e, "G", T0 + 150, 38, 40);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).expect("hedge staged on reconciliation");
    assert_eq!((h.price_cents, h.count), (38, 10));
    assert!(h.post_only, "maker/post-only");
}

#[test]
fn b_follows_event_by_event_to_the_current_bid_with_no_timer_and_no_one_cent_walk() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    assert_eq!(h.price_cents, 32);
    rest(&mut e, T0 + 210, "G", &h);
    // B jumps 32 -> 38: after the 50 ms anti-thrash dwell the replacement targets 38, not 33
    let acts = book_b(&mut e, "G", T0 + 400, 38, 40);
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { client_order_id, .. } if *client_order_id == h.client_order_id)), "{acts:?}");
    assert_eq!(t(&e).hedge_target_cents, Some(38));
    let acts = cancel(&mut e, T0 + 410, "G", &h.client_order_id, 10);
    let h2 = submit_of(&acts, OrderRole::Hedge).expect("replacement");
    assert_eq!((h2.price_cents, h2.count), (38, 10));
    assert_eq!(e.policy.hedge_reprice_ms, 50);
}

#[test]
fn the_hedge_never_goes_below_its_stop_floor_and_never_reaches_75() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    // B falls to 28/31: a maker order at the floor (32) would cross: nothing new, stop still set
    book_b(&mut e, "G", T0 + 400, 28, 31);
    assert_eq!(t(&e).hedge_target_cents, None);
    assert!(t(&e).stop_high.is_some());
    // B 73/75 -> target is capped at 74 (below the catastrophe boundary)
    book_b(&mut e, "G", T0 + 600, 74, 76);
    assert_eq!(t(&e).hedge_target_cents, Some(74));
}

#[test]
fn a_partial_b_fill_reduces_the_replacement_to_the_remaining_residual() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    fill(&mut e, T0 + 250, "G", &h.client_order_id, 4, 32, "b1");
    // B rises: replace for the REMAINING 6, never the original 10
    book_b(&mut e, "G", T0 + 500, 36, 38);
    let acts = cancel(&mut e, T0 + 510, "G", &h.client_order_id, 6);
    let h2 = submit_of(&acts, OrderRole::Hedge).expect("replacement");
    assert_eq!(h2.count, 6);
    assert_eq!(t(&e).book.exposure().opponent_long, 4);
}

#[test]
fn a_late_a_fill_after_the_trigger_is_classified_by_its_actual_price_and_raises_the_hedge() {
    // HIGH triggered; a late A fill at 82 (HIGH) after the cancel request is added to the hedge need;
    // a late A fill at 77 (LOW, not triggered) is not
    let (mut e, o) = position(&[(10, 80)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    ord(
        &mut e,
        T0 + 150,
        "G",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    fill(
        &mut e,
        T0 + 160,
        "G",
        &o.client_order_id,
        3,
        82,
        "late-high",
    );
    fill(&mut e, T0 + 161, "G", &o.client_order_id, 2, 77, "late-low");
    let rem = o.count - 15;
    let acts = ord(
        &mut e,
        T0 + 200,
        "G",
        &o.client_order_id,
        OrderEvent::CancelAcked { reduced_by: rem },
    );
    assert_eq!(bucket_a_qty(t(&e)), (2, 13));
    let h = submit_of(&acts, OrderRole::Hedge).expect("hedge staged");
    assert_eq!(
        h.count, 13,
        "HIGH (10 + 3 late) only; the LOW late fill is not triggered"
    );
    // when B reaches 34 the LOW bucket triggers too
    book_b(&mut e, "G", T0 + 300, 34, 36);
    let e_x = t(&e).book.exposure();
    assert_eq!(hedge_need(t(&e), &e_x), 15);
}

#[test]
fn b_fills_never_exceed_the_triggered_unpaired_a() {
    let (mut e, o) = position(&[(10, 77), (10, 80)]);
    book_b(&mut e, "G", T0 + 100, 32, 34); // only HIGH (10) triggered
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    assert_eq!(h.count, 10, "not 20: the LOW bucket is not triggered");
    rest(&mut e, T0 + 210, "G", &h);
    let x = t(&e).book.exposure();
    assert!(x.opponent_long + i64::from(x.potential_opponent_buy) <= 10);
}

// ------------------------------------------------------------------------- B75 -> A25

#[test]
fn b75_cancels_b_reconciles_and_sells_only_the_exact_unpaired_a_at_25_reduce_only() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    fill(&mut e, T0 + 250, "G", &h.client_order_id, 4, 32, "b1"); // 4 paired, 6 unpaired
    // B reaches 75 with 6 A unpaired: stop adding B, cancel the working hedge
    let acts = book_b(&mut e, "G", T0 + 400, 75, 77);
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { client_order_id, .. } if *client_order_id == h.client_order_id)), "{acts:?}");
    assert_eq!(t(&e).exit_kind, ExitKind::B75Catastrophe);
    assert!(t(&e).emergency);
    // no IOC while the hedge is unsettled; after reconciliation: exactly the 6 unpaired, at 25
    let acts = cancel(&mut e, T0 + 410, "G", &h.client_order_id, 6);
    let x = submit_of(&acts, OrderRole::Emergency).expect("A exit staged");
    assert_eq!((x.price_cents, x.count), (25, 6));
    assert!(x.reduce_only);
    assert_eq!(
        t(&e).book.exposure().hedged_pairs,
        4,
        "the paired 4 are never sold"
    );
}

#[test]
fn a_late_b_fill_during_the_a25_exit_shrinks_the_exit_to_the_current_residual() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    book_b(&mut e, "G", T0 + 400, 75, 77);
    ord(
        &mut e,
        T0 + 405,
        "G",
        &h.client_order_id,
        OrderEvent::CancelSent,
    );
    // a late B fill of 3 arrives BEFORE the cancel ack: the exit is sized from the reconciled residual
    fill(&mut e, T0 + 408, "G", &h.client_order_id, 3, 33, "late-b");
    let acts = ord(
        &mut e,
        T0 + 410,
        "G",
        &h.client_order_id,
        OrderEvent::CancelAcked { reduced_by: 7 },
    );
    let x = submit_of(&acts, OrderRole::Emergency).expect("exit");
    assert_eq!(x.count, 7, "10 A - 3 paired");
}

#[test]
fn the_exit_ladder_is_25_then_24_down_to_1_and_finite() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    book_b(&mut e, "G", T0 + 400, 75, 77);
    let acts = cancel(&mut e, T0 + 410, "G", &h.client_order_id, 10);
    let mut x = submit_of(&acts, OrderRole::Emergency).unwrap();
    let mut prices = vec![x.price_cents];
    for step in 0..40 {
        // each IOC finishes with no fill at its rung
        ord(
            &mut e,
            T0 + 500 + step * 10,
            "G",
            &x.client_order_id,
            OrderEvent::Sending,
        );
        let acts = ord(
            &mut e,
            T0 + 501 + step * 10,
            "G",
            &x.client_order_id,
            OrderEvent::Acked {
                venue_order_id: "x".into(),
                fill_count: 0,
                remaining_count: 0,
            },
        );
        match submit_of(&acts, OrderRole::Emergency) {
            Some(n) => {
                prices.push(n.price_cents);
                x = n;
            }
            None => break,
        }
    }
    assert_eq!(prices.first(), Some(&25));
    assert_eq!(prices.last(), Some(&1));
    assert_eq!(prices.len(), 25, "25, 24, ..., 1: finite, one rung each");
    assert!(prices.windows(2).all(|w| w[1] + 1 == w[0]));
}

#[test]
fn no_b75_means_no_exit_whatever_else_happens() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    // minutes later, feeds stale, B flapping: still no exit and no timer escalation
    for (k, bid) in [40u16, 20, 60, 33, 74, 10].into_iter().enumerate() {
        let at = T0 + 100_000 * (k as i64 + 1);
        e.apply(at, sp("G", "in", 3, 300, at)).unwrap();
        book_b(&mut e, "G", at, bid, bid + 2);
        assert_eq!(t(&e).exit_kind, ExitKind::None, "B {bid}");
        assert!(!t(&e).emergency);
    }
    let _ = hedge_orders(&e);
}
