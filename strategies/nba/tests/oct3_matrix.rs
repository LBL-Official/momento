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
fn v1_contract_names_25_01_and_keeps_five_owner_blanks() {
    let raw =
        include_str!("../../../research/vital/bots/nba-001/strategy/execution_contract_v1.json");
    let v: serde_json::Value = serde_json::from_str(raw).unwrap();
    assert_eq!(v["v1_runtime_policy"]["emergency_start_cents"], 25);
    assert_eq!(v["v1_runtime_policy"]["emergency_floor_cents"], 1);
    assert_eq!(v["resolved"]["emergency_floor"]["status"], "RESOLVED_OWNER");
    let unresolved = v["unresolved_owner_input"].as_object().unwrap();
    assert!(!unresolved.contains_key("emergency_floor_cents"));
    assert_eq!(unresolved.len(), 5);
}
