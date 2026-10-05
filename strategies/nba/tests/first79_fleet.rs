//! FIRST79 fleet: four lanes, one global first touch per game, integer capacity units (3 / 2 / 24),
//! exact hedge-collateral reservation, 4% / 6% sizing. Evidence class: FIXTURE / SIMULATED_FILL.
use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, Fill, Liquidity, OrderEvent, OrderRole, OrderSpec,
    live_v1::*,
};

const EQUITY_CENTS: u64 = 200_000; // $2,000.00
const CASH_CC: i64 = 200_000 * 100;
const T0: i64 = 1_791_165_600_000; // 2026-10-05T02:00:00Z (inside session 2026-10-04)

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

fn engine(cash_cc: i64) -> Engine {
    let mut e = Engine::new(policy(), 0).unwrap();
    account(&mut e, T0, EQUITY_CENTS, cash_cc);
    e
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

fn mapping(id: &str, sport: Sport, p5: bool, evidence: bool) -> Mapping {
    Mapping {
        event_id: id.into(),
        sport,
        tickers: [format!("{id}-A"), format!("{id}-B")],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: evidence.then(|| "fixture".to_string()),
        both_p5: p5,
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

fn entry_of(a: &[Action]) -> Option<OrderSpec> {
    a.iter().find_map(|x| match x {
        Action::Submit { order, .. } if order.role == OrderRole::Entry => Some(order.clone()),
        _ => None,
    })
}

fn admitted(a: &[Action]) -> Vec<(String, u32, u32)> {
    a.iter()
        .filter_map(|x| match x {
            Action::Admitted {
                strategy_id,
                entry_budget_bps,
                capacity_units,
                ..
            } => Some((strategy_id.clone(), *entry_budget_bps, *capacity_units)),
            _ => None,
        })
        .collect()
}

/// Register a game and establish complete pregame history (the live feed order).
fn pregame(e: &mut Engine, id: &str, sport: Sport, p5: bool, evidence: bool, at: i64) {
    e.apply(
        at,
        Input::Register {
            mapping: mapping(id, sport, p5, evidence),
        },
    )
    .unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
    e.apply(at, qt(id, 0, 50, 52, at)).unwrap();
    e.apply(at, qt(id, 1, 48, 50, at)).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
}

/// In-game state, the opponent's book, then the first A touch at 78/80 (mid 79).
fn touch_at(e: &mut Engine, id: &str, period: u8, clock: u16, at: i64) -> Vec<Action> {
    e.apply(at, sp(id, "in", period, clock, at)).unwrap();
    e.apply(at, qt(id, 1, 20, 22, at)).unwrap();
    e.apply(at, qt(id, 0, 78, 80, at)).unwrap()
}

fn nba(e: &mut Engine, id: &str, period: u8, clock: u16, at: i64) -> Vec<Action> {
    pregame(e, id, Sport::NBA, false, false, at);
    touch_at(e, id, period, clock, at)
}

fn ncaab(e: &mut Engine, id: &str, period: u8, clock: u16, at: i64) -> Vec<Action> {
    pregame(e, id, Sport::NCAAB, true, true, at);
    touch_at(e, id, period, clock, at)
}

fn lane(e: &Engine, id: &str) -> Option<LaneId> {
    e.games[id].trade.as_ref().map(|t| t.lane)
}

fn touch_lane(e: &Engine, id: &str) -> Option<Option<LaneId>> {
    e.games[id].first_touch.as_ref().map(|f| f.lane)
}

/// A later A re-touch of 78 after the book dipped (any period), to prove nothing re-enters.
fn rehit(e: &mut Engine, id: &str, period: u8, clock: u16, at: i64) -> usize {
    e.apply(at, sp(id, "in", period, clock, at)).unwrap();
    e.apply(at, qt(id, 0, 60, 62, at)).unwrap();
    let mut n = submits(&e.apply(at + 10, qt(id, 0, 78, 80, at + 10)).unwrap());
    n += submits(&e.apply(at + 20, qt(id, 0, 81, 83, at + 20)).unwrap());
    n
}

fn roundtrip(e: &Engine) -> Engine {
    serde_json::from_slice(&serde_json::to_vec(e).unwrap()).unwrap()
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

fn rest(e: &mut Engine, at: i64, id: &str, o: &OrderSpec) {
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

fn fill(e: &mut Engine, at: i64, id: &str, o: &OrderSpec, n: u32, fid: &str) {
    let fee = policy()
        .fee_model
        .order_fee_centicents(Liquidity::Maker, n, o.price_cents)
        .unwrap();
    ord(
        e,
        at,
        id,
        &o.client_order_id,
        OrderEvent::Fill(Fill {
            fill_id: fid.into(),
            count: n,
            yes_price_centicents: u32::from(o.price_cents) * 100,
            is_taker: Some(false),
            fee_centicents: Some(fee),
            ts: at,
        }),
    );
}

fn units(e: &Engine, now: i64) -> (u32, u32, u32) {
    let f = e.fleet_snapshot(now);
    (
        f.capacity_units_used,
        f.capacity_units_reserved,
        f.capacity_units_available,
    )
}

// ============================================================================ first touch: NBA

#[test]
fn nba_1_first79_in_q1_never_trades_and_consumes_the_game() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N1", 1, 300, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(
        touch_lane(&e, "N1"),
        Some(None),
        "consumed, outside every window"
    );
    assert!(e.games["N1"].trade.is_none());
    assert_eq!(rehit(&mut e, "N1", 2, 400, T0 + 1000), 0, "Q2 re-hit");
    assert_eq!(rehit(&mut e, "N1", 3, 400, T0 + 5000), 0, "Q3 re-hit");
    assert!(e.games["N1"].trade.is_none());
}

#[test]
fn nba_2_first79_in_q2_trades_the_q2_lane_only_at_4_percent() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N2", 2, 400, T0);
    assert_eq!(submits(&a), 1);
    assert_eq!(admitted(&a), vec![("NBA_FIRST79_Q2_4".to_string(), 400, 2)]);
    assert_eq!(lane(&e, "N2"), Some(LaneId::NbaFirst79Q2_4));
    // 4% of the frozen $2,000 epoch = $80.00; the whole entry order stays inside it
    let t = e.games["N2"].trade.as_ref().unwrap();
    assert_eq!(t.budget.acquisition_budget_cents, 8_000);
    let o = entry_of(&a).unwrap();
    assert!(i64::from(o.count) * i64::from(o.price_cents) * 100 <= 8_000 * 100);
}

#[test]
fn nba_3_q2_trade_then_q3_rehit_creates_no_second_trade() {
    let mut e = engine(CASH_CC);
    nba(&mut e, "N3", 2, 400, T0);
    assert_eq!(rehit(&mut e, "N3", 3, 600, T0 + 2000), 0);
    let t = e.games["N3"].trade.as_ref().unwrap();
    assert_eq!(t.lane, LaneId::NbaFirst79Q2_4, "identity never mutates");
    assert_eq!(
        t.book
            .orders
            .iter()
            .filter(|o| o.spec.role == OrderRole::Entry)
            .count()
            .min(1),
        1
    );
}

#[test]
fn nba_4_first79_at_halftime_consumes_and_blocks_q3() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N4", 2, 0, T0); // Q2 0:00 = intermission
    assert_eq!(submits(&a), 0);
    assert_eq!(touch_lane(&e, "N4"), Some(None));
    assert_eq!(rehit(&mut e, "N4", 3, 650, T0 + 3000), 0);
    assert!(e.games["N4"].trade.is_none());
}

#[test]
fn nba_5_no_earlier_touch_first79_in_q3_trades_the_q3_lane_at_6_percent() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N5", 3, 700, T0);
    assert_eq!(submits(&a), 1);
    assert_eq!(admitted(&a), vec![("NBA_FIRST79_Q3_6".to_string(), 600, 3)]);
    assert_eq!(
        e.games["N5"]
            .trade
            .as_ref()
            .unwrap()
            .budget
            .acquisition_budget_cents,
        12_000
    );
}

#[test]
fn nba_6_first79_in_q4_consumes_without_a_trade() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N6", 4, 600, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(touch_lane(&e, "N6"), Some(None));
}

#[test]
fn nba_7_a_duplicate_q2_signal_is_one_admission() {
    let mut e = engine(CASH_CC);
    let first = nba(&mut e, "N7", 2, 400, T0);
    assert_eq!(admitted(&first).len(), 1);
    let mut again = 0;
    let mut adm = 0;
    for k in 1..6 {
        let a = e.apply(T0 + k, qt("N7", 0, 78, 80, T0 + k)).unwrap();
        again += submits(&a);
        adm += admitted(&a).len();
    }
    assert_eq!((again, adm), (0, 0), "duplicates are inert");
}

#[test]
fn nba_8_restart_after_a_q2_consumption_keeps_q3_blocked() {
    let mut e = engine(CASH_CC);
    nba(&mut e, "N8", 2, 400, T0);
    let mut e = roundtrip(&e);
    assert_eq!(lane(&e, "N8"), Some(LaneId::NbaFirst79Q2_4));
    assert_eq!(rehit(&mut e, "N8", 3, 600, T0 + 4000), 0);
    // and an outside-window consumption survives a restart too
    nba(&mut e, "N8b", 1, 300, T0 + 6000);
    let mut e = roundtrip(&e);
    assert_eq!(rehit(&mut e, "N8b", 3, 600, T0 + 9000), 0);
}

#[test]
fn nba_9_a_q2_zero_fill_still_consumes_the_game_and_releases_capacity() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N9", 2, 400, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "N9", &o);
    assert_eq!(
        units(&e, T0).1,
        2,
        "reserved while the entry can still fill"
    );
    // a Q2 signal is NOT erased when Q2 ends: it carries into Q3 (same strategy, same units)
    let carry = e
        .apply(T0 + 3000, sp("N9", "in", 3, 700, T0 + 3000))
        .unwrap();
    assert!(
        !carry.iter().any(|x| matches!(x, Action::Cancel { .. })),
        "the signal stays alive into Q3: {carry:?}"
    );
    assert_eq!(
        units(&e, T0 + 3000).1,
        2,
        "still reserved, still the Q2 lane"
    );
    // the END OF Q3 is the final execution window: the engine cancels the resting entry; the venue
    // proves zero fills
    let acts = e.apply(T0 + 6000, sp("N9", "in", 3, 0, T0 + 6000)).unwrap();
    assert!(
        acts.iter().any(|x| matches!(x, Action::Cancel { .. })),
        "{acts:?}"
    );
    ord(
        &mut e,
        T0 + 6001,
        "N9",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        T0 + 6002,
        "N9",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count,
        },
    );
    ord(
        &mut e,
        T0 + 6003,
        "N9",
        &o.client_order_id,
        OrderEvent::Snapshot {
            venue_order_id: "v".into(),
            status: momento_strategy_nba::orders::VenueStatus::Canceled,
            fill_count: 0,
            remaining_count: 0,
        },
    );
    assert_eq!(
        units(&e, T0 + 6004),
        (0, 0, 24),
        "zero-fill, reconciled: released"
    );
    assert_eq!(
        rehit(&mut e, "N9", 3, 650, T0 + 7000),
        0,
        "the game stays consumed"
    );
    assert_eq!(lane(&e, "N9"), Some(LaneId::NbaFirst79Q2_4));
}

#[test]
fn nba_10_a_q2_partial_fill_is_a_normal_smaller_position_and_keeps_its_units() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "N10", 2, 400, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "N10", &o);
    fill(&mut e, T0 + 1, "N10", &o, 3, "f1");
    e.apply(T0 + 6000, sp("N10", "in", 3, 700, T0 + 6000))
        .unwrap();
    assert_eq!(
        units(&e, T0 + 6001).0,
        2,
        "an open position keeps exactly 2 units"
    );
    assert_eq!(rehit(&mut e, "N10", 3, 650, T0 + 7000), 0);
    assert_eq!(lane(&e, "N10"), Some(LaneId::NbaFirst79Q2_4));
}

// ============================================================================ first touch: NCAAB

#[test]
fn ncaab_1_first79_in_h1_first_ten_consumes_and_blocks_every_later_lane() {
    let mut e = engine(CASH_CC);
    let a = ncaab(&mut e, "C1", 1, 700, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(touch_lane(&e, "C1"), Some(None));
    assert_eq!(rehit(&mut e, "C1", 1, 300, T0 + 1000), 0, "H1 second ten");
    assert_eq!(rehit(&mut e, "C1", 2, 1100, T0 + 5000), 0, "H2 first ten");
}

#[test]
fn ncaab_2_boundaries_h1_follow_the_frozen_research_window() {
    // research backtest_ncaab.py: H1_2 = period 1 and 0 < remaining <= 600
    for (clock, lane_expected) in [
        (601u16, None),
        (600, Some(LaneId::NcaabFirst79H1Second10_4)),
        (599, Some(LaneId::NcaabFirst79H1Second10_4)),
        (1, Some(LaneId::NcaabFirst79H1Second10_4)),
        (0, None),
    ] {
        let mut e = engine(CASH_CC);
        ncaab(&mut e, "C2", 1, clock, T0);
        assert_eq!(
            touch_lane(&e, "C2"),
            Some(lane_expected),
            "H1 clock {clock}"
        );
        assert_eq!(lane(&e, "C2"), lane_expected, "H1 clock {clock}");
    }
}

#[test]
fn ncaab_3_h1_second_ten_trades_the_early_lane_at_4_percent() {
    let mut e = engine(CASH_CC);
    let a = ncaab(&mut e, "C3", 1, 300, T0);
    assert_eq!(submits(&a), 1);
    assert_eq!(
        admitted(&a),
        vec![("NCAAB_FIRST79_H1_SECOND10_4".to_string(), 400, 2)]
    );
    assert_eq!(
        e.games["C3"]
            .trade
            .as_ref()
            .unwrap()
            .budget
            .acquisition_budget_cents,
        8_000
    );
}

#[test]
fn ncaab_4_a_later_h2_rehit_after_an_h1_admission_is_blocked() {
    let mut e = engine(CASH_CC);
    ncaab(&mut e, "C4", 1, 300, T0);
    assert_eq!(rehit(&mut e, "C4", 2, 1100, T0 + 5000), 0);
    assert_eq!(lane(&e, "C4"), Some(LaneId::NcaabFirst79H1Second10_4));
}

#[test]
fn ncaab_5_a_halftime_first_touch_consumes() {
    let mut e = engine(CASH_CC);
    let a = ncaab(&mut e, "C5", 1, 0, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(touch_lane(&e, "C5"), Some(None));
    assert_eq!(rehit(&mut e, "C5", 2, 1100, T0 + 5000), 0);
}

#[test]
fn ncaab_6_no_earlier_touch_h2_first_ten_trades_the_late_lane_at_6_percent() {
    let mut e = engine(CASH_CC);
    let a = ncaab(&mut e, "C6", 2, 1100, T0);
    assert_eq!(submits(&a), 1);
    assert_eq!(
        admitted(&a),
        vec![("NCAAB_FIRST79_H2_FIRST10_6".to_string(), 600, 3)]
    );
    assert_eq!(
        e.games["C6"]
            .trade
            .as_ref()
            .unwrap()
            .budget
            .acquisition_budget_cents,
        12_000
    );
}

#[test]
fn ncaab_7_h2_boundaries_follow_the_contract_and_a_late_h2_touch_consumes() {
    // contract + research: H2_1 = period 2 and 600 <= remaining <= 1200
    for (clock, lane_expected) in [
        (1200u16, Some(LaneId::NcaabFirst79H2First10_6)),
        (1199, Some(LaneId::NcaabFirst79H2First10_6)),
        (601, Some(LaneId::NcaabFirst79H2First10_6)),
        (600, Some(LaneId::NcaabFirst79H2First10_6)),
        (599, None),
        (500, None),
    ] {
        let mut e = engine(CASH_CC);
        ncaab(&mut e, "C7", 2, clock, T0);
        assert_eq!(
            touch_lane(&e, "C7"),
            Some(lane_expected),
            "H2 clock {clock}"
        );
        assert_eq!(lane(&e, "C7"), lane_expected, "H2 clock {clock}");
    }
}

#[test]
fn ncaab_8_a_non_p5_game_is_never_admitted_but_is_consumed() {
    let mut e = engine(CASH_CC);
    pregame(&mut e, "C8", Sport::NCAAB, false, true, T0);
    let a = touch_at(&mut e, "C8", 1, 300, T0);
    assert_eq!(submits(&a), 0);
    assert!(e.games["C8"].trade.is_none());
    assert_eq!(
        e.games["C8"]
            .first_touch
            .as_ref()
            .unwrap()
            .reason
            .as_deref(),
        Some("NCAAB_P5_MEMBERSHIP_UNVERIFIED")
    );
    assert_eq!(rehit(&mut e, "C8", 2, 1100, T0 + 5000), 0);
}

#[test]
fn ncaab_9_uncertain_conference_evidence_blocks_admission() {
    let mut e = engine(CASH_CC);
    pregame(&mut e, "C9", Sport::NCAAB, true, false, T0); // both_p5 claimed, no evidence
    let a = touch_at(&mut e, "C9", 1, 300, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(
        e.games["C9"]
            .first_touch
            .as_ref()
            .unwrap()
            .reason
            .as_deref(),
        Some("NCAAB_P5_MEMBERSHIP_UNVERIFIED")
    );
}

#[test]
fn ncaab_10_restart_preserves_the_consumed_state() {
    let mut e = engine(CASH_CC);
    ncaab(&mut e, "C10", 1, 700, T0);
    let mut e = roundtrip(&e);
    assert_eq!(touch_lane(&e, "C10"), Some(None));
    assert_eq!(rehit(&mut e, "C10", 2, 1100, T0 + 5000), 0);
    ncaab(&mut e, "C10b", 1, 300, T0 + 6000);
    let mut e = roundtrip(&e);
    assert_eq!(lane(&e, "C10b"), Some(LaneId::NcaabFirst79H1Second10_4));
    assert_eq!(rehit(&mut e, "C10b", 2, 1100, T0 + 9000), 0);
}

// ============================================================================ capacity (integers)

/// Admit one game per (sport/period/clock) lane request; returns whether it got a trade.
fn admit_n(e: &mut Engine, prefix: &str, n: usize, kind: LaneId, at: &mut i64) -> usize {
    let mut got = 0;
    for i in 0..n {
        let id = format!("{prefix}{i}");
        *at += 10;
        let a = match kind {
            LaneId::NbaFirst79Q3_6 => nba(e, &id, 3, 700, *at),
            LaneId::NbaFirst79Q2_4 => nba(e, &id, 2, 400, *at),
            LaneId::NcaabFirst79H2First10_6 => ncaab(e, &id, 2, 1100, *at),
            LaneId::NcaabFirst79H1Second10_4 => ncaab(e, &id, 1, 300, *at),
        };
        got += usize::from(submits(&a) == 1);
    }
    got
}

#[test]
fn capacity_accepts_every_combination_that_sums_to_at_most_24() {
    use LaneId::*;
    for (std_n, early_n) in [(8usize, 0usize), (0, 12), (4, 6), (6, 3), (0, 0)] {
        let mut e = engine(CASH_CC);
        let mut at = T0;
        assert_eq!(admit_n(&mut e, "S", std_n, NbaFirst79Q3_6, &mut at), std_n);
        assert_eq!(
            admit_n(&mut e, "E", early_n, NbaFirst79Q2_4, &mut at),
            early_n
        );
        let (used, reserved, avail) = units(&e, at);
        assert_eq!(
            used + reserved,
            (std_n * 3 + early_n * 2) as u32,
            "{std_n}x3 + {early_n}x2"
        );
        assert_eq!(avail, 24 - used - reserved);
        assert_eq!(e.fleet_snapshot(at).hedge_capacity_safe, Some(true));
    }
}

#[test]
fn capacity_rejects_25_units_in_every_combination() {
    use LaneId::*;
    // 7 standard + 2 early = 25: the second early is refused
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "S", 7, NbaFirst79Q3_6, &mut at), 7);
    assert_eq!(admit_n(&mut e, "E", 2, NbaFirst79Q2_4, &mut at), 1);
    assert_eq!(units(&e, at).2, 1);
    // 5 standard + 5 early = 25: the fifth early is refused
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "S", 5, NbaFirst79Q3_6, &mut at), 5);
    assert_eq!(admit_n(&mut e, "E", 5, NbaFirst79Q2_4, &mut at), 4);
    // a ninth standard is refused (8 x 3 = 24)
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "S", 9, NbaFirst79Q3_6, &mut at), 8);
    let blocked = e.games["S8"].first_touch.as_ref().unwrap().reason.clone();
    assert_eq!(blocked.as_deref(), Some("CONCURRENT_HEDGE_CAPACITY_LIMIT"));
}

#[test]
fn ncaab_lanes_share_the_same_24_units_and_there_is_no_separate_pool() {
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "A", 4, LaneId::NbaFirst79Q3_6, &mut at), 4); // 12
    assert_eq!(
        admit_n(&mut e, "B", 2, LaneId::NcaabFirst79H2First10_6, &mut at),
        2
    ); // 6
    assert_eq!(
        admit_n(&mut e, "C", 3, LaneId::NcaabFirst79H1Second10_4, &mut at),
        3
    ); // 6
    assert_eq!(units(&e, at), (0, 24, 0), "all reserved, none available");
    assert_eq!(admit_n(&mut e, "D", 1, LaneId::NbaFirst79Q2_4, &mut at), 0);
}

#[test]
fn capacity_available_but_collateral_short_rejects_and_capacity_full_with_cash_rejects() {
    // plenty of units, but cash covers only one $2,000 x 12% reservation... not two
    let mut e = engine(CASH_CC / 6);
    let mut at = T0;
    let got = admit_n(&mut e, "L", 3, LaneId::NbaFirst79Q3_6, &mut at);
    assert_eq!(got, 1, "collateral, not capacity, stops it");
    assert!(units(&e, at).2 > 0);
    // abundant cash, capacity full
    let mut e = engine(CASH_CC * 10);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "F", 9, LaneId::NbaFirst79Q3_6, &mut at), 8);
    // both available: admits
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "G", 1, LaneId::NbaFirst79Q2_4, &mut at), 1);
}

#[test]
fn two_simultaneous_candidates_for_the_last_capacity_admit_exactly_one() {
    let mut e = engine(CASH_CC);
    let mut at = T0;
    assert_eq!(admit_n(&mut e, "S", 7, LaneId::NbaFirst79Q3_6, &mut at), 7); // 21 units, 3 left
    // two Q3 games touch in the same instant: only one 3-unit slot exists
    pregame(&mut e, "R1", Sport::NBA, false, false, at + 100);
    pregame(&mut e, "R2", Sport::NBA, false, false, at + 100);
    let a = touch_at(&mut e, "R1", 3, 700, at + 200);
    let b = touch_at(&mut e, "R2", 3, 700, at + 200);
    assert_eq!(submits(&a) + submits(&b), 1);
    assert_eq!(units(&e, at + 300), (0, 24, 0));
}

#[test]
fn capacity_lifecycle_release_retain_and_never_on_unknown() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "K1", 3, 700, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "K1", &o);
    assert_eq!(units(&e, T0), (0, 3, 21));
    fill(&mut e, T0 + 1, "K1", &o, 2, "f1");
    assert_eq!(
        units(&e, T0 + 2),
        (3, 0, 21),
        "any fill: held as an open position"
    );
    // an UNKNOWN outcome on a resting order never releases
    let a2 = nba(&mut e, "K2", 3, 700, T0 + 10);
    let o2 = entry_of(&a2).unwrap();
    ord(
        &mut e,
        T0 + 11,
        "K2",
        &o2.client_order_id,
        OrderEvent::Sending,
    );
    ord(
        &mut e,
        T0 + 12,
        "K2",
        &o2.client_order_id,
        OrderEvent::Ambiguous {
            reason: "timeout".into(),
        },
    );
    assert_eq!(units(&e, T0 + 13).1, 3, "UNKNOWN keeps its units");
    // an ACK is not a release either
    rest(&mut e, T0 + 14, "K1", &o);
    // restart preserves ownership of the units
    let e2 = roundtrip(&e);
    assert_eq!(units(&e2, T0 + 20), units(&e, T0 + 20));
}

#[test]
fn a_late_fill_after_a_cancellation_reacquires_the_units() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "K3", 2, 400, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "K3", &o);
    e.apply(T0 + 6000, sp("K3", "in", 3, 700, T0 + 6000))
        .unwrap();
    ord(
        &mut e,
        T0 + 6001,
        "K3",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        T0 + 6002,
        "K3",
        &o.client_order_id,
        OrderEvent::CancelNotFound,
    );
    // a fill the venue reports after the cancel
    fill(&mut e, T0 + 6003, "K3", &o, 1, "late");
    let (used, reserved, _) = units(&e, T0 + 6004);
    assert_eq!(
        used + reserved,
        2,
        "the late fill is a real position: its 2 units are held"
    );
}

#[test]
fn settlement_completion_releases_the_units_and_counts_one_unweighted_trade() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "K4", 2, 400, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "K4", &o);
    fill(&mut e, T0 + 1, "K4", &o, o.count, "f1");
    ord(
        &mut e,
        T0 + 2,
        "K4",
        &o.client_order_id,
        OrderEvent::Snapshot {
            venue_order_id: "v".into(),
            status: momento_strategy_nba::orders::VenueStatus::Executed,
            fill_count: o.count,
            remaining_count: 0,
        },
    );
    // not complete yet: the position is open
    assert_eq!(units(&e, T0 + 3).0, 2);
    e.apply(
        T0 + 4,
        Input::Complete {
            event_id: "K4".into(),
            net_pnl_centicents: -1_000,
            initial_contracts: o.count,
            reconciliation_id: "settle:K4:x".into(),
        },
    )
    .unwrap();
    assert_eq!(units(&e, T0 + 5), (0, 0, 24));
    let f = e.fleet_snapshot(T0 + 5);
    let lane_row = f
        .lanes
        .iter()
        .find(|l| l.strategy_id == "NBA_FIRST79_Q2_4")
        .unwrap();
    assert_eq!(
        lane_row.completions, 1,
        "one trade is one completion, not 2/3"
    );
}

// ============================================================================ trade counts unweighted

#[test]
fn the_session_cap_counts_trades_not_capacity_units() {
    let mut p = policy();
    p.max_filled_trades_per_session = 3;
    p.lanes = LaneTable::with_portfolio_units(240); // capacity is not the limiting factor
    let mut e = Engine::new(p, 0).unwrap();
    account(&mut e, T0, EQUITY_CENTS, CASH_CC * 20);
    let mut at = T0;
    // three 2-unit early trades = 3 trades (not 2.0)
    assert_eq!(admit_n(&mut e, "E", 3, LaneId::NbaFirst79Q2_4, &mut at), 3);
    assert_eq!(admit_n(&mut e, "X", 1, LaneId::NbaFirst79Q2_4, &mut at), 0);
    assert_eq!(
        e.games["X0"]
            .first_touch
            .as_ref()
            .unwrap()
            .reason
            .as_deref(),
        Some("SESSION_TRADE_CAP_REACHED")
    );
}

// ============================================================================ exact hedge reservation

fn trade<'a>(e: &'a Engine, id: &str) -> &'a Trade {
    e.games[id].trade.as_ref().unwrap()
}

#[test]
fn exact_hedge_reserve_is_residual_times_the_ceiling_plus_maker_fees() {
    let p = policy();
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "H1", 3, 700, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "H1", &o);
    fill(&mut e, T0 + 1, "H1", &o, 60, "f1");
    // 60 filled; the rest of the entry order can still fill: worst-case residual is the whole order
    let t = trade(&e, "H1");
    let worst = i64::from(o.count);
    let ceiling = p.hedge_ceiling_cents;
    let expect = worst * i64::from(ceiling) * 100
        + p.fee_model
            .order_fee_centicents(Liquidity::Maker, o.count, ceiling)
            .unwrap();
    assert_eq!(exact_hedge_cc(&p, t), expect);
    // the entry is cancelled and settled at 60: residual is exactly 60 contracts
    e.apply(T0 + 100, sp("H1", "in", 4, 700, T0 + 100)).unwrap();
    ord(
        &mut e,
        T0 + 101,
        "H1",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        T0 + 102,
        "H1",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count - 60,
        },
    );
    ord(
        &mut e,
        T0 + 103,
        "H1",
        &o.client_order_id,
        OrderEvent::Snapshot {
            venue_order_id: "v".into(),
            status: momento_strategy_nba::orders::VenueStatus::Canceled,
            fill_count: 60,
            remaining_count: 0,
        },
    );
    let t = trade(&e, "H1");
    let exact = 60 * i64::from(p.hedge_ceiling_cents) * 100
        + p.fee_model
            .order_fee_centicents(Liquidity::Maker, 60, p.hedge_ceiling_cents)
            .unwrap();
    assert_eq!(exact_hedge_cc(&p, t), exact);
    assert!(e.fleet_snapshot(T0 + 104).exact_required_hedge_reserve_cc >= exact);
}

#[test]
fn partial_b_fills_release_reserve_and_a_late_a_fill_raises_it_before_the_next_admission() {
    let p = policy();
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "H2", 3, 700, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "H2", &o);
    fill(&mut e, T0 + 1, "H2", &o, 40, "f1");
    // Q3 ends: the remainder is cancelled; the venue proves exactly 40 filled
    e.apply(T0 + 100, sp("H2", "in", 4, 700, T0 + 100)).unwrap();
    ord(
        &mut e,
        T0 + 101,
        "H2",
        &o.client_order_id,
        OrderEvent::CancelSent,
    );
    ord(
        &mut e,
        T0 + 102,
        "H2",
        &o.client_order_id,
        OrderEvent::CancelAcked {
            reduced_by: o.count - 40,
        },
    );
    ord(
        &mut e,
        T0 + 103,
        "H2",
        &o.client_order_id,
        OrderEvent::Snapshot {
            venue_order_id: "v".into(),
            status: momento_strategy_nba::orders::VenueStatus::Canceled,
            fill_count: 40,
            remaining_count: 0,
        },
    );
    let cost = |q: u32| {
        i64::from(q) * i64::from(p.hedge_ceiling_cents) * 100
            + p.fee_model
                .order_fee_centicents(Liquidity::Maker, q, p.hedge_ceiling_cents)
                .unwrap()
    };
    assert_eq!(exact_hedge_cc(&p, trade(&e, "H2")), cost(40));
    // B reaches the LOW-bucket stop (best bid 34 for fills at 78) on a consistent book: the hedge is staged for the residual
    let t = T0 + 200;
    let mut acts = e.apply(t, qt("H2", 1, 35, 37, t)).unwrap();
    acts.extend(e.apply(t, qt("H2", 0, 63, 65, t)).unwrap());
    let h = acts
        .iter()
        .find_map(|x| match x {
            Action::Submit { order, .. } if order.role == OrderRole::Hedge => Some(order.clone()),
            _ => None,
        })
        .expect("hedge staged");
    assert_eq!(h.count, 40);
    rest(&mut e, t + 1, "H2", &h);
    fill(&mut e, t + 2, "H2", &h, 15, "b1");
    assert_eq!(
        exact_hedge_cc(&p, trade(&e, "H2")),
        cost(25),
        "15 paired: reserve released to 25"
    );
}

#[test]
fn exact_requirement_never_exceeds_the_conservative_lane_reserve_before_fills() {
    let p = policy();
    for (bps, lane_id) in [
        (600u32, LaneId::NbaFirst79Q3_6),
        (400, LaneId::NbaFirst79Q2_4),
    ] {
        let mut e = engine(CASH_CC);
        let a = match lane_id {
            LaneId::NbaFirst79Q3_6 => nba(&mut e, "X", 3, 700, T0),
            _ => nba(&mut e, "X", 2, 400, T0),
        };
        assert_eq!(submits(&a), 1);
        let t = trade(&e, "X");
        assert_eq!(
            t.hedge_reserve_cents,
            EQUITY_CENTS * u64::from(bps) / 10_000
        );
        assert!(
            exact_hedge_cc(&p, t) <= t.hedge_reserve_cents as i64 * 100,
            "the frozen lane reserve ({bps} bps) is the stricter figure before any fill"
        );
    }
}

#[test]
fn a_balance_reduction_stops_new_admissions_but_never_manages_existing_exposure_away() {
    let mut e = engine(CASH_CC);
    let a = nba(&mut e, "B1", 3, 700, T0);
    let o = entry_of(&a).unwrap();
    rest(&mut e, T0, "B1", &o);
    fill(&mut e, T0 + 1, "B1", &o, o.count, "f1");
    // the account falls well below what the open trade's hedge needs
    account(&mut e, T0 + 2, EQUITY_CENTS, 1_000);
    let f = e.fleet_snapshot(T0 + 3);
    assert_eq!(
        f.hedge_capacity_safe,
        Some(false),
        "UNSAFE is reported, not hidden"
    );
    let b = nba(&mut e, "B2", 2, 400, T0 + 4);
    assert_eq!(submits(&b), 0, "no new admission");
    // the existing trade is still managed: the hedge trigger still stages its hedge
    let acts = {
        e.apply(T0 + 5, qt("B1", 1, 35, 37, T0 + 5)).unwrap();
        e.apply(T0 + 5, qt("B1", 0, 63, 65, T0 + 5)).unwrap()
    };
    let t = trade(&e, "B1");
    assert!(
        t.hedge_trigger_ms.is_some(),
        "management continues: {acts:?}"
    );
}

#[test]
fn the_fleet_view_reports_unknown_not_zero_when_the_account_is_unreconciled() {
    let mut e = Engine::new(policy(), 0).unwrap();
    let f = e.fleet_snapshot(T0);
    assert_eq!(f.exact_available_collateral_cc, None);
    assert_eq!(f.hedge_capacity_safe, None);
    account(&mut e, T0, EQUITY_CENTS, CASH_CC);
    assert_eq!(
        e.fleet_snapshot(T0).exact_available_collateral_cc,
        Some(CASH_CC)
    );
}

// ============================================================================ sizing

#[test]
fn early_lane_budget_is_the_existing_method_at_400_bps_and_late_stays_600() {
    for (equity, early, late) in [
        (200_000u64, 8_000u64, 12_000u64),
        (5_797, 231, 347), // the live canary epoch: $57.97 -> $2.31 / $3.47
        (1, 0, 0),         // tiny balance: floor, never rounds up
        (333, 13, 19),
    ] {
        let mut e = Engine::new(policy(), 0).unwrap();
        account(&mut e, T0, equity, i64::try_from(equity).unwrap() * 100);
        let ep = e.epochs.as_ref().unwrap();
        assert_eq!(
            ep.admission_budget_bps(400)
                .unwrap()
                .acquisition_budget_cents,
            early,
            "equity {equity}"
        );
        assert_eq!(
            ep.admission_budget_bps(600)
                .unwrap()
                .acquisition_budget_cents,
            late
        );
        assert_eq!(
            ep.admission_budget().acquisition_budget_cents,
            late,
            "existing method unchanged"
        );
    }
}

#[test]
fn a_deposit_never_resizes_an_active_epoch() {
    let mut e = engine(CASH_CC);
    let before = e
        .epochs
        .as_ref()
        .unwrap()
        .admission_budget_bps(400)
        .unwrap();
    account(&mut e, T0 + 10, EQUITY_CENTS * 10, CASH_CC * 10);
    let after = e
        .epochs
        .as_ref()
        .unwrap()
        .admission_budget_bps(400)
        .unwrap();
    assert_eq!(before, after, "frozen epoch equity");
}

// ============================================================================ strategy identity

#[test]
fn the_lane_is_fixed_at_admission_and_survives_replay_and_restart() {
    let mut e = engine(CASH_CC);
    nba(&mut e, "I1", 2, 400, T0);
    nba(&mut e, "I2", 3, 700, T0 + 10);
    let e2 = roundtrip(&e);
    assert_eq!(lane(&e2, "I1"), Some(LaneId::NbaFirst79Q2_4));
    assert_eq!(lane(&e2, "I2"), Some(LaneId::NbaFirst79Q3_6));
    assert_eq!(
        serde_json::to_string(&e2.fleet_snapshot(T0 + 20)).unwrap(),
        serde_json::to_string(&e.fleet_snapshot(T0 + 20)).unwrap(),
        "replay yields the same fleet state"
    );
}

#[test]
fn fleet_snapshot_reports_per_lane_and_per_game_ownership() {
    let mut e = engine(CASH_CC);
    nba(&mut e, "F1", 1, 300, T0);
    nba(&mut e, "F2", 2, 400, T0 + 10);
    nba(&mut e, "F3", 3, 700, T0 + 20);
    let f = e.fleet_snapshot(T0 + 30);
    let c = |id: &str| {
        f.games
            .iter()
            .find(|g| g.event_id == id)
            .unwrap()
            .classification
    };
    assert_eq!(
        (c("F1"), c("F2"), c("F3")),
        ("OUTSIDE_WINDOW", "NBA_Q2_4", "NBA_Q3_6")
    );
    let g2 = f.games.iter().find(|g| g.event_id == "F2").unwrap();
    assert_eq!(
        (g2.first79_period, g2.first79_clock_seconds),
        (Some(2), Some(400))
    );
    assert_eq!(f.lanes.len(), 4);
    let q2 = f
        .lanes
        .iter()
        .find(|l| l.strategy_id == "NBA_FIRST79_Q2_4")
        .unwrap();
    assert_eq!(
        (q2.entry_budget_bps, q2.capacity_units, q2.consumed_games),
        (400, 2, 1)
    );
    assert_eq!(f.portfolio_capacity_units, 24);
}

#[test]
fn the_lane_table_is_validated_and_defaults_to_the_owner_values() {
    let t = LaneTable::default();
    t.validate().unwrap();
    assert_eq!(t.portfolio_capacity_units, 24);
    let spec = |id| t.spec(id).unwrap().clone();
    assert_eq!(
        (
            spec(LaneId::NbaFirst79Q3_6).entry_budget_bps,
            spec(LaneId::NbaFirst79Q3_6).capacity_units
        ),
        (600, 3)
    );
    assert_eq!(
        (
            spec(LaneId::NbaFirst79Q2_4).entry_budget_bps,
            spec(LaneId::NbaFirst79Q2_4).capacity_units
        ),
        (400, 2)
    );
    assert_eq!(
        (
            spec(LaneId::NcaabFirst79H2First10_6).entry_budget_bps,
            spec(LaneId::NcaabFirst79H2First10_6).capacity_units
        ),
        (600, 3)
    );
    assert_eq!(
        (
            spec(LaneId::NcaabFirst79H1Second10_4).entry_budget_bps,
            spec(LaneId::NcaabFirst79H1Second10_4).capacity_units
        ),
        (400, 2)
    );
    // 4/6 = 2/3 exactly, in integers
    assert_eq!(400 * 3, 600 * 2);
    assert_eq!(
        8 * STANDARD_6_PERCENT_CAPACITY_UNITS,
        PORTFOLIO_CAPACITY_UNITS
    );
    // invalid tables are refused
    let mut bad = LaneTable::default();
    bad.lanes.pop();
    assert!(bad.validate().is_err());
    let mut bad = LaneTable::default();
    bad.lanes[0].capacity_units = 0;
    assert!(bad.validate().is_err());
    let bad = LaneTable {
        portfolio_capacity_units: 2,
        ..LaneTable::default()
    };
    assert!(bad.validate().is_err());
}

#[test]
fn the_exact_hedge_reserve_binds_on_its_own_when_the_frozen_lane_reserve_is_weak() {
    // A policy whose frozen hedge reserve is only 1% of equity: the conservative gate would admit,
    // but the independent exact proof (ceiling x worst fill + fees) must still refuse.
    let mk = |cash_cc: i64| {
        let mut p = policy();
        p.hedge_reserve_bps = 100;
        let mut e = Engine::new(p, 0).unwrap();
        account(&mut e, T0, EQUITY_CENTS, cash_cc);
        e
    };
    // budget $120.00 + $20.00 frozen reserve = $140.00 passes; exact needs ~$240 (hedge worst case 74c)
    let mut e = mk(15_000 * 100);
    let a = nba(&mut e, "X1", 3, 700, T0);
    assert_eq!(submits(&a), 0);
    assert_eq!(
        e.games["X1"]
            .first_touch
            .as_ref()
            .unwrap()
            .reason
            .as_deref(),
        Some("INSUFFICIENT_EXACT_HEDGE_COLLATERAL")
    );
    // with the cash the exact proof needs, the same trade is admitted
    let mut e = mk(26_000 * 100);
    assert_eq!(submits(&nba(&mut e, "X2", 3, 700, T0)), 1);
    assert_eq!(e.fleet_snapshot(T0).hedge_capacity_safe, Some(true));
}
