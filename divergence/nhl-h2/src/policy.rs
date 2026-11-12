//! Quote-placement policies (A/B/C), passive exit policies and the net P&L ledger math. Pure functions, no I/O.
use crate::fees::{fee_total_c, MAKER_RATE};

/// Opponent winner contract quotes in whole cents (YES bid/ask). NO is the mirror image of the same market.
#[derive(Clone, Copy, Debug)]
pub struct Opp { pub yes_bid_c: i64, pub yes_ask_c: i64 }
impl Opp {
    pub fn no_ask_c(&self) -> i64 { 100 - self.yes_bid_c }   // price to BUY NO now (taking)
    pub fn no_bid_c(&self) -> i64 { 100 - self.yes_ask_c }   // best resting NO bid
    pub fn valid(&self) -> bool { self.yes_bid_c > 0 && self.yes_ask_c > self.yes_bid_c && self.yes_ask_c < 100 }
    pub fn no_mid(&self) -> f64 { (self.no_ask_c() + self.no_bid_c()) as f64 / 200.0 }
}

/// A buy-NO limit at `price_c` is post-only safe only if it sits strictly below the NO ask (it must rest, never take).
pub fn passive_ok(o: &Opp, price_c: i64) -> bool { price_c >= 1 && price_c < o.no_ask_c() }

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct QuoteChoice { pub a_join: Option<i64>, pub b_improve: Option<i64>, pub c_cap: Option<i64> }

/// A: join the best NO bid. B: improve it by one tick. C: as aggressive as possible below the cap while passive. Each is None when it would
/// breach the fair-value cap or cross the ask.
pub fn quote_policies(o: &Opp, max_bid_c: i64) -> QuoteChoice {
    let ok = |p: i64| if p <= max_bid_c && passive_ok(o, p) { Some(p) } else { None };
    QuoteChoice { a_join: ok(o.no_bid_c()), b_improve: ok(o.no_bid_c() + 1), c_cap: ok(max_bid_c.min(o.no_ask_c() - 1)) }
}

pub fn choose(q: &QuoteChoice, policy: char) -> Option<i64> { match policy { 'A' => q.a_join, 'B' => q.b_improve, _ => q.c_cap } }

/// Passive exit research policies for a filled NO position. Targets are NO prices in cents; the exit is a resting order, never taken.
#[derive(Clone, Copy, Debug)]
pub struct ExitPolicy { pub name: &'static str, pub gain_c: Option<i64> }   // gain_c None = convergence to Pinnacle fair - 1c
pub const EXIT_POLICIES: [ExitPolicy; 4] = [
    ExitPolicy { name: "GAIN_1C", gain_c: Some(1) }, ExitPolicy { name: "GAIN_2C", gain_c: Some(2) },
    ExitPolicy { name: "GAIN_3C", gain_c: Some(3) }, ExitPolicy { name: "CONVERGE_FAIR_M1", gain_c: None },
];

pub fn exit_target_c(p: &ExitPolicy, entry_c: i64, fair_no: f64) -> Option<i64> {
    let t = match p.gain_c { Some(g) => entry_c + g, None => (fair_no * 100.0 + 1e-9).floor() as i64 - 1 };
    if t > entry_c && t <= 98 { Some(t) } else { None }
}

/// Net cash P&L in CENTS (f64) for one policy: entry filled `qty` at `entry_c` (maker fee), `exit_qty` of it sold passively at `exit_c` (maker fee), the rest carried to
/// settlement (NO of the opponent pays 100c if the underdog won, else 0; no settlement fee). Maker rate is ASSUMED (see fees.rs).
pub fn net_pnl_c(entry_c: i64, qty: i64, exit: Option<(i64, i64)>, underdog_won: bool) -> f64 {
    if qty <= 0 { return 0.0; }
    let mut pnl = -fee_total_c(MAKER_RATE, qty, entry_c);
    let (xc, xq) = exit.map(|(c, q)| (c, q.min(qty))).unwrap_or((0, 0));
    if xq > 0 { pnl += (xq * (xc - entry_c)) as f64 - fee_total_c(MAKER_RATE, xq, xc); }
    let rem = qty - xq;
    if rem > 0 { pnl += if underdog_won { (rem * (100 - entry_c)) as f64 } else { -((rem * entry_c) as f64) }; }
    (pnl * 100.0).round() / 100.0
}

#[cfg(test)]
mod tests {
    use super::*;
    fn o(b: i64, a: i64) -> Opp { Opp { yes_bid_c: b, yes_ask_c: a } }
    #[test] fn mirror() { let q = o(21, 24); assert_eq!((q.no_ask_c(), q.no_bid_c()), (79, 76)); assert!(q.valid()); assert!(!o(0, 24).valid()); assert!(!o(30, 30).valid()); }
    #[test] fn post_only_enforcement() {
        let q = o(21, 24);                                   // NO bid 76 / ask 79
        assert!(passive_ok(&q, 78)); assert!(!passive_ok(&q, 79)); assert!(!passive_ok(&q, 80)); assert!(!passive_ok(&q, 0));
    }
    #[test] fn policies() {
        let q = o(21, 24);
        let c = quote_policies(&q, 78);
        assert_eq!(c, QuoteChoice { a_join: Some(76), b_improve: Some(77), c_cap: Some(78) });
        let c = quote_policies(&q, 76);                      // cap equals the best bid: improving would breach the cap
        assert_eq!(c, QuoteChoice { a_join: Some(76), b_improve: None, c_cap: Some(76) });
        let c = quote_policies(&q, 70);                      // cap far below the book: nothing is admissible except under-the-market C
        assert_eq!(c, QuoteChoice { a_join: None, b_improve: None, c_cap: Some(70) });
        let c = quote_policies(&o(40, 41), 90);              // NO bid 59 / ask 60: C is capped by the ask - 1, B improves to 60? no: 60 is the ask -> crossing
        assert_eq!(c.b_improve, None); assert_eq!(c.c_cap, Some(59)); assert_eq!(c.a_join, Some(59));
        assert_eq!(choose(&QuoteChoice { a_join: Some(1), b_improve: Some(2), c_cap: Some(3) }, 'B'), Some(2));
    }
    #[test] fn exits() {
        assert_eq!(exit_target_c(&EXIT_POLICIES[0], 78, 0.82), Some(79)); assert_eq!(exit_target_c(&EXIT_POLICIES[2], 78, 0.82), Some(81));
        assert_eq!(exit_target_c(&EXIT_POLICIES[3], 78, 0.82), Some(81)); assert_eq!(exit_target_c(&EXIT_POLICIES[3], 81, 0.82), None);
        assert_eq!(exit_target_c(&EXIT_POLICIES[2], 96, 0.99), None);       // 99 > 98 cap
    }
    #[test] fn ledger() {
        let near = |a: f64, b: f64| assert!((a - b).abs() < 0.011, "{a} vs {b}");
        // 10 @ 78c, exit all 10 @ 80c: gross 20c; fees entry ceil(.0175*10*.78*.22*1e4)=301 -> 3.01c, exit 2.80c -> 14.19c
        near(net_pnl_c(78, 10, Some((80, 10)), false), 14.19);
        near(net_pnl_c(78, 10, None, true), 220.0 - 3.01); near(net_pnl_c(78, 10, None, false), -780.0 - 3.01);
        // partial exit 4 @ 80c, 6 carried to settlement (underdog lost)
        near(net_pnl_c(78, 10, Some((80, 4)), false), 8.0 - 3.01 - fee_total_c(MAKER_RATE, 4, 80) - 468.0);
        assert_eq!(net_pnl_c(78, 0, None, true), 0.0);
    }
}
