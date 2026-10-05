use momento_strategy_nba::live_v1::emergency_ioc_cents;
use momento_strategy_nba::quantity::{QtyHundredths, paired_residual};

#[test]
fn emergency_ladder_25_to_01() {
    assert_eq!(emergency_ioc_cents(25, 1, 0), 25);
    assert_eq!(emergency_ioc_cents(25, 1, 1), 24);
    assert_eq!(emergency_ioc_cents(25, 1, 23), 2);
    assert_eq!(emergency_ioc_cents(25, 1, 24), 1);
    assert_eq!(emergency_ioc_cents(25, 1, 99), 1);
}

#[test]
fn capital_examples_are_not_inputs() {
    let twenty = QtyHundredths::parse_count_fp("0").unwrap();
    assert_eq!(twenty.hundredths(), 0);
    let a = QtyHundredths::from_whole(1).unwrap();
    let b = QtyHundredths::parse_count_fp("0.50").unwrap();
    let (paired, residual) = paired_residual(a, b);
    assert_eq!(paired.hundredths(), 50);
    assert_eq!(residual.hundredths(), 50);
    assert!(b.whole_contracts().is_err());
}

#[test]
fn v1_contract_carries_every_owner_resolved_value_and_has_nothing_unresolved() {
    use momento_strategy_nba::live_v1::Policy;
    let raw =
        include_str!("../../../research/vital/bots/nba-001/strategy/execution_contract_v1.json");
    let v: serde_json::Value = serde_json::from_str(raw).unwrap();
    assert_eq!(v["resolved"]["emergency_floor"]["status"], "RESOLVED_OWNER");
    assert!(
        v["unresolved_owner_input"].as_object().unwrap().is_empty(),
        "no owner field may remain unresolved before ARMED"
    );
    // The policy the supervisor actually runs is read from this file: pin every owner value.
    let p: Policy = serde_json::from_value(v["v1_runtime_policy"].clone()).unwrap();
    p.validate().unwrap();
    assert_eq!(p.emergency_start_cents, Some(25));
    assert_eq!(p.emergency_floor_cents, Some(1));
    assert_eq!(p.max_filled_trades_per_session, 20);
    assert_eq!(
        p.lanes.portfolio_capacity_units, 24,
        "eight 6% positions = 24 units"
    );
    assert_eq!(p.session_start_hour_la, 4);
    assert_eq!(p.hedge_reserve_bps, 600);
    assert_eq!(p.entry_abandon_mid2, 170, "85 cents");
    assert_eq!(p.hedge_soft_timeout_ms, 15_000);
    assert_eq!(p.hedge_hard_timeout_ms, 60_000);
    assert_eq!(p.hedge_ceiling_cents, 74, "FIRST79 V2 stop-hedge ceiling");
    assert_eq!(
        p.entry_reprice_ms, 25,
        "entry dwell selected by research/first78_67_bt/first79_study/dwell_sweep.json"
    );
    assert_eq!(
        p.hedge_reprice_ms, 10,
        "hedge dwell selected by the same sweep"
    );
    // and the code defaults agree with the contract, so a missing field can never change policy
    let defaults: Policy = serde_json::from_value({
        let mut m = v["v1_runtime_policy"].clone();
        for k in [
            "account_max_age_ms",
            "max_filled_trades_per_session",
            "lanes",
            "session_start_hour_la",
            "hedge_reserve_bps",
            "entry_abandon_mid2",
            "hedge_soft_timeout_ms",
            "hedge_hard_timeout_ms",
            "hedge_ceiling_cents",
            "max_quote_gap_ms",
            "hedge_reprice_ms",
            "hedge_stale_ms",
        ] {
            m.as_object_mut().unwrap().remove(k);
        }
        m
    })
    .unwrap();
    assert_eq!(
        serde_json::to_value(&defaults).unwrap(),
        serde_json::to_value(&p).unwrap()
    );
}
