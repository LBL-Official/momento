//! Kalshi fee model. VERIFIED on the demo host (2026-11-11): series fee_type = quadratic, multiplier 1; a taker fill of 1 @ 0.28 paid 0.0142 and 1 @ 0.33 paid 0.0155, i.e.
//! fee = ceil_to_1e-4_dollars(rate * count * p * (1 - p)) with taker rate 0.07 (NOT whole cents). The MAKER rate (assumed 0.0175 = taker/4) could not be observed: no maker fill was
//! available on demo, so every maker-fee figure is labelled assumed. Ticks are 1 cent (price_level_structure = linear_cent).

pub const MAKER_RATE: f64 = 0.0175;
pub const TAKER_RATE: f64 = 0.07;

/// Fee in CENTS (fractional, rounded UP to 0.01c = 1e-4 dollars) for one order of `count` contracts at `price_c`.
pub fn fee_total_c(rate: f64, count: i64, price_c: i64) -> f64 {
    let p = price_c as f64 / 100.0;
    ((rate * count as f64 * p * (1.0 - p) * 10_000.0 - 1e-9).ceil().max(0.0)) / 100.0
}

pub fn fee_per_contract_c(rate: f64, count: i64, price_c: i64) -> f64 {
    if count <= 0 { 0.0 } else { fee_total_c(rate, count, price_c) / count as f64 }
}

/// Highest NO bid (cents) such that  fair - bid - maker fee/contract - buffer >= required net edge, sized from `usd`. None if even 1c fails.
pub fn max_bid_c(fair_no: f64, net_edge_c: f64, buffer_c: f64, maker_rate: f64, usd: f64) -> Option<i64> {
    let fair_c = fair_no * 100.0;
    let mut b = (fair_c + 1e-9).floor() as i64;
    while b >= 1 {
        let count = ((usd * 100.0) / b as f64).floor() as i64;
        if count >= 1 {
            let net = fair_c - b as f64 - fee_per_contract_c(maker_rate, count, b) - buffer_c;
            if net >= net_edge_c - 1e-9 { return Some(b); }
        }
        b -= 1;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn matches_the_venue_demo_fills() {
        // observed on the demo exchange (taker, 1 contract): 0.0142 @ 0.28 and 0.0155 @ 0.33 dollars
        assert!((fee_total_c(TAKER_RATE, 1, 28) - 1.42).abs() < 1e-9);
        assert!((fee_total_c(TAKER_RATE, 1, 33) - 1.55).abs() < 1e-9);
        assert_eq!(fee_total_c(0.0, 10, 50), 0.0);
        assert!(fee_total_c(MAKER_RATE, 1, 99) > 0.0 && fee_total_c(MAKER_RATE, 1, 99) <= 0.02 + 1e-9);   // rounds up to the next 0.01c, never to zero
    }
    #[test] fn cap_includes_fee_and_buffer() {
        let b = max_bid_c(0.82, 2.0, 1.0, MAKER_RATE, 10.0).unwrap();
        assert_eq!(b, 78);       // 79 would net 82-79-0.29-1 = 1.71c < 2c; 78 nets 2.70c
        let count = 1000 / b; assert!(82.0 - b as f64 - fee_per_contract_c(MAKER_RATE, count, b) - 1.0 >= 2.0);
        assert!(max_bid_c(0.82, 90.0, 1.0, MAKER_RATE, 10.0).is_none());
    }
    #[test] fn never_bid_at_fair() { let b = max_bid_c(0.80, 2.0, 0.0, MAKER_RATE, 10.0).unwrap(); assert!(b < 80); }
}
