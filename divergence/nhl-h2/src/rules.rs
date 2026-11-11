//! Pure decision logic (no I/O). Rule set "nhl-h2-local-v1", owner brief 2026-11-11 (+ h2_rules_v1 safety defaults):
//! pregame-closing-line UNDERDOG leads by exactly two goals in game minute 30-40 (period 2, 0 < remaining <= 10:00 + 5 s),
//! best ask in [81c, 90c], Pinnacle live de-vigged fair >= Kalshi mid + 0.5pp for that team -> post-only bid ladder 80..84c
//! (only rungs strictly below the ask), $10 per game. Cancel at best ask >= 90c, 15 min, next goal + 5 s, end of regulation.
//! Entry only; a filled position is held to settlement. Demo account; decisions use PRODUCTION public quotes.

pub const MIN_ASK_C: i64 = 81;
pub const MAX_ASK_C: i64 = 90;
pub const RUNGS_C: [i64; 5] = [80, 81, 82, 83, 84];
pub const MIN_DIV: f64 = 0.005;
pub const MAX_SPREAD_C: i64 = 4;
pub const MAX_PIN_AGE_S: f64 = 20.0;
pub const MAX_POLL_GAP_S: f64 = 15.0;
pub const WINDOW_S: f64 = 600.0 + 5.0;
pub const TTL_S: f64 = 15.0 * 60.0;
pub const GOAL_CANCEL_DELAY_S: f64 = 5.0;
pub const HARD_CAP_CONTRACTS: i64 = 25;

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Side { Home, Away }

/// Leader of a game that is led by exactly two goals.
pub fn two_goal_leader(hs: i64, as_: i64) -> Option<Side> {
    match hs - as_ {
        2 => Some(Side::Home),
        -2 => Some(Side::Away),
        _ => None,
    }
}

pub fn in_window(period: i64, remaining_s: f64) -> bool {
    period == 2 && remaining_s > 0.0 && remaining_s <= WINDOW_S
}

/// Fair probability of side 1 from decimal odds with vig, power method (sum (1/o)^k = 1).
pub fn devig_power(o1: f64, o2: f64) -> Option<f64> {
    if !(o1 > 1.0 && o2 > 1.0) { return None; }
    let (a, b) = (1.0 / o1, 1.0 / o2);
    if a + b <= 1.0000001 { return Some(a / (a + b)); }
    let (la, lb) = (a.ln(), b.ln());
    let mut k = 1.0 + (a + b - 1.0) / (a * -la + b * -lb);
    for _ in 0..8 {
        let (ak, bk) = ((k * la).exp(), (k * lb).exp());
        let f = ak + bk - 1.0;
        if f.abs() < 1e-10 { break; }
        k -= f / (ak * la + bk * lb);
    }
    Some((k * la).exp())
}

#[derive(Debug, Clone)]
pub struct Inputs {
    pub poll_gap_ok: bool,
    pub period: i64,
    pub remaining_s: f64,
    pub hs: i64,
    pub as_: i64,
    /// pregame closing-line fair P(home) (Pinnacle), None if never captured
    pub pre_p_home: Option<f64>,
    /// live Pinnacle fair P(home) with its age in seconds
    pub pin_p_home: Option<f64>,
    pub pin_age_s: Option<f64>,
    /// leader's Kalshi YES quote in whole cents
    pub bid_c: Option<i64>,
    pub ask_c: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct Eval {
    pub ok: bool,
    pub reason: String,
    pub leader: Option<Side>,
    pub underdog: Option<bool>,
    pub pin_fair: Option<f64>,
    pub div: Option<f64>,
    pub ladder: Vec<(i64, i64)>,
}

fn skip(reason: &str, mut e: Eval) -> Eval { e.reason = reason.to_string(); e }

pub fn evaluate(i: &Inputs, usd: f64) -> Eval {
    let mut e = Eval { ok: false, reason: String::new(), leader: None, underdog: None, pin_fair: None, div: None, ladder: vec![] };
    if !in_window(i.period, i.remaining_s) { return skip("OUTSIDE_WINDOW", e); }
    let Some(leader) = two_goal_leader(i.hs, i.as_) else { return skip("NOT_TWO_GOAL_LEAD", e) };
    e.leader = Some(leader);
    if !i.poll_gap_ok { return skip("POLL_GAP", e); }
    let Some(pre) = i.pre_p_home else { return skip("NO_PRE_LINE", e) };
    let pre_leader = if leader == Side::Home { pre } else { 1.0 - pre };
    e.underdog = Some(pre_leader < 0.5);
    if pre_leader >= 0.5 { return skip("NOT_UNDERDOG", e); }
    let (Some(bid), Some(ask)) = (i.bid_c, i.ask_c) else { return skip("NO_QUOTE", e) };
    if bid <= 0 || ask <= 0 || bid >= ask { return skip("NO_QUOTE", e); }
    if ask - bid > MAX_SPREAD_C { return skip("SPREAD_TOO_WIDE", e); }
    if ask < MIN_ASK_C { return skip("ASK_BELOW_81", e); }
    if ask >= MAX_ASK_C { return skip("ASK_AT_OR_ABOVE_90", e); }
    let (Some(p), Some(age)) = (i.pin_p_home, i.pin_age_s) else { return skip("NO_PIN_LIVE", e) };
    if age > MAX_PIN_AGE_S { return skip("PIN_STALE", e); }
    let fair = if leader == Side::Home { p } else { 1.0 - p };
    let mid = (bid + ask) as f64 / 200.0;
    e.pin_fair = Some(fair);
    e.div = Some(fair - mid);
    if fair - mid < MIN_DIV - 1e-9 { return skip("DIV_BELOW_0.5PP", e); }
    let l = ladder(ask, usd);
    if l.is_empty() { return skip("SIZE_ZERO", e); }
    e.ladder = l;
    e.ok = true;
    e.reason = "SIGNAL".into();
    e
}

/// Rungs strictly below the ask (post-only must not cross), counts fill the $ budget: uniform floor, then +1 from the top rung down.
pub fn ladder(ask_c: i64, usd: f64) -> Vec<(i64, i64)> {
    let rungs: Vec<i64> = RUNGS_C.iter().copied().filter(|r| *r < ask_c).collect();
    if rungs.is_empty() { return vec![]; }
    let budget_c = (usd * 100.0).round() as i64;
    let sum: i64 = rungs.iter().sum();
    let n = budget_c / sum;
    let mut counts: Vec<i64> = vec![n; rungs.len()];
    let mut spent = n * sum;
    for idx in (0..rungs.len()).rev() {
        if spent + rungs[idx] <= budget_c { counts[idx] += 1; spent += rungs[idx]; }
    }
    let mut total: i64 = counts.iter().sum();
    while total > HARD_CAP_CONTRACTS {            // trim from the lowest rung
        if let Some(j) = counts.iter().position(|c| *c > 0) { counts[j] -= 1; total -= 1; } else { break; }
    }
    rungs.into_iter().zip(counts).filter(|(_, c)| *c > 0).collect()
}

#[derive(Debug)]
pub struct ManageInputs {
    pub now: f64,
    pub posted_ts: f64,
    pub goal_seen_ts: Option<f64>,
    pub ask_c: Option<i64>,
    pub game_state: String,
    pub period: i64,
    pub remaining_s: f64,
}

/// Earliest-applicable reason to cancel the resting ladder, if any.
pub fn cancel_reason(m: &ManageInputs) -> Option<&'static str> {
    if matches!(m.ask_c, Some(a) if a >= MAX_ASK_C) { return Some("ASK_90"); }
    if m.game_state == "post" { return Some("FINAL"); }
    if m.period > 3 || (m.period == 3 && m.remaining_s <= 0.0) { return Some("END_OF_REGULATION"); }
    if let Some(g) = m.goal_seen_ts { if m.now >= g + GOAL_CANCEL_DELAY_S { return Some("NEXT_GOAL"); } }
    if m.now - m.posted_ts >= TTL_S { return Some("TTL_15M"); }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    fn base() -> Inputs {
        Inputs { poll_gap_ok: true, period: 2, remaining_s: 420.0, hs: 0, as_: 2, pre_p_home: Some(0.62), pin_p_home: Some(0.14),
                 pin_age_s: Some(2.0), bid_c: Some(81), ask_c: Some(83) }
    }
    #[test] fn leader() { assert_eq!(two_goal_leader(0, 2), Some(Side::Away)); assert_eq!(two_goal_leader(4, 2), Some(Side::Home));
        assert_eq!(two_goal_leader(1, 2), None); assert_eq!(two_goal_leader(0, 3), None); assert_eq!(two_goal_leader(2, 2), None); }
    #[test] fn window() { assert!(in_window(2, 600.0)); assert!(in_window(2, 604.0)); assert!(!in_window(2, 606.0)); assert!(!in_window(2, 0.0));
        assert!(!in_window(1, 300.0)); assert!(!in_window(3, 300.0)); }
    #[test] fn devig() { assert!((devig_power(2.0, 2.0).unwrap() - 0.5).abs() < 1e-6); let p = devig_power(1.5, 2.6).unwrap(); assert!(p > 0.60 && p < 0.66);
        assert!(devig_power(1.0, 2.0).is_none()); }
    #[test] fn signal() {
        // away is the underdog (home pre 62%), leads 2-0 ... leader fair 0.86 vs mid .82 -> div 4c
        let mut i = base(); i.pin_p_home = Some(0.14);
        let e = evaluate(&i, 10.0); assert!(e.ok, "{:?}", e.reason); assert_eq!(e.leader, Some(Side::Away)); assert_eq!(e.underdog, Some(true));
        assert!(e.ladder.iter().all(|(p, _)| *p < 83)); assert_eq!(e.ladder.iter().map(|x| x.0).collect::<Vec<_>>(), vec![80, 81, 82]);
    }
    #[test] fn favourite_is_skipped() { let mut i = base(); i.pre_p_home = Some(0.40); assert_eq!(evaluate(&i, 10.0).reason, "NOT_UNDERDOG"); }
    #[test] fn no_pre() { let mut i = base(); i.pre_p_home = None; assert_eq!(evaluate(&i, 10.0).reason, "NO_PRE_LINE"); }
    #[test] fn ask_band() {
        let mut i = base(); i.bid_c = Some(78); i.ask_c = Some(80); assert_eq!(evaluate(&i, 10.0).reason, "ASK_BELOW_81");
        i.bid_c = Some(88); i.ask_c = Some(90); assert_eq!(evaluate(&i, 10.0).reason, "ASK_AT_OR_ABOVE_90");
        i.bid_c = Some(86); i.ask_c = Some(89); assert!(evaluate(&i, 10.0).reason != "ASK_AT_OR_ABOVE_90");
        i.bid_c = Some(81); i.ask_c = Some(81); assert_eq!(evaluate(&i, 10.0).reason, "NO_QUOTE");
    }
    #[test] fn divergence() {
        let mut i = base(); i.pin_p_home = Some(0.175); // leader fair .825 vs mid .82 = 0.5pp -> ok
        assert!(evaluate(&i, 10.0).ok);
        i.pin_p_home = Some(0.178); assert_eq!(evaluate(&i, 10.0).reason, "DIV_BELOW_0.5PP");
        i.pin_p_home = Some(0.1); i.pin_age_s = Some(30.0); assert_eq!(evaluate(&i, 10.0).reason, "PIN_STALE");
        i.pin_age_s = None; assert_eq!(evaluate(&i, 10.0).reason, "NO_PIN_LIVE");
    }
    #[test] fn gates() { let mut i = base(); i.poll_gap_ok = false; assert_eq!(evaluate(&i, 10.0).reason, "POLL_GAP");
        let mut i = base(); i.bid_c = Some(78); assert_eq!(evaluate(&i, 10.0).reason, "SPREAD_TOO_WIDE");
        let mut i = base(); i.hs = 1; i.as_ = 2; assert_eq!(evaluate(&i, 10.0).reason, "NOT_TWO_GOAL_LEAD"); }
    #[test] fn ladder_sizes() {
        let l = ladder(90, 10.0); assert_eq!(l.iter().map(|x| x.0).collect::<Vec<_>>(), vec![80, 81, 82, 83, 84]);
        let cost: i64 = l.iter().map(|(p, c)| p * c).sum(); assert!(cost <= 1000 && cost > 900, "{cost}");
        assert_eq!(ladder(81, 10.0), vec![(80, 12)]);        // only rung 80 sits below an 81 ask: 12 x 80c = $9.60
        assert!(ladder(80, 10.0).is_empty());
        assert!(ladder(85, 0.5).is_empty());
        assert!(ladder(90, 100.0).iter().map(|x| x.1).sum::<i64>() <= HARD_CAP_CONTRACTS);
    }
    #[test] fn cancels() {
        let m = |ask, st: &str, p, rem, goal, now| ManageInputs { now, posted_ts: 0.0, goal_seen_ts: goal, ask_c: ask, game_state: st.into(), period: p, remaining_s: rem };
        assert_eq!(cancel_reason(&m(Some(90), "in", 2, 300.0, None, 10.0)), Some("ASK_90"));
        assert_eq!(cancel_reason(&m(Some(89), "in", 2, 300.0, None, 10.0)), None);
        assert_eq!(cancel_reason(&m(Some(85), "post", 3, 0.0, None, 10.0)), Some("FINAL"));
        assert_eq!(cancel_reason(&m(Some(85), "in", 3, 0.0, None, 10.0)), Some("END_OF_REGULATION"));
        assert_eq!(cancel_reason(&m(Some(85), "in", 2, 300.0, Some(10.0), 12.0)), None);
        assert_eq!(cancel_reason(&m(Some(85), "in", 2, 300.0, Some(10.0), 15.0)), Some("NEXT_GOAL"));
        assert_eq!(cancel_reason(&m(Some(85), "in", 3, 900.0, None, 901.0)), Some("TTL_15M"));
    }
}
