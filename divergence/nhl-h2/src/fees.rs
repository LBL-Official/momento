//! Kalshi fee model (assumed rates, configurable): fee = ceil_to_cent(rate * count * p * (1 - p)) per order, in cents of dollars.
//! Rates used by the research (h2 brief): taker 0.07, maker 0.0175. The demo host's fees may differ; these are NOT read from the exchange.

pub const MAKER_RATE: f64 = 0.0175;
pub const TAKER_RATE: f64 = 0.07;

/// Total fee in whole cents for `count` contracts at `price_c` (a single order), rounded UP to the next cent.
pub fn fee_total_c(rate: f64, count: i64, price_c: i64) -> i64 {
    let p = price_c as f64 / 100.0;
    (rate * count as f64 * p * (1.0 - p) * 100.0 - 1e-9).ceil().max(0.0) as i64
}

/// Fee per contract in cents (fractional) for sizing the quote cap.
pub fn fee_per_contract_c(rate: f64, count: i64, price_c: i64) -> f64 {
    if count <= 0 { 0.0 } else { fee_total_c(rate, count, price_c) as f64 / count as f64 }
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
    #[test] fn fee_rounding() {
        assert_eq!(fee_total_c(TAKER_RATE, 1, 50), 2);            // 0.07*0.25 = 1.75c -> 2c
        assert_eq!(fee_total_c(MAKER_RATE, 12, 78), 4);           // 0.0175*12*.78*.22*100 = 3.6c -> 4c
        assert_eq!(fee_total_c(MAKER_RATE, 1, 99), 1);            // any positive fee rounds up to a cent
        assert_eq!(fee_total_c(0.0, 10, 50), 0);
    }
    #[test] fn cap_includes_fee_and_buffer() {
        let b = max_bid_c(0.82, 2.0, 1.0, MAKER_RATE, 10.0).unwrap();
        // 82 - b - fee/contract(~0.33) - 1 >= 2  ->  b <= 78.67 -> 78
        assert_eq!(b, 78);
        let count = (1000 / b) as i64; assert!(82.0 - b as f64 - fee_per_contract_c(MAKER_RATE, count, b) - 1.0 >= 2.0);
        assert!(max_bid_c(0.82, 90.0, 1.0, MAKER_RATE, 10.0).is_none());      // impossible edge requirement
    }
    #[test] fn never_bid_at_fair() { let b = max_bid_c(0.80, 2.0, 0.0, MAKER_RATE, 10.0).unwrap(); assert!(b < 80); }
}
