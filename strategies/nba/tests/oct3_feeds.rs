use momento_strategy_nba::live_v1::{Sport, SportsState, window};

fn sports(status: &str, period: u8, clock: u16) -> SportsState {
    SportsState {
        event_id: "g".into(),
        status: status.into(),
        period,
        clock_seconds: clock,
        scores: [0, 0],
        received_ms: 1,
        provider_ms: None,
    }
}

#[test]
fn nba_window_is_q3_only_preseason_and_regular() {
    assert!(window(Sport::NBA, &sports("in", 3, 720)));
    assert!(window(Sport::NBA, &sports("in", 3, 1)));
    assert!(!window(Sport::NBA, &sports("in", 1, 720)));
    assert!(!window(Sport::NBA, &sports("in", 2, 720)));
    assert!(!window(Sport::NBA, &sports("in", 4, 720)));
    assert!(!window(Sport::NBA, &sports("pre", 3, 720)));
    assert!(!window(Sport::NBA, &sports("in", 3, 721)));
}

#[test]
fn ncaab_window_is_h2_first_ten() {
    assert!(window(Sport::NCAAB, &sports("in", 2, 1200)));
    assert!(window(Sport::NCAAB, &sports("in", 2, 600)));
    assert!(!window(Sport::NCAAB, &sports("in", 2, 599)));
    assert!(!window(Sport::NCAAB, &sports("in", 1, 1200)));
}
