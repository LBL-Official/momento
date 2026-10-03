//! ESPN clock/period/status matrix at engine level. Evidence class: FIXTURE.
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
        max_concurrent_positions: 8,
        session_start_hour_la: 4,
        hedge_reserve_bps: 600,
        entry_abandon_mid2: 170,
        hedge_soft_timeout_ms: 15_000,
        hedge_hard_timeout_ms: 60_000,
        hedge_ceiling_cents: 50,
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
fn mapping() -> Mapping {
    Mapping {
        event_id: "g".into(),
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
fn st(status: &str, period: u8, clock: u16, scores: [u32; 2], at: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: "g".into(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores,
            received_ms: at,
            provider_ms: None,
        },
    }
}
fn st_provider(period: u8, clock: u16, at: i64, provider: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: "g".into(),
            status: "in".into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: at,
            provider_ms: Some(provider),
        },
    }
}
fn q(side: usize, bid: u16, ask: u16, at: i64) -> Input {
    Input::Quote {
        event_id: "g".into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: at,
            exchange_ms: Some(at),
        },
    }
}
fn submits(a: &[Action]) -> usize {
    a.iter()
        .filter(|a| matches!(a, Action::Submit { .. }))
        .count()
}

/// Account + registration + observed pregame with both books: FIRST78 history is complete.
fn pregame() -> (Engine, i64) {
    let mut e = Engine::new(policy(), 0).unwrap();
    let t = 1000;
    e.apply(
        t,
        Input::Account {
            clean: true,
            cash_centicents: 20_000_000,
            equity_cents: 200_000,
            snapshot_id: "s".into(),
            observed_ms: t,
        },
    )
    .unwrap();
    e.apply(t, Input::Register { mapping: mapping() }).unwrap();
    e.apply(t, st("pre", 0, 0, [0, 0], t)).unwrap();
    e.apply(t, q(0, 50, 52, t)).unwrap();
    e.apply(t, q(1, 48, 50, t)).unwrap();
    e.apply(t, st("pre", 0, 0, [0, 0], t)).unwrap();
    assert!(e.games["g"].history_complete);
    (e, t)
}

/// Re-establish fresh books at `at` so staleness never masks the rule under test.
fn books(e: &mut Engine, at: i64) {
    e.apply(at, q(1, 20, 22, at)).unwrap();
}

#[test]
fn a_normal_game_progresses_through_every_phase_and_history_stays_coherent() {
    let (mut e, mut t) = pregame();
    let phases = [
        ("in", 1u8, 720u16),
        ("in", 1, 300),
        ("in", 2, 720),
        ("in", 2, 0), // halftime: ESPN keeps state "in", period 2, 0:00
        ("in", 3, 720),
        ("in", 3, 400),
        ("in", 4, 720),
        ("in", 4, 0),
        ("post", 4, 0),
    ];
    for (status, p, c) in phases {
        t += 1000;
        e.apply(t, st(status, p, c, [0, 0], t)).unwrap();
        let g = &e.games["g"];
        let s = g
            .sports
            .as_ref()
            .unwrap_or_else(|| panic!("state dropped at {status} {p} {c}"));
        assert_eq!(
            (s.status.as_str(), s.period, s.clock_seconds),
            (status, p, c)
        );
        assert!(
            g.history_complete,
            "history lost at {status} P{p} {c}: {:?}",
            g.blocker
        );
        assert!(g.blocker.is_none(), "{:?}", g.blocker);
    }
}

#[test]
fn invalid_transitions_drop_the_state_and_make_history_uncertain() {
    // (setup state, bad next state)
    type St = (&'static str, u8, u16, [u32; 2]);
    let cases: Vec<(&str, St, St)> = vec![
        (
            "Q3 08:10 -> Q3 09:00 (clock runs backwards)",
            ("in", 3, 490, [50, 48]),
            ("in", 3, 540, [50, 48]),
        ),
        (
            "Q3 -> Q2",
            ("in", 3, 400, [50, 48]),
            ("in", 2, 100, [50, 48]),
        ),
        (
            "Q4 -> Q3",
            ("in", 4, 600, [80, 78]),
            ("in", 3, 300, [80, 78]),
        ),
        (
            "final -> Q4",
            ("post", 4, 0, [100, 98]),
            ("in", 4, 300, [100, 98]),
        ),
        (
            "final -> pre",
            ("post", 4, 0, [100, 98]),
            ("pre", 0, 0, [100, 98]),
        ),
        (
            "score corrected downward",
            ("in", 3, 400, [50, 48]),
            ("in", 3, 390, [49, 48]),
        ),
    ];
    for (name, good, bad) in cases {
        let (mut e, mut t) = pregame();
        t += 1000;
        e.apply(t, st(good.0, good.1, good.2, good.3, t)).unwrap();
        t += 1000;
        e.apply(t, st(bad.0, bad.1, bad.2, bad.3, t)).unwrap();
        let g = &e.games["g"];
        assert!(g.sports.is_none(), "{name}: bad state must not be accepted");
        assert!(!g.history_complete, "{name}: history must become uncertain");
        assert_eq!(
            g.blocker.as_deref(),
            Some("SPORTS_STATE_REGRESSION"),
            "{name}"
        );
        // A qualifying touch afterwards never admits.
        t += 1000;
        e.apply(t, st("in", 3, 380, [60, 58], t)).unwrap();
        books(&mut e, t);
        let acts = e.apply(t, q(0, 77, 79, t)).unwrap();
        assert_eq!(submits(&acts), 0, "{name}: no entry after a regression");
        assert!(e.games["g"].trade.is_none(), "{name}");
    }
}

#[test]
fn duplicates_are_idempotent_and_overtime_is_not_a_regression() {
    let (mut e, mut t) = pregame();
    t += 1000;
    e.apply(t, st("in", 3, 400, [50, 48], t)).unwrap();
    for _ in 0..3 {
        e.apply(t, st("in", 3, 400, [50, 48], t)).unwrap();
    }
    assert!(e.games["g"].history_complete && e.games["g"].blocker.is_none());
    t += 1000;
    e.apply(t, st("in", 4, 0, [90, 90], t)).unwrap();
    t += 1000;
    e.apply(t, st("in", 5, 300, [90, 90], t)).unwrap(); // OT1
    assert_eq!(e.games["g"].sports.as_ref().unwrap().period, 5);
    // OT is outside the Q3 window: a first 78 touch there records a reason and never admits.
    books(&mut e, t);
    let acts = e.apply(t, q(0, 77, 79, t)).unwrap();
    assert_eq!(submits(&acts), 0);
    assert_eq!(
        e.games["g"].first_touch.as_ref().unwrap().reason.as_deref(),
        Some("PRIOR_FIRST78_OUTSIDE_WINDOW")
    );
}

#[test]
fn a_stale_sports_state_blocks_entry_even_with_fresh_quotes() {
    let (mut e, mut t) = pregame();
    t += 1000;
    e.apply(t, st("in", 3, 700, [0, 0], t)).unwrap();
    let later = t + 6_000; // ESPN went quiet for 6 s; quotes keep arriving
    e.apply(later, q(1, 20, 22, later)).unwrap();
    let acts = e.apply(later, q(0, 77, 79, later)).unwrap();
    assert_eq!(submits(&acts), 0);
    assert_eq!(
        e.games["g"].first_touch.as_ref().unwrap().reason.as_deref(),
        Some("SPORTS_STATE_STALE")
    );
}

#[test]
fn provider_timestamps_older_than_accepted_or_stale_are_never_fresh_observations() {
    let (mut e, mut t) = pregame();
    t += 1000;
    e.apply(t, st_provider(3, 400, t, t - 100)).unwrap();
    // an older provider state delivered later is ignored; the newer one stays
    t += 1000;
    e.apply(t, st_provider(3, 390, t, t - 50)).unwrap();
    let newer = e.games["g"].sports.clone().unwrap();
    t += 1000;
    e.apply(t, st_provider(3, 395, t, newer.provider_ms.unwrap() - 500))
        .unwrap();
    assert_eq!(
        e.games["g"].sports.as_ref().unwrap().clock_seconds,
        390,
        "older provider state ignored"
    );
    // received just now, but the provider dated it 8 s ago: stale despite a current receive time
    t += 1000;
    e.apply(t, st_provider(3, 380, t, t - 8_000)).unwrap();
    assert!(e.games["g"].sports.is_none());
    assert_eq!(
        e.games["g"].blocker.as_deref(),
        Some("SPORTS_PROVIDER_STALE")
    );
}

/// An open position keeps being managed when ESPN turns bad: the hedge still goes out on the
/// opponent quote, while new entries stay closed.
#[test]
fn existing_position_management_does_not_depend_on_espn() {
    let (mut e, mut t) = pregame();
    t += 1000;
    e.apply(t, st("in", 3, 700, [0, 0], t)).unwrap();
    books(&mut e, t);
    let acts = e.apply(t, q(0, 77, 79, t)).unwrap();
    let Some(Action::Submit { order, .. }) =
        acts.iter().find(|a| matches!(a, Action::Submit { .. }))
    else {
        panic!("{acts:?}")
    };
    let (cid, n) = (order.client_order_id.clone(), order.count);
    let ev = |e: &mut Engine, ev: OrderEvent| {
        e.apply(
            t,
            Input::Order {
                event_id: "g".into(),
                client_order_id: cid.clone(),
                evidence: ev,
            },
        )
        .unwrap();
    };
    ev(&mut e, OrderEvent::Sending);
    ev(
        &mut e,
        OrderEvent::Acked {
            venue_order_id: "v".into(),
            fill_count: 0,
            remaining_count: n,
        },
    );
    ev(
        &mut e,
        OrderEvent::Fill(momento_strategy_nba::Fill {
            fill_id: "f".into(),
            count: n,
            yes_price_centicents: 7800,
            is_taker: Some(false),
            fee_centicents: Some(0),
            ts: t,
        }),
    );
    // ESPN delivers an impossible state, then goes silent.
    t += 500;
    e.apply(t, st("in", 3, 900, [0, 0], t)).unwrap();
    assert!(e.games["g"].sports.is_none());
    assert!(
        e.games["g"].trade.as_ref().unwrap().entry_paused,
        "entry work pauses while sports is unreliable"
    );
    // The opponent quote crosses the hedge trigger: the hedge must still be staged.
    t += 500;
    e.apply(t, q(0, 62, 64, t)).unwrap(); // A is the complement of B, same observation instant
    let acts = e.apply(t, q(1, 36, 38, t)).unwrap();
    let hedge = acts
        .iter()
        .any(|a| matches!(a, Action::Submit { order, .. } if order.role == OrderRole::Hedge));
    assert!(
        hedge,
        "risk management must not disappear because ESPN is bad: {acts:?}"
    );
}

/// Regression: the account snapshot is read every 60 s, so its freshness bound must not be the
/// 5 s sports bound. Under that bound ~90% of genuine first touches were burned (a first touch
/// is terminal) with ACCOUNT_UNRECONCILED.
#[test]
fn a_thirty_second_old_account_snapshot_admits_a_genuine_signal() {
    let (mut e, t) = pregame(); // account observed at t=1000
    let at = t + 30_000;
    e.apply(at, st("in", 3, 700, [0, 0], at)).unwrap();
    books(&mut e, at);
    let acts = e.apply(at, q(0, 77, 79, at)).unwrap();
    assert_eq!(submits(&acts), 1, "{acts:?}");
}

#[test]
fn an_account_snapshot_older_than_two_reconciliation_cycles_still_blocks() {
    let (mut e, t) = pregame();
    let at = t + 130_000;
    e.apply(at, st("pre", 0, 0, [0, 0], at)).unwrap();
    e.apply(at, q(0, 50, 52, at)).unwrap();
    e.apply(at, q(1, 48, 50, at)).unwrap();
    e.apply(at, st("pre", 0, 0, [0, 0], at)).unwrap();
    e.apply(at, st("in", 3, 700, [0, 0], at)).unwrap();
    books(&mut e, at);
    let acts = e.apply(at, q(0, 77, 79, at)).unwrap();
    assert_eq!(submits(&acts), 0);
    assert_eq!(
        e.games["g"].first_touch.as_ref().unwrap().reason.as_deref(),
        Some("ACCOUNT_UNRECONCILED")
    );
}

// ---- unobserved time: outages and restarts make in-game history untrustworthy ----

/// Pregame history, Q3 started, books flowing every 5 s, then `silence` ms with nothing, then a
/// qualifying touch. Returns whether an entry was staged and the engine.
fn touch_after_silence(silence: i64) -> (bool, Engine) {
    let (mut e, mut t) = pregame();
    t += 1000;
    e.apply(t, st("in", 3, 720, [0, 0], t)).unwrap();
    books(&mut e, t);
    e.apply(t, q(0, 50, 52, t)).unwrap();
    t += 5_000;
    e.apply(t, st("in", 3, 700, [0, 0], t)).unwrap();
    e.apply(t, q(0, 60, 62, t)).unwrap();
    t += silence;
    e.apply(t, st("in", 3, 650, [0, 0], t)).unwrap();
    books(&mut e, t);
    let acts = e.apply(t, q(0, 77, 79, t)).unwrap();
    (submits(&acts) == 1, e)
}

#[test]
fn a_short_silence_keeps_history_and_a_long_one_destroys_it_in_game() {
    let (entered, _) = touch_after_silence(6_000);
    assert!(entered, "an ordinary poll interval must not disqualify");
    let (entered, e) = touch_after_silence(45_000);
    assert!(
        !entered,
        "45 s unobserved: the touch may have happened earlier"
    );
    let g = &e.games["g"];
    assert_eq!(
        g.first_touch.as_ref().unwrap().reason.as_deref(),
        Some("FIRST78_HISTORY_UNCERTAIN")
    );
}

#[test]
fn pregame_history_is_rebuilt_after_a_gap_but_in_game_history_is_not() {
    // pregame: silence, then fresh books and the next observed pregame state re-establish it
    let (mut e, mut t) = pregame();
    t += 60_000;
    e.apply(t, q(0, 50, 52, t)).unwrap();
    assert!(!e.games["g"].history_complete);
    e.apply(t, q(1, 48, 50, t)).unwrap();
    e.apply(t, st("pre", 0, 0, [0, 0], t)).unwrap();
    assert!(
        e.games["g"].history_complete,
        "re-established from observed pregame state"
    );
    // in game: an explicit Gap (restart) cannot be repaired
    t += 1000;
    e.apply(t, st("in", 3, 700, [0, 0], t)).unwrap();
    e.apply(
        t,
        Input::Gap {
            reason: "SUPERVISOR_RESTART".into(),
        },
    )
    .unwrap();
    t += 1000;
    e.apply(t, st("in", 3, 690, [0, 0], t)).unwrap();
    books(&mut e, t);
    e.apply(t, q(0, 50, 52, t)).unwrap();
    assert!(!e.games["g"].history_complete);
}
