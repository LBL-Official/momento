//! FIRST79_LIVE_V2 owner-resolved production policy, pinned at engine level.
//! Evidence class: FIXTURE / SIMULATED_FILL.
use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, Fill, OrderEvent, OrderRole, OrderStatus, live_v1::*,
};

fn policy() -> Policy {
    Policy {
        quote_max_age_ms: 5000,
        sports_max_age_ms: 5000,
        account_max_age_ms: 120_000,
        max_filled_trades_per_session: 20,
        lanes: Default::default(),
        session_start_hour_la: 4,
        hedge_reserve_bps: 600,
        entry_abandon_mid2: 170,
        hedge_soft_timeout_ms: 15_000,
        hedge_hard_timeout_ms: 60_000,
        hedge_ceiling_cents: 74,
        max_quote_gap_ms: 30_000,
        hedge_reprice_ms: 50,
        hedge_stale_ms: 20_000,
        entry_reprice_ms: 250,
        emergency_start_cents: Some(25),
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

fn ms(s: &str) -> i64 {
    chrono::DateTime::parse_from_rfc3339(s)
        .unwrap()
        .timestamp_millis()
}

fn engine(p: Policy) -> Engine {
    Engine::new(p, 0).unwrap()
}

fn map(id: &str) -> Mapping {
    Mapping {
        event_id: id.into(),
        sport: Sport::NBA,
        tickers: [format!("{id}-A"), format!("{id}-B")],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: None,
        both_p5: false,
        complement_evidence: "fixture".into(),
    }
}

fn sp(id: &str, status: &str, period: u8, clock: u16, at: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: id.into(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: at,
            provider_ms: None,
        },
    }
}

fn qt(id: &str, side: usize, bid: u16, ask: u16, at: i64) -> Input {
    Input::Quote {
        event_id: id.into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: at,
            exchange_ms: Some(at),
        },
    }
}

/// Both books of `id` at one observation instant, A as the complement of B.
fn books(e: &mut Engine, id: &str, at: i64, b_bid: u16, b_ask: u16) -> Vec<Action> {
    e.apply(at, qt(id, 0, 100 - b_ask, 100 - b_bid, at))
        .unwrap();
    e.apply(at, qt(id, 1, b_bid, b_ask, at)).unwrap()
}

fn account(e: &mut Engine, at: i64, equity_cents: u64, cash_cc: i64) {
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: cash_cc,
            equity_cents,
            snapshot_id: format!("s{at}"),
            observed_ms: at,
        },
    )
    .unwrap();
}

fn submit_of(a: &[Action], role: OrderRole) -> Option<momento_strategy_nba::OrderSpec> {
    a.iter().find_map(|x| match x {
        Action::Submit { order, .. } if order.role == role => Some(order.clone()),
        _ => None,
    })
}

fn blocked(e: &Engine, id: &str) -> Option<String> {
    e.games[id]
        .first_touch
        .as_ref()
        .and_then(|f| f.reason.clone())
}

/// Register `id`, establish pregame history, go to Q3 and make the qualifying touch.
/// Returns the entry order if one was staged.
fn touch(e: &mut Engine, id: &str, at: i64) -> Option<momento_strategy_nba::OrderSpec> {
    e.apply(at, Input::Register { mapping: map(id) }).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
    e.apply(at, qt(id, 0, 50, 52, at)).unwrap();
    e.apply(at, qt(id, 1, 48, 50, at)).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
    e.apply(at, sp(id, "in", 3, 700, at)).unwrap();
    e.apply(at, qt(id, 1, 20, 22, at)).unwrap();
    submit_of(
        &e.apply(at, qt(id, 0, 78, 80, at)).unwrap(),
        OrderRole::Entry,
    )
}

fn ord(e: &mut Engine, at: i64, id: &str, cid: &str, ev: OrderEvent) -> Vec<Action> {
    e.apply(
        at,
        Input::Order {
            event_id: id.into(),
            client_order_id: cid.into(),
            evidence: ev,
        },
    )
    .unwrap()
}

fn rest(e: &mut Engine, at: i64, id: &str, o: &momento_strategy_nba::OrderSpec) {
    ord(e, at, id, &o.client_order_id, OrderEvent::Sending);
    ord(
        e,
        at,
        id,
        &o.client_order_id,
        OrderEvent::Acked {
            venue_order_id: "v".into(),
            fill_count: 0,
            remaining_count: o.count,
        },
    );
}

fn fill(e: &mut Engine, at: i64, id: &str, cid: &str, n: u32, fid: &str, price: u32) {
    ord(
        e,
        at,
        id,
        cid,
        OrderEvent::Fill(Fill {
            fill_id: fid.into(),
            count: n,
            yes_price_centicents: price * 100,
            is_taker: Some(false),
            // the exchange charges what the model says (a mismatch is its own incident)
            fee_centicents: Some(
                policy()
                    .fee_model
                    .order_fee_centicents(momento_strategy_nba::Liquidity::Maker, n, price as u16)
                    .unwrap(),
            ),
            ts: at,
        }),
    );
}

/// A game whose whole entry order fills at 78.
fn open_position(e: &mut Engine, id: &str, at: i64) -> u32 {
    let o =
        touch(e, id, at).unwrap_or_else(|| panic!("{id}: entry not staged: {:?}", blocked(e, id)));
    rest(e, at, id, &o);
    fill(
        e,
        at,
        id,
        &o.client_order_id,
        o.count,
        &format!("{id}-f"),
        78,
    );
    o.count
}

fn complete(e: &mut Engine, at: i64, id: &str, n: u32) {
    e.apply(
        at,
        Input::Complete {
            event_id: id.into(),
            net_pnl_centicents: 0,
            initial_contracts: n,
            reconciliation_id: format!("settle:{id}:x"),
        },
    )
    .unwrap();
}

const T0: &str = "2026-10-05T02:00:00Z"; // 19:00 PDT on Oct 4: inside session "2026-10-04"

// ------------------------------------------------------------------ session cap

#[test]
fn the_session_cap_counts_filled_trades_not_attempts_and_defaults_to_twenty() {
    assert_eq!(policy().max_filled_trades_per_session, 20);
    let mut p = policy();
    p.max_filled_trades_per_session = 2;
    let mut e = engine(p);
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    open_position(&mut e, "s1", t);
    open_position(&mut e, "s2", t + 1_000);
    account(&mut e, t + 2_000, 2_000_000, 200_000_000);
    assert!(touch(&mut e, "s3", t + 2_000).is_none());
    assert_eq!(
        blocked(&e, "s3").as_deref(),
        Some("SESSION_TRADE_CAP_REACHED")
    );
}

#[test]
fn a_zero_fill_attempt_that_is_released_does_not_use_the_session_cap() {
    let mut p = policy();
    p.max_filled_trades_per_session = 1;
    let mut e = engine(p);
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    // game z1 is admitted, its entry is cancelled with no fill when Q3 ends, and reconciled
    let o = touch(&mut e, "z1", t).unwrap();
    rest(&mut e, t, "z1", &o);
    e.apply(t + 1_000, sp("z1", "in", 3, 0, t + 1_000)).unwrap(); // Q3 over
    ord(
        &mut e,
        t + 1_100,
        "z1",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        t + 1_200,
        "z1",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    let tr = e.games["z1"].trade.as_ref().unwrap();
    assert_eq!(tr.entry_state, EntryState::EntryExpiredUnfilled);
    assert!(
        !holds_slot(tr),
        "released only after the cancel was reconciled"
    );
    // the one session slot is therefore still free for a real trade
    account(&mut e, t + 2_000, 2_000_000, 200_000_000);
    assert!(
        touch(&mut e, "z2", t + 2_000).is_some(),
        "{:?}",
        blocked(&e, "z2")
    );
}

#[test]
fn session_boundary_is_04_00_los_angeles_and_dst_aware() {
    for (late_night, morning) in [
        ("2026-10-05T10:30:00Z", "2026-10-05T11:30:00Z"), // PDT (UTC-7): 03:30 and 04:30
        ("2026-11-05T11:30:00Z", "2026-11-05T12:30:00Z"), // PST (UTC-8): 03:30 and 04:30
    ] {
        let mut p = policy();
        p.max_filled_trades_per_session = 1;
        let mut e = engine(p);
        let (a, b) = (ms(late_night), ms(morning));
        account(&mut e, a, 2_000_000, 200_000_000);
        open_position(&mut e, "n1", a);
        account(&mut e, b, 2_000_000, 200_000_000);
        assert!(
            touch(&mut e, "n2", b).is_some(),
            "04:30 LA is a new session ({morning})"
        );
        // but a second trade inside the same session is capped
        account(&mut e, b + 1000, 2_000_000, 200_000_000);
        assert!(touch(&mut e, "n3", b + 1000).is_none());
        assert_eq!(
            blocked(&e, "n3").as_deref(),
            Some("SESSION_TRADE_CAP_REACHED")
        );
    }
}

// --------------------------------------------------------- concurrent slots + collateral

#[test]
fn eight_open_positions_is_the_hard_limit_and_only_settlement_frees_a_slot() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let mut sizes = Vec::new();
    for i in 0..8 {
        account(&mut e, t + i * 1_000, 2_000_000, 200_000_000);
        sizes.push(open_position(&mut e, &format!("c{i}"), t + i * 1_000));
    }
    account(&mut e, t + 10_000, 2_000_000, 200_000_000);
    assert!(touch(&mut e, "c8", t + 10_000).is_none());
    assert_eq!(
        blocked(&e, "c8").as_deref(),
        Some("CONCURRENT_HEDGE_CAPACITY_LIMIT"),
        "Example A"
    );
    // being fully paired / exited / flat does not free the slot; only an authoritative completion does
    complete(&mut e, t + 11_000, "c0", sizes[0]);
    account(&mut e, t + 12_000, 2_000_000, 200_000_000);
    assert!(
        touch(&mut e, "c9", t + 12_000).is_some(),
        "Example B: 8 -> 7 after settlement: {:?}",
        blocked(&e, "c9")
    );
}

#[test]
fn fewer_than_eight_positions_is_not_proof_of_hedge_capacity() {
    // Cash that can reserve (6% entry + 6% hedge) for three trades but not four, at $20,000 equity
    // (budget 120,000 c; reserve per trade 240,000 c = 24,000,000 centicents).
    let mut e = engine(policy());
    let t = ms(T0);
    let cash = 3 * 24_000_000 + 5_000_000;
    account(&mut e, t, 2_000_000, cash);
    for i in 0..3 {
        // the account's cash falls by each fill, as a real reconciliation would show
        account(&mut e, t + i * 1_000, 2_000_000, cash - i * 12_000_000);
        open_position(&mut e, &format!("k{i}"), t + i * 1_000);
    }
    account(&mut e, t + 5_000, 2_000_000, cash - 3 * 12_000_000);
    assert!(touch(&mut e, "k3", t + 5_000).is_none());
    assert_eq!(
        blocked(&e, "k3").as_deref(),
        Some("INSUFFICIENT_HEDGE_COLLATERAL"),
        "3 slots used of 8"
    );
}

#[test]
fn working_entries_reserve_capital_before_they_fill() {
    let mut e = engine(policy());
    let t = ms(T0);
    let cash = 2 * 24_000_000 + 1_000_000; // room for two reservations, not three
    account(&mut e, t, 2_000_000, cash);
    // two entries are admitted and left WORKING (no fills yet)
    for i in 0..2 {
        account(&mut e, t + i * 1_000, 2_000_000, cash);
        let o = touch(&mut e, &format!("w{i}"), t + i * 1_000).expect("admitted");
        rest(&mut e, t + i * 1_000, &format!("w{i}"), &o);
    }
    account(&mut e, t + 4_000, 2_000_000, cash);
    assert!(touch(&mut e, "w2", t + 4_000).is_none());
    assert_eq!(
        blocked(&e, "w2").as_deref(),
        Some("INSUFFICIENT_HEDGE_COLLATERAL")
    );
}

// ------------------------------------------------------------------------- entry rules

#[test]
fn q3_ending_cancels_the_entry_and_there_is_no_q4_reentry() {
    for (period, clock) in [(3u8, 0u16), (4, 720)] {
        let mut e = engine(policy());
        let t = ms(T0);
        account(&mut e, t, 2_000_000, 200_000_000);
        let o = touch(&mut e, "q", t).unwrap();
        rest(&mut e, t, "q", &o);
        let acts = e
            .apply(t + 500, sp("q", "in", period, clock, t + 500))
            .unwrap();
        assert!(
            acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
            "P{period} {clock}: {acts:?}"
        );
        assert!(acts.iter().any(|a| matches!(
            a,
            Action::EntryState {
                state: EntryState::EntryExpiredQ3End,
                ..
            }
        )));
        ord(
            &mut e,
            t + 600,
            "q",
            &o.client_order_id,
            OrderEvent::CancelSent,
        );
        ord(
            &mut e,
            t + 700,
            "q",
            &o.client_order_id,
            OrderEvent::CancelAcked {
                reduced_by: o.count,
            },
        );
        // Q4 prices at 78-82 do nothing
        e.apply(t + 2_000, sp("q", "in", 4, 600, t + 2_000))
            .unwrap();
        let again = e.apply(t + 2_000, qt("q", 0, 77, 79, t + 2_000)).unwrap();
        assert!(submit_of(&again, OrderRole::Entry).is_none());
    }
}

#[test]
fn a_refused_top_rung_cannot_loop_the_entry_forever() {
    // Shadow-style refusal of every entry order: re-staged only after the dwell, and never beyond the bound.
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let mut orders = 0usize;
    let mut pending = touch(&mut e, "r", t);
    let mut now = t;
    for _ in 0..200 {
        if let Some(o) = pending.take() {
            orders += 1;
            ord(
                &mut e,
                now,
                "r",
                &o.client_order_id,
                OrderEvent::LocalRefusal {
                    reason: "SHADOW_WOULD_SUBMIT".into(),
                },
            );
        }
        now += 1_100;
        account(&mut e, now, 2_000_000, 200_000_000);
        let mut staged = Vec::new();
        for input in [
            sp("r", "in", 3, 600, now),
            qt("r", 1, 20, 22, now),
            qt("r", 0, 70, 85, now),
            Input::Tick,
        ] {
            staged.extend(e.apply(now, input).unwrap());
        }
        pending = submit_of(&staged, OrderRole::Entry);
        if e.games["r"].trade.as_ref().unwrap().entry_closed && pending.is_none() {
            break;
        }
    }
    assert!(orders <= MAX_ENTRY_ORDERS, "bounded: {orders}");
    assert!(
        orders >= 5,
        "the refused entry was retried (bounded, with a dwell) before the bound closed it: {orders}"
    );
    let tr = e.games["r"].trade.as_ref().unwrap();
    assert_eq!(tr.entry_state, EntryState::EntryExpiredUnfilled);
    assert!(
        !holds_slot(tr),
        "an exhausted unfilled entry gives its slot back"
    );
}

// ----------------------------------------------------------------------------- hedge

/// A filled position whose B book is quiet; returns (engine, id, quantity, time).
fn held(n_equity: u64) -> (Engine, &'static str, u32, i64) {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, n_equity, n_equity as i64 * 100_000);
    let qty = open_position(&mut e, "h", t);
    (e, "h", qty, t)
}

#[test]
fn hedge_quantity_is_always_the_reconciled_residual_never_the_requested_size() {
    let (mut e, id, qty, t) = held(2_000_000);
    let acts = books(&mut e, id, t + 1_000, 36, 38);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    assert_eq!(h.count, qty);
    rest(&mut e, t + 1_000, id, &h);
    fill(&mut e, t + 1_100, id, &h.client_order_id, 3, "b-3", 37);
    // reprice: cancel -> reconcile -> new order for qty-3
    let _ = books(&mut e, id, t + 2_500, 38, 40);
    ord(
        &mut e,
        t + 2_600,
        id,
        &h.client_order_id,
        OrderEvent::CancelSent,
    );
    let acts = ord(
        &mut e,
        t + 2_700,
        id,
        &h.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: qty - 3,
        },
    );
    let re = submit_of(&acts, OrderRole::Hedge).expect("reprice");
    assert_eq!(re.count, qty - 3);
    assert!(matches!(
        e.games[id]
            .trade
            .as_ref()
            .unwrap()
            .book
            .order(&h.client_order_id)
            .unwrap()
            .status,
        OrderStatus::Cancelled
    ));
}

// ----------------------------------------------------------------- book-driven entry repricing

fn refresh_sports(e: &mut Engine, id: &str, at: i64) {
    e.apply(at, sp(id, "in", 3, 700, at)).unwrap();
}

// ------------------------------------------------------------- economic comparison availability

use momento_strategy_nba::live_v1::{
    ComparisonUnavailable as U, EconomicComparison as C, economic_comparison,
};

fn q(side: usize, bid: u16, ask: u16, at: i64) -> Quote {
    Quote {
        side,
        bid,
        ask,
        receive_ms: at,
        exchange_ms: None,
    }
}

fn depth(bids: Vec<(u16, u32)>, at: i64) -> Option<BookDepth> {
    Some(BookDepth {
        bids,
        receive_ms: at,
    })
}

fn cmp_with(a_depth: Option<BookDepth>, residual: u32, now: i64, a_age: i64, skew: i64) -> C {
    let p = policy();
    let a = q(0, 60, 62, now - a_age);
    let a_valid = if a_age <= 5_000 { Some(&a) } else { None };
    let b = q(1, 36, 38, now - a_age + skew);
    economic_comparison(&p, Some(&a), a_valid, &b, &a_depth, residual, 37, now)
}

// ----------------------------------------------------------------------- portfolio loss breaker

use momento_strategy_nba::live_v1::LossLimits;

fn limits(session_real: u32, session_total: u32, epoch_dd: u32) -> Policy {
    let mut p = policy();
    p.loss = LossLimits {
        max_session_realized_loss_bps: Some(session_real),
        max_session_total_loss_bps: Some(session_total),
        max_epoch_drawdown_bps: Some(epoch_dd),
    };
    p
}

/// Complete a fully-settled trade with an explicit authoritative P&L.
fn complete_pnl(e: &mut Engine, at: i64, id: &str, n: u32, pnl_cc: i64) {
    e.apply(
        at,
        Input::Complete {
            event_id: id.into(),
            net_pnl_centicents: pnl_cc,
            initial_contracts: n,
            reconciliation_id: format!("settle:{id}:p"),
        },
    )
    .unwrap();
}

const E2: u64 = 2_000_000; // $20,000 epoch equity: 1 bps = 20,000 cc

#[test]
fn a_breaker_with_no_thresholds_is_inert_and_reports_unresolved() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, E2, 200_000_000);
    let q = open_position(&mut e, "i1", t);
    complete_pnl(&mut e, t + 10, "i1", q, -999_000_000);
    account(&mut e, t + 20, E2, 200_000_000);
    assert!(
        touch(&mut e, "i2", t + 20).is_some(),
        "no limits resolved: nothing is blocked"
    );
    let snap = e.loss_snapshot(t + 30);
    assert!(!snap.limits_resolved);
    assert_eq!(snap.session_state, "THRESHOLDS_UNRESOLVED");
}

#[test]
fn realized_loss_crossing_the_threshold_blocks_new_entries_only() {
    // 100 bps of $20,000 = $200 = 2,000,000 cc
    let mut e = engine(limits(100, 10_000, 10_000));
    let t = ms(T0);
    account(&mut e, t, E2, 200_000_000);
    let q = open_position(&mut e, "r1", t);
    // a still-open second position that must remain managed
    account(&mut e, t + 1, E2, 200_000_000);
    let _q2 = open_position(&mut e, "r2", t + 1_000);
    complete_pnl(&mut e, t + 2_000, "r1", q, -2_500_000);
    assert_eq!(
        e.loss.session_tripped.as_deref(),
        Some("SESSION_REALIZED_LOSS")
    );
    // new entry: blocked with the breaker reason
    account(&mut e, t + 3_000, E2, 200_000_000);
    assert!(touch(&mut e, "r3", t + 3_000).is_none());
    assert_eq!(blocked(&e, "r3").as_deref(), Some("LOSS_BREAKER_SESSION"));
    // the open position r2 is still managed: B reaches 36c and the hedge is staged
    let acts = books(&mut e, "r2", t + 4_000, 36, 38);
    assert!(
        submit_of(&acts, OrderRole::Hedge).is_some(),
        "management continues: {acts:?}"
    );
}

#[test]
fn open_loss_marked_conservatively_counts_and_an_improving_mark_never_rearms() {
    let mut e = engine(limits(10_000, 100, 10_000));
    let t = ms(T0);
    account(&mut e, t, E2, 200_000_000);
    let q = open_position(&mut e, "o1", t);
    // a filled, unhedged position with NO fresh depth: the residual is marked at zero, so the whole
    // cost is an open loss and the total threshold ($200) is crossed
    let snap = e.loss_snapshot(t + 100);
    assert_eq!(
        snap.unmarked_positions, 1,
        "no depth: unmarked, never a midpoint"
    );
    assert!(snap.open_conservative_cc < -2_000_000, "{snap:?}");
    assert_eq!(
        e.loss.session_tripped.as_deref(),
        Some("SESSION_TOTAL_LOSS")
    );
    // the mark improves a lot (deep bid at 90c): the latch stays
    e.apply(
        t + 200,
        Input::Depth {
            event_id: "o1".into(),
            side: 0,
            bids: vec![(90, q)],
            receive_ms: t + 200,
        },
    )
    .unwrap();
    let snap = e.loss_snapshot(t + 210);
    assert!(snap.open_conservative_cc > 0, "now a gain: {snap:?}");
    assert!(
        e.loss.session_tripped.is_some(),
        "an improving mark does not re-arm the session"
    );
    account(&mut e, t + 300, E2, 200_000_000);
    assert!(touch(&mut e, "o2", t + 300).is_none());
    assert_eq!(blocked(&e, "o2").as_deref(), Some("LOSS_BREAKER_SESSION"));
}

#[test]
fn the_latch_survives_restart_deposits_and_ends_with_the_session() {
    let mut e = engine(limits(100, 10_000, 10_000));
    let t = ms("2026-10-05T10:00:00Z"); // 03:00 PDT: still the previous session
    account(&mut e, t, E2, 200_000_000);
    let q = open_position(&mut e, "s1", t);
    complete_pnl(&mut e, t + 10, "s1", q, -3_000_000);
    assert!(e.loss.session_tripped.is_some());
    // restart: engine state round-trips through serde exactly as snapshots/WAL replay do
    let bytes = serde_json::to_vec(&e).unwrap();
    let mut e: Engine = serde_json::from_slice(&bytes).unwrap();
    assert!(
        e.loss.session_tripped.is_some(),
        "restart preserves the breaker"
    );
    // a deposit (higher equity and cash) cannot erase a session loss
    account(&mut e, t + 1_000, 3_000_000, 300_000_000);
    assert!(touch(&mut e, "s2", t + 1_000).is_none());
    assert_eq!(blocked(&e, "s2").as_deref(), Some("LOSS_BREAKER_SESSION"));
    assert_eq!(e.loss_snapshot(t + 1_100).session_realized_cc, -3_000_000);
    // 04:30 LA: a new session, a clean slate
    let morning = ms("2026-10-05T11:30:00Z");
    account(&mut e, morning, 3_000_000, 300_000_000);
    assert!(
        touch(&mut e, "s3", morning).is_some(),
        "{:?}",
        blocked(&e, "s3")
    );
    assert!(e.loss.session_tripped.is_none());
}

#[test]
fn epoch_drawdown_latches_until_the_owner_resets_or_a_new_epoch_starts() {
    // 50 bps of $20,000 = $100 = 1,000,000 cc peak-to-trough
    let mut e = engine(limits(10_000, 10_000, 50));
    let t = ms(T0);
    account(&mut e, t, E2, 200_000_000);
    let q1 = open_position(&mut e, "d1", t);
    complete_pnl(&mut e, t + 10, "d1", q1, 3_000_000); // +$300: peak
    assert!(e.loss.epoch_tripped.is_none());
    account(&mut e, t + 20, E2, 200_000_000);
    let q2 = open_position(&mut e, "d2", t + 1_000);
    complete_pnl(&mut e, t + 1_010, "d2", q2, -1_500_000); // -$150: drawdown from the peak
    assert_eq!(e.loss.epoch_tripped.as_deref(), Some("EPOCH_DRAWDOWN"));
    assert_eq!(e.loss_snapshot(t + 1_020).epoch_drawdown_cc, 1_500_000);
    account(&mut e, t + 2_000, E2, 200_000_000);
    assert!(touch(&mut e, "d3", t + 2_000).is_none());
    assert_eq!(blocked(&e, "d3").as_deref(), Some("LOSS_BREAKER_EPOCH"));
    // only an explicit owner reset clears it inside the epoch
    e.apply(
        t + 3_000,
        Input::BreakerReset {
            scope: "EPOCH".into(),
        },
    )
    .unwrap();
    account(&mut e, t + 3_100, E2, 200_000_000);
    assert!(
        touch(&mut e, "d4", t + 3_100).is_some(),
        "{:?}",
        blocked(&e, "d4")
    );
    assert!(
        e.apply(
            t + 3_200,
            Input::BreakerReset {
                scope: "NOPE".into()
            }
        )
        .is_err()
    );
}

#[test]
fn the_deploy_guard_report_is_flat_only_when_nothing_is_open_or_in_flight() {
    let mut e = engine(policy());
    let t = ms(T0);
    assert!(e.exposure_report().flat, "no trades at all");
    account(&mut e, t, E2, 200_000_000);
    let q = open_position(&mut e, "x1", t);
    let r = e.exposure_report();
    assert!(!r.flat);
    assert_eq!(r.open_positions, vec!["x1".to_string()]);
    complete_pnl(&mut e, t + 10, "x1", q, 1_000);
    assert!(e.exposure_report().flat, "{:?}", e.exposure_report());
}

// ----------------------------------------------------------------------- resize invariants 20-22

fn resized(a: &[Action]) -> bool {
    a.iter().any(|x| matches!(x, Action::Resized { .. }))
}

fn resize_at(e: &mut Engine, at: i64, equity_cents: u64) -> Vec<Action> {
    e.apply(
        at,
        Input::Resize {
            equity_cents,
            snapshot_id: format!("r{at}"),
            observed_ms: at,
            clean: true,
        },
    )
    .unwrap_or_default()
}

#[test]
fn resize_needs_ten_authoritative_completions_and_the_la_window_and_never_a_deposit() {
    let mut e = engine(policy());
    let t = ms(T0); // 19:00 PDT
    account(&mut e, t, E2, 900_000_000);
    let window = ms("2026-10-05T08:30:00Z"); // 01:30 PDT: inside the resize window
    let outside = ms("2026-10-05T19:00:00Z"); // 12:00 PDT: outside it
    for i in 0..9 {
        let id = format!("Z{i}");
        let q = open_position(&mut e, &id, t + i * 10_000);
        complete_pnl(&mut e, t + i * 10_000 + 5, &id, q, 1_000);
        account(&mut e, t + i * 10_000 + 6, E2, 900_000_000);
    }
    // 9 completions: not enough, even inside the window with a much bigger balance
    assert!(!resized(&resize_at(&mut e, window, 5_000_000)));
    // the 10th completion
    let q = open_position(&mut e, "Z9", t + 100_000);
    complete_pnl(&mut e, t + 100_005, "Z9", q, 1_000);
    // a deposit alone (Account input) never resizes
    let acts = e
        .apply(
            window,
            Input::Account {
                clean: true,
                cash_centicents: 900_000_000,
                equity_cents: 5_000_000,
                snapshot_id: "dep".into(),
                observed_ms: window,
            },
        )
        .unwrap();
    assert!(!resized(&acts), "22: a deposit resized");
    // ten completions but outside 01:00-03:00 LA: no
    assert!(
        !resized(&resize_at(&mut e, outside, 5_000_000)),
        "21: resized outside the LA window"
    );
    // ten completions inside the window: yes
    assert!(
        resized(&resize_at(&mut e, window + 60_000, 5_000_000)),
        "20/21: should resize"
    );
}

// ------------------------------------------------------------------------- fee audit (issue 10)

#[allow(clippy::too_many_arguments)]
fn fill_with_fee(
    e: &mut Engine,
    at: i64,
    id: &str,
    cid: &str,
    fid: &str,
    n: u32,
    fee: Option<i64>,
    taker: Option<bool>,
) {
    ord(
        e,
        at,
        id,
        cid,
        OrderEvent::Fill(Fill {
            fill_id: fid.into(),
            count: n,
            yes_price_centicents: 7_800,
            is_taker: taker,
            fee_centicents: fee,
            ts: at,
        }),
    );
}

#[test]
fn a_fee_that_matches_the_model_is_recorded_and_a_mismatch_blocks_entries_until_the_owner_resolves()
{
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, E2, 900_000_000);
    let o = touch(&mut e, "F1", t).unwrap();
    rest(&mut e, t, "F1", &o);
    let want = policy()
        .fee_model
        .order_fee_centicents(momento_strategy_nba::Liquidity::Maker, 3, 78)
        .unwrap();
    // exact match: compared, no incident
    fill_with_fee(
        &mut e,
        t + 1,
        "F1",
        &o.client_order_id,
        "a",
        3,
        Some(want),
        Some(false),
    );
    assert_eq!((e.fee_audit.compared, e.fee_audit.mismatches), (1, 0));
    let last = e.fee_audit.last.clone().unwrap();
    assert_eq!(
        (last.expected_fee_cc, last.actual_fee_cc, last.delta_cc),
        (want, want, 0)
    );
    // a duplicate delivery of the same fill is inert (not compared twice)
    fill_with_fee(
        &mut e,
        t + 2,
        "F1",
        &o.client_order_id,
        "a",
        3,
        Some(want),
        Some(false),
    );
    assert_eq!(e.fee_audit.compared, 1);
    // an unread fee is counted as unread, never as zero and never as a mismatch
    fill_with_fee(
        &mut e,
        t + 3,
        "F1",
        &o.client_order_id,
        "b",
        1,
        None,
        Some(false),
    );
    assert_eq!((e.fee_audit.unread, e.fee_audit.mismatches), (1, 0));
    assert!(e.authority.entries_allowed());
    // the exchange charges more than the model: incident, entries blocked
    fill_with_fee(
        &mut e,
        t + 4,
        "F1",
        &o.client_order_id,
        "c",
        2,
        Some(900),
        Some(false),
    );
    assert_eq!(e.fee_audit.mismatches, 1);
    let m = e.fee_audit.last_mismatch.clone().unwrap();
    assert!(m.delta_cc != 0 && m.actual_fee_cc == 900, "{m:?}");
    assert!(!e.authority.entries_allowed());
    assert!(touch(&mut e, "F2", t + 5).is_none());
    assert_eq!(
        blocked(&e, "F2").as_deref(),
        Some("PORTFOLIO_ENTRIES_BLOCKED")
    );
    // only an explicit resolution with evidence clears it
    e.apply(
        t + 6,
        Input::ResolveIncident {
            id: "fee-actual-mismatch".into(),
            evidence_id: "owner-reviewed-fee-schedule".into(),
        },
    )
    .unwrap();
    assert!(e.authority.entries_allowed());
}
