//! FIRST79_LIVE_V2 release proof: hedge floor vs post-only edge, mixed-bucket accounting identity,
//! admission ask boundary, hedge ceiling. Evidence class: FIXTURE / SIMULATED_FILL.
include!("f79/common.rs");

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

fn settle_entry(e: &mut Engine, at: i64, o: &OrderSpec) -> Vec<Action> {
    let rem = o.count
        - t(e)
            .book
            .order(&o.client_order_id)
            .unwrap()
            .confirmed_filled();
    cancel(e, at, "G", &o.client_order_id, rem)
}

// ---------------------------------------------------------------- admission ask boundary

#[test]
fn admission_at_ask_86_is_allowed_and_ask_87_is_blocked() {
    for (bid, ask, admitted) in [(72u16, 86u16, true), (71, 87, false)] {
        let mut e = engine();
        pregame(&mut e, "S", Sport::NBA, T0);
        let a = touch(&mut e, "S", 3, 600, T0, bid, ask);
        assert_eq!(
            submit_of(&a, OrderRole::Entry).is_some(),
            admitted,
            "{bid}/{ask}"
        );
    }
}

// ----------------------------------------------------- floor vs post-only: the venue-safe state

fn assert_only_legal_makers(acts: &[Action], bid_ask: (u16, u16)) {
    for a in acts {
        if let Action::Submit { order, .. } = a {
            assert!(order.post_only, "no taker is authorized: {order:?}");
            if order.role == OrderRole::Hedge {
                assert!(
                    order.price_cents < bid_ask.1,
                    "a post-only buy must not cross/lock the ask"
                );
            }
        }
    }
}

fn floor_edge(fill_px: u32, floor: u16) {
    let (mut e, o) = position(&[(10, fill_px)]);
    book_b(&mut e, "G", T0 + 100, floor, floor + 2); // trigger exactly at the floor
    assert!(t(&e).stop_high.is_some() || t(&e).stop_low.is_some());
    // B falls under the floor and the ask drops onto it: a post-only buy at the floor would lock
    book_b(&mut e, "G", T0 + 150, floor - 1, floor);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    assert_only_legal_makers(&acts, (floor - 1, floor));
    assert!(
        submit_of(&acts, OrderRole::Hedge).is_none(),
        "no legal maker price: nothing is sent"
    );
    assert_eq!(t(&e).hedge_target_cents, None);
    assert!(
        t(&e).stop_high.is_some() || t(&e).stop_low.is_some(),
        "the stop stays triggered"
    );
    assert!(t(&e).hedge_trigger_ms.is_some());
    assert_eq!(
        t(&e).book.exposure().unhedged_original,
        10,
        "exposure is still tracked, unhedged"
    );
    // every further event while there is no room: still nothing illegal, still tracked
    for k in 0..4 {
        let acts = book_b(&mut e, "G", T0 + 300 + 100 * k, floor - 1, floor);
        assert_only_legal_makers(&acts, (floor - 1, floor));
        assert!(submit_of(&acts, OrderRole::Hedge).is_none());
    }
    // the ask lifts one cent: the floor price is a legal maker again and the hedge resumes at once
    let acts = book_b(&mut e, "G", T0 + 800, floor - 1, floor + 1);
    assert_only_legal_makers(&acts, (floor - 1, floor + 1));
    let h = submit_of(&acts, OrderRole::Hedge).expect("hedge resumes the moment it is legal");
    assert_eq!((h.price_cents, h.count), (floor, 10));
    assert!(h.post_only);
}

#[test]
fn low_bucket_b34_floor_with_book_33_34_has_no_legal_maker_then_resumes() {
    floor_edge(78, 34);
}

#[test]
fn high_bucket_b32_floor_with_book_31_32_has_no_legal_maker_then_resumes() {
    floor_edge(80, 32);
}

#[test]
fn a_resting_hedge_at_the_floor_survives_a_book_that_locks_its_price() {
    let (mut e, o) = position(&[(10, 78)]);
    book_b(&mut e, "G", T0 + 100, 34, 36);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    let acts = book_b(&mut e, "G", T0 + 400, 33, 34);
    assert!(
        acts.iter().all(|a| !matches!(a, Action::Cancel { .. })),
        "no churn: {acts:?}"
    );
    assert!(t(&e).stop_low.is_some());
}

// ----------------------------------------------------------------------- hedge ceiling

#[test]
fn the_policy_hedge_ceiling_caps_the_target() {
    let (mut e, o) = position(&[(10, 79)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 210, "G", &h);
    std::sync::Arc::make_mut(&mut e.policy).hedge_ceiling_cents = 50;
    book_b(&mut e, "G", T0 + 400, 60, 62);
    assert_eq!(t(&e).hedge_target_cents, Some(50));
}

// -------------------------------------------------------------- mixed-bucket accounting identity

#[test]
fn hedge_need_subtracts_b_bought_and_a_sold_and_is_capped_by_the_unpaired_a() {
    // 10 LOW + 10 HIGH, only HIGH triggered
    let (mut e, o) = position(&[(10, 77), (10, 80)]);
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    assert_eq!(h.count, 10);
    rest(&mut e, T0 + 210, "G", &h);
    fill(&mut e, T0 + 250, "G", &h.client_order_id, 4, 32, "b1");
    let x = t(&e).book.exposure();
    assert_eq!(
        (x.original_long, x.opponent_long, x.unhedged_original),
        (20, 4, 16)
    );
    assert_eq!(
        hedge_need(t(&e), &x),
        6,
        "B already bought is not bought again; LOW stays untriggered"
    );
    // direct A sold settles against triggered exposure first
    let mut s = x.clone();
    s.original_long = 16;
    s.unhedged_original = 12;
    assert_eq!(hedge_need(t(&e), &s), 2, "10 triggered - 4 B - 4 A sold");
    // never more than the whole unpaired A
    let mut c = x.clone();
    c.unhedged_original = 1;
    assert_eq!(hedge_need(t(&e), &c), 1);
    // LOW triggers too: all 20 A are covered, minus the 4 B
    book_b(&mut e, "G", T0 + 300, 34, 36);
    let x = t(&e).book.exposure();
    assert_eq!(hedge_need(t(&e), &x), 16);
}

#[test]
fn random_fill_sequences_never_overhedge_and_every_fill_lands_in_exactly_one_bucket() {
    let mut s = 0x9E37_79B9_7F4A_7C15u64;
    let mut next = |m: u64| {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        s % m
    };
    for _ in 0..200 {
        let nf = 1 + next(4) as usize;
        let fills: Vec<(u32, u32)> = (0..nf)
            .map(|_| (1 + next(6) as u32, 77 + next(7) as u32))
            .collect();
        let total: u32 = fills.iter().map(|f| f.0).sum();
        let (mut e, o) = position(&fills);
        let (l, h) = bucket_a_qty(t(&e));
        assert_eq!(l + h, total);
        let low: u32 = fills.iter().filter(|f| f.1 <= 78).map(|f| f.0).sum();
        assert_eq!(l, low);
        let bid = [31u16, 32, 33, 34, 40][next(5) as usize];
        book_b(&mut e, "G", T0 + 100, bid, bid + 2);
        let acts = settle_entry(&mut e, T0 + 200, &o);
        let triggered = if bid >= 34 {
            total
        } else if bid >= 32 {
            h
        } else {
            0
        };
        let x = t(&e).book.exposure();
        let need = hedge_need(t(&e), &x);
        assert_eq!(need, i64::from(triggered));
        if let Some(hd) = submit_of(&acts, OrderRole::Hedge) {
            assert_eq!(i64::from(hd.count), need);
            rest(&mut e, T0 + 210, "G", &hd);
            let part = (next(u64::from(hd.count)) as u32).max(1);
            fill(
                &mut e,
                T0 + 220,
                "G",
                &hd.client_order_id,
                part,
                u32::from(bid),
                "bx",
            );
            let x = t(&e).book.exposure();
            assert!(x.opponent_long <= x.original_long, "no overhedge");
            assert_eq!(
                hedge_need(t(&e), &x),
                i64::from(triggered) - i64::from(part)
            );
        }
    }
}

// ------------------------------------------------------------------- selected dwell parameters

#[test]
fn the_hedge_dwell_is_enforced_at_the_selected_10_ms_and_not_longer() {
    let (mut e, o) = position(&[(10, 79)]);
    std::sync::Arc::make_mut(&mut e.policy).hedge_reprice_ms = 10;
    book_b(&mut e, "G", T0 + 100, 32, 34);
    let acts = settle_entry(&mut e, T0 + 200, &o);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, T0 + 201, "G", &h);
    let last = t(&e).hedge_last_reprice_ms;
    // 5 ms after the last hedge write the dwell has not elapsed: no cancel
    let acts = book_b(&mut e, "G", last + 5, 38, 40);
    assert!(
        acts.iter().all(|a| !matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    // 10 ms is enough: B moved, the hedge follows
    let acts = book_b(&mut e, "G", last + 10, 38, 40);
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
}

// ------------------------------------------------------- migration: imported session count

#[test]
fn an_imported_session_count_enforces_the_cap_and_goes_dormant_in_a_new_session() {
    let key = |e: &Engine| e.session_key(T0).unwrap();
    // 20 filled trades already happened in this session under the previous WAL generation
    let mut e = engine();
    let k = key(&e);
    e.session_import = Some(SessionImport {
        session: k.clone(),
        filled: 20,
    });
    pregame(&mut e, "S", Sport::NBA, T0);
    let a = touch(&mut e, "S", 3, 600, T0, 78, 80);
    assert!(
        submit_of(&a, OrderRole::Entry).is_none(),
        "cap reached by imported trades"
    );
    assert!(
        e.games["S"]
            .blocker
            .as_deref()
            .unwrap_or("")
            .contains("SESSION_TRADE_CAP"),
        "{:?}",
        e.games["S"].blocker
    );
    // 19 imported: one more is allowed
    let mut e = engine();
    e.session_import = Some(SessionImport {
        session: k.clone(),
        filled: 19,
    });
    pregame(&mut e, "S", Sport::NBA, T0);
    assert!(submit_of(&touch(&mut e, "S", 3, 600, T0, 78, 80), OrderRole::Entry).is_some());
    // an import labelled with another session never counts
    let mut e = engine();
    e.session_import = Some(SessionImport {
        session: "1999-01-01".into(),
        filled: 20,
    });
    pregame(&mut e, "S", Sport::NBA, T0);
    assert!(submit_of(&touch(&mut e, "S", 3, 600, T0, 78, 80), OrderRole::Entry).is_some());
}
