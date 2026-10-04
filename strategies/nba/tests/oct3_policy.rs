//! Owner-resolved production policy (PRODUCTION_POLICY_V1.md), pinned at engine level.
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
        hedge_ceiling_cents: 50,
        max_quote_gap_ms: 30_000,
        hedge_reprice_ms: 1_000,
        hedge_stale_ms: 20_000,
        entry_reprice_ms: 1000,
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
        &e.apply(at, qt(id, 0, 77, 79, at)).unwrap(),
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
fn selected_midpoint_85_abandons_the_entry_with_a_partial_fill_accepted_as_the_position() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "p", t).unwrap();
    rest(&mut e, t, "p", &o);
    let part = o.count / 3;
    fill(&mut e, t + 100, "p", &o.client_order_id, part, "p-1", 78);
    // the selected side jumps to 85/87 (mid 86): cancel the remainder
    let acts = e.apply(t + 500, qt("p", 0, 85, 87, t + 500)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    assert!(acts.iter().any(|a| matches!(
        a,
        Action::EntryState {
            state: EntryState::EntryPartialRemainderCanceled,
            ..
        }
    )));
    ord(
        &mut e,
        t + 600,
        "p",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    // a late fill during cancellation counts toward the actual position
    fill(&mut e, t + 650, "p", &o.client_order_id, 2, "p-late", 78);
    ord(
        &mut e,
        t + 700,
        "p",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count - part - 2,
        },
    );
    let tr = e.games["p"].trade.as_ref().unwrap();
    assert_eq!(
        tr.book.exposure().original_long,
        i64::from(part) + 2,
        "reconciled partial IS the position"
    );
    assert!(holds_slot(tr), "a filled trade keeps its slot");
    // no re-entry: back at 78-82 later creates nothing
    let again = e.apply(t + 5_000, qt("p", 0, 77, 79, t + 5_000)).unwrap();
    assert!(submit_of(&again, OrderRole::Entry).is_none());
}

#[test]
fn midpoint_85_with_no_fill_is_terminal_and_releases_everything_after_reconciliation() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "u", t).unwrap();
    rest(&mut e, t, "u", &o);
    let acts = e.apply(t + 500, qt("u", 0, 85, 87, t + 500)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(
            a,
            Action::EntryState {
                state: EntryState::EntryExpiredPrice85,
                ..
            }
        )),
        "{acts:?}"
    );
    let tr = e.games["u"].trade.as_ref().unwrap();
    assert!(
        holds_slot(tr),
        "NOT released until the cancel is reconciled (a cancel ack is not proof of no fill)"
    );
    ord(
        &mut e,
        t + 600,
        "u",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        t + 700,
        "u",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    let tr = e.games["u"].trade.as_ref().unwrap();
    assert_eq!(tr.entry_state, EntryState::EntryExpiredUnfilled);
    assert!(!holds_slot(tr));
    assert_eq!(
        remaining_reservation_cc(&policy(), tr),
        0,
        "entry and hedge reservations released"
    );
    // a return to 78-82 never re-opens the game
    let again = e.apply(t + 9_000, qt("u", 0, 77, 79, t + 9_000)).unwrap();
    assert!(submit_of(&again, OrderRole::Entry).is_none());
}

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
    // Shadow-style refusal of every rung with a wide ask: previously re-staged without dwell, forever.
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
            qt("r", 0, 70, 90, now),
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
        "the whole 78-82 ladder was tried first: {orders}"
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
fn soft_timeout_at_15_seconds_moves_to_the_most_aggressive_maker_price() {
    let (mut e, id, qty, t) = held(2_000_000);
    // trigger at B 36/40 (wide spread): normal price = bid+1 = 37
    let acts = books(&mut e, id, t + 1_000, 36, 40);
    let h = submit_of(&acts, OrderRole::Hedge).expect("hedge at the trigger");
    assert_eq!((h.price_cents, h.count, h.post_only), (37, qty, true));
    rest(&mut e, t + 1_000, id, &h);
    // 14 s later the book is unchanged: still the normal price, nothing to do
    let acts = books(&mut e, id, t + 15_000, 36, 40);
    assert!(
        acts.iter().all(|a| !matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    // 15 s after the TRIGGER (t+1000+15000): urgency -> ask-1 = 39
    let acts = books(&mut e, id, t + 16_100, 36, 40);
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "reprice: cancel first"
    );
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().hedge_target_cents,
        Some(39)
    );
}

#[test]
fn hard_timeout_is_one_clock_from_the_trigger_and_partial_fills_never_reset_it() {
    let (mut e, id, qty, t) = held(2_000_000);
    let acts = books(&mut e, id, t + 1_000, 36, 38);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, t + 1_000, id, &h);
    let half = qty / 2;
    fill(&mut e, t + 12_000, id, &h.client_order_id, half, "b1", 37); // partial at 12 s
    for k in [10_000, 20_000, 30_000] {
        let _ = books(&mut e, id, t + k, 36, 38); // fresh books: staleness is a different trigger
    }
    assert!(
        !e.games[id].trade.as_ref().unwrap().emergency,
        "30 s: still passive"
    );
    for k in [40_000, 50_000] {
        let _ = books(&mut e, id, t + k, 36, 38);
    }
    let acts = books(&mut e, id, t + 61_100, 36, 38); // 60.1 s after the trigger
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(tr.emergency);
    assert_eq!(tr.exit_kind, ExitKind::HedgeTimeout);
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "cancel the passive hedge first: {acts:?}"
    );
    // reconcile, then direct-exit ONLY the residual
    ord(
        &mut e,
        t + 61_200,
        id,
        &h.client_order_id,
        OrderEvent::CancelSent,
    );
    let acts = ord(
        &mut e,
        t + 61_300,
        id,
        &h.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: qty - half,
        },
    );
    let ioc = submit_of(&acts, OrderRole::Emergency).expect("direct exit staged");
    assert_eq!((ioc.count, ioc.price_cents), (qty - half, 25));
    assert!(ioc.reduce_only);
}

/// The hedge clock lives in the engine state, which is what the WAL and snapshots persist. A restart
/// in the middle of the 60 s window must not give the hedge a fresh minute.
#[test]
fn a_restart_in_the_middle_of_the_hedge_window_does_not_restart_the_timeout() {
    let (mut e, id, qty, t) = held(2_000_000);
    let acts = books(&mut e, id, t + 1_000, 36, 38);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, t + 1_000, id, &h);
    for k in [10_000, 20_000, 30_000] {
        let _ = books(&mut e, id, t + k, 36, 38);
    }
    // process dies and comes back from its persisted state
    let bytes = serde_json::to_vec(&e).unwrap();
    let mut e: Engine = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().hedge_trigger_ms,
        Some(t + 1_000)
    );
    let _ = qty;
    for k in [40_000, 50_000] {
        let _ = books(&mut e, id, t + k, 36, 38); // fresh books after the restart
    }
    // 60.1 s after the ORIGINAL trigger, only ~31 s after the restart
    let _ = books(&mut e, id, t + 61_100, 36, 38);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(tr.emergency);
    assert_eq!(tr.exit_kind, ExitKind::HedgeTimeout);
}

#[test]
fn a_fully_paired_position_is_untouched_by_the_timeout() {
    let (mut e, id, qty, t) = held(2_000_000);
    let acts = books(&mut e, id, t + 1_000, 36, 38);
    let h = submit_of(&acts, OrderRole::Hedge).unwrap();
    rest(&mut e, t + 1_000, id, &h);
    fill(&mut e, t + 59_000, id, &h.client_order_id, qty, "b-all", 37);
    let _ = books(&mut e, id, t + 90_000, 36, 38);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(!tr.emergency, "residual 0: nothing to abandon");
    assert_eq!(tr.book.exposure().unhedged_original, 0);
}

#[test]
fn hard_ceiling_50_cents_abandons_the_chase_and_both_alternatives_are_recorded() {
    let (mut e, id, qty, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    e.apply(
        t + 3_000,
        Input::Depth {
            event_id: id.into(),
            side: 0,
            bids: vec![(70, qty)],
            receive_ms: t + 3_000,
        },
    )
    .unwrap();
    // B jumps to 52/54: even the best maker price (53) exceeds the 50c catastrophe ceiling
    let acts = books(&mut e, id, t + 3_000, 52, 54);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(tr.emergency);
    assert_eq!(tr.exit_kind, ExitKind::HedgeCeiling);
    let rec = acts.iter().find_map(|a| match a {
        Action::HedgeDecision {
            decision,
            pairing_value_centicents,
            direct_exit_value_centicents,
            ceiling_cents,
            ..
        } if decision.starts_with("ABANDON_HARD_CEILING") => Some((
            *pairing_value_centicents,
            *direct_exit_value_centicents,
            *ceiling_cents,
        )),
        _ => None,
    });
    let (pair, exit, ceiling) = rec.expect("the decision is recorded with both values");
    assert_eq!(ceiling, 50);
    assert!(
        pair != 0 && exit != 0,
        "both alternatives priced: {pair} vs {exit}"
    );
}

#[test]
fn economic_ceiling_uses_the_depth_ladder_and_abandons_when_exit_beats_pairing() {
    let (mut e, id, qty, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    // A has a deep, rich bid ladder (a distorted book): selling A beats buying B at 40
    e.apply(
        t + 3_000,
        Input::Depth {
            event_id: id.into(),
            side: 0,
            bids: vec![(80, qty * 2)],
            receive_ms: t + 3_000,
        },
    )
    .unwrap();
    let acts = books(&mut e, id, t + 3_000, 39, 41);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(tr.emergency, "pairing 100-40=60 < exit 80: {acts:?}");
    assert!(acts.iter().any(|a| matches!(a, Action::HedgeDecision { decision, exit_priced_from_depth: true, .. } if decision == "ABANDON_EXIT_BETTER_THAN_PAIRING")));
}

#[test]
fn thin_depth_values_the_unsellable_remainder_at_zero_so_pairing_wins() {
    let (mut e, id, qty, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    // only 1 contract can be sold at 80; the rest has no bid: exit is worth little, so keep pairing
    e.apply(
        t + 3_000,
        Input::Depth {
            event_id: id.into(),
            side: 0,
            bids: vec![(80, 1)],
            receive_ms: t + 3_000,
        },
    )
    .unwrap();
    let _ = books(&mut e, id, t + 3_000, 39, 41);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(!tr.emergency, "qty {qty}: the chase continues");
    assert_eq!(tr.hedge_target_cents, Some(40).or(tr.hedge_target_cents));
}

#[test]
fn a_stale_opponent_book_or_a_halted_market_or_missing_collateral_ends_the_passive_hedge() {
    // stale: no B book for more than 20 s while a hedge is live
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    e.apply(t + 25_000, Input::Tick).unwrap();
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().exit_kind,
        ExitKind::HedgeStale
    );
    // market not trading
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    e.apply(
        t + 2_000,
        Input::MarketStatus {
            event_id: id.into(),
            side: 1,
            active: false,
            receive_ms: t + 2_000,
        },
    )
    .unwrap();
    let _ = books(&mut e, id, t + 3_000, 36, 38);
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().exit_kind,
        ExitKind::MarketInactive
    );
    // collateral: cash cannot pay for the hedge
    let (mut e, id, qty, t) = held(2_000_000);
    account(&mut e, t + 500, 2_000_000, i64::from(qty) * 3_000); // far less than qty * 37c
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().exit_kind,
        ExitKind::HedgeCollateral
    );
}

#[test]
fn b_at_or_below_25_cents_stops_the_chase_and_goes_to_the_direct_exit_path() {
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    let _ = books(&mut e, id, t + 3_000, 24, 26);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert_eq!((tr.exit_kind, tr.emergency), (ExitKind::Floor25, true));
}

#[test]
fn a_skewed_pair_of_books_never_decides_the_economics() {
    // A updates first at a NEW instant while B still carries the OLD one: an inconsistent snapshot.
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 38);
    e.apply(t + 4_000, qt(id, 0, 77, 79, t + 4_000)).unwrap(); // A looks great, B is stale-by-3s
    let tr = e.games[id].trade.as_ref().unwrap();
    assert_eq!(
        tr.exit_kind,
        ExitKind::None,
        "a half-updated market must not abandon the hedge"
    );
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

#[test]
fn the_entry_price_does_not_climb_on_a_static_book() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "s", t).unwrap();
    assert_eq!(o.price_cents, 78);
    rest(&mut e, t, "s", &o);
    // ten seconds of an unchanged book (best bid 77 < our 78): previously +1c per second to 82
    for k in 1..=10 {
        let at = t + k * 1_000;
        refresh_sports(&mut e, "s", at);
        let acts = e.apply(at, qt("s", 0, 77, 79, at)).unwrap();
        assert!(
            acts.iter()
                .all(|a| !matches!(a, Action::Cancel { .. } | Action::Submit { .. })),
            "second {k}: {acts:?}"
        );
    }
    let entries = e.games["s"]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .filter(|o| o.spec.role == OrderRole::Entry)
        .count();
    assert_eq!(
        entries, 1,
        "one economic entry order, never replaced without a reason"
    );
}

#[test]
fn a_book_move_above_our_order_reprices_one_cent_above_the_best_bid_with_the_cancel_reconcile_replace_sequence()
 {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "m", t).unwrap();
    rest(&mut e, t, "m", &o);
    // the market lifts to 79/81: our 78 is behind the best bid
    let at = t + 1_000;
    refresh_sports(&mut e, "m", at);
    let acts = e.apply(at, qt("m", 0, 79, 81, at)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "{acts:?}"
    );
    assert!(
        submit_of(&acts, OrderRole::Entry).is_none(),
        "nothing is replaced before the cancel is reconciled"
    );
    ord(
        &mut e,
        at + 50,
        "m",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    let acts = ord(
        &mut e,
        at + 120,
        "m",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    let n = submit_of(&acts, OrderRole::Entry).expect("replacement after the cancel is reconciled");
    assert_eq!(
        (n.price_cents, n.post_only),
        (80, true),
        "best bid 79 + 1c, still below the 81 ask"
    );
    assert!(n.count > 0 && n.count <= o.count, "remaining quantity only");
}

#[test]
fn the_repriced_entry_never_exceeds_82_or_touches_the_ask() {
    let mut e = engine(policy());
    let t = ms(T0);
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "c", t).unwrap();
    rest(&mut e, t, "c", &o);
    // best bid 83, ask 85 (mid 84c < the 85c abandonment): cap at 82
    let at = t + 1_000;
    refresh_sports(&mut e, "c", at);
    let acts = e.apply(at, qt("c", 0, 83, 85, at)).unwrap();
    assert!(acts.iter().any(|a| matches!(a, Action::Cancel { .. })));
    ord(
        &mut e,
        at + 50,
        "c",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    let acts = ord(
        &mut e,
        at + 120,
        "c",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    let n = submit_of(&acts, OrderRole::Entry).unwrap();
    assert_eq!(n.price_cents, 82);
    rest(&mut e, at + 150, "c", &n);
    // at the 82c cap nothing further happens however the bid moves
    let at2 = at + 2_000;
    refresh_sports(&mut e, "c", at2);
    let acts = e.apply(at2, qt("c", 0, 84, 86, at2)).unwrap();
    // 84/86 is mid 85c: abandonment, not a reprice
    assert!(
        acts.iter().any(|a| matches!(
            a,
            Action::EntryState {
                state: EntryState::EntryExpiredPrice85,
                ..
            }
        )),
        "{acts:?}"
    );
    // a tight book: bid 80, ask 81 leaves no maker price above ours
    let mut e = engine(policy());
    account(&mut e, t, 2_000_000, 200_000_000);
    let o = touch(&mut e, "t", t).unwrap();
    rest(&mut e, t, "t", &o);
    let at = t + 1_000;
    refresh_sports(&mut e, "t", at);
    let acts = e.apply(at, qt("t", 0, 80, 81, at)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(a, Action::Cancel { .. })),
        "bid 80 / ask 81: our 78 is behind the best bid"
    );
    ord(
        &mut e,
        at + 50,
        "t",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    let acts = ord(
        &mut e,
        at + 120,
        "t",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    let n = submit_of(&acts, OrderRole::Entry).unwrap();
    assert!(n.price_cents < 81, "{}", n.price_cents);
}

#[test]
fn entry_improvement_is_a_pure_function_of_the_book_and_the_current_price() {
    use momento_strategy_nba::live_v1::entry_improvement;
    let q = |bid, ask| Quote {
        side: 0,
        bid,
        ask,
        receive_ms: 0,
        exchange_ms: None,
    };
    assert_eq!(
        entry_improvement(&q(77, 79), 78),
        None,
        "we are above the best bid"
    );
    assert_eq!(entry_improvement(&q(78, 80), 78), None, "joined at the top");
    assert_eq!(entry_improvement(&q(79, 82), 78), Some(80));
    assert_eq!(entry_improvement(&q(82, 84), 78), Some(82), "capped at 82");
    assert_eq!(entry_improvement(&q(82, 84), 82), None);
    assert_eq!(
        entry_improvement(&q(80, 81), 78),
        Some(80),
        "one below the ask"
    );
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

#[test]
fn the_comparison_is_computed_only_from_fresh_well_formed_evidence() {
    let now = 100_000;
    // full fresh depth: sells everything at 60 (taker fees included)
    let C::Available {
        pairing_cc,
        exit_cc,
        depth_qty,
        depth_age_ms,
    } = cmp_with(depth(vec![(60, 10)], now - 100), 10, now, 0, 0)
    else {
        panic!()
    };
    assert_eq!((depth_qty, depth_age_ms), (10, 100));
    assert!(
        pairing_cc > 0 && exit_cc > 0 && exit_cc < 10 * 6_000,
        "fees reduce the exit"
    );
    // shallow depth: only 3 of 10 sellable, the rest is worth zero
    let C::Available {
        exit_cc: shallow,
        depth_qty,
        ..
    } = cmp_with(depth(vec![(60, 3)], now - 100), 10, now, 0, 0)
    else {
        panic!()
    };
    assert_eq!(depth_qty, 3);
    let C::Available { exit_cc: half, .. } =
        cmp_with(depth(vec![(60, 5)], now - 100), 10, now, 0, 0)
    else {
        panic!()
    };
    assert!(shallow < half, "{shallow} < {half}");
    // zero depth (a fresh, empty ladder): nothing can be sold, the exit is worth zero
    let C::Available {
        exit_cc: none,
        depth_qty,
        ..
    } = cmp_with(depth(vec![], now - 100), 10, now, 0, 0)
    else {
        panic!()
    };
    assert_eq!((none, depth_qty), (0, 0));
    // unavailable, each with its own reason
    assert_eq!(cmp_with(None, 10, now, 0, 0), C::Unavailable(U::NoDepth));
    assert_eq!(
        cmp_with(depth(vec![(60, 10)], now - 30_000), 10, now, 0, 0),
        C::Unavailable(U::StaleDepth)
    );
    assert_eq!(
        cmp_with(depth(vec![(60, 10)], now - 100), 10, now, 9_000, 0),
        C::Unavailable(U::StaleAQuote)
    );
    assert_eq!(
        cmp_with(depth(vec![(60, 10)], now - 100), 10, now, 0, 250),
        C::Unavailable(U::SkewedObservation)
    );
    for bad in [
        vec![(60, 10), (61, 5)],
        vec![(60, 10), (60, 5)],
        vec![(0, 5)],
        vec![(100, 5)],
        vec![(60, 0)],
    ] {
        assert_eq!(
            cmp_with(depth(bad.clone(), now - 100), 10, now, 0, 0),
            C::Unavailable(U::MalformedDepth),
            "{bad:?}"
        );
    }
    // no A quote at all
    let p = policy();
    let b = q(1, 36, 38, now);
    assert_eq!(
        economic_comparison(&p, None, None, &b, &depth(vec![(60, 10)], now), 10, 37, now),
        C::Unavailable(U::NoAQuote)
    );
}

#[test]
fn pairing_beats_exit_and_exit_beats_pairing_on_real_numbers() {
    let now = 100_000;
    let C::Available {
        pairing_cc,
        exit_cc,
        ..
    } = cmp_with(depth(vec![(20, 10)], now - 10), 10, now, 0, 0)
    else {
        panic!()
    };
    assert!(pairing_cc > exit_cc, "a 20c bid: pairing wins");
    let C::Available {
        pairing_cc,
        exit_cc,
        ..
    } = cmp_with(depth(vec![(80, 10)], now - 10), 10, now, 0, 0)
    else {
        panic!()
    };
    assert!(pairing_cc < exit_cc, "an 80c bid: exit wins");
}

/// Hedge held, A's depth never provided: the economics are unavailable but the hedge continues
/// inside the safe region, and the independent safety exits still fire.
#[test]
fn with_the_comparison_unavailable_the_hedge_continues_but_every_independent_exit_still_fires() {
    let unavailable = |acts: &[Action]| {
        acts.iter().any(|a| matches!(a, Action::HedgeDecision { comparison_unavailable: Some(_), decision, .. } if decision.starts_with("PAIR_COMPARISON_UNAVAILABLE:NO_DEPTH")))
    };
    // 1. inside the safe region: keep pairing, record the reason
    let (mut e, id, qty, t) = held(2_000_000);
    let acts = books(&mut e, id, t + 1_000, 36, 40);
    assert!(unavailable(&acts), "{acts:?}");
    let h = submit_of(&acts, OrderRole::Hedge).expect("the hedge is staged without depth");
    assert_eq!((h.price_cents, h.count), (37, qty));
    assert!(!e.games[id].trade.as_ref().unwrap().emergency);
    rest(&mut e, t + 1_000, id, &h);
    // even with the 'exit looks better' world unknowable, many seconds later it is still passive
    for k in [5_000, 10_000] {
        let _ = books(&mut e, id, t + k, 36, 40);
        assert!(!e.games[id].trade.as_ref().unwrap().emergency, "k={k}");
    }
    // 2. the 60 s timeout still exits
    for k in [20_000, 30_000, 40_000, 50_000] {
        let _ = books(&mut e, id, t + k, 36, 40);
    }
    let _ = books(&mut e, id, t + 61_100, 36, 40);
    let tr = e.games[id].trade.as_ref().unwrap();
    assert!(tr.emergency && tr.exit_kind == ExitKind::HedgeTimeout);
    // 3. B above the 50c ceiling exits
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 40);
    let _ = books(&mut e, id, t + 3_000, 52, 56);
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().exit_kind,
        ExitKind::HedgeCeiling
    );
    // 4. B at or below 25c (recovery) takes the recovery path
    let (mut e, id, _q, t) = held(2_000_000);
    let _ = books(&mut e, id, t + 1_000, 36, 40);
    let _ = books(&mut e, id, t + 3_000, 24, 26);
    assert_eq!(
        e.games[id].trade.as_ref().unwrap().exit_kind,
        ExitKind::Floor25
    );
}

/// A skewed A/B pair (WS-style separate updates) no longer freezes the hedge: it keeps pairing and
/// the comparison is simply recorded as unavailable.
#[test]
fn a_skewed_pair_keeps_the_hedge_alive_and_records_why_the_comparison_is_unavailable() {
    let (mut e, id, qty, t) = held(2_000_000);
    e.apply(t + 1_000, qt(id, 0, 60, 62, t + 1_000)).unwrap();
    let acts = e.apply(t + 1_200, qt(id, 1, 36, 38, t + 1_200)).unwrap();
    assert!(
        acts.iter().any(|a| matches!(a, Action::HedgeDecision { comparison_unavailable: Some(r), .. } if r == "SKEWED_OBSERVATION" || r == "NO_DEPTH")),
        "{acts:?}"
    );
    let h = submit_of(&acts, OrderRole::Hedge).expect("hedge staged despite the skew");
    assert_eq!(h.count, qty);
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

#[test]
fn the_85_cent_midpoint_boundary_is_exact_at_admission() {
    // mid2 = bid + ask. 169 admits; exactly 170 (85.0c) is already expired.
    for (bid, ask, admitted) in [(83u16, 86u16, true), (84, 86, false)] {
        let mut e = engine(policy());
        let t = ms(T0);
        account(&mut e, t, E2, 900_000_000);
        let id = "B1";
        e.apply(t, Input::Register { mapping: map(id) }).unwrap();
        e.apply(t, sp(id, "pre", 0, 0, t)).unwrap();
        e.apply(t, qt(id, 0, 50, 52, t)).unwrap();
        e.apply(t, qt(id, 1, 48, 50, t)).unwrap();
        e.apply(t, sp(id, "pre", 0, 0, t)).unwrap();
        e.apply(t, sp(id, "in", 3, 700, t)).unwrap();
        e.apply(t, qt(id, 1, 20, 22, t)).unwrap();
        let acts = e.apply(t, qt(id, 0, bid, ask, t)).unwrap();
        assert_eq!(
            submit_of(&acts, OrderRole::Entry).is_some(),
            admitted,
            "bid {bid} ask {ask}: {:?}",
            blocked(&e, id)
        );
        if !admitted {
            assert_eq!(blocked(&e, id).as_deref(), Some("ENTRY_EXPIRED_PRICE_85"));
        }
    }
}

#[test]
fn the_36_cent_hedge_trigger_boundary_is_exact() {
    // opponent mid2 = bid + ask: 71 (35.5c) does not trigger, 72 (36.0c) does.
    for (bid, ask, triggers) in [(35u16, 36u16, false), (35, 37, true)] {
        let mut e = engine(policy());
        let t = ms(T0);
        account(&mut e, t, E2, 900_000_000);
        open_position(&mut e, "H1", t);
        let acts = books(&mut e, "H1", t + 500, bid, ask);
        let trade = e.games["H1"].trade.as_ref().unwrap();
        assert_eq!(
            trade.hedge_trigger_ms.is_some(),
            triggers,
            "B {bid}/{ask}: {acts:?}"
        );
        if triggers {
            assert!(
                submit_of(&acts, OrderRole::Hedge).is_some(),
                "hedge staged at the trigger: {acts:?}"
            );
        } else {
            assert!(submit_of(&acts, OrderRole::Hedge).is_none());
        }
    }
}
