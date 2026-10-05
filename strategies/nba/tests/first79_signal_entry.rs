//! FIRST79_LIVE_V2: signal, ownership, carry, entry price range and event-driven repricing.
//! Evidence class: FIXTURE / SIMULATED_FILL.
include!("f79/common.rs");

fn nba_q2(e: &mut Engine, id: &str, at: i64, bid: u16, ask: u16) -> Vec<Action> {
    pregame(e, id, Sport::NBA, at);
    touch(e, id, 2, 400, at, bid, ask)
}

fn lane_of(e: &Engine, id: &str) -> LaneId {
    trade(e, id).lane
}

fn latest_entry(t: &Trade) -> Option<&OrderRecord> {
    orders_of(t, OrderRole::Entry).into_iter().last()
}

// ------------------------------------------------------------------------------ the signal

#[test]
fn a_midpoint_of_78_5_is_no_signal_and_79_is() {
    for (bid, ask, signal) in [
        (77u16, 80u16, false),
        (78, 79, false),
        (76, 81, false),
        (78, 80, true),
        (79, 80, true),
    ] {
        let mut e = engine();
        pregame(&mut e, "S", Sport::NBA, T0);
        touch(&mut e, "S", 3, 600, T0, bid, ask);
        assert_eq!(e.games["S"].first_touch.is_some(), signal, "{bid}/{ask}");
        assert_eq!(e.games["S"].trade.is_some(), signal, "{bid}/{ask}");
    }
}

#[test]
fn the_signal_record_is_durable_and_immutable() {
    let mut e = engine();
    pregame(&mut e, "S", Sport::NBA, T0);
    let acts = touch(&mut e, "S", 3, 600, T0, 78, 80);
    let t = trade(&e, "S");
    let s = &t.signal;
    assert_eq!(s.strategy_version, "FIRST79_LIVE_V2");
    assert_eq!(s.strategy_id, "NBA_FIRST79_Q3_6");
    assert_eq!((s.signal_period, s.signal_clock_seconds), (3, 600));
    assert_eq!((s.signal_bid, s.signal_ask, s.signal_mid2), (78, 80, 158));
    assert_eq!((s.entry_budget_bps, s.capacity_units), (600, 3));
    assert_eq!(s.frozen_epoch_equity_cents, EQUITY);
    assert!(
        acts.iter()
            .any(|a| matches!(a, Action::Admitted { signal, .. } if signal == s))
    );
    let before = t.signal.clone();
    // nothing later changes it: quotes, period changes, fills, restart
    let o = submit_of(&acts, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 10, "S", &o);
    fill(&mut e, T0 + 20, "S", &o.client_order_id, 5, 78, "f1");
    e.apply(T0 + 30, sp("S", "in", 3, 200, T0 + 30)).unwrap();
    e.apply(T0 + 40, qt("S", 0, 70, 72, T0 + 40)).unwrap();
    let re: Engine = serde_json::from_slice(&serde_json::to_vec(&e).unwrap()).unwrap();
    assert_eq!(trade(&e, "S").signal, before);
    assert_eq!(trade(&re, "S").signal, before);
}

#[test]
fn a_signal_whose_price_drops_stays_active_and_ask_86_lives_ask_87_dies_forever() {
    let mut e = engine();
    pregame(&mut e, "S", Sport::NBA, T0);
    touch(&mut e, "S", 3, 600, T0, 78, 80);
    // the price falls away: no maker room at 77 (ask 76), the signal is not cancelled by a lower price
    e.apply(T0 + 10, qt("S", 0, 73, 76, T0 + 10)).unwrap();
    assert!(!trade(&e, "S").entry_closed);
    // ask 86: still alive
    e.apply(T0 + 20, qt("S", 0, 84, 86, T0 + 20)).unwrap();
    assert!(!trade(&e, "S").entry_closed, "ask 86 is alive");
    // ask 87: terminal for new A acquisition
    e.apply(T0 + 30, qt("S", 0, 85, 87, T0 + 30)).unwrap();
    let t = trade(&e, "S");
    assert!(t.entry_closed);
    assert_eq!(t.entry_end_reason.as_deref(), Some("ASK_ABOVE_86"));
    // back to 82: never resurrected, no new entry order is ever staged
    for k in 1..=5 {
        let a = e
            .apply(T0 + 1_000 * k, qt("S", 0, 81, 82, T0 + 1_000 * k))
            .unwrap();
        assert!(submit_of(&a, OrderRole::Entry).is_none(), "{k}");
    }
    assert!(trade(&e, "S").entry_closed);
}

#[test]
fn the_signal_ends_with_the_final_execution_window() {
    // NBA: end of Q3
    let mut e = engine();
    pregame(&mut e, "S", Sport::NBA, T0);
    let a = touch(&mut e, "S", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 5, "S", &o);
    let acts = e.apply(T0 + 100, sp("S", "in", 3, 0, T0 + 100)).unwrap();
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
    assert_eq!(trade(&e, "S").entry_end_reason.as_deref(), Some("Q3_END"));
    // NCAAB: end of the H2 first ten minutes
    let mut e = engine();
    pregame(&mut e, "C", Sport::NCAAB, T0);
    let a = touch(&mut e, "C", 2, 1100, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 5, "C", &o);
    let acts = e.apply(T0 + 100, sp("C", "in", 2, 599, T0 + 100)).unwrap();
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
    assert_eq!(
        trade(&e, "C").entry_end_reason.as_deref(),
        Some("WINDOW_END")
    );
}

// ---------------------------------------------------------------------- ownership and carry

#[test]
fn nba_q2_signal_filling_in_q3_stays_q2_four_percent_two_units() {
    let mut e = engine();
    let a = nba_q2(&mut e, "N", T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).expect("entry staged");
    assert_eq!(lane_of(&e, "N"), LaneId::NbaFirst79Q2_4);
    let units = |e: &Engine| e.fleet_snapshot(T0 + 10_000).capacity_units_reserved;
    assert_eq!(units(&e), 2);
    let budget = trade(&e, "N").budget.acquisition_budget_cents;
    assert_eq!(
        budget,
        EQUITY * 400 / 10_000,
        "4% of the frozen epoch equity"
    );
    rest(&mut e, T0 + 10, "N", &o);
    // halftime (Q2 clock 0, in game) and the start of Q3 do NOT erase or cancel the signal
    for (k, (p, c)) in [(2u8, 0u16), (3, 720), (3, 400)].into_iter().enumerate() {
        let acts = e
            .apply(
                T0 + 1_000 * (k as i64 + 1),
                sp("N", "in", p, c, T0 + 1_000 * (k as i64 + 1)),
            )
            .unwrap();
        assert!(
            !acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
            "{p} {c}: {acts:?}"
        );
        assert!(!trade(&e, "N").entry_closed, "{p} {c}");
    }
    // the fill arrives in Q3: still the Q2 strategy, same budget, same units, one trade
    fill(
        &mut e,
        T0 + 5_000,
        "N",
        &o.client_order_id,
        o.count,
        78,
        "f1",
    );
    let t = trade(&e, "N");
    assert_eq!(t.lane, LaneId::NbaFirst79Q2_4);
    assert_eq!(t.signal.strategy_id, "NBA_FIRST79_Q2_4");
    assert_eq!(t.budget.acquisition_budget_cents, budget);
    assert_eq!(lane_units(&e.policy, t), 2);
    let f = e.fleet_snapshot(T0 + 6_000);
    assert_eq!(f.capacity_units_used + f.capacity_units_reserved, 2);
}

#[test]
fn a_q2_partial_fill_then_the_remainder_in_q3_is_one_trade() {
    let mut e = engine();
    let a = nba_q2(&mut e, "N", T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 10, "N", &o);
    fill(&mut e, T0 + 20, "N", &o.client_order_id, 4, 78, "f1"); // in Q2
    e.apply(T0 + 3_000, sp("N", "in", 3, 600, T0 + 3_000))
        .unwrap();
    fill(
        &mut e,
        T0 + 3_100,
        "N",
        &o.client_order_id,
        o.count - 4,
        78,
        "f2",
    ); // in Q3
    let t = trade(&e, "N");
    // one entry order carried the whole position (a leftover-budget remainder may stage a new order,
    // but the position and the trade are one)
    assert_eq!(
        orders_of(t, OrderRole::Entry)[0].confirmed_filled(),
        o.count
    );
    assert_eq!(t.lane, LaneId::NbaFirst79Q2_4);
    assert_eq!(t.book.exposure().original_long, i64::from(o.count));
}

#[test]
fn a_q2_signal_with_zero_fills_blocks_any_later_q3_six_percent_owner() {
    let mut e = engine();
    let a = nba_q2(&mut e, "N", T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 10, "N", &o);
    // the signal lives through Q3 and expires unfilled at the end of Q3
    e.apply(T0 + 100, sp("N", "in", 3, 700, T0 + 100)).unwrap();
    // a later Q3 re-hit creates nothing: the one FIRST79 owner of the game is the Q2 signal
    for k in 1..=4 {
        e.apply(T0 + 200 * k, qt("N", 0, 60, 62, T0 + 200 * k))
            .unwrap();
        let a = e
            .apply(T0 + 200 * k + 1, qt("N", 0, 80, 82, T0 + 200 * k + 1))
            .unwrap();
        assert!(
            submit_of(&a, OrderRole::Entry).is_none() || lane_of(&e, "N") == LaneId::NbaFirst79Q2_4
        );
    }
    assert_eq!(lane_of(&e, "N"), LaneId::NbaFirst79Q2_4);
    assert_eq!(
        e.games["N"].first_touch.as_ref().unwrap().lane,
        Some(LaneId::NbaFirst79Q2_4)
    );
    // end of Q3: expired unfilled, the game stays consumed and the 6% lane never appears
    let acts = e
        .apply(T0 + 5_000, sp("N", "in", 3, 0, T0 + 5_000))
        .unwrap();
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
    cancel(&mut e, T0 + 5_100, "N", &o.client_order_id, o.count);
    assert_eq!(trade(&e, "N").entry_state, EntryState::EntryExpiredUnfilled);
    assert_eq!(lane_of(&e, "N"), LaneId::NbaFirst79Q2_4);
}

#[test]
fn nba_q3_standalone_is_six_percent_three_units_and_q1_q4_only_consume() {
    let mut e = engine();
    pregame(&mut e, "N", Sport::NBA, T0);
    touch(&mut e, "N", 3, 600, T0, 78, 80);
    assert_eq!(lane_of(&e, "N"), LaneId::NbaFirst79Q3_6);
    assert_eq!(
        trade(&e, "N").budget.acquisition_budget_cents,
        EQUITY * 600 / 10_000
    );
    assert_eq!(lane_units(&e.policy, trade(&e, "N")), 3);
    for (p, c) in [(1u8, 300u16), (4, 600)] {
        let mut e = engine();
        pregame(&mut e, "X", Sport::NBA, T0);
        let a = touch(&mut e, "X", p, c, T0, 78, 80);
        assert!(submit_of(&a, OrderRole::Entry).is_none(), "P{p}");
        assert!(e.games["X"].trade.is_none());
        assert_eq!(
            e.games["X"].first_touch.as_ref().unwrap().lane,
            None,
            "consumed"
        );
    }
}

#[test]
fn ncaab_h1_second_ten_signal_fills_in_h2_stays_h1_four_percent_and_blocks_h2() {
    let mut e = engine();
    pregame(&mut e, "C", Sport::NCAAB, T0);
    let a = touch(&mut e, "C", 1, 500, T0, 78, 80); // H1, second ten minutes
    let o = submit_of(&a, OrderRole::Entry).expect("entry");
    assert_eq!(lane_of(&e, "C"), LaneId::NcaabFirst79H1Second10_4);
    rest(&mut e, T0 + 10, "C", &o);
    // half time and the first ten minutes of H2 keep the signal alive
    for (k, (p, c)) in [(1u8, 0u16), (2, 1200), (2, 1000)].into_iter().enumerate() {
        let at = T0 + 1_000 * (k as i64 + 1);
        let acts = e.apply(at, sp("C", "in", p, c, at)).unwrap();
        assert!(
            !acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
            "{p} {c}"
        );
    }
    fill(
        &mut e,
        T0 + 9_000,
        "C",
        &o.client_order_id,
        o.count,
        78,
        "f1",
    );
    let t = trade(&e, "C");
    assert_eq!(t.lane, LaneId::NcaabFirst79H1Second10_4);
    assert_eq!(t.budget.acquisition_budget_cents, EQUITY * 400 / 10_000);
    assert_eq!(lane_units(&e.policy, t), 2);
    // an H2 re-hit cannot create a 6% owner
    e.apply(T0 + 9_100, qt("C", 0, 60, 62, T0 + 9_100)).unwrap();
    e.apply(T0 + 9_200, qt("C", 0, 80, 82, T0 + 9_200)).unwrap();
    assert_eq!(lane_of(&e, "C"), LaneId::NcaabFirst79H1Second10_4);
    assert_eq!(orders_of(trade(&e, "C"), OrderRole::Entry).len(), 1);
}

// ------------------------------------------------------------------- entry range and policy

fn staged_price(e: &Engine, id: &str) -> Option<u16> {
    latest_entry(trade(e, id)).map(|o| o.spec.price_cents)
}

/// Drive one cancel -> reconcile -> restage cycle after the book moved; returns the new order.
fn reprice(e: &mut Engine, id: &str, at: i64, bid: u16, ask: u16) -> Option<OrderSpec> {
    let cur_rec = latest_entry(trade(e, id)).unwrap();
    let cur = cur_rec.spec.clone();
    let remaining = cur.count - cur_rec.confirmed_filled();
    let acts = e.apply(at, qt(id, 0, bid, ask, at)).unwrap();
    if !acts.iter().any(|a| matches!(a, Action::Cancel { .. })) {
        return None;
    }
    let after = cancel(e, at + 1, id, &cur.client_order_id, remaining);
    submit_of(&after, OrderRole::Entry).inspect(|o| rest(e, at + 3, id, o))
}

#[test]
fn entry_joins_the_best_bid_inside_77_to_83_and_follows_the_book_up_and_down() {
    let mut e = engine();
    pregame(&mut e, "N", Sport::NBA, T0);
    let a = touch(&mut e, "N", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    assert_eq!(o.price_cents, 78, "joins the best bid");
    rest(&mut e, T0 + 1, "N", &o);
    // up: the book strengthens
    let o2 = reprice(&mut e, "N", T0 + 1_000, 80, 82).expect("repriced up");
    assert_eq!(o2.price_cents, 80);
    // down: the book deteriorates; a legal maker order at 77 is allowed (no monotone-up rule)
    let o3 = reprice(&mut e, "N", T0 + 2_000, 77, 79).expect("repriced down");
    assert_eq!(o3.price_cents, 77);
    // below 77: post 77 if there is maker room (ask 79)
    let o4 = reprice(&mut e, "N", T0 + 3_000, 74, 79);
    assert!(
        o4.is_none() || o4.as_ref().unwrap().price_cents == 77,
        "{o4:?}"
    );
}

#[test]
fn entry_never_exceeds_83_never_crosses_the_ask_and_needs_maker_room() {
    let mut e = engine();
    pregame(&mut e, "N", Sport::NBA, T0);
    let a = touch(&mut e, "N", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 1, "N", &o);
    // bid 85 / ask 86 is alive (ask <= 86) but the entry is capped at 83
    let o2 = reprice(&mut e, "N", T0 + 1_000, 85, 86).expect("repriced");
    assert_eq!(o2.price_cents, 83);
    for (bid, ask, want) in [
        (83u16, 84u16, Some(83u16)),
        (82, 83, Some(82)),
        (80, 81, Some(80)),
    ] {
        assert_eq!(
            entry_target(&Quote {
                side: 0,
                bid,
                ask,
                receive_ms: 0,
                exchange_ms: None
            }),
            want,
            "{bid}/{ask}"
        );
    }
    // ask <= 77 leaves no legal maker price: nothing is posted
    assert_eq!(
        entry_target(&Quote {
            side: 0,
            bid: 76,
            ask: 77,
            receive_ms: 0,
            exchange_ms: None
        }),
        None
    );
    assert_eq!(
        entry_target(&Quote {
            side: 0,
            bid: 70,
            ask: 77,
            receive_ms: 0,
            exchange_ms: None
        }),
        None
    );
    assert_eq!(
        entry_target(&Quote {
            side: 0,
            bid: 70,
            ask: 78,
            receive_ms: 0,
            exchange_ms: None
        }),
        Some(77)
    );
    for (bid, ask) in [(60u16, 90u16), (79, 82), (84, 85)] {
        let p = entry_target(&Quote {
            side: 0,
            bid,
            ask,
            receive_ms: 0,
            exchange_ms: None,
        });
        if let Some(p) = p {
            assert!((77..=83).contains(&p) && p < ask);
        }
    }
}

#[test]
fn a_flickering_book_cannot_replace_the_entry_faster_than_the_anti_thrash_dwell() {
    let mut e = engine();
    pregame(&mut e, "N", Sport::NBA, T0);
    let a = touch(&mut e, "N", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 1, "N", &o);
    // 100 ms after the order: the book moved, but the dwell (250 ms) has not elapsed
    let acts = e.apply(T0 + 100, qt("N", 0, 80, 82, T0 + 100)).unwrap();
    assert!(
        !acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    // after the dwell the replacement is allowed
    let acts = e.apply(T0 + 300, qt("N", 0, 80, 82, T0 + 300)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    assert_eq!(e.policy.entry_reprice_ms, 250);
}

#[test]
fn a_replacement_uses_the_remaining_budget_and_never_duplicates_exposure() {
    let mut e = engine();
    pregame(&mut e, "N", Sport::NBA, T0);
    let a = touch(&mut e, "N", 3, 600, T0, 78, 80);
    let o = submit_of(&a, OrderRole::Entry).unwrap();
    rest(&mut e, T0 + 1, "N", &o);
    fill(&mut e, T0 + 2, "N", &o.client_order_id, 10, 78, "f1");
    let o2 = reprice(&mut e, "N", T0 + 1_000, 81, 83).expect("repriced after a partial fill");
    let t = trade(&e, "N");
    let spent: i64 = 10 * 78 * 100 + 70; // approx: 10 contracts at 78
    let budget_cc = (t.budget.acquisition_budget_cents as i64) * 100;
    assert!(
        i64::from(o2.count) * 81 * 100 <= budget_cc - spent + 10_000,
        "remaining budget only"
    );
    assert!(
        o2.count + 10 < o.count + 10,
        "fewer contracts than a fresh order at the higher price"
    );
    // exactly one working entry order at any time
    assert_eq!(live_orders(t, OrderRole::Entry).len(), 1);
}
