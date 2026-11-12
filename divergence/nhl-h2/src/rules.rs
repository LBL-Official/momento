//! FASTPUCK Goal Shock V1 decision logic (pure, no I/O). Owner briefs 2026-11-11.
//!
//! Hypothesis: when a pregame-closing-line UNDERDOG extends its lead from one goal to two, Pinnacle reprices before Kalshi. The signal is the Pinnacle
//! repricing (not ESPN, which only supplies the pre-shock verified score and later confirms). Response: a post-only resting BUY NO on the OPPONENT's winner
//! contract (the NHL winner market is two-way, OT/SO included, so P(NO opponent) = 1 - P(opponent wins) = Pinnacle's two-way underdog fair), priced under a
//! fee-aware cap, never at fair and never crossing. Shadow / demo only; decisions use PRODUCTION public quotes.
use crate::fees;
use crate::policy::{choose, quote_policies, Opp, QuoteChoice};

pub const SHOCK_LOG_PP: f64 = 0.03;       // every shock >= 3pp is journaled (research thresholds 3/5/7 are all derivable offline)
pub const SHOCK_WINDOW_S: f64 = 20.0;
pub const SHOCK_COOLDOWN_S: f64 = 60.0;
pub const MAX_PIN_AGE_S: f64 = 5.0;       // Pinnacle record age at the decision (speed is the premise)
pub const CANCEL_PIN_AGE_S: f64 = 10.0;
pub const CANCEL_KALSHI_AGE_S: f64 = 10.0; // kill switch: production book too old
pub const CLOSE_DIV: f64 = 0.005;
pub const MAX_NO_SPREAD_C: i64 = 8;
pub const WINDOW_S: f64 = 600.0 + 5.0;    // period 2, game minute 30-40 (+5 s slack for a lagging ESPN clock)
pub const CONFIRM_DEADLINE_S: f64 = 90.0;
pub const TTL_S: f64 = 300.0;
pub const ESPN_FRESH_S: f64 = 15.0;
pub const UNVERIFIED_MIN_SHOCK: f64 = 0.07;   // an unverified-state trade (opt-in) needs at least a 7pp shock
pub const MARKOUT_S: [f64; 6] = [1.0, 5.0, 10.0, 30.0, 60.0, 180.0];

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Side { Home, Away }
impl Side { pub fn other(self) -> Side { if self == Side::Home { Side::Away } else { Side::Home } } }

/// Frozen per experiment (env at start). Research ranges: shock 3/5/7c, divergence/net edge 2-5c.
#[derive(Clone, Debug)]
pub struct Params {
    pub usd: f64,
    pub shock_pp: f64,        // trading threshold (fraction): 0.03 / 0.05 / 0.07
    pub min_div: f64,         // fair NO - Kalshi NO mid required to post
    pub net_edge_c: f64,      // required NET edge after fee and buffer, cents
    pub buffer_c: f64,        // execution / adverse-selection buffer, cents
    pub maker_rate: f64,
    pub policy: char,         // A join / B improve / C cap
    pub require_lead1: bool,  // game-state check on (default); off = pure market-first trigger
    pub allow_unverified: bool, // opt-in: trade when ESPN is stale but Pinnacle's own live score shows the underdog up two (shock >= 7pp)
}
impl Default for Params {
    fn default() -> Self { Params { usd: 10.0, shock_pp: 0.05, min_div: 0.02, net_edge_c: 2.0, buffer_c: 1.0, maker_rate: fees::MAKER_RATE, policy: 'C', require_lead1: true, allow_unverified: false } }
}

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

pub fn underdog(pre_p_home: f64) -> Option<Side> {
    if pre_p_home < 0.5 { Some(Side::Home) } else if pre_p_home > 0.5 { Some(Side::Away) } else { None }
}
pub fn lead(side: Side, hs: i64, as_: i64) -> i64 { if side == Side::Home { hs - as_ } else { as_ - hs } }
/// How much we know about the game state at the moment of the Pinnacle shock. A stale ESPN score is never proof of the present score.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum StateConf { Verified, TooLate, Contradicted, UnverifiedConsistent, Unverified }
impl StateConf { pub fn name(&self) -> &'static str { match self { StateConf::Verified => "VERIFIED", StateConf::TooLate => "ESPN_TOO_LATE", StateConf::Contradicted => "ESPN_CONTRADICTS", StateConf::UnverifiedConsistent => "UNVERIFIED_PIN_SCORE_CONSISTENT", StateConf::Unverified => "STATE_UNVERIFIED" } } }
/// `espn_lead` = underdog lead on the last ESPN poll; `pin_score_lead` = underdog lead on Pinnacle's own live score if the feed supplied one.
pub fn state_conf(espn_age_s: Option<f64>, espn_lead: i64, pin_score_lead: Option<i64>) -> StateConf {
    match espn_age_s {
        Some(a) if a <= ESPN_FRESH_S => match espn_lead { 1 => StateConf::Verified, 2 => StateConf::TooLate, _ => StateConf::Contradicted },
        _ => if pin_score_lead == Some(2) { StateConf::UnverifiedConsistent } else { StateConf::Unverified },
    }
}

pub fn in_window(period: i64, remaining_s: f64) -> bool { period == 2 && remaining_s > 0.0 && remaining_s <= WINDOW_S }

#[derive(Debug, Clone, PartialEq)]
pub struct Shock { pub from: f64, pub to: f64, pub delta: f64, pub dt_s: f64 }

/// `hist` = (receipt time, Pinnacle fair P(home)). A shock for `side` = its fair now exceeds the lowest value inside the window by >= thr.
pub fn shock(hist: &[(f64, f64)], side: Side, thr: f64) -> Option<Shock> {
    let (t_now, p_now) = *hist.last()?;
    let f = |p: f64| if side == Side::Home { p } else { 1.0 - p };
    let cur = f(p_now);
    let base = hist.iter().filter(|(t, _)| t_now - t <= SHOCK_WINDOW_S && *t < t_now).map(|(t, p)| (*t, f(*p)))
        .fold(None, |acc: Option<(f64, f64)>, x| match acc { Some(a) if a.1 <= x.1 => Some(a), _ => Some(x) })?;
    let d = cur - base.1;
    if d >= thr - 1e-9 { Some(Shock { from: base.1, to: cur, delta: d, dt_s: t_now - base.0 }) } else { None }
}

#[derive(Debug, Clone)]
pub struct Inputs {
    pub period: i64,
    pub remaining_s: f64,
    pub pre_p_home: Option<f64>,
    pub hs: i64,
    pub as_: i64,
    pub shock_side: Option<Side>,
    pub shock_delta: Option<f64>,
    pub espn_age_s: Option<f64>,
    pub pin_score_lead: Option<i64>,
    pub fair_underdog: Option<f64>,
    pub pin_age_s: Option<f64>,
    pub opp: Option<Opp>,
}

#[derive(Debug, Clone)]
pub struct Eval {
    pub ok: bool,
    pub reason: String,
    pub underdog: Option<Side>,
    pub fair_no: Option<f64>,
    pub div: Option<f64>,
    pub max_bid_c: Option<i64>,
    pub quotes: Option<QuoteChoice>,
    pub bid_c: Option<i64>,
    pub count: i64,
    pub gross_c: Option<f64>,
    pub net_c: Option<f64>,
    pub conf: Option<StateConf>,
}

fn skip(r: &str, mut e: Eval) -> Eval { e.reason = r.into(); e }

pub fn evaluate(i: &Inputs, p: &Params) -> Eval {
    let mut e = Eval { ok: false, reason: String::new(), underdog: None, fair_no: None, div: None, max_bid_c: None, quotes: None, bid_c: None, count: 0, gross_c: None, net_c: None, conf: None };
    let Some(pre) = i.pre_p_home else { return skip("NO_PRE_LINE", e) };
    let Some(dog) = underdog(pre) else { return skip("NO_UNDERDOG", e) };
    e.underdog = Some(dog);
    if !in_window(i.period, i.remaining_s) { return skip("OUTSIDE_WINDOW", e); }
    let conf = state_conf(i.espn_age_s, lead(dog, i.hs, i.as_), i.pin_score_lead);
    e.conf = Some(conf);
    if p.require_lead1 {
        match conf {
            StateConf::Verified => {}
            StateConf::UnverifiedConsistent if p.allow_unverified && i.shock_delta.map_or(false, |d| d >= UNVERIFIED_MIN_SHOCK - 1e-9) => {}
            c => return skip(c.name(), e),
        }
    }
    if i.shock_side != Some(dog) { return skip("NO_UNDERDOG_SHOCK", e); }
    let (Some(fair), Some(age)) = (i.fair_underdog, i.pin_age_s) else { return skip("NO_PIN_LIVE", e) };
    if age > MAX_PIN_AGE_S { return skip("PIN_STALE", e); }
    e.fair_no = Some(fair);                                   // two-way market: P(NO opponent) = P(underdog wins) = 1 - P(opponent wins)
    let Some(opp) = i.opp else { return skip("NO_QUOTE", e) };
    if !opp.valid() { return skip("NO_QUOTE", e); }
    if opp.no_ask_c() - opp.no_bid_c() > MAX_NO_SPREAD_C { return skip("SPREAD_TOO_WIDE", e); }
    e.div = Some(fair - opp.no_mid());
    if fair - opp.no_mid() < p.min_div - 1e-9 { return skip("ALREADY_ADJUSTED", e); }
    let Some(maxb) = fees::max_bid_c(fair, p.net_edge_c, p.buffer_c, p.maker_rate, p.usd) else { return skip("NO_EDGE_AFTER_FEES", e) };
    e.max_bid_c = Some(maxb);
    let q = quote_policies(&opp, maxb);
    e.quotes = Some(q);
    let Some(bid) = choose(&q, p.policy) else { return skip("NO_PASSIVE_QUOTE", e) };
    let count = ((p.usd * 100.0) / bid as f64).floor() as i64;
    if count < 1 { return skip("SIZE_ZERO", e); }
    let gross = fair * 100.0 - bid as f64;
    e.gross_c = Some(gross);
    e.net_c = Some(gross - fees::fee_per_contract_c(p.maker_rate, count, bid) - p.buffer_c);
    e.ok = true; e.reason = "SIGNAL".into(); e.bid_c = Some(bid); e.count = count;
    e
}

/// Buying NO of the opponent = a post-only ASK on that ticker at YES price (100 - NO price).
pub fn order_yes_price_c(no_price_c: i64) -> i64 { 100 - no_price_c }

#[derive(Debug)]
pub struct ManageInputs {
    pub now: f64,
    pub posted_ts: f64,
    pub game_state: String,
    pub period: i64,
    pub remaining_s: f64,
    pub lead_now: i64,
    pub lead_at_post: i64,
    pub confirmed_ts: Option<f64>,
    pub fair_underdog: Option<f64>,
    pub pin_age_s: Option<f64>,
    pub kalshi_age_s: Option<f64>,
    pub opp: Option<Opp>,
}

pub fn cancel_reason(m: &ManageInputs) -> Option<&'static str> {
    if m.game_state == "post" { return Some("FINAL"); }
    if m.period > 3 || (m.period == 3 && m.remaining_s <= 0.0) { return Some("END_OF_REGULATION"); }
    match m.confirmed_ts {
        None => {
            if m.lead_now == 2 { /* confirmation handled by the caller */ }
            else if m.lead_now != m.lead_at_post { return Some("SCORE_REVERSED_OR_OTHER"); }
            else if m.now - m.posted_ts >= CONFIRM_DEADLINE_S { return Some("UNCONFIRMED"); }
        }
        Some(_) => { if m.lead_now != 2 { return Some("SCORE_CHANGED"); } }
    }
    if matches!(m.pin_age_s, Some(a) if a > CANCEL_PIN_AGE_S) || m.pin_age_s.is_none() { return Some("PIN_STALE"); }
    if m.kalshi_age_s.map_or(true, |a| a > CANCEL_KALSHI_AGE_S) { return Some("KALSHI_STALE"); }
    if let Some(opp) = m.opp {
        if !opp.valid() { return Some("QUOTE_GONE"); }
        if let Some(f) = m.fair_underdog { if f - opp.no_mid() < CLOSE_DIV { return Some("DIVERGENCE_CLOSED"); } }
    }
    if m.now - m.posted_ts >= TTL_S { return Some("TTL"); }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    fn opp(b: i64, a: i64) -> Option<Opp> { Some(Opp { yes_bid_c: b, yes_ask_c: a }) }
    fn base() -> Inputs {
        // home pregame 62% -> AWAY is the underdog, ESPN (stale) shows away +1, Pinnacle just repriced away to 82%; opponent (home) YES 21/24 -> NO 76/79
        Inputs { period: 2, remaining_s: 400.0, pre_p_home: Some(0.62), hs: 0, as_: 1, shock_side: Some(Side::Away), shock_delta: Some(0.20), espn_age_s: Some(1.0), pin_score_lead: None, fair_underdog: Some(0.82), pin_age_s: Some(1.0), opp: opp(21, 24) }
    }
    #[test] fn devig() { assert!((devig_power(2.0, 2.0).unwrap() - 0.5).abs() < 1e-6); let p = devig_power(1.5, 2.6).unwrap(); assert!(p > 0.60 && p < 0.66); assert!(devig_power(1.0, 2.0).is_none());
        // vig is removed: two-way fair probabilities sum to 1
        let (a, b) = (devig_power(1.62, 2.30).unwrap(), devig_power(2.30, 1.62).unwrap()); assert!((a + b - 1.0).abs() < 1e-9); }
    #[test] fn underdog_is_frozen_pregame() { assert_eq!(underdog(0.62), Some(Side::Away)); assert_eq!(underdog(0.41), Some(Side::Home)); assert_eq!(underdog(0.5), None); }
    #[test] fn settlement_mapping_two_way() {
        let o = Opp { yes_bid_c: 21, yes_ask_c: 24 };
        assert_eq!((o.no_ask_c(), o.no_bid_c()), (79, 76)); assert_eq!(order_yes_price_c(78), 22);
        let fair_no: f64 = 1.0 - 0.18; assert!((fair_no - 0.82).abs() < 1e-12);       // opponent 18% -> NO opponent 82% (== underdog 82% when two-way)
    }
    #[test] fn shock_detect_thresholds() {
        let h = vec![(0.0, 0.40), (5.0, 0.40), (10.0, 0.41), (12.0, 0.55), (13.0, 0.60)];
        assert!(shock(&h, Side::Home, 0.07).is_some() && shock(&h, Side::Away, 0.03).is_none());
        assert!((shock(&h, Side::Home, 0.05).unwrap().delta - 0.20).abs() < 1e-9);
        let away = vec![(0.0, 0.60), (10.0, 0.60), (11.0, 0.45)]; assert!(shock(&away, Side::Away, 0.05).is_some() && shock(&away, Side::Home, 0.03).is_none());
        let slow = vec![(0.0, 0.40), (30.0, 0.50)]; assert!(shock(&slow, Side::Home, 0.03).is_none());               // outside the 20 s window
        let mid = vec![(0.0, 0.40), (5.0, 0.455)]; assert!(shock(&mid, Side::Home, 0.05).is_some() && shock(&mid, Side::Home, 0.07).is_none());
        assert!(shock(&[(1.0, 0.5)], Side::Home, 0.03).is_none());
    }
    #[test] fn signal_prices_and_net_edge() {
        let p = Params::default();
        let e = evaluate(&base(), &p);
        assert!(e.ok, "{}", e.reason);
        // fair 82, edge 2, buffer 1, fee ~0.33 -> cap 78; NO ask 79 -> C = min(78, 78) = 78
        assert_eq!(e.max_bid_c, Some(78)); assert_eq!(e.bid_c, Some(78)); assert_eq!(e.count, 12);
        assert!(e.net_c.unwrap() >= 2.0 - 1e-9 && e.gross_c.unwrap() > e.net_c.unwrap());
        assert!(e.div.unwrap() > 0.04);
    }
    #[test] fn never_at_fair_never_crossing() {
        let p = Params::default();
        let mut i = base(); i.opp = opp(40, 43);                        // NO 57/60, fair .82: cap 78, passive cap 59
        assert_eq!(evaluate(&i, &p).bid_c, Some(59));
        let mut i = base(); i.fair_underdog = Some(0.90); i.opp = opp(25, 28);   // NO 72/75: cap floor(90)-... ~86, passive cap 74
        assert_eq!(evaluate(&i, &p).bid_c, Some(74));
        let mut i = base(); i.opp = opp(5, 8); assert_eq!(evaluate(&i, &p).reason, "ALREADY_ADJUSTED");
        for pol in ['A', 'B', 'C'] { let mut q = p.clone(); q.policy = pol; let e = evaluate(&base(), &q); if let (Some(b), true) = (e.bid_c, e.ok) { assert!(b < 79, "{pol}: {b}"); } }
        let mut q = p.clone(); q.policy = 'A'; assert_eq!(evaluate(&base(), &q).bid_c, Some(76)); q.policy = 'B'; assert_eq!(evaluate(&base(), &q).bid_c, Some(77));
    }
    #[test] fn thresholds_configurable() {
        let mut p = Params::default(); p.min_div = 0.06; assert_eq!(evaluate(&base(), &p).reason, "ALREADY_ADJUSTED");   // div 4.5pp < 6pp
        let mut p = Params::default(); p.net_edge_c = 9.0; assert_eq!(evaluate(&base(), &p).bid_c, Some(71));            // cap = 82 - 9 - fee - 1 -> 71
        let mut p = Params::default(); p.require_lead1 = false; let mut i = base(); i.hs = 0; i.as_ = 0; assert!(evaluate(&i, &p).ok);
    }
    #[test] fn state_confidence_ladder() {
        assert_eq!(state_conf(Some(2.0), 1, None), StateConf::Verified);
        assert_eq!(state_conf(Some(2.0), 2, None), StateConf::TooLate);
        assert_eq!(state_conf(Some(2.0), 0, Some(2)), StateConf::Contradicted);            // fresh ESPN wins over the Pinnacle score
        assert_eq!(state_conf(Some(40.0), 1, None), StateConf::Unverified);               // a stale score proves nothing
        assert_eq!(state_conf(None, 0, Some(2)), StateConf::UnverifiedConsistent);
        let p = Params::default();
        let mut i = base(); i.espn_age_s = Some(40.0); assert_eq!(evaluate(&i, &p).reason, "STATE_UNVERIFIED");        // default: not tradable, still a logged candidate
        let mut i = base(); i.espn_age_s = None; i.pin_score_lead = Some(2); assert_eq!(evaluate(&i, &p).reason, "UNVERIFIED_PIN_SCORE_CONSISTENT");
        let mut q = p.clone(); q.allow_unverified = true;
        assert!(evaluate(&i, &q).ok);                                                      // opt-in + consistent Pinnacle score + shock 20pp
        let mut j = i.clone(); j.shock_delta = Some(0.05); assert_eq!(evaluate(&j, &q).reason, "UNVERIFIED_PIN_SCORE_CONSISTENT");   // too small a shock
        let mut k = base(); k.espn_age_s = Some(40.0); assert_eq!(evaluate(&k, &q).reason, "STATE_UNVERIFIED");        // no corroboration
        let mut m = p.clone(); m.require_lead1 = false; let mut z = base(); z.espn_age_s = None; assert!(evaluate(&z, &m).ok);   // market-first mode
    }
    #[test] fn gates() {
        let p = Params::default();
        let mut i = base(); i.pre_p_home = None; assert_eq!(evaluate(&i, &p).reason, "NO_PRE_LINE");
        let mut i = base(); i.period = 1; assert_eq!(evaluate(&i, &p).reason, "OUTSIDE_WINDOW");
        let mut i = base(); i.remaining_s = 700.0; assert_eq!(evaluate(&i, &p).reason, "OUTSIDE_WINDOW");
        let mut i = base(); i.as_ = 2; assert_eq!(evaluate(&i, &p).reason, "ESPN_TOO_LATE");          // ESPN already shows 2: the goal was seen, too late for this rule
        let mut i = base(); i.hs = 1; i.as_ = 1; assert_eq!(evaluate(&i, &p).reason, "ESPN_CONTRADICTS");
        let mut i = base(); i.shock_side = Some(Side::Home); assert_eq!(evaluate(&i, &p).reason, "NO_UNDERDOG_SHOCK");
        let mut i = base(); i.pin_age_s = Some(6.0); assert_eq!(evaluate(&i, &p).reason, "PIN_STALE");     // feed freshness
        let mut i = base(); i.opp = opp(0, 24); assert_eq!(evaluate(&i, &p).reason, "NO_QUOTE");
        let mut i = base(); i.opp = opp(10, 30); assert_eq!(evaluate(&i, &p).reason, "SPREAD_TOO_WIDE");
        let mut i = base(); i.opp = opp(17, 20); assert_eq!(evaluate(&i, &p).reason, "ALREADY_ADJUSTED");
    }
    fn mi() -> ManageInputs { ManageInputs { now: 100.0, posted_ts: 90.0, game_state: "in".into(), period: 2, remaining_s: 400.0, lead_now: 1, lead_at_post: 1,
        confirmed_ts: None, fair_underdog: Some(0.82), pin_age_s: Some(1.0), kalshi_age_s: Some(1.0), opp: opp(21, 24) } }
    #[test] fn cancels_and_races() {
        assert_eq!(cancel_reason(&mi()), None);
        let mut m = mi(); m.lead_now = 2; assert_eq!(cancel_reason(&m), None);                       // ESPN caught up: confirmation, not a cancel
        let mut m = mi(); m.lead_now = 0; assert_eq!(cancel_reason(&m), Some("SCORE_REVERSED_OR_OTHER"));
        let mut m = mi(); m.now = 200.0; assert_eq!(cancel_reason(&m), Some("UNCONFIRMED"));
        let mut m = mi(); m.confirmed_ts = Some(95.0); m.lead_now = 3; assert_eq!(cancel_reason(&m), Some("SCORE_CHANGED"));
        let mut m = mi(); m.pin_age_s = Some(11.0); assert_eq!(cancel_reason(&m), Some("PIN_STALE"));
        let mut m = mi(); m.kalshi_age_s = Some(11.0); assert_eq!(cancel_reason(&m), Some("KALSHI_STALE"));
        let mut m = mi(); m.opp = opp(0, 0); assert_eq!(cancel_reason(&m), Some("QUOTE_GONE"));
        let mut m = mi(); m.opp = opp(16, 19); assert_eq!(cancel_reason(&m), Some("DIVERGENCE_CLOSED"));
        let mut m = mi(); m.game_state = "post".into(); assert_eq!(cancel_reason(&m), Some("FINAL"));
        let mut m = mi(); m.confirmed_ts = Some(95.0); m.lead_now = 2; m.now = 400.0; assert_eq!(cancel_reason(&m), Some("TTL"));
    }
}
