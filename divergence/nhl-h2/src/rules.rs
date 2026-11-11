//! Pure decision logic (no I/O). Rule set "nhl-goal-shock-v1", owner brief 2026-11-11 (STRYKE Goal Shock V1, adapted to NHL).
//!
//! Hypothesis: when a pregame-closing-line UNDERDOG scores to go from 1 goal up to 2 goals up, Pinnacle (fast) reprices before Kalshi.
//! Signal = Pinnacle live de-vigged fair for the underdog jumps >= 6pp inside 20 s while the last ESPN-verified score still shows the
//! underdog up exactly one. Response = a post-only resting BUY NO on the OPPONENT's winner contract (economically the underdog's YES: the
//! NHL winner market is two-way, OT and shootout included, so P(NO opponent) = 1 - P(opponent wins) = Pinnacle's two-way underdog fair).
//! Price = Pinnacle fair - buffer, never crossing. $10 per game, one per game. Entry only; a filled position is held to settlement.
//! Shadow / demo only. Decisions use PRODUCTION public quotes; demo fills are API mechanics, not evidence.

pub const SHOCK_PP: f64 = 0.06;           // Pinnacle underdog fair rise that arms a candidate
pub const SHOCK_WINDOW_S: f64 = 20.0;     // ... measured against the lowest sample inside this window
pub const SHOCK_COOLDOWN_S: f64 = 60.0;   // journal at most one shock per game/side per cooldown
pub const MAX_PIN_AGE_S: f64 = 5.0;       // Pinnacle record age at the decision (speed is the premise)
pub const CANCEL_PIN_AGE_S: f64 = 10.0;   // working order is cancelled when Pinnacle goes this stale
pub const MIN_DIV: f64 = 0.02;            // fair NO - Kalshi NO mid required to post (Kalshi has not adjusted)
pub const CLOSE_DIV: f64 = 0.005;         // cancel when the divergence is below this
pub const BUFFER_C: i64 = 2;              // bid = floor(fair cents) - BUFFER_C (a positive margin, never bid at fair)
pub const MAX_NO_SPREAD_C: i64 = 8;
pub const WINDOW_S: f64 = 600.0 + 5.0;    // period 2, game minute 30-40 (+5 s slack for a lagging ESPN clock)
pub const CONFIRM_DEADLINE_S: f64 = 90.0; // ESPN must show the 2-goal lead by then, else the Pinnacle jump was not this event
pub const TTL_S: f64 = 300.0;
pub const MARKOUT_S: [f64; 6] = [1.0, 5.0, 10.0, 30.0, 60.0, 180.0];
pub const EXIT_MIN_GAIN_C: i64 = 2;       // passive exit only if it clears the entry by this much

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Side { Home, Away }
impl Side { pub fn other(self) -> Side { if self == Side::Home { Side::Away } else { Side::Home } } }

/// Pinnacle two-way de-vig, power method (sum (1/o)^k = 1).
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

/// Underdog from the frozen pregame closing line (fair P(home)); None when it is exactly a coin flip.
pub fn underdog(pre_p_home: f64) -> Option<Side> {
    if pre_p_home < 0.5 { Some(Side::Home) } else if pre_p_home > 0.5 { Some(Side::Away) } else { None }
}

/// Goals by which `side` leads (negative = trails).
pub fn lead(side: Side, hs: i64, as_: i64) -> i64 { if side == Side::Home { hs - as_ } else { as_ - hs } }

pub fn in_window(period: i64, remaining_s: f64) -> bool { period == 2 && remaining_s > 0.0 && remaining_s <= WINDOW_S }

#[derive(Debug, Clone, PartialEq)]
pub struct Shock { pub from: f64, pub to: f64, pub delta: f64, pub dt_s: f64 }

/// `hist` = (provider receipt time, Pinnacle fair P(home)) samples in time order. Returns a shock for `side` when its fair now exceeds the
/// lowest fair seen inside the window by >= SHOCK_PP.
pub fn shock(hist: &[(f64, f64)], side: Side) -> Option<Shock> {
    let (t_now, p_now) = *hist.last()?;
    let f = |p: f64| if side == Side::Home { p } else { 1.0 - p };
    let cur = f(p_now);
    let base = hist.iter().filter(|(t, _)| t_now - t <= SHOCK_WINDOW_S && *t < t_now).map(|(t, p)| (*t, f(*p)))
        .fold(None, |acc: Option<(f64, f64)>, x| match acc { Some(a) if a.1 <= x.1 => Some(a), _ => Some(x) })?;
    let d = cur - base.1;
    if d >= SHOCK_PP - 1e-9 { Some(Shock { from: base.1, to: cur, delta: d, dt_s: t_now - base.0 }) } else { None }
}

/// Opponent winner contract quotes in whole cents (YES bid/ask). The NO side of the same market is the mirror image.
#[derive(Clone, Copy, Debug)]
pub struct Opp { pub yes_bid_c: i64, pub yes_ask_c: i64 }
impl Opp {
    pub fn no_ask_c(&self) -> i64 { 100 - self.yes_bid_c }   // price to BUY NO now (taking)
    pub fn no_bid_c(&self) -> i64 { 100 - self.yes_ask_c }   // best resting NO bid
    pub fn valid(&self) -> bool { self.yes_bid_c > 0 && self.yes_ask_c > self.yes_bid_c && self.yes_ask_c < 100 }
    pub fn no_mid(&self) -> f64 { (self.no_ask_c() + self.no_bid_c()) as f64 / 200.0 }
}

#[derive(Debug, Clone)]
pub struct Inputs {
    pub period: i64,
    pub remaining_s: f64,
    pub pre_p_home: Option<f64>,
    pub hs: i64,
    pub as_: i64,
    pub shock_side: Option<Side>,
    pub fair_underdog: Option<f64>,   // Pinnacle two-way fair of the underdog now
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
    pub bid_c: Option<i64>,
    pub count: i64,
}

fn skip(r: &str, mut e: Eval) -> Eval { e.reason = r.into(); e }

pub fn evaluate(i: &Inputs, usd: f64) -> Eval {
    let mut e = Eval { ok: false, reason: String::new(), underdog: None, fair_no: None, div: None, bid_c: None, count: 0 };
    let Some(pre) = i.pre_p_home else { return skip("NO_PRE_LINE", e) };
    let Some(dog) = underdog(pre) else { return skip("NO_UNDERDOG", e) };
    e.underdog = Some(dog);
    if !in_window(i.period, i.remaining_s) { return skip("OUTSIDE_WINDOW", e); }
    if lead(dog, i.hs, i.as_) != 1 { return skip("ESPN_LEAD_NOT_1", e); }       // 1 -> 2 candidate: the verified score is still one goal
    if i.shock_side != Some(dog) { return skip("NO_UNDERDOG_SHOCK", e); }
    let (Some(fair), Some(age)) = (i.fair_underdog, i.pin_age_s) else { return skip("NO_PIN_LIVE", e) };
    if age > MAX_PIN_AGE_S { return skip("PIN_STALE", e); }
    e.fair_no = Some(fair);                                                    // two-way market: P(NO opponent) = P(underdog wins)
    let Some(opp) = i.opp else { return skip("NO_QUOTE", e) };
    if !opp.valid() { return skip("NO_QUOTE", e); }
    if opp.no_ask_c() - opp.no_bid_c() > MAX_NO_SPREAD_C { return skip("SPREAD_TOO_WIDE", e); }
    e.div = Some(fair - opp.no_mid());
    if fair - opp.no_mid() < MIN_DIV - 1e-9 { return skip("ALREADY_ADJUSTED", e); }
    let fair_c = (fair * 100.0 + 1e-9).floor() as i64;
    let bid = (fair_c - BUFFER_C).min(opp.no_ask_c() - 1);                      // post-only: strictly below the NO ask
    if bid < 1 { return skip("BID_BELOW_1C", e); }
    let count = ((usd * 100.0) / bid as f64).floor() as i64;
    if count < 1 { return skip("SIZE_ZERO", e); }
    e.ok = true; e.reason = "SIGNAL".into(); e.bid_c = Some(bid); e.count = count;
    e
}

/// Passive exit price for a filled NO position, in NO cents: sell into the convergence toward Pinnacle fair (fair - 1c), at least entry + 2c,
/// never above 98c. None when there is no room (the position is then simply held to settlement). Always a resting order: never taken, never chased.
pub fn exit_no_price_c(entry_c: i64, fair_no: f64) -> Option<i64> {
    let fair_c = (fair_no * 100.0 + 1e-9).floor() as i64;
    let target = (fair_c - 1).max(entry_c + EXIT_MIN_GAIN_C).min(98);
    if target >= entry_c + EXIT_MIN_GAIN_C { Some(target) } else { None }
}

/// Which side of the opponent market to send: buying NO of the opponent = an ASK on that ticker at YES price (100 - no price).
pub fn order_yes_price_c(no_bid_c: i64) -> i64 { 100 - no_bid_c }

#[derive(Debug)]
pub struct ManageInputs {
    pub now: f64,
    pub posted_ts: f64,
    pub bid_c: i64,
    pub game_state: String,
    pub period: i64,
    pub remaining_s: f64,
    pub lead_now: i64,                // underdog lead per the latest ESPN poll
    pub lead_at_post: i64,
    pub confirmed_ts: Option<f64>,
    pub fair_underdog: Option<f64>,
    pub pin_age_s: Option<f64>,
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
        // home pregame 62% -> AWAY is the underdog; away leads 1-0->(0-1 shown by ESPN); Pinnacle just repriced away to 82%
        Inputs { period: 2, remaining_s: 400.0, pre_p_home: Some(0.62), hs: 0, as_: 1, shock_side: Some(Side::Away), fair_underdog: Some(0.82),
                 pin_age_s: Some(1.0), opp: opp(21, 24) }   // opponent (home) YES 21/24 -> NO bid 76 / NO ask 79, mid .775
    }
    #[test] fn devig() { assert!((devig_power(2.0, 2.0).unwrap() - 0.5).abs() < 1e-6); let p = devig_power(1.5, 2.6).unwrap(); assert!(p > 0.60 && p < 0.66); }
    #[test] fn underdog_is_frozen_pregame() { assert_eq!(underdog(0.62), Some(Side::Away)); assert_eq!(underdog(0.41), Some(Side::Home)); assert_eq!(underdog(0.5), None); }
    #[test] fn no_mapping_two_way() {
        // contract equivalence: NO of the opponent == underdog YES in a two-outcome winner market
        let o = Opp { yes_bid_c: 21, yes_ask_c: 24 };
        assert_eq!(o.no_ask_c(), 79); assert_eq!(o.no_bid_c(), 76); assert_eq!(order_yes_price_c(78), 22);
        let fair_no: f64 = 1.0 - 0.18; assert!((fair_no - 0.82).abs() < 1e-12);
    }
    #[test] fn shock_detect() {
        let h = vec![(0.0, 0.40), (5.0, 0.40), (10.0, 0.41), (12.0, 0.55), (13.0, 0.60)];
        assert!(shock(&h, Side::Home).is_some() && shock(&h, Side::Away).is_none());
        let s = shock(&h, Side::Home).unwrap(); assert!((s.delta - 0.20).abs() < 1e-9);
        let hist_away = vec![(0.0, 0.60), (10.0, 0.60), (11.0, 0.45)];   // home fair falls => away shocked
        assert!(shock(&hist_away, Side::Away).is_some() && shock(&hist_away, Side::Home).is_none());
        let slow = vec![(0.0, 0.40), (30.0, 0.50)]; assert!(shock(&slow, Side::Home).is_none());   // outside the 20 s window
        let small = vec![(0.0, 0.40), (5.0, 0.45)]; assert!(shock(&small, Side::Home).is_none());
        assert!(shock(&[(1.0, 0.5)], Side::Home).is_none());
    }
    #[test] fn signal() {
        let e = evaluate(&base(), 10.0);
        assert!(e.ok, "{}", e.reason); assert_eq!(e.bid_c, Some(78)); assert_eq!(e.count, 12);           // floor(82)-2 = 80, capped at NO ask 79 - 1 = 78
        assert!(e.div.unwrap() > 0.04);
    }
    #[test] fn bid_is_never_at_fair_and_never_crossing() {
        let mut i = base(); i.opp = opp(40, 43);                       // NO bid 57 / ask 60, far below fair .82: fair-2 = 80 but passive cap = 59
        assert_eq!(evaluate(&i, 10.0).bid_c, Some(59));
        let mut i = base(); i.fair_underdog = Some(0.90); i.opp = opp(25, 28);   // NO ask 75, fair 90: cap 74
        assert_eq!(evaluate(&i, 10.0).bid_c, Some(74));
        let mut i = base(); i.opp = opp(5, 8);                          // NO ask 95 already above fair .82: Kalshi has adjusted, no trade
        assert_eq!(evaluate(&i, 10.0).reason, "ALREADY_ADJUSTED");
    }
    #[test] fn gates() {
        let mut i = base(); i.pre_p_home = None; assert_eq!(evaluate(&i, 10.0).reason, "NO_PRE_LINE");
        let mut i = base(); i.period = 1; assert_eq!(evaluate(&i, 10.0).reason, "OUTSIDE_WINDOW");
        let mut i = base(); i.remaining_s = 700.0; assert_eq!(evaluate(&i, 10.0).reason, "OUTSIDE_WINDOW");
        let mut i = base(); i.hs = 0; i.as_ = 2; assert_eq!(evaluate(&i, 10.0).reason, "ESPN_LEAD_NOT_1");   // ESPN already shows 2: too late for this rule
        let mut i = base(); i.hs = 1; i.as_ = 1; assert_eq!(evaluate(&i, 10.0).reason, "ESPN_LEAD_NOT_1");
        let mut i = base(); i.shock_side = Some(Side::Home); assert_eq!(evaluate(&i, 10.0).reason, "NO_UNDERDOG_SHOCK");   // favourite shock never trades
        let mut i = base(); i.pin_age_s = Some(6.0); assert_eq!(evaluate(&i, 10.0).reason, "PIN_STALE");
        let mut i = base(); i.opp = opp(0, 24); assert_eq!(evaluate(&i, 10.0).reason, "NO_QUOTE");
        let mut i = base(); i.opp = opp(10, 30); assert_eq!(evaluate(&i, 10.0).reason, "SPREAD_TOO_WIDE");
        let mut i = base(); i.opp = opp(17, 20); i.fair_underdog = Some(0.82); assert_eq!(evaluate(&i, 10.0).reason, "ALREADY_ADJUSTED"); // NO mid .815: div 0.5pp
    }
    #[test] fn exits() {
        assert_eq!(exit_no_price_c(78, 0.82), Some(81));      // fair-1 = 81 >= 78+2
        assert_eq!(exit_no_price_c(78, 0.79), Some(80));      // fair-1 = 78 -> lifted to entry+2
        assert_eq!(exit_no_price_c(97, 0.99), None);          // entry+2 = 99 > 98 cap: hold
        assert_eq!(exit_no_price_c(50, 0.90), Some(89));
    }
    fn mi() -> ManageInputs { ManageInputs { now: 100.0, posted_ts: 90.0, bid_c: 78, game_state: "in".into(), period: 2, remaining_s: 400.0, lead_now: 1, lead_at_post: 1,
        confirmed_ts: None, fair_underdog: Some(0.82), pin_age_s: Some(1.0), opp: opp(21, 24) } }
    #[test] fn cancels() {
        assert_eq!(cancel_reason(&mi()), None);
        let mut m = mi(); m.lead_now = 2; assert_eq!(cancel_reason(&m), None);                       // ESPN caught up: confirmation, not a cancel
        let mut m = mi(); m.lead_now = 0; assert_eq!(cancel_reason(&m), Some("SCORE_REVERSED_OR_OTHER"));
        let mut m = mi(); m.now = 200.0; assert_eq!(cancel_reason(&m), Some("UNCONFIRMED"));
        let mut m = mi(); m.confirmed_ts = Some(95.0); m.lead_now = 3; assert_eq!(cancel_reason(&m), Some("SCORE_CHANGED"));
        let mut m = mi(); m.pin_age_s = Some(11.0); assert_eq!(cancel_reason(&m), Some("PIN_STALE"));
        let mut m = mi(); m.opp = opp(0, 0); assert_eq!(cancel_reason(&m), Some("QUOTE_GONE"));
        let mut m = mi(); m.opp = opp(16, 19); assert_eq!(cancel_reason(&m), Some("DIVERGENCE_CLOSED"));
        let mut m = mi(); m.game_state = "post".into(); assert_eq!(cancel_reason(&m), Some("FINAL"));
        let mut m = mi(); m.confirmed_ts = Some(95.0); m.lead_now = 2; m.now = 400.0; assert_eq!(cancel_reason(&m), Some("TTL"));
    }
}
