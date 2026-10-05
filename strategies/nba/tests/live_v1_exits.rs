use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, Fill, OrderEvent, OrderRole, OrderStatus, Residual,
    VenueStatus, live_v1::*,
};

fn policy(floor: Option<u16>) -> Policy {
    Policy {
        quote_max_age_ms: 5000,
        sports_max_age_ms: 5000,
        account_max_age_ms: 120_000,
        max_quote_gap_ms: 30_000,
        max_filled_trades_per_session: 20,
        lanes: Default::default(),
        session_start_hour_la: 4,
        hedge_reserve_bps: 600,
        entry_abandon_mid2: 170,
        hedge_soft_timeout_ms: 15_000,
        hedge_hard_timeout_ms: 60_000,
        hedge_ceiling_cents: 74,
        hedge_reprice_ms: 50,
        hedge_stale_ms: 20_000,
        entry_reprice_ms: 250,
        emergency_start_cents: floor,
        emergency_floor_cents: floor,
        fee_model: FeeModel::new(
            FeeType::QuadraticWithMakerFees,
            1000,
            BalancePrecision::Cent,
        ),
        fee_version: "TEST_ONLY".into(),
        loss: Default::default(),
    }
}

fn mapping() -> Mapping {
    Mapping {
        event_id: "game".into(),
        sport: Sport::NBA,
        tickers: ["A".into(), "B".into()],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: None,
        both_p5: false,
        complement_evidence: "fixture".into(),
    }
}

fn quote(side: usize, bid: u16, ask: u16, at: i64) -> Input {
    Input::Quote {
        event_id: "game".into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: at,
            exchange_ms: Some(at),
        },
    }
}

/// Settle hedge/emergency intents only after `emergency` is already set.
/// Settling earlier re-queues a replacement hedge.
fn settle_open_intents(e: &mut Engine, at: i64) {
    for _ in 0..8 {
        let open: Vec<(String, OrderStatus, u32, OrderRole)> = e
            .games
            .get("game")
            .and_then(|g| g.trade.as_ref())
            .map(|t| {
                t.book
                    .orders
                    .iter()
                    .filter(|o| !o.is_settled())
                    .map(|o| {
                        (
                            o.spec.client_order_id.clone(),
                            o.status.clone(),
                            o.potential_additional().max(o.spec.count),
                            o.spec.role,
                        )
                    })
                    .collect()
            })
            .unwrap_or_default();
        if open.is_empty() {
            return;
        }
        for (id, status, remaining, role) in open {
            if role == OrderRole::Entry && matches!(status, OrderStatus::Filled) {
                continue;
            }
            match status {
                OrderStatus::Staged | OrderStatus::Sending => {
                    let _ = e.apply(
                        at,
                        Input::Order {
                            event_id: "game".into(),
                            client_order_id: id,
                            evidence: OrderEvent::LocalRefusal {
                                reason: "fixture_not_sent".into(),
                            },
                        },
                    );
                }
                OrderStatus::Resting => {
                    let _ = e.apply(
                        at,
                        Input::Order {
                            event_id: "game".into(),
                            client_order_id: id.clone(),
                            evidence: OrderEvent::CancelSent,
                        },
                    );
                    let _ = e.apply(
                        at,
                        Input::Order {
                            event_id: "game".into(),
                            client_order_id: id,
                            evidence: OrderEvent::CancelAcked {
                                reduced_by: remaining,
                            },
                        },
                    );
                }
                _ => {}
            }
        }
    }
}

fn fill_entry(e: &mut Engine, equity_cents: u64, at: i64) -> u32 {
    e.apply(at, Input::Register { mapping: mapping() }).unwrap();
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: equity_cents as i64 * 100,
            equity_cents,
            snapshot_id: "s".into(),
            observed_ms: at,
        },
    )
    .unwrap();
    e.apply(
        at,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "pre".into(),
                period: 0,
                clock_seconds: 0,
                scores: [0, 0],
                received_ms: at,
                provider_ms: Some(at),
            },
        },
    )
    .unwrap();
    e.apply(at, quote(0, 50, 52, at)).unwrap();
    e.apply(at, quote(1, 48, 50, at)).unwrap();
    e.apply(
        at,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "pre".into(),
                period: 0,
                clock_seconds: 0,
                scores: [0, 0],
                received_ms: at,
                provider_ms: Some(at),
            },
        },
    )
    .unwrap();
    e.apply(
        at,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "in".into(),
                period: 3,
                clock_seconds: 700,
                scores: [0, 0],
                received_ms: at,
                provider_ms: Some(at),
            },
        },
    )
    .unwrap();
    // Keep the opponent bid below the stop thresholds so the fill does not immediately arm the hedge.
    e.apply(at, quote(1, 20, 22, at)).unwrap();
    let actions = e.apply(at, quote(0, 78, 80, at)).unwrap();
    let Some(Action::Submit { order, .. }) =
        actions.iter().find(|a| matches!(a, Action::Submit { .. }))
    else {
        panic!("{actions:?}")
    };
    let id = order.client_order_id.clone();
    let count = order.count;
    e.apply(
        at,
        Input::Order {
            event_id: "game".into(),
            client_order_id: id.clone(),
            evidence: OrderEvent::Sending,
        },
    )
    .unwrap();
    e.apply(
        at,
        Input::Order {
            event_id: "game".into(),
            client_order_id: id.clone(),
            evidence: OrderEvent::Acked {
                venue_order_id: "v".into(),
                fill_count: 0,
                remaining_count: count,
            },
        },
    )
    .unwrap();
    e.apply(
        at,
        Input::Order {
            event_id: "game".into(),
            client_order_id: id,
            evidence: OrderEvent::Fill(Fill {
                fill_id: "f1".into(),
                count,
                yes_price_centicents: 7800,
                is_taker: Some(false),
                fee_centicents: None,
                ts: at,
            }),
        },
    )
    .unwrap();
    count
}

/// B book plus the consistent A book (A bid = 100 - B ask, A ask = 100 - B bid). A static A book
/// beside a moving B is an inconsistent market, which the economic ceiling rightly refuses to pair.
fn book_b(e: &mut Engine, at: i64, bid: u16, ask: u16) -> Vec<Action> {
    e.apply(at, quote(0, 100 - ask, 100 - bid, at)).unwrap();
    e.apply(at, quote(1, bid, ask, at)).unwrap()
}

/// B best bid reaches 75 after the stop trigger at `trigger_at`: the passive hedge is stopped and the
/// direct-exit ladder takes over. Returns the engine time reached.
fn after_hard_timeout(e: &mut Engine, trigger_at: i64) -> i64 {
    let at = trigger_at + 1_000;
    let _ = book_b(e, at, 75, 77);
    at
}

fn trigger_hedge(e: &mut Engine, at: i64) {
    book_b(e, at, 36, 38);
    assert!(
        e.games["game"]
            .trade
            .as_ref()
            .unwrap()
            .hedge_trigger_ms
            .is_some()
    );
}

#[test]
fn rising_b_never_abandons_the_hedge_by_itself_it_reprices_up() {
    for equity in [2000u64, 2_000_000] {
        let mut e = Engine::new(policy(None), 0).unwrap();
        let qty = fill_entry(&mut e, equity, 1000);
        // stop trigger at B 36/38 (A filled at 78, LOW bucket, stop B34): the hedge joins the current
        // best bid, 36, for the whole residual
        let acts = e.apply(1000, quote(0, 62, 64, 1000)).unwrap();
        let _ = acts;
        let acts = e.apply(1000, quote(1, 36, 38, 1000)).unwrap();
        let h = acts
            .iter()
            .find_map(|a| match a {
                Action::Submit { order, .. } if order.role == OrderRole::Hedge => {
                    Some(order.clone())
                }
                _ => None,
            })
            .expect("hedge staged at the trigger");
        assert_eq!((h.price_cents, h.count), (36, qty));
        assert!(h.post_only, "the hedge is always post-only");
        order_evt(&mut e, 1000, &h.client_order_id, OrderEvent::Sending).unwrap();
        order_evt(
            &mut e,
            1000,
            &h.client_order_id,
            OrderEvent::Acked {
                venue_order_id: "h".into(),
                fill_count: 0,
                remaining_count: qty,
            },
        )
        .unwrap();
        // B rises 3c over the next seconds (A falls in step): that is NOT an exit trigger
        book_b(&mut e, 2500, 39, 41);
        let t = e.games["game"].trade.as_ref().unwrap();
        assert_eq!(t.exit_kind, ExitKind::None);
        assert!(!t.emergency, "rising B must not abandon the passive hedge");
        // the resting bid (36) was left behind the book, so it is cancelled to be repriced
        assert!(
            t.book
                .orders
                .iter()
                .any(|o| o.spec.role == OrderRole::Hedge)
        );
        order_evt(&mut e, 2501, &h.client_order_id, OrderEvent::CancelSent).unwrap();
        let acts = order_evt(
            &mut e,
            2502,
            &h.client_order_id,
            OrderEvent::CancelAcked { reduced_by: qty },
        )
        .unwrap();
        let re = acts
            .iter()
            .find_map(|a| match a {
                Action::Submit { order, .. } if order.role == OrderRole::Hedge => {
                    Some(order.clone())
                }
                _ => None,
            })
            .expect("repriced hedge for the reconciled residual");
        // followed to the CURRENT best bid
        assert_eq!((re.price_cents, re.count), (39, qty));
    }
}

#[test]
fn b75_is_the_only_economic_exit_trigger() {
    for equity in [2000u64, 2_000_000] {
        let mut e = Engine::new(policy(None), 0).unwrap();
        fill_entry(&mut e, equity, 1000);
        trigger_hedge(&mut e, 1000);
        let kind = |e: &Engine| e.games["game"].trade.as_ref().unwrap().exit_kind;
        for (t, bid) in [(1001, 34), (1002, 50), (1003, 70), (1004, 74)] {
            book_b(&mut e, t, bid, bid + 2);
            assert_eq!(kind(&e), ExitKind::None, "B bid {bid} only follows");
        }
        // falling B is not an exit either: the stop is sticky and the hedge stays alive
        book_b(&mut e, 1005, 20, 22);
        assert_eq!(kind(&e), ExitKind::None);
        book_b(&mut e, 1006, 75, 77);
        assert_eq!(kind(&e), ExitKind::B75Catastrophe);
    }
}

#[test]
fn unresolved_floor_blocks_one_and_thousands() {
    for equity in [2000u64, 2_000_000] {
        let mut e = Engine::new(policy(None), 0).unwrap();
        let qty = fill_entry(&mut e, equity, 1000);
        assert!(qty >= 1);
        trigger_hedge(&mut e, 1000);
        book_b(&mut e, 1001, 75, 77);
        settle_open_intents(&mut e, 1001);
        let actions = e.apply(1002, Input::Tick).unwrap();
        assert!(
            actions.iter().any(|a| matches!(
                a,
                Action::Block { reason, .. } if reason ==
                    "EMERGENCY_PRICE_POLICY_UNRESOLVED"
            )),
            "{actions:?}"
        );
    }
}

#[test]
fn the_hedge_joins_the_current_bid_floors_at_the_stop_and_never_reaches_75() {
    let mut e = Engine::new(policy(None), 0).unwrap();
    fill_entry(&mut e, 2000, 1000);
    trigger_hedge(&mut e, 1000); // A filled at 78 = LOW bucket: stop at B34
    let target = |e: &Engine| e.games["game"].trade.as_ref().unwrap().hedge_target_cents;
    assert_eq!(
        target(&e),
        Some(36),
        "joins the CURRENT best bid, not a stale trigger price"
    );
    // B jumps: the target is the current bid, not a one-cent walk
    book_b(&mut e, 1_100, 45, 47);
    assert_eq!(target(&e), Some(45));
    book_b(&mut e, 1_200, 74, 76);
    assert_eq!(
        target(&e),
        Some(74),
        "capped strictly below the catastrophe boundary"
    );
    // B falls back: the floor (34) holds; at 33/36 a maker order at 34 is legal
    book_b(&mut e, 1_300, 33, 36);
    assert_eq!(target(&e), Some(34));
    // and when no maker price at or above the floor exists the working order simply stays
    book_b(&mut e, 1_400, 30, 32);
    assert_eq!(target(&e), None);
    assert_eq!(
        e.games["game"].trade.as_ref().unwrap().exit_kind,
        ExitKind::None
    );
}

#[test]
fn cancel_then_late_fill_holds_residual() {
    let mut e = Engine::new(policy(None), 0).unwrap();
    let qty = fill_entry(&mut e, 2000, 1000);
    let actions = book_b(&mut e, 1000, 36, 38);
    let hedge = actions
        .iter()
        .find_map(|a| match a {
            Action::Submit { order, .. } if order.role == OrderRole::Hedge => Some(order.clone()),
            _ => None,
        })
        .expect("hedge submit");
    e.apply(
        1000,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge.client_order_id.clone(),
            evidence: OrderEvent::Sending,
        },
    )
    .unwrap();
    e.apply(
        1000,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge.client_order_id.clone(),
            evidence: OrderEvent::Acked {
                venue_order_id: "h".into(),
                fill_count: 0,
                remaining_count: hedge.count,
            },
        },
    )
    .unwrap();
    // B rises: the resting bid is left behind, so it is cancelled and repriced (never abandoned)
    let actions = book_b(&mut e, 2500, 37, 39);
    assert!(actions.iter().any(|a| matches!(a, Action::Cancel { .. })));
    e.apply(
        2501,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge.client_order_id.clone(),
            evidence: OrderEvent::CancelSent,
        },
    )
    .unwrap();
    e.apply(
        2502,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge.client_order_id.clone(),
            evidence: OrderEvent::Fill(Fill {
                fill_id: "late".into(),
                count: 1,
                yes_price_centicents: 3500,
                is_taker: Some(false),
                fee_centicents: None,
                ts: 2502,
            }),
        },
    )
    .unwrap();
    e.apply(
        2503,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge.client_order_id,
            evidence: OrderEvent::CancelAcked {
                reduced_by: hedge.count.saturating_sub(1),
            },
        },
    )
    .unwrap();
    let t = e.games["game"].trade.as_ref().unwrap();
    // The late fill is held: fill-derived residual is qty-1 (a repriced hedge may be staged for it).
    assert_eq!(t.book.exposure().unhedged_original, i64::from(qty) - 1);
    assert!(!t.emergency);
}

#[test]
fn no_bid_and_zero_collateral_block() {
    let mut e = Engine::new(policy(None), 0).unwrap();
    e.apply(0, Input::Register { mapping: mapping() }).unwrap();
    e.apply(
        0,
        Input::Account {
            clean: true,
            cash_centicents: 0,
            equity_cents: 0,
            snapshot_id: "empty".into(),
            observed_ms: 0,
        },
    )
    .unwrap();
    e.apply(
        0,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "pre".into(),
                period: 0,
                clock_seconds: 0,
                scores: [0, 0],
                received_ms: 0,
                provider_ms: Some(0),
            },
        },
    )
    .unwrap();
    e.apply(0, quote(0, 50, 52, 0)).unwrap();
    e.apply(0, quote(1, 48, 50, 0)).unwrap();
    e.apply(
        0,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "pre".into(),
                period: 0,
                clock_seconds: 0,
                scores: [0, 0],
                received_ms: 0,
                provider_ms: Some(0),
            },
        },
    )
    .unwrap();
    e.apply(
        0,
        Input::Sports {
            state: SportsState {
                event_id: "game".into(),
                status: "in".into(),
                period: 3,
                clock_seconds: 700,
                scores: [0, 0],
                received_ms: 0,
                provider_ms: Some(0),
            },
        },
    )
    .unwrap();
    let actions = e.apply(0, quote(0, 78, 80, 0)).unwrap();
    assert!(
        actions.iter().any(|a| match a {
            Action::SizeBelowMinimum {
                remaining_centicents: 0,
                ..
            } => true,
            Action::Block { reason, .. } => {
                reason == "INSUFFICIENT_AVAILABLE_CASH" || reason == "ACCOUNT_UNRECONCILED"
            }
            _ => false,
        }),
        "{actions:?}"
    );
}

fn named_ladder() -> Policy {
    let mut p = policy(Some(1));
    p.emergency_start_cents = Some(25);
    p.emergency_floor_cents = Some(1);
    p
}

#[test]
fn owner_named_emergency_ladder_starts_at_25_and_stops_at_1() {
    assert_eq!(emergency_ioc_cents(25, 1, 0), 25);
    assert_eq!(emergency_ioc_cents(25, 1, 1), 24);
    assert_eq!(emergency_ioc_cents(25, 1, 24), 1);
    assert_eq!(emergency_ioc_cents(25, 1, 25), 1);
    let mut e = Engine::new(named_ladder(), 0).unwrap();
    let qty = fill_entry(&mut e, 2000, 1000);
    assert!(qty >= 1);
    trigger_hedge(&mut e, 1000);
    after_hard_timeout(&mut e, 1000);
    assert!(e.games["game"].trade.as_ref().unwrap().emergency);
    let hedge_id = e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Hedge && !o.is_settled())
        .unwrap()
        .spec
        .client_order_id
        .clone();
    e.apply(
        1001,
        Input::Order {
            event_id: "game".into(),
            client_order_id: hedge_id,
            evidence: OrderEvent::LocalRefusal {
                reason: "fixture_cancel_hedge".into(),
            },
        },
    )
    .unwrap();
    let staged_price = |e: &Engine| {
        e.games["game"]
            .trade
            .as_ref()
            .unwrap()
            .book
            .orders
            .iter()
            .rev()
            .find(|o| o.spec.role == OrderRole::Emergency && !o.is_settled())
            .map(|o| o.spec.price_cents)
    };
    assert_eq!(staged_price(&e), Some(25));
    let id = e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Emergency && !o.is_settled())
        .unwrap()
        .spec
        .client_order_id
        .clone();
    let count = e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .order(&id)
        .unwrap()
        .spec
        .count;
    // The 25c IOC reached the exchange and expired unfilled: that rung is spent.
    sim_ioc(&mut e, 1002, &id, count, 25, 0, "named0");
    assert_eq!(staged_price(&e), Some(24));
}

#[test]
fn residual_never_negative_and_paired_is_min() {
    let mut e = Engine::new(policy(None), 0).unwrap();
    let qty = fill_entry(&mut e, 2000, 1000);
    let exp = e.games["game"].trade.as_ref().unwrap().book.exposure();
    assert_eq!(exp.original_long as u32, qty);
    assert_eq!(exp.opponent_long, 0);
    assert!(exp.unhedged_original >= 0);
}

// ---- §17 cross-race: late hedge fill after the direct-exit IOC is staged, before it is sent ----

fn order_evt(
    e: &mut Engine,
    at: i64,
    id: &str,
    evidence: OrderEvent,
) -> Result<Vec<Action>, String> {
    e.apply(
        at,
        Input::Order {
            event_id: "game".into(),
            client_order_id: id.into(),
            evidence,
        },
    )
}

fn hedge_fill(id: &str, count: u32, at: i64) -> OrderEvent {
    OrderEvent::Fill(Fill {
        fill_id: id.into(),
        count,
        yes_price_centicents: 3500,
        is_taker: Some(false),
        fee_centicents: None,
        ts: at,
    })
}

fn staged_emergency(e: &Engine) -> Option<(String, u32)> {
    e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Emergency && !o.is_settled())
        .map(|o| (o.spec.client_order_id.clone(), o.spec.count))
}

fn open_hedge(e: &mut Engine, n: u32) -> String {
    let acts = book_b(e, 1000, 36, 38);
    let hedge = acts
        .iter()
        .find_map(|a| match a {
            Action::Submit { order, .. } if order.role == OrderRole::Hedge => Some(order.clone()),
            _ => None,
        })
        .expect("hedge submit");
    assert_eq!(hedge.count, n);
    let hid = hedge.client_order_id;
    order_evt(e, 1000, &hid, OrderEvent::Sending).unwrap();
    order_evt(
        e,
        1000,
        &hid,
        OrderEvent::Acked {
            venue_order_id: "h".into(),
            fill_count: 0,
            remaining_count: n,
        },
    )
    .unwrap();
    hid
}

/// Consistent ordering: both B fills (3 then 2) are known before the cancel is acknowledged.
/// The IOC is planned once, from fill evidence: A=n, B=5, residual n-5.
#[test]
fn cross_race_fills_before_cancel_ack_sizes_ioc_from_current_residual() {
    let mut e = Engine::new(named_ladder(), 0).unwrap();
    let n = fill_entry(&mut e, 200_000, 1000);
    assert!(
        n >= 10,
        "fixture needs a position large enough to split: {n}"
    );
    let hid = open_hedge(&mut e, n);
    order_evt(&mut e, 1001, &hid, hedge_fill("b1", 3, 1001)).unwrap();
    let acts = book_b(&mut e, 62_000, 75, 77);
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
    order_evt(&mut e, 1002, &hid, OrderEvent::CancelSent).unwrap();
    assert!(
        staged_emergency(&e).is_none(),
        "no IOC while a hedge is still unsettled"
    );
    order_evt(&mut e, 1003, &hid, hedge_fill("b2", 2, 1003)).unwrap();
    assert!(staged_emergency(&e).is_none());
    order_evt(
        &mut e,
        1004,
        &hid,
        OrderEvent::CancelAcked { reduced_by: n - 5 },
    )
    .unwrap();
    let (_, qty) = staged_emergency(&e).expect("IOC staged");
    assert_eq!(qty, n - 5);
    let exp = e.games["game"].trade.as_ref().unwrap().book.exposure();
    assert_eq!((exp.original_long, exp.opponent_long), (i64::from(n), 5));
}

/// Adversarial ordering: IOC staged from residual n-3, then a late B fill of 2 that contradicts the
/// cancel acknowledgement arrives before the IOC is sent. The staged IOC must be withdrawn: it may
/// never be sent for more than the residual evidence allows, and the ladder step must not advance.
#[test]
fn cross_race_late_hedge_fill_after_ioc_staged_withdraws_the_stale_ioc() {
    let mut e = Engine::new(named_ladder(), 0).unwrap();
    let n = fill_entry(&mut e, 200_000, 1000);
    let hid = open_hedge(&mut e, n);
    order_evt(&mut e, 1001, &hid, hedge_fill("b1", 3, 1001)).unwrap();
    let _ = book_b(&mut e, 62_000, 75, 77);
    order_evt(&mut e, 1002, &hid, OrderEvent::CancelSent).unwrap();
    order_evt(
        &mut e,
        1003,
        &hid,
        OrderEvent::CancelAcked { reduced_by: n - 3 },
    )
    .unwrap();
    let (ioc_id, ioc_qty) = staged_emergency(&e).expect("IOC staged");
    assert_eq!(ioc_qty, n - 3);
    let attempts = e.games["game"].trade.as_ref().unwrap().direct_exit_attempts;
    // Late fill contradicts the cancel ack: the book must not trust either.
    let _ = order_evt(&mut e, 1004, &hid, hedge_fill("b2", 2, 1004));
    let t = e.games["game"].trade.as_ref().unwrap();
    let exp = t.book.exposure();
    assert_eq!(exp.opponent_long, 5, "late fill is recorded as evidence");
    assert!(
        staged_emergency(&e).is_none(),
        "stale staged IOC {ioc_id} must be withdrawn, residual is {}",
        exp.unhedged_original
    );
    assert_eq!(
        t.direct_exit_attempts,
        attempts - 1,
        "withdrawn IOC does not consume a ladder step"
    );
    assert!(matches!(
        t.book.reconciled_residual(),
        Residual::Inconsistent { .. }
    ));
}

// ---- §16 25→1 ladder against a deterministic SIMULATED venue (evidence class: SIMULATED_FILL) ----

/// Put the engine into the direct-exit ladder with the hedge cancelled and no B fills.
fn enter_ladder(n_equity: u64) -> (Engine, u32) {
    let mut e = Engine::new(named_ladder(), 0).unwrap();
    let n = fill_entry(&mut e, n_equity, 1000);
    trigger_hedge(&mut e, 1000);
    after_hard_timeout(&mut e, 1000);
    let hid = e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Hedge && !o.is_settled())
        .map(|o| o.spec.client_order_id.clone())
        .expect("hedge");
    order_evt(
        &mut e,
        1001,
        &hid,
        OrderEvent::LocalRefusal {
            reason: "fixture_hedge_not_sent".into(),
        },
    )
    .unwrap();
    (e, n)
}

fn exposure_of(e: &Engine) -> (i64, i64, i64) {
    let x = e.games["game"].trade.as_ref().unwrap().book.exposure();
    (x.original_long, x.opponent_long, x.unhedged_original)
}

/// Simulated IOC outcome: `filled` contracts execute at the order price, remainder cancelled.
fn sim_ioc(e: &mut Engine, at: i64, id: &str, count: u32, price: u16, filled: u32, tag: &str) {
    assert!(filled <= count);
    order_evt(e, at, id, OrderEvent::Sending).unwrap();
    if filled > 0 {
        order_evt(
            e,
            at,
            id,
            OrderEvent::Fill(Fill {
                fill_id: format!("sim-{tag}"),
                count: filled,
                yes_price_centicents: u32::from(price) * 100,
                is_taker: Some(true),
                fee_centicents: None,
                ts: at,
            }),
        )
        .unwrap();
    }
    order_evt(
        e,
        at,
        id,
        OrderEvent::Acked {
            venue_order_id: format!("v-{tag}"),
            fill_count: filled,
            remaining_count: 0,
        },
    )
    .unwrap();
}

fn price_of(e: &Engine, id: &str) -> u16 {
    e.games["game"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .order(id)
        .unwrap()
        .spec
        .price_cents
}

/// Partials at every level: each IOC is sized from the CURRENT residual and steps one cent down.
#[test]
fn ladder_sizes_each_ioc_from_current_residual_and_steps_one_cent() {
    let (mut e, n) = enter_ladder(200_000);
    let script = [2u32, 1, 4, 0, 3, 7, 0, 5, 11, 2];
    let mut held = i64::from(n);
    for (k, want_fill) in script.iter().enumerate() {
        let (id, count) = staged_emergency(&e).expect("IOC staged");
        assert_eq!(
            i64::from(count),
            held,
            "level {k}: IOC must equal current residual"
        );
        assert_eq!(price_of(&e, &id), 25 - k as u16, "level {k} price");
        let fill = (*want_fill).min(count);
        sim_ioc(
            &mut e,
            2000 + k as i64,
            &id,
            count,
            25 - k as u16,
            fill,
            &format!("{k}"),
        );
        held -= i64::from(fill);
        let (a, b, resid) = exposure_of(&e);
        assert_eq!(
            (a, b, resid),
            (i64::from(n) - (i64::from(n) - held), 0, held)
        );
    }
}

/// Zero fills all the way: each of the 25 rungs (25..=1) is sent exactly once, then the ladder is
/// finished: FLOOR_EXHAUSTED, a P0 block, no further order of any kind.
#[test]
fn ladder_is_finite_25_to_1_then_floor_exhausted_and_never_repeats_the_floor() {
    let (mut e, n) = enter_ladder(200_000);
    let mut prices = Vec::new();
    for k in 0..25 {
        let (id, count) = staged_emergency(&e).unwrap_or_else(|| panic!("rung {k}: IOC staged"));
        assert_eq!(count, n);
        let p = price_of(&e, &id);
        prices.push(p);
        let acts = {
            sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("z{k}"));
            Vec::<Action>::new()
        };
        let _ = acts;
    }
    assert_eq!(
        prices,
        (1..=25u16).rev().collect::<Vec<_>>(),
        "25,24,...,1 once each"
    );
    // after the floor rung: exhausted, nothing staged, however often the engine is poked
    let t = e.games["game"].trade.as_ref().unwrap();
    assert_eq!(t.exit_state, ExitLadderState::FloorExhausted);
    assert!(staged_emergency(&e).is_none());
    let before = e.games["game"].trade.as_ref().unwrap().book.orders.len();
    let mut blocks = 0;
    for k in 0..60 {
        let at = 4000 + k;
        for input in [
            Input::Tick,
            quote(1, 40, 42, at),
            quote(0, 55, 57, at),
            Input::Tick,
        ] {
            let acts = e.apply(at, input).unwrap();
            assert!(
                acts.iter()
                    .all(|a| !matches!(a, Action::Submit { .. } | Action::Cancel { .. })),
                "{acts:?}"
            );
            blocks += acts.iter().filter(|a| matches!(a, Action::Block { reason, .. } if reason == "EXIT_FLOOR_EXHAUSTED")).count();
        }
    }
    assert_eq!(
        e.games["game"].trade.as_ref().unwrap().book.orders.len(),
        before,
        "zero additional orders"
    );
    assert_eq!(blocks, 0, "the P0 block is emitted once, at the transition");
    // the residual stays visible and is never called flat
    assert_eq!(exposure_of(&e).2, i64::from(n));
}

/// Unresolved emergency exposure blocks every new entry in the portfolio.
#[test]
fn an_exhausted_ladder_blocks_new_entries_everywhere() {
    let (mut e, _n) = enter_ladder(200_000);
    for k in 0..25 {
        let (id, count) = staged_emergency(&e).unwrap();
        let p = price_of(&e, &id);
        sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("b{k}"));
    }
    assert_eq!(
        e.games["game"].trade.as_ref().unwrap().exit_state,
        ExitLadderState::FloorExhausted
    );
    // a second game reaches a clean FIRST79 touch
    let at = 9_000_000;
    e.apply(
        at,
        Input::Register {
            mapping: Mapping {
                event_id: "g2".into(),
                tickers: ["A2".into(), "B2".into()],
                ..mapping()
            },
        },
    )
    .unwrap();
    let q = |id: &str, side: usize, bid: u16, ask: u16, t: i64| Input::Quote {
        event_id: id.into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: t,
            exchange_ms: Some(t),
        },
    };
    let sp = |st: &str, per: u8, clk: u16, t: i64| Input::Sports {
        state: SportsState {
            event_id: "g2".into(),
            status: st.into(),
            period: per,
            clock_seconds: clk,
            scores: [0, 0],
            received_ms: t,
            provider_ms: None,
        },
    };
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: 20_000_000,
            equity_cents: 200_000,
            snapshot_id: "s9".into(),
            observed_ms: at,
        },
    )
    .unwrap();
    e.apply(at, sp("pre", 0, 0, at)).unwrap();
    e.apply(at, q("g2", 0, 50, 52, at)).unwrap();
    e.apply(at, q("g2", 1, 48, 50, at)).unwrap();
    e.apply(at, sp("pre", 0, 0, at)).unwrap();
    e.apply(at, sp("in", 3, 700, at)).unwrap();
    e.apply(at, q("g2", 1, 20, 22, at)).unwrap();
    let acts = e.apply(at, q("g2", 0, 78, 80, at)).unwrap();
    assert!(
        acts.iter().all(|a| !matches!(a, Action::Submit { .. })),
        "{acts:?}"
    );
    assert_eq!(
        e.games["g2"].blocker.as_deref(),
        Some("EMERGENCY_EXPOSURE_UNRESOLVED")
    );
}

/// 1c partial fill: the residual after the floor rung is exhausted, never re-sold.
#[test]
fn a_partial_fill_at_the_floor_leaves_a_visible_exhausted_residual() {
    let (mut e, n) = enter_ladder(200_000);
    for k in 0..24 {
        let (id, count) = staged_emergency(&e).unwrap();
        let p = price_of(&e, &id);
        sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("p{k}"));
    }
    let (id, count) = staged_emergency(&e).unwrap();
    assert_eq!(price_of(&e, &id), 1);
    let sold = 1.min(count);
    sim_ioc(&mut e, 3100, &id, count, 1, sold, "floor");
    let t = e.games["game"].trade.as_ref().unwrap();
    assert_eq!(t.exit_state, ExitLadderState::FloorExhausted);
    assert_eq!(exposure_of(&e).2, i64::from(n) - i64::from(sold));
    assert!(staged_emergency(&e).is_none());
}

/// Timeout at the floor: UNKNOWN stays UNKNOWN (no new order); the read then decides.
#[test]
fn a_timeout_at_the_floor_waits_for_the_read_then_exhausts_or_flattens() {
    for late_fill in [0u32, 99] {
        let (mut e, n) = enter_ladder(200_000);
        for k in 0..24 {
            let (id, count) = staged_emergency(&e).unwrap();
            let p = price_of(&e, &id);
            sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("t{k}"));
        }
        let (id, count) = staged_emergency(&e).unwrap();
        assert_eq!(price_of(&e, &id), 1);
        order_evt(&mut e, 3200, &id, OrderEvent::Sending).unwrap();
        order_evt(
            &mut e,
            3201,
            &id,
            OrderEvent::Ambiguous {
                reason: "http timeout".into(),
            },
        )
        .unwrap();
        assert_eq!(
            e.games["game"].trade.as_ref().unwrap().exit_state,
            ExitLadderState::Unknown
        );
        for t in 3202..3210 {
            let acts = e.apply(t, Input::Tick).unwrap();
            assert!(acts.iter().all(|a| !matches!(a, Action::Submit { .. })));
        }
        let filled = late_fill.min(count);
        if filled > 0 {
            order_evt(
                &mut e,
                3300,
                &id,
                OrderEvent::Fill(Fill {
                    fill_id: "late".into(),
                    count: filled,
                    yes_price_centicents: 100,
                    is_taker: Some(true),
                    fee_centicents: None,
                    ts: 3300,
                }),
            )
            .unwrap();
        }
        order_evt(
            &mut e,
            3301,
            &id,
            OrderEvent::Snapshot {
                venue_order_id: "v".into(),
                status: VenueStatus::Canceled,
                fill_count: filled,
                remaining_count: 0,
            },
        )
        .unwrap();
        let t = e.games["game"].trade.as_ref().unwrap();
        if filled >= n {
            assert_eq!(t.exit_state, ExitLadderState::Flat);
        } else {
            assert_eq!(t.exit_state, ExitLadderState::FloorExhausted);
            assert_eq!(exposure_of(&e).2, i64::from(n - filled));
        }
        assert!(staged_emergency(&e).is_none());
    }
}

/// Restart after floor exhaustion (engine state round-trips through serde as the WAL/snapshot does).
#[test]
fn restart_after_floor_exhaustion_does_not_resume_selling() {
    let (mut e, n) = enter_ladder(200_000);
    for k in 0..25 {
        let (id, count) = staged_emergency(&e).unwrap();
        let p = price_of(&e, &id);
        sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("r{k}"));
    }
    let bytes = serde_json::to_vec(&e).unwrap();
    let mut e: Engine = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(
        e.games["game"].trade.as_ref().unwrap().exit_state,
        ExitLadderState::FloorExhausted
    );
    for t in 5000..5100 {
        for input in [Input::Tick, quote(1, 40, 42, t)] {
            let acts = e.apply(t, input).unwrap();
            assert!(acts.iter().all(|a| !matches!(a, Action::Submit { .. })));
        }
    }
    assert_eq!(exposure_of(&e).2, i64::from(n));
}

/// Mid-ladder restart resumes at the correct rung (counted from venue evidence).
#[test]
fn restart_mid_ladder_resumes_at_the_next_rung_not_the_first() {
    let (mut e, _n) = enter_ladder(200_000);
    for k in 0..7 {
        let (id, count) = staged_emergency(&e).unwrap();
        let p = price_of(&e, &id);
        sim_ioc(&mut e, 3000 + k, &id, count, p, 0, &format!("m{k}"));
    }
    let bytes = serde_json::to_vec(&e).unwrap();
    let e: Engine = serde_json::from_slice(&bytes).unwrap();
    let (id, _) = staged_emergency(&e).expect("the next rung is already staged");
    assert_eq!(price_of(&e, &id), 18, "25 - 7 finished rungs");
}

/// An exit that keeps being refused before it reaches the exchange holds with an incident; it
/// neither walks down the ladder nor loops.
#[test]
fn repeated_unsent_exit_orders_hold_instead_of_walking_or_looping() {
    let (mut e, _n) = enter_ladder(200_000);
    let mut blocks = 0;
    for k in 0..12 {
        let Some((id, _)) = staged_emergency(&e) else {
            break;
        };
        assert_eq!(
            price_of(&e, &id),
            25,
            "an unsent attempt never advances the rung (k={k})"
        );
        let acts = order_evt(
            &mut e,
            3000 + k,
            &id,
            OrderEvent::LocalRefusal {
                reason: "LIVE_BOUNDARY_NOT_AUTHORIZED".into(),
            },
        )
        .unwrap();
        blocks += acts.iter().filter(|a| matches!(a, Action::Block { reason, .. } if reason == "EXIT_ORDER_REFUSED_REPEATEDLY")).count();
    }
    assert!(staged_emergency(&e).is_none(), "held");
    assert_eq!(blocks, 1);
    assert_eq!(
        e.games["game"].trade.as_ref().unwrap().exit_state,
        ExitLadderState::ReconciliationRequired
    );
}

/// Randomized ladder: arbitrary fills, zero-fills, timeouts, late fills, duplicate events and
/// restarts. Invariants: prices in [1,25] and never rising, each rung sent at most once, never more
/// sold than the residual, and no order at all once the ladder is exhausted or flat.
#[test]
fn property_the_ladder_is_bounded_monotone_and_never_oversells() {
    for seed in 1..=400u64 {
        let mut r = Rng(0xA5A5_5A5A_1234_5678 ^ seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
        let (mut e, n) = enter_ladder(200_000);
        let mut last_price = 26u16;
        let mut sent_rungs: Vec<u16> = Vec::new();
        let mut sold: i64 = 0;
        for step in 0..400u64 {
            let at = 10_000 + step as i64 * 10;
            if r.below(15) == 0 {
                let bytes = serde_json::to_vec(&e).unwrap();
                e = serde_json::from_slice(&bytes).unwrap();
            }
            let _ = e.apply(at, Input::Tick);
            let t = e.games["game"].trade.as_ref().unwrap();
            let open: Vec<(String, u32, u16, bool)> = t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Emergency && !o.is_settled())
                .map(|o| {
                    (
                        o.spec.client_order_id.clone(),
                        o.spec.count,
                        o.spec.price_cents,
                        matches!(o.status, OrderStatus::Unknown { .. }),
                    )
                })
                .collect();
            let ctx = format!("seed {seed} step {step}");
            for (id, count, price, unknown) in open {
                assert!((1..=25).contains(&price), "{ctx}: price {price}");
                let t = e.games["game"].trade.as_ref().unwrap();
                let first_time = t
                    .book
                    .order(&id)
                    .map(|o| matches!(o.status, OrderStatus::Staged))
                    .unwrap_or(false);
                if first_time {
                    assert!(
                        price <= last_price,
                        "{ctx}: price rose {last_price} -> {price}"
                    );
                    last_price = price;
                    assert!(
                        !sent_rungs.contains(&price)
                            || sent_rungs.iter().filter(|p| **p == price).count()
                                < 1 + MAX_UNSENT_EXIT_ATTEMPTS,
                        "{ctx}: rung {price} repeated"
                    );
                }
                let resid = exposure_of(&e).2;
                assert!(
                    i64::from(count) <= resid.max(0),
                    "{ctx}: IOC {count} exceeds residual {resid}"
                );
                match r.below(6) {
                    0 | 1 => {
                        let f = u32::try_from(r.below(u64::from(count) + 1)).unwrap();
                        sim_ioc(
                            &mut e,
                            at + 1,
                            &id,
                            count,
                            price,
                            f,
                            &format!("{seed}-{step}-{id}"),
                        );
                        sent_rungs.push(price);
                        sold += i64::from(f);
                    }
                    2 if !unknown => {
                        let _ = order_evt(&mut e, at + 1, &id, OrderEvent::Sending);
                        let _ = order_evt(
                            &mut e,
                            at + 2,
                            &id,
                            OrderEvent::Ambiguous {
                                reason: "timeout".into(),
                            },
                        );
                    }
                    3 if unknown => {
                        let f = u32::try_from(r.below(u64::from(count) + 1)).unwrap();
                        if f > 0 {
                            let _ = order_evt(
                                &mut e,
                                at + 3,
                                &id,
                                OrderEvent::Fill(Fill {
                                    fill_id: format!("l{seed}-{step}"),
                                    count: f,
                                    yes_price_centicents: u32::from(price) * 100,
                                    is_taker: Some(true),
                                    fee_centicents: None,
                                    ts: at,
                                }),
                            );
                        }
                        let _ = order_evt(
                            &mut e,
                            at + 4,
                            &id,
                            OrderEvent::Snapshot {
                                venue_order_id: "v".into(),
                                status: VenueStatus::Canceled,
                                fill_count: f,
                                remaining_count: 0,
                            },
                        );
                        sent_rungs.push(price);
                        sold += i64::from(f);
                    }
                    4 => {
                        let _ = order_evt(
                            &mut e,
                            at + 1,
                            &id,
                            OrderEvent::LocalRefusal { reason: "x".into() },
                        );
                    }
                    _ => {}
                }
            }
            let x = e.games["game"].trade.as_ref().unwrap().book.exposure();
            assert!(
                x.unhedged_original >= 0,
                "seed {seed} step {step}: oversold"
            );
            assert_eq!(
                x.original_long,
                i64::from(n) - sold.min(i64::from(n)).max(0),
                "seed {seed} step {step}: A conservation"
            );
        }
        // finish: once flat or exhausted nothing is ever staged again
        let t = e.games["game"].trade.as_ref().unwrap();
        if matches!(
            t.exit_state,
            ExitLadderState::FloorExhausted | ExitLadderState::Flat
        ) {
            assert!(staged_emergency(&e).is_none(), "seed {seed}");
        }
    }
}

/// Timeout at a level: no blind progression until the venue is read; the read decides the next size.
#[test]
fn ladder_timeout_halts_until_snapshot_then_sizes_from_it() {
    let (mut e, n) = enter_ladder(200_000);
    let (id0, c0) = staged_emergency(&e).unwrap();
    sim_ioc(&mut e, 4000, &id0, c0, 25, 0, "t0"); // 25¢: nothing filled
    let (id1, c1) = staged_emergency(&e).unwrap();
    assert_eq!((price_of(&e, &id1), c1), (24, n));
    order_evt(&mut e, 4001, &id1, OrderEvent::Sending).unwrap();
    // HTTP timeout: outcome unknown.
    order_evt(
        &mut e,
        4002,
        &id1,
        OrderEvent::Ambiguous {
            reason: "http timeout".into(),
        },
    )
    .unwrap();
    let t = e.games["game"].trade.as_ref().unwrap();
    let staged_after: Vec<_> = t
        .book
        .orders
        .iter()
        .filter(|o| {
            o.spec.role == OrderRole::Emergency && !o.is_settled() && o.spec.client_order_id != id1
        })
        .collect();
    assert!(
        staged_after.is_empty(),
        "no next IOC while the previous one is UNKNOWN"
    );
    // The venue shows 3 contracts executed at 24¢ before the IOC expired.
    for _ in 0..1 {
        order_evt(
            &mut e,
            4003,
            &id1,
            OrderEvent::Fill(Fill {
                fill_id: "sim-t1".into(),
                count: 3,
                yes_price_centicents: 2400,
                is_taker: Some(true),
                fee_centicents: None,
                ts: 4003,
            }),
        )
        .unwrap();
    }
    order_evt(
        &mut e,
        4004,
        &id1,
        OrderEvent::Snapshot {
            venue_order_id: "v".into(),
            status: VenueStatus::Canceled,
            fill_count: 3,
            remaining_count: 0,
        },
    )
    .unwrap();
    let (id2, c2) = staged_emergency(&e).expect("next IOC after reconciliation");
    assert_eq!((price_of(&e, &id2), c2), (23, n - 3));
}

/// Position reaches zero → ladder stops; nothing further is staged on later ticks or quotes.
#[test]
fn ladder_stops_when_flat() {
    let (mut e, n) = enter_ladder(200_000);
    let (id0, c0) = staged_emergency(&e).unwrap();
    sim_ioc(&mut e, 5000, &id0, c0, 25, 0, "f0");
    let (id1, c1) = staged_emergency(&e).unwrap();
    sim_ioc(&mut e, 5001, &id1, c1, 24, c1, "f1"); // everything sells at 24
    assert_eq!(exposure_of(&e).2, 0, "flat on fill evidence (n={n})");
    assert!(staged_emergency(&e).is_none());
    for at in [5002, 5003] {
        let acts = e.apply(at, quote(1, 40, 42, at)).unwrap();
        assert!(!acts.iter().any(|a| matches!(a, Action::Submit { .. })));
        let acts = e.apply(at, Input::Tick).unwrap();
        assert!(!acts.iter().any(|a| matches!(a, Action::Submit { .. })));
    }
}

// ---- §18 seeded property tests against a ground-truth SIMULATED venue ----
// Deterministic (xorshift), no new dependency, every failure prints its seed.

use std::collections::BTreeMap;

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n.max(1)
    }
}

#[derive(Clone)]
struct VOrder {
    count: u32,
    filled: u32,
    reported: u32,
    open: bool,
    seq: u32,
}

struct Sim {
    e: Engine,
    log: Vec<(i64, Input)>,
    venue: BTreeMap<String, VOrder>,
    now: i64,
    entry_qty: u32,
    emergency_submits: Vec<(u32, i64)>, // (ioc count, residual at stage time)
}

impl Sim {
    fn new(equity: u64) -> Self {
        let mut e = Engine::new(named_ladder(), 0).unwrap();
        let n = fill_entry(&mut e, equity, 1000);
        Sim {
            e,
            log: Vec::new(),
            venue: BTreeMap::new(),
            now: 1100,
            entry_qty: n,
            emergency_submits: Vec::new(),
        }
    }
    fn feed(&mut self, input: Input) -> Result<(), String> {
        self.now += 1;
        self.log.push((self.now, input.clone()));
        let before = exposure_of(&self.e);
        let acts = self.e.apply(self.now, input)?;
        for a in acts {
            if let Action::Submit { order, .. } = a {
                if order.role == OrderRole::Emergency {
                    // residual BEFORE staging = fill-derived A-B of the exposure at this instant
                    let x = exposure_of(&self.e);
                    let _ = before;
                    self.emergency_submits.push((order.count, x.2));
                }
            }
        }
        Ok(())
    }
    fn order(&mut self, id: &str, ev: OrderEvent) {
        let _ = self.feed(Input::Order {
            event_id: "game".into(),
            client_order_id: id.into(),
            evidence: ev,
        });
    }
    fn fill_ev(&self, id: &str, o: &VOrder, k: u32, price: u16, taker: bool) -> OrderEvent {
        OrderEvent::Fill(Fill {
            fill_id: format!("{id}-{}", o.seq),
            count: k,
            yes_price_centicents: u32::from(price) * 100,
            is_taker: Some(taker),
            fee_centicents: None,
            ts: self.now,
        })
    }
    /// One randomized step. Returns false when nothing is left to do.
    fn step(&mut self, r: &mut Rng) {
        let open: Vec<(String, OrderStatus, OrderRole, u32, u16)> = self.e.games["game"]
            .trade
            .as_ref()
            .unwrap()
            .book
            .orders
            .iter()
            .filter(|o| !o.is_settled() && o.spec.role != OrderRole::Entry)
            .map(|o| {
                (
                    o.spec.client_order_id.clone(),
                    o.status.clone(),
                    o.spec.role,
                    o.spec.count,
                    o.spec.price_cents,
                )
            })
            .collect();
        if open.is_empty() || r.below(5) == 0 {
            // opponent quote wanders through hedge / recovery / deterioration territory
            let bid = 20 + r.below(60) as u16;
            self.now += 400;
            let at = self.now + 1;
            // A is the complement of B and both carry the same observation instant
            let _ = self.feed(quote(0, 98 - bid, 100 - bid, at));
            let _ = self.feed(quote(1, bid, bid + 2, at));
            // keep sports fresh so staleness never masks logic
            let at = self.now;
            let _ = self.feed(Input::Sports {
                state: SportsState {
                    event_id: "game".into(),
                    status: "in".into(),
                    period: 3,
                    clock_seconds: 600,
                    scores: [0, 0],
                    received_ms: at,
                    provider_ms: Some(at),
                },
            });
            return;
        }
        let (id, status, role, count, price) = open[r.below(open.len() as u64) as usize].clone();
        let ioc = role == OrderRole::Emergency;
        match status {
            OrderStatus::Staged => {
                if r.below(10) == 0 {
                    self.order(
                        &id,
                        OrderEvent::LocalRefusal {
                            reason: "sim".into(),
                        },
                    );
                } else {
                    self.order(&id, OrderEvent::Sending);
                }
            }
            OrderStatus::Sending => match r.below(10) {
                0 => self.order(
                    &id,
                    OrderEvent::Rejected {
                        http_status: 400,
                        code: "sim".into(),
                    },
                ),
                1 => {
                    // timeout; the venue may or may not have created it
                    if r.below(2) == 0 {
                        let f = if ioc {
                            r.below(u64::from(count) + 1) as u32
                        } else {
                            0
                        };
                        self.venue.insert(
                            id.clone(),
                            VOrder {
                                count,
                                filled: f,
                                reported: 0,
                                open: !ioc,
                                seq: 0,
                            },
                        );
                    }
                    self.order(
                        &id,
                        OrderEvent::Ambiguous {
                            reason: "timeout".into(),
                        },
                    );
                }
                _ => {
                    let mut o = VOrder {
                        count,
                        filled: 0,
                        reported: 0,
                        open: !ioc,
                        seq: 0,
                    };
                    if ioc {
                        o.filled = r.below(u64::from(count) + 1) as u32;
                        if o.filled > 0 {
                            o.seq += 1;
                            let ev = self.fill_ev(&id, &o, o.filled, price, true);
                            self.order(&id, ev.clone());
                            if r.below(3) == 0 {
                                self.order(&id, ev); // duplicate delivery
                            }
                            o.reported = o.filled;
                        }
                        self.order(
                            &id,
                            OrderEvent::Acked {
                                venue_order_id: format!("v-{id}"),
                                fill_count: o.filled,
                                remaining_count: 0,
                            },
                        );
                    } else {
                        self.order(
                            &id,
                            OrderEvent::Acked {
                                venue_order_id: format!("v-{id}"),
                                fill_count: 0,
                                remaining_count: count,
                            },
                        );
                    }
                    self.venue.insert(id, o);
                }
            },
            OrderStatus::Resting | OrderStatus::CancelRequested => {
                let Some(mut o) = self.venue.get(&id).cloned() else {
                    return;
                };
                let remaining = o.count - o.filled;
                if o.open && remaining > 0 && r.below(2) == 0 {
                    let k = 1 + r.below(u64::from(remaining)) as u32;
                    o.filled += k;
                    o.seq += 1;
                    o.reported += k;
                    if o.filled == o.count {
                        o.open = false;
                    }
                    let ev = self.fill_ev(&id, &o, k, price, false);
                    self.venue.insert(id.clone(), o);
                    self.order(&id, ev.clone());
                    if r.below(3) == 0 {
                        self.order(&id, ev);
                    }
                } else if status == OrderStatus::Resting {
                    self.order(&id, OrderEvent::CancelSent);
                } else if o.open || o.filled == o.count || o.reported == o.filled {
                    let reduced_by = o.count - o.filled;
                    o.open = false;
                    self.venue.insert(id.clone(), o);
                    self.order(&id, OrderEvent::CancelAcked { reduced_by });
                }
            }
            OrderStatus::Unknown { .. } => match self.venue.get(&id).cloned() {
                None => self.order(&id, OrderEvent::NotFoundOnVenue),
                Some(mut o) => {
                    if o.reported < o.filled {
                        o.seq += 1;
                        let k = o.filled - o.reported;
                        o.reported = o.filled;
                        let ev = self.fill_ev(&id, &o, k, price, ioc);
                        self.venue.insert(id.clone(), o.clone());
                        self.order(&id, ev);
                    }
                    let st = if o.open {
                        VenueStatus::Resting
                    } else if o.filled == o.count {
                        VenueStatus::Executed
                    } else {
                        VenueStatus::Canceled
                    };
                    self.order(
                        &id,
                        OrderEvent::Snapshot {
                            venue_order_id: format!("v-{id}"),
                            status: st,
                            fill_count: o.filled,
                            remaining_count: if o.open { o.count - o.filled } else { 0 },
                        },
                    );
                }
            },
            _ => {}
        }
    }
}

fn state_fingerprint(e: &Engine) -> String {
    let t = e.games["game"].trade.as_ref().unwrap();
    let statuses: Vec<String> = t
        .book
        .orders
        .iter()
        .map(|o| {
            format!(
                "{}:{:?}:{}",
                o.spec.client_order_id,
                o.status,
                o.confirmed_filled()
            )
        })
        .collect();
    format!("{:?}|{}", exposure_of(e), statuses.join(","))
}

#[test]
fn property_conservation_and_exit_never_exceed_residual() {
    // Coverage guard: the generator must actually reach the states the invariants are about.
    let (mut iocs, mut hedged, mut unknowns, mut flat_after_exit, mut partial_iocs) =
        (0usize, 0usize, 0usize, 0usize, 0usize);
    for seed in 1..=300u64 {
        let mut r = Rng(0x9E37_79B9_7F4A_7C15 ^ seed.wrapping_mul(0xD1B5_4A32_D192_ED03));
        let mut s = Sim::new(200_000);
        for step in 0..250 {
            s.step(&mut r);
            let t = s.e.games["game"].trade.as_ref().unwrap();
            let x = t.book.exposure();
            let ctx = format!("seed {seed} step {step}");
            assert!(
                t.book
                    .orders
                    .iter()
                    .all(|o| !matches!(o.status, OrderStatus::Inconsistent { .. })),
                "{ctx}: a truthful venue must never drive an order Inconsistent"
            );
            assert!(
                x.original_long >= 0 && x.opponent_long >= 0,
                "{ctx}: negative leg {x:?}"
            );
            assert_eq!(
                x.hedged_pairs,
                x.original_long.min(x.opponent_long),
                "{ctx}: paired = min(A,B)"
            );
            assert!(
                x.original_long <= i64::from(s.entry_qty),
                "{ctx}: sold more than entered / bought phantom A"
            );
            let resid = (x.original_long - x.opponent_long).max(0);
            assert_eq!(
                x.unhedged_original.max(0),
                resid,
                "{ctx}: residual_A = max(0, A-B)"
            );
            if x.opponent_long > 0 {
                hedged += 1;
            }
            if t.book
                .orders
                .iter()
                .any(|o| matches!(o.status, OrderStatus::Unknown { .. }))
            {
                unknowns += 1;
            }
        }
        {
            let t = s.e.games["game"].trade.as_ref().unwrap();
            let sold: u32 = t
                .book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Emergency)
                .map(|o| o.confirmed_filled())
                .sum();
            if sold > 0 && exposure_of(&s.e).2 == 0 {
                flat_after_exit += 1;
            }
            partial_iocs += t
                .book
                .orders
                .iter()
                .filter(|o| {
                    o.spec.role == OrderRole::Emergency
                        && o.confirmed_filled() > 0
                        && o.confirmed_filled() < o.spec.count
                })
                .count();
        }
        iocs += s.emergency_submits.len();
        for (cnt, resid) in &s.emergency_submits {
            assert!(
                i64::from(*cnt) <= *resid,
                "seed {seed}: IOC {cnt} > residual {resid} at stage time"
            );
        }
    }
    eprintln!(
        "coverage: iocs={iocs} hedged_steps={hedged} unknown_steps={unknowns} flat_after_exit_seeds={flat_after_exit} partial_iocs={partial_iocs}"
    );
    assert!(
        iocs >= 200 && hedged >= 500 && unknowns >= 100 && partial_iocs >= 50,
        "generator too weak: {iocs} {hedged} {unknowns} {partial_iocs}"
    );
}
#[test]
fn property_replaying_the_same_stream_converges_to_the_same_state() {
    for seed in 1..=100u64 {
        let mut r = Rng(0xA5A5_5A5A_1234_5678 ^ seed.wrapping_mul(0x9E37_79B9));
        let mut s = Sim::new(200_000);
        for _ in 0..200 {
            s.step(&mut r);
        }
        let want = state_fingerprint(&s.e);
        // Replay from an identical starting engine.
        let mut e = Engine::new(named_ladder(), 0).unwrap();
        fill_entry(&mut e, 200_000, 1000);
        for (at, input) in &s.log {
            let _ = e.apply(*at, input.clone());
        }
        assert_eq!(state_fingerprint(&e), want, "seed {seed}: replay diverged");
        // Replaying every event twice (duplicate delivery of the whole stream's order evidence)
        // must not change holdings.
        let held = exposure_of(&e);
        for (at, input) in &s.log {
            if matches!(
                input,
                Input::Order {
                    evidence: OrderEvent::Fill(_),
                    ..
                }
            ) {
                let _ = e.apply(*at, input.clone());
            }
        }
        assert_eq!(
            exposure_of(&e),
            held,
            "seed {seed}: duplicate fills changed holdings"
        );
    }
}
