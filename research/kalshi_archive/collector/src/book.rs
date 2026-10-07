//! Minimal integer order book used only to detect corruption and expose best bid/ask for
//! health. It never produces archive data (Python replay is canonical, see `replay_v1.md`).
//!
//! Units: `price_e4` = USD x 10 000 (`"0.6000"` -> 6000); `qty_h` = hundredths of a contract
//! (`"12.00"` -> 1200). Strings with more decimals than that are refused, never rounded.

use std::collections::BTreeMap;

pub const ONE_DOLLAR_E4: i64 = 10_000;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ParseError {
    Empty,
    NotDecimal,
    TooPrecise,
    OutOfRange,
}

impl std::fmt::Display for ParseError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            ParseError::Empty => "empty number",
            ParseError::NotDecimal => "not a decimal",
            ParseError::TooPrecise => "more precision than supported",
            ParseError::OutOfRange => "out of range",
        })
    }
}

/// Parse `[-]digits[.digits]` into integer units of 10^-scale with NO rounding: more than
/// `scale` fractional digits (even zeros) is [`ParseError::TooPrecise`].
pub fn parse_fp(raw: &str, scale: usize) -> Result<i64, ParseError> {
    let (neg, body) = match raw.strip_prefix('-') {
        Some(b) => (true, b),
        None => (false, raw),
    };
    if body.is_empty() {
        return Err(ParseError::Empty);
    }
    let (int_part, frac_part) = body.split_once('.').unwrap_or((body, ""));
    if int_part.is_empty() && frac_part.is_empty() {
        return Err(ParseError::Empty);
    }
    if !int_part.bytes().all(|b| b.is_ascii_digit())
        || !frac_part.bytes().all(|b| b.is_ascii_digit())
    {
        return Err(ParseError::NotDecimal);
    }
    if frac_part.len() > scale {
        return Err(ParseError::TooPrecise);
    }
    if int_part.len() > 13 {
        return Err(ParseError::OutOfRange);
    }
    let mut v: i64 = 0;
    for b in int_part.bytes() {
        v = v * 10 + i64::from(b - b'0');
    }
    for b in frac_part.bytes() {
        v = v * 10 + i64::from(b - b'0');
    }
    for _ in frac_part.len()..scale {
        v *= 10;
    }
    Ok(if neg { -v } else { v })
}

pub fn parse_price(raw: &str) -> Result<i64, ParseError> {
    let p = parse_fp(raw, 4)?;
    if !(0..=ONE_DOLLAR_E4).contains(&p) {
        return Err(ParseError::OutOfRange);
    }
    Ok(p)
}

/// Quantity in hundredths; may be negative (deltas).
pub fn parse_qty(raw: &str) -> Result<i64, ParseError> {
    parse_fp(raw, 2)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ApplyError {
    /// The delta would drive a level below zero. The delta is NOT applied.
    NegativeQty {
        price_e4: i64,
        delta_h: i64,
        resting_h: i64,
    },
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Book {
    yes: BTreeMap<i64, i64>,
    no: BTreeMap<i64, i64>,
}

impl Book {
    /// Build from snapshot levels. A negative level quantity is refused.
    pub fn from_snapshot(yes: &[(i64, i64)], no: &[(i64, i64)]) -> Result<Self, ApplyError> {
        let mut b = Book::default();
        for (side, levels) in [(&mut b.yes, yes), (&mut b.no, no)] {
            for &(p, q) in levels {
                if q < 0 {
                    return Err(ApplyError::NegativeQty {
                        price_e4: p,
                        delta_h: q,
                        resting_h: 0,
                    });
                }
                if q > 0 {
                    *side.entry(p).or_insert(0) += q;
                }
            }
        }
        Ok(b)
    }

    pub fn apply_delta(
        &mut self,
        yes_side: bool,
        price_e4: i64,
        delta_h: i64,
    ) -> Result<(), ApplyError> {
        let side = if yes_side {
            &mut self.yes
        } else {
            &mut self.no
        };
        let cur = side.get(&price_e4).copied().unwrap_or(0);
        let next = cur + delta_h;
        if next < 0 {
            return Err(ApplyError::NegativeQty {
                price_e4,
                delta_h,
                resting_h: cur,
            });
        }
        if next == 0 {
            side.remove(&price_e4);
        } else {
            side.insert(price_e4, next);
        }
        Ok(())
    }

    pub fn best_bid(&self) -> Option<i64> {
        self.yes.keys().next_back().copied()
    }

    /// Best YES ask = $1 - best NO bid.
    pub fn best_ask(&self) -> Option<i64> {
        self.no.keys().next_back().map(|p| ONE_DOLLAR_E4 - p)
    }

    pub fn levels(&self) -> (usize, usize) {
        (self.yes.len(), self.no.len())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_prices_and_quantities_exactly() {
        assert_eq!(parse_price("0.6000"), Ok(6000));
        assert_eq!(parse_price("0.6"), Ok(6000));
        assert_eq!(parse_price("1"), Ok(10_000));
        assert_eq!(parse_price("0"), Ok(0));
        assert_eq!(parse_qty("12.00"), Ok(1200));
        assert_eq!(parse_qty("0.55"), Ok(55));
        assert_eq!(parse_qty("-3.00"), Ok(-300));
        assert_eq!(parse_qty("7"), Ok(700));
    }

    #[test]
    fn refuses_extra_precision_and_garbage_without_rounding() {
        assert_eq!(parse_price("0.60001"), Err(ParseError::TooPrecise));
        assert_eq!(parse_price("0.600000"), Err(ParseError::TooPrecise));
        assert_eq!(parse_qty("1.001"), Err(ParseError::TooPrecise));
        assert_eq!(parse_price("1.00001"), Err(ParseError::TooPrecise));
        assert_eq!(parse_price("1.0001"), Err(ParseError::OutOfRange));
        assert_eq!(parse_price("1.0100"), Err(ParseError::OutOfRange));
        assert_eq!(parse_price("-0.1000"), Err(ParseError::OutOfRange));
        assert_eq!(parse_price(""), Err(ParseError::Empty));
        assert_eq!(parse_price("."), Err(ParseError::Empty));
        assert_eq!(parse_price("abc"), Err(ParseError::NotDecimal));
        assert_eq!(parse_price(" 0.5"), Err(ParseError::NotDecimal));
        assert_eq!(parse_price("+0.5"), Err(ParseError::NotDecimal));
        assert_eq!(parse_qty("99999999999999.00"), Err(ParseError::OutOfRange));
    }

    #[test]
    fn snapshot_delta_and_best_prices() {
        let mut b = Book::from_snapshot(&[(6000, 1200), (5900, 100)], &[(3900, 500)]).unwrap();
        assert_eq!(b.best_bid(), Some(6000));
        assert_eq!(b.best_ask(), Some(6100));
        b.apply_delta(true, 6000, -1200).unwrap();
        assert_eq!(b.best_bid(), Some(5900));
        b.apply_delta(false, 4000, 700).unwrap();
        assert_eq!(b.best_ask(), Some(6000));
        assert_eq!(b.levels(), (1, 2));
    }

    #[test]
    fn negative_quantity_is_refused_and_not_applied() {
        let mut b = Book::from_snapshot(&[(6000, 100)], &[]).unwrap();
        let err = b.apply_delta(true, 6000, -101).unwrap_err();
        assert_eq!(
            err,
            ApplyError::NegativeQty {
                price_e4: 6000,
                delta_h: -101,
                resting_h: 100
            }
        );
        assert_eq!(b.best_bid(), Some(6000));
        assert!(b.apply_delta(true, 5000, -1).is_err());
        assert!(Book::from_snapshot(&[(6000, -1)], &[]).is_err());
    }
}
