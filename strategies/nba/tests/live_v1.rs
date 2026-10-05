use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, OrderEvent, OrderRole, live_v1::*,
};
fn policy() -> Policy {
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
        emergency_start_cents: Some(1),
        emergency_floor_cents: Some(1),
        fee_model: FeeModel::new(
            FeeType::QuadraticWithMakerFees,
            1000,
            BalancePrecision::Cent,
        ),
        fee_version: "TEST_ONLY".into(),
        loss: Default::default(),
    }
}
fn mapping(sport: Sport, p5: bool) -> Mapping {
    Mapping {
        event_id: "game".into(),
        sport,
        tickers: ["A".into(), "B".into()],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: if p5 { Some("fixture".into()) } else { None },
        both_p5: p5,
        complement_evidence: "fixture".into(),
    }
}
fn sports(status: &str, period: u8, clock: u16, at: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: "game".into(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: at,
            provider_ms: None,
        },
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
fn account(equity: u64, at: i64) -> Input {
    Input::Account {
        clean: true,
        cash_centicents: equity as i64 * 100,
        equity_cents: equity,
        snapshot_id: format!("account-{at}"),
        observed_ms: at,
    }
}
fn ready(equity: u64, sport: Sport, p5: bool) -> Engine {
    let mut e = Engine::new(policy(), 0).unwrap();
    e.apply(1000, account(equity, 1000)).unwrap();
    e.apply(
        1000,
        Input::Register {
            mapping: mapping(sport, p5),
        },
    )
    .unwrap();
    e.apply(1000, sports("pre", 0, 0, 1000)).unwrap();
    e.apply(1000, quote(0, 50, 52, 1000)).unwrap();
    e.apply(1000, quote(1, 48, 50, 1000)).unwrap();
    e.apply(1000, sports("pre", 0, 0, 1000)).unwrap();
    e
}
#[test]
fn same_policy_and_lifecycle_at_twenty_and_twenty_thousand() {
    let mut counts = Vec::new();
    for equity in [2000, 2_000_000] {
        let mut e = ready(equity, Sport::NBA, false);
        e.apply(1000, sports("in", 3, 700, 1000)).unwrap();
        let a = e.apply(1000, quote(0, 78, 80, 1000)).unwrap();
        let order = a
            .iter()
            .find_map(|x| match x {
                Action::Submit { order, .. } => Some(order.clone()),
                _ => None,
            })
            .expect("no order");
        assert_eq!(order.role, OrderRole::Entry);
        assert_eq!(order.price_cents, 78);
        assert!(order.post_only);
        let budget = e.epochs.as_ref().unwrap().active().trade_budget_cents;
        let fees = e
            .policy
            .fee_model
            .order_fee_centicents(momento_strategy_nba::Liquidity::Maker, order.count, 78)
            .unwrap();
        assert!(i64::from(order.count) * 7800 + fees <= budget as i64 * 100);
        counts.push(order.count);
        e.apply(
            1000,
            Input::Order {
                event_id: "game".into(),
                client_order_id: order.client_order_id.clone(),
                evidence: OrderEvent::Sending,
            },
        )
        .unwrap();
        e.apply(
            1000,
            Input::Order {
                event_id: "game".into(),
                client_order_id: order.client_order_id.clone(),
                evidence: OrderEvent::Acked {
                    venue_order_id: "v".into(),
                    fill_count: 0,
                    remaining_count: order.count,
                },
            },
        )
        .unwrap();
        let actions = e.apply(1001, quote(0, 85, 87, 1001)).unwrap();
        assert!(actions.iter().any(|a| matches!(a, Action::Cancel { .. })));
        // It must not place a replacement while cancellation is unconfirmed.
        assert!(
            !e.apply(1002, Input::Tick)
                .unwrap()
                .iter()
                .any(|a| matches!(a, Action::Submit { .. }))
        );
    }
    assert_eq!(counts[0], 1);
    assert!(counts[1] > 1000);
}
#[test]
fn no_reference_bankroll_and_stale_account_cannot_bootstrap() {
    let mut e = Engine::new(policy(), 0).unwrap();
    assert!(e.epochs.is_none());
    // 200 s old: beyond two reconciliation cycles, so it cannot bootstrap sizing.
    e.apply(200_000, account(2000, 0)).unwrap();
    assert!(e.epochs.is_none());
    assert!(!e.account_clean);
    e.apply(200_000, account(2000, 200_000)).unwrap();
    assert_eq!(e.epochs.as_ref().unwrap().active().trade_budget_cents, 120);
    e.apply(200_001, account(2_000_000, 200_001)).unwrap();
    assert_eq!(e.epochs.as_ref().unwrap().active().trade_budget_cents, 120); // deposits do not bypass frozen epoch
}
#[test]
fn ncaab_requires_both_p5_and_never_retries_a_prior_touch() {
    for p5 in [false, true] {
        let mut e = ready(2000, Sport::NCAAB, p5);
        e.apply(1000, sports("in", 2, 1000, 1000)).unwrap();
        let actions = e.apply(1000, quote(0, 78, 80, 1000)).unwrap();
        assert_eq!(
            actions.iter().any(|a| matches!(a, Action::Submit { .. })),
            p5
        );
    }
    let mut e = ready(2000, Sport::NBA, false);
    e.apply(1000, sports("in", 1, 700, 1000)).unwrap();
    e.apply(1000, quote(0, 78, 80, 1000)).unwrap();
    e.apply(1000, sports("in", 3, 700, 1000)).unwrap();
    assert!(
        !e.apply(1000, quote(0, 79, 81, 1000))
            .unwrap()
            .iter()
            .any(|a| matches!(a, Action::Submit { .. }))
    );
}
#[test]
fn gap_and_stale_pregame_cannot_create_a_second_chance() {
    let mut e = ready(2000, Sport::NBA, false);
    e.apply(
        1000,
        Input::Gap {
            reason: "disconnect".into(),
        },
    )
    .unwrap();
    e.apply(1000, sports("in", 3, 700, 1000)).unwrap();
    assert!(matches!(
        &e.apply(1000, quote(0, 78, 80, 1000)).unwrap()[0],
        Action::Block { .. }
    ));
    // A stale PRE state is not proof the game started: the high quote is unverifiable, it does
    // not burn FIRST79, and nothing is admitted from it (see tests/first79_pregame.rs).
    let mut e = ready(2000, Sport::NBA, false);
    e.apply(7000, quote(0, 78, 80, 7000)).unwrap();
    assert!(e.games["game"].first_touch.is_none());
    assert!(e.games["game"].trade.is_none());
    assert_eq!(e.games["game"].unverified_touch_ms, Some(7000));
}

fn submits(a: &[Action]) -> usize {
    a.iter()
        .filter(|a| matches!(a, Action::Submit { .. }))
        .count()
}

/// Exact threshold on integer cents: midpoint 78.5 (157) no, 79.00 (158) yes. No floats.
#[test]
fn first79_exact_threshold_78_5_vs_79() {
    for (bid, ask, enters) in [
        (78u16, 79u16, false), // 78.5
        (77, 80, false),       // 78.5
        (76, 81, false),       // 78.5
        (78, 80, true),        // 79.0
        (79, 80, true),        // 79.5
    ] {
        let mut e = ready(2000, Sport::NBA, false);
        e.apply(1000, sports("in", 3, 700, 1000)).unwrap();
        e.apply(1000, quote(1, 20, 22, 1000)).unwrap();
        let acts = e.apply(1000, quote(0, bid, ask, 1000)).unwrap();
        assert_eq!(
            e.games["game"].first_touch.is_some(),
            enters,
            "bid={bid} ask={ask}"
        );
        assert_eq!(submits(&acts) == 1, enters, "bid={bid} ask={ask}");
    }
}

/// Climb 73,74,76,78,79: exactly one admission, and a repeat of the same quote adds no order.
#[test]
fn first79_climb_admits_once_and_duplicates_are_inert() {
    let mut e = ready(2000, Sport::NBA, false);
    e.apply(1000, sports("in", 3, 700, 1000)).unwrap();
    e.apply(1000, quote(1, 20, 22, 1000)).unwrap();
    let mut total = 0;
    for mid in [73u16, 74, 76, 78, 79] {
        total += submits(&e.apply(1000, quote(0, mid - 1, mid + 1, 1000)).unwrap());
    }
    assert_eq!(total, 1);
    for _ in 0..5 {
        assert_eq!(submits(&e.apply(1000, quote(0, 78, 80, 1000)).unwrap()), 0);
    }
    assert_eq!(e.games["game"].trade.as_ref().unwrap().book.orders.len(), 1);
}

/// §8 window edges: Q3 (late lane) and Q2 (early lane) clock>0 admit; 0:00, halftime, Q1, Q4 do not.
#[test]
fn first79_eligibility_window_edges() {
    for (status, period, clock, enters) in [
        ("in", 3u8, 720u16, true),
        ("in", 3, 0, false), // Q3 has ended at 0:00: no entry (owner rule)
        ("in", 3, 721, false),
        ("in", 2, 1, true),   // Q2 with 0:01 left: NBA_FIRST79_Q2_4
        ("in", 2, 720, true), // Q2 start
        ("in", 2, 0, false),  // Q2 clock 0:00 = halftime/intermission: outside, game consumed
        ("in", 2, 721, false),
        ("in", 1, 300, false), // Q1
        ("halftime", 3, 720, false),
        ("in", 4, 700, false),
    ] {
        let mut e = ready(2000, Sport::NBA, false);
        e.apply(1000, sports(status, period, clock, 1000)).unwrap();
        e.apply(1000, quote(1, 20, 22, 1000)).unwrap();
        let acts = e.apply(1000, quote(0, 78, 80, 1000)).unwrap();
        assert_eq!(submits(&acts) == 1, enters, "{status} P{period} {clock}");
    }
}

/// §8 late attachment: first book seen mid-Q3 already at 81 with no earlier history → no entry.
#[test]
fn first79_late_attachment_without_history_never_enters() {
    let mut e = Engine::new(policy(), 0).unwrap();
    e.apply(1000, account(2000, 1000)).unwrap();
    e.apply(
        1000,
        Input::Register {
            mapping: mapping(Sport::NBA, false),
        },
    )
    .unwrap();
    e.apply(1000, sports("in", 3, 400, 1000)).unwrap();
    e.apply(1000, quote(1, 18, 20, 1000)).unwrap();
    let acts = e.apply(1000, quote(0, 80, 82, 1000)).unwrap();
    assert_eq!(submits(&acts), 0);
    assert!(e.games["game"].trade.is_none());
}
