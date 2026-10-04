//! FIRST78 means the first verified IN-GAME touch. Pregame prices never consume it; a stale sports
//! state whose last word was `pre` is not proof the game started; an unverifiable interval that may
//! contain the tip fails closed. Evidence class: FIXTURE.
use momento_strategy_nba::live_v1::*;

const T0: i64 = 1_791_165_600_000; // 2026-10-05T02:00:00Z
const EQUITY: u64 = 200_000;
const CASH_CC: i64 = 200_000 * 100;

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
        fee_model: momento_strategy_nba::FeeModel::new(
            momento_strategy_nba::FeeType::QuadraticWithMakerFees,
            1000,
            momento_strategy_nba::BalancePrecision::Cent,
        ),
        fee_version: "TEST_ONLY".into(),
        loss: Default::default(),
    }
}

fn engine() -> Engine {
    let mut e = Engine::new(policy(), 0).unwrap();
    account(&mut e, T0);
    e
}

fn account(e: &mut Engine, at: i64) {
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: CASH_CC,
            equity_cents: EQUITY,
            snapshot_id: format!("s{at}"),
            observed_ms: at,
        },
    )
    .unwrap();
}

fn mapping(id: &str) -> Mapping {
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

fn submits(a: &[Action]) -> usize {
    a.iter()
        .filter(|x| matches!(x, Action::Submit { .. }))
        .count()
}

fn blocks(a: &[Action], reason: &str) -> bool {
    a.iter()
        .any(|x| matches!(x, Action::Block { reason: r, .. } if r.starts_with(reason)))
}

/// Registered, pregame history established (fresh `pre` state + both books), at time `at`.
fn pregame(e: &mut Engine, id: &str, at: i64) {
    e.apply(
        at,
        Input::Register {
            mapping: mapping(id),
        },
    )
    .unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
    e.apply(at, qt(id, 0, 50, 52, at)).unwrap();
    e.apply(at, qt(id, 1, 48, 50, at)).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
}

fn g<'a>(e: &'a Engine, id: &str) -> &'a Game {
    &e.games[id]
}

fn untouched(e: &Engine, id: &str) {
    let game = g(e, id);
    assert!(
        game.first_touch.is_none(),
        "FIRST78 must not be consumed: {:?}",
        game.first_touch
    );
    assert!(game.trade.is_none());
}

/// Both books at `at` (quiet, below 78 on A).
fn quiet(e: &mut Engine, id: &str, at: i64) {
    e.apply(at, qt(id, 0, 60, 62, at)).unwrap();
    e.apply(at, qt(id, 1, 38, 40, at)).unwrap();
}

/// Q3 starts and the first in-game A touch happens: returns the actions of the touch.
fn q3_touch(e: &mut Engine, id: &str, at: i64) -> Vec<Action> {
    e.apply(at, sp(id, "in", 3, 700, at)).unwrap();
    e.apply(at, qt(id, 1, 20, 22, at)).unwrap();
    e.apply(at, qt(id, 0, 77, 79, at)).unwrap()
}

// --------------------------------------------------------------------------- A. fresh pre

#[test]
fn fresh_pre_with_a_midpoint_78_neither_records_nor_consumes_first78() {
    let mut e = engine();
    pregame(&mut e, "P1", T0);
    let a = e.apply(T0 + 1000, qt("P1", 0, 77, 79, T0 + 1000)).unwrap();
    assert_eq!(submits(&a), 0);
    assert!(!blocks(&a, "PRIOR_FIRST78_OUTSIDE_WINDOW") && !blocks(&a, "SPORTS_STATE_STALE"));
    untouched(&e, "P1");
    assert_eq!(
        g(&e, "P1").unverified_touch_ms,
        None,
        "fresh pre is verified pregame"
    );
    // it is still eligible once the game really starts
    let t = T0 + 3000;
    e.apply(t, sp("P1", "pre", 0, 0, t)).unwrap();
    let a = q3_touch(&mut e, "P1", t + 1000);
    assert_eq!(submits(&a), 1, "first TRUE in-game touch in Q3 trades");
}

// --------------------------------------------------------------------------- B. stale pre

#[test]
fn stale_pre_with_a_midpoint_78_does_not_burn_and_does_not_count_as_in_game() {
    let mut e = engine();
    pregame(&mut e, "P2", T0);
    let at = T0 + 9_996; // the ESPN state is ~10 s old: stale
    let a = e.apply(at, qt("P2", 0, 77, 79, at)).unwrap();
    assert_eq!(submits(&a), 0);
    assert!(!blocks(&a, "PRIOR_FIRST78_OUTSIDE_WINDOW") && !blocks(&a, "SPORTS_STATE_STALE"));
    untouched(&e, "P2");
    assert_eq!(
        g(&e, "P2").unverified_touch_ms,
        Some(at),
        "recorded as unverifiable only"
    );
    assert_eq!(
        g(&e, "P2").blocker.as_deref(),
        Some("UNVERIFIED_SPORTS_STATE_HIGH_QUOTE")
    );
}

#[test]
fn stale_pre_with_repeated_78_80_pregame_books_stays_unconsumed() {
    let mut e = engine();
    pregame(&mut e, "P3", T0);
    let first = T0 + 8_000;
    for (k, (bid, ask)) in [(77u16, 79u16), (78, 80), (79, 81), (78, 80), (77, 79)]
        .into_iter()
        .enumerate()
    {
        let at = first + k as i64 * 2_000;
        let a = e.apply(at, qt("P3", 0, bid, ask, at)).unwrap();
        assert_eq!(submits(&a), 0);
        assert!(!blocks(&a, "PRIOR_FIRST78_OUTSIDE_WINDOW"));
    }
    untouched(&e, "P3");
    assert_eq!(
        g(&e, "P3").unverified_touch_ms,
        Some(first),
        "the first unverified quote is kept"
    );
}

// --------------------------------------------------------------------------- C. stale -> fresh pre

#[test]
fn stale_pre_then_a_fresh_pre_restores_clean_tracking_and_the_game_stays_eligible() {
    let mut e = engine();
    pregame(&mut e, "P4", T0);
    let at = T0 + 9_000;
    e.apply(at, qt("P4", 0, 77, 79, at)).unwrap();
    assert!(g(&e, "P4").unverified_touch_ms.is_some());
    // fresh pregame state arrives: the earlier quote was provably pregame
    e.apply(at + 500, qt("P4", 1, 48, 50, at + 500)).unwrap();
    e.apply(at + 500, sp("P4", "pre", 0, 0, at + 500)).unwrap();
    assert_eq!(g(&e, "P4").unverified_touch_ms, None);
    assert!(g(&e, "P4").history_complete && g(&e, "P4").pregame_ready);
    assert_eq!(g(&e, "P4").blocker, None);
    untouched(&e, "P4");
    let a = q3_touch(&mut e, "P4", at + 3_000);
    assert_eq!(submits(&a), 1);
}

// --------------------------------------------------------------------------- D. stale -> fresh Q1

#[test]
fn stale_pre_then_fresh_q1_with_no_gap_and_no_high_quote_across_tip_begins_normal_observation() {
    let mut e = engine();
    pregame(&mut e, "P5", T0);
    // the ESPN feed lags for ~20 s while the books keep arriving, all below 78
    for k in 1..=4 {
        quiet(&mut e, "P5", T0 + k * 5_000);
    }
    assert_eq!(
        g(&e, "P5").unverified_touch_ms,
        None,
        "no high quote, nothing unverifiable"
    );
    // the game is now provably in progress (Q1) and the market history was continuous
    let t = T0 + 21_000;
    e.apply(t, sp("P5", "in", 1, 700, t)).unwrap();
    assert!(
        g(&e, "P5").history_complete,
        "continuous history across the tip is trustworthy"
    );
    // normal observation: the first true in-game touch in Q3 trades
    let mut at = t;
    while at < t + 60_000 {
        at += 8_000;
        quiet(&mut e, "P5", at);
        e.apply(at, sp("P5", "in", 1, 600, at)).unwrap();
    }
    let a = q3_touch(&mut e, "P5", at + 1_000);
    assert_eq!(submits(&a), 1);
}

// --------------------------------------------------------------------------- E. spans the tip

#[test]
fn stale_pre_then_an_unverifiable_interval_spanning_the_tip_fails_closed() {
    let mut e = engine();
    pregame(&mut e, "P6", T0);
    let at = T0 + 12_000;
    e.apply(at, qt("P6", 0, 77, 79, at)).unwrap(); // could be pregame OR the real first touch
    assert!(g(&e, "P6").unverified_touch_ms.is_some());
    // the game turns out to be in progress: the interval may contain the tip and the touch
    let t = at + 3_000;
    e.apply(t, sp("P6", "in", 1, 650, t)).unwrap();
    assert!(!g(&e, "P6").history_complete);
    assert_eq!(
        g(&e, "P6").blocker.as_deref(),
        Some("FIRST78_HISTORY_UNCERTAIN:UNVERIFIED_INTERVAL_SPANS_TIP")
    );
    // nothing is invented: the next high quote consumes the game as UNCERTAIN, never as a trade
    let a = e.apply(t + 100, qt("P6", 0, 77, 79, t + 100)).unwrap();
    assert_eq!(submits(&a), 0);
    assert_eq!(
        g(&e, "P6").first_touch.as_ref().unwrap().reason.as_deref(),
        Some("FIRST78_HISTORY_UNCERTAIN")
    );
    // and it is never retroactively tradable
    assert_eq!(submits(&q3_touch(&mut e, "P6", t + 30_000)), 0);
    assert!(g(&e, "P6").trade.is_none());
}

#[test]
fn a_quote_gap_across_the_tip_fails_closed_even_without_a_high_quote() {
    let mut e = engine();
    pregame(&mut e, "P7", T0);
    quiet(&mut e, "P7", T0 + 4_000);
    // 40 s without any book: a touch could have happened unobserved
    quiet(&mut e, "P7", T0 + 44_000);
    assert!(!g(&e, "P7").pregame_ready);
    let t = T0 + 45_000;
    e.apply(t, sp("P7", "in", 1, 600, t)).unwrap();
    assert!(!g(&e, "P7").history_complete);
    assert_eq!(submits(&q3_touch(&mut e, "P7", t + 20_000)), 0);
}

// --------------------------------------------------------------------------- restarts

#[test]
fn a_restart_while_definitely_pre_recovers_pregame_history() {
    let mut e = engine();
    pregame(&mut e, "R1", T0);
    e.apply(
        T0 + 1_000,
        Input::Gap {
            reason: "SUPERVISOR_RESTART".into(),
        },
    )
    .unwrap();
    assert!(!g(&e, "R1").history_complete);
    // after the restart the feeds return and the game is still pre
    let t = T0 + 3_000;
    e.apply(t, qt("R1", 0, 50, 52, t)).unwrap();
    e.apply(t, qt("R1", 1, 48, 50, t)).unwrap();
    e.apply(t, sp("R1", "pre", 0, 0, t)).unwrap();
    assert!(g(&e, "R1").history_complete && g(&e, "R1").pregame_ready);
    account(&mut e, t + 100); // the restart also dropped the account snapshot
    assert_eq!(submits(&q3_touch(&mut e, "R1", t + 5_000)), 1);
}

#[test]
fn a_restart_close_enough_to_tip_that_history_cannot_be_proven_stays_closed() {
    let mut e = engine();
    pregame(&mut e, "R2", T0);
    e.apply(
        T0 + 1_000,
        Input::Gap {
            reason: "SUPERVISOR_RESTART".into(),
        },
    )
    .unwrap();
    // the first fresh state after the restart is already in-game: the tip happened in the gap
    let t = T0 + 90_000;
    account(&mut e, t);
    e.apply(t, qt("R2", 0, 60, 62, t)).unwrap();
    e.apply(t, qt("R2", 1, 38, 40, t)).unwrap();
    e.apply(t, sp("R2", "in", 1, 400, t)).unwrap();
    assert!(!g(&e, "R2").history_complete);
    assert_eq!(submits(&q3_touch(&mut e, "R2", t + 10_000)), 0);
}

// --------------------------------------------------------------------------- pregame vs true in-game

#[test]
fn a_pregame_78_followed_by_the_first_true_q1_78_consumes_via_the_in_game_touch_only() {
    let mut e = engine();
    pregame(&mut e, "Q1", T0);
    e.apply(T0 + 1_000, qt("Q1", 0, 77, 79, T0 + 1_000))
        .unwrap(); // pregame: ignored
    untouched(&e, "Q1");
    let t = T0 + 2_000;
    e.apply(t, sp("Q1", "in", 1, 700, t)).unwrap();
    e.apply(t, qt("Q1", 1, 20, 22, t)).unwrap();
    let a = e.apply(t, qt("Q1", 0, 77, 79, t)).unwrap();
    assert_eq!(submits(&a), 0);
    assert!(
        blocks(&a, "PRIOR_FIRST78_OUTSIDE_WINDOW"),
        "the genuine Q1 touch consumes it"
    );
    let ft = g(&e, "Q1").first_touch.as_ref().unwrap();
    assert_eq!((ft.lane, ft.sports.as_ref().unwrap().period), (None, 1));
    assert_eq!(
        submits(&q3_touch(&mut e, "Q1", t + 20_000)),
        0,
        "later Q3 is not eligible"
    );
}

#[test]
fn a_pregame_ge_78_followed_by_the_first_q2_crossing_trades_the_q2_lane() {
    let mut e = engine();
    pregame(&mut e, "Q2", T0);
    e.apply(T0 + 1_000, qt("Q2", 0, 78, 80, T0 + 1_000))
        .unwrap(); // pregame >= 78: ignored
    untouched(&e, "Q2");
    let t = T0 + 2_000;
    e.apply(t, sp("Q2", "in", 1, 700, t)).unwrap();
    e.apply(t, qt("Q2", 1, 30, 32, t)).unwrap();
    e.apply(t, qt("Q2", 0, 70, 72, t)).unwrap(); // the book fell below 78 after the tip
    untouched(&e, "Q2");
    let t2 = t + 5_000;
    e.apply(t2, sp("Q2", "in", 2, 500, t2)).unwrap();
    e.apply(t2, qt("Q2", 1, 20, 22, t2)).unwrap();
    let a = e.apply(t2, qt("Q2", 0, 77, 79, t2)).unwrap();
    assert_eq!(submits(&a), 1);
    assert_eq!(
        g(&e, "Q2").trade.as_ref().unwrap().lane,
        LaneId::NbaFirst78Q2_4
    );
}

// --------------------------------------------------------------------------- exact BKN @ CHA regression

#[test]
fn bkn_at_cha_exact_regression_a_stale_pre_state_no_longer_burns_the_game() {
    // 2026-10-03 07:37:59.284Z: CHA (side 1) quoted 76/80 while ESPN's `pre` state was 9.996 s old.
    let mut e = engine();
    let sports_at = T0;
    let quote_at = T0 + 9_996;
    e.apply(
        sports_at,
        Input::Register {
            mapping: mapping("BKNCHA"),
        },
    )
    .unwrap();
    e.apply(sports_at, sp("BKNCHA", "pre", 0, 0, sports_at))
        .unwrap();
    e.apply(sports_at, qt("BKNCHA", 0, 28, 31, sports_at))
        .unwrap();
    e.apply(sports_at, qt("BKNCHA", 1, 72, 74, sports_at))
        .unwrap();
    e.apply(sports_at, sp("BKNCHA", "pre", 0, 0, sports_at))
        .unwrap();
    let a = e
        .apply(quote_at, qt("BKNCHA", 1, 76, 80, quote_at))
        .unwrap();
    assert!(
        !blocks(&a, "SPORTS_STATE_STALE"),
        "the old behaviour logged SPORTS_STATE_STALE here"
    );
    untouched(&e, "BKNCHA");
    // ESPN catches up: still pre. The game is fully eligible again.
    let t = quote_at + 400;
    e.apply(t, qt("BKNCHA", 0, 24, 27, t)).unwrap();
    e.apply(t, qt("BKNCHA", 1, 72, 74, t)).unwrap();
    e.apply(t, sp("BKNCHA", "pre", 0, 0, t)).unwrap();
    assert!(g(&e, "BKNCHA").history_complete && g(&e, "BKNCHA").pregame_ready);
    // tip, Q3, and the first true in-game touch by CHA (the B side) trades
    let t2 = t + 4_000;
    account(&mut e, t2);
    e.apply(t2, sp("BKNCHA", "in", 3, 700, t2)).unwrap();
    e.apply(t2, qt("BKNCHA", 0, 20, 22, t2)).unwrap();
    let a = e.apply(t2, qt("BKNCHA", 1, 77, 79, t2)).unwrap();
    assert_eq!(submits(&a), 1);
    assert_eq!(g(&e, "BKNCHA").trade.as_ref().unwrap().selected, 1);
}

// --------------------------------------------------------------------------- invariants

#[test]
fn no_pregame_or_unverified_quote_can_create_an_outside_window_block_or_consume_the_token() {
    // every mix of fresh/stale `pre` state with high books, repeated, never touches FIRST78
    for stale_gap in [0i64, 1_000, 4_999, 5_001, 9_996, 25_000] {
        for (bid, ask) in [(77u16, 79u16), (78, 80), (82, 84), (90, 92)] {
            let mut e = engine();
            pregame(&mut e, "I1", T0);
            let mut all: Vec<Action> = Vec::new();
            for k in 0..6i64 {
                let at = T0 + stale_gap + k * 1_500;
                all.extend(e.apply(at, qt("I1", 0, bid, ask, at)).unwrap());
                all.extend(e.apply(at, qt("I1", 1, 100 - ask, 100 - bid, at)).unwrap());
            }
            assert!(
                !blocks(&all, "PRIOR_FIRST78_OUTSIDE_WINDOW"),
                "gap {stale_gap} book {bid}/{ask}"
            );
            assert!(
                !blocks(&all, "SPORTS_STATE_STALE"),
                "gap {stale_gap} book {bid}/{ask}"
            );
            assert_eq!(submits(&all), 0);
            untouched(&e, "I1");
        }
    }
}

#[test]
fn a_genuine_in_game_gap_still_fails_closed_and_a_stale_in_game_state_still_refuses_the_touch() {
    // the sports feed goes stale AFTER the game was observed in progress: that is a real in-game
    // touch we cannot classify, so it is consumed and refused (unchanged fail-closed behaviour)
    let mut e = engine();
    pregame(&mut e, "G1", T0);
    let t = T0 + 1_000;
    e.apply(t, sp("G1", "in", 3, 700, t)).unwrap();
    quiet(&mut e, "G1", t + 1_000);
    let at = t + 9_000; // the in-game state is now 9 s old
    let a = e.apply(at, qt("G1", 0, 77, 79, at)).unwrap();
    assert_eq!(submits(&a), 0);
    assert_eq!(
        g(&e, "G1").first_touch.as_ref().unwrap().reason.as_deref(),
        Some("SPORTS_STATE_STALE")
    );
    assert!(g(&e, "G1").trade.is_none());
}

#[test]
fn global_first_in_game_touch_and_one_trade_per_game_are_preserved() {
    let mut e = engine();
    pregame(&mut e, "O1", T0);
    e.apply(T0 + 500, qt("O1", 0, 80, 82, T0 + 500)).unwrap(); // pregame, ignored
    let a = q3_touch(&mut e, "O1", T0 + 3_000);
    assert_eq!(submits(&a), 1);
    let lane = g(&e, "O1").trade.as_ref().unwrap().lane;
    // nothing afterwards creates a second trade or changes the owner
    let t = T0 + 8_000;
    e.apply(t, sp("O1", "in", 3, 600, t)).unwrap();
    e.apply(t, qt("O1", 0, 60, 62, t)).unwrap();
    let a = e.apply(t + 100, qt("O1", 0, 80, 82, t + 100)).unwrap();
    assert_eq!(submits(&a), 0);
    assert_eq!(g(&e, "O1").trade.as_ref().unwrap().lane, lane);
}
