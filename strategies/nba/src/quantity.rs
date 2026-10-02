//! Lossless Kalshi count representation. Official `count_fp` is 2 decimals.
//! Strategy submits stay whole contracts. Holdings never round a fraction away.

use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub struct QtyHundredths(i64);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QtyError {
    Malformed,
    Overflow,
    UnsupportedPrecision,
}

impl QtyHundredths {
    pub fn from_hundredths(v: i64) -> Self {
        Self(v)
    }

    pub fn from_whole(contracts: u32) -> Result<Self, QtyError> {
        i64::from(contracts)
            .checked_mul(100)
            .map(Self)
            .ok_or(QtyError::Overflow)
    }

    pub fn parse_count_fp(raw: &str) -> Result<Self, QtyError> {
        let (sign, s) = if let Some(rest) = raw.strip_prefix('-') {
            (-1i64, rest)
        } else if let Some(rest) = raw.strip_prefix('+') {
            (1i64, rest)
        } else {
            (1i64, raw)
        };
        let (whole, frac) = s.split_once('.').unwrap_or((s, ""));
        if whole.is_empty() || !whole.chars().all(|c| c.is_ascii_digit()) {
            return Err(QtyError::Malformed);
        }
        if !frac.chars().all(|c| c.is_ascii_digit()) || frac.len() > 2 {
            return Err(QtyError::Malformed);
        }
        let mut f = frac.to_string();
        while f.len() < 2 {
            f.push('0');
        }
        let w: i64 = whole.parse().map_err(|_| QtyError::Malformed)?;
        let fr: i64 = if f.is_empty() {
            0
        } else {
            f.parse().map_err(|_| QtyError::Malformed)?
        };
        w.checked_mul(100)
            .and_then(|v| v.checked_add(fr))
            .and_then(|v| v.checked_mul(sign))
            .map(Self)
            .ok_or(QtyError::Overflow)
    }

    pub fn hundredths(self) -> i64 {
        self.0
    }

    pub fn is_whole(self) -> bool {
        self.0 % 100 == 0
    }

    pub fn whole_contracts(self) -> Result<u32, QtyError> {
        if !self.is_whole() {
            return Err(QtyError::UnsupportedPrecision);
        }
        if self.0 < 0 {
            return Err(QtyError::UnsupportedPrecision);
        }
        u32::try_from(self.0 / 100).map_err(|_| QtyError::Overflow)
    }

    pub fn saturating_add(self, other: Self) -> Result<Self, QtyError> {
        self.0
            .checked_add(other.0)
            .map(Self)
            .ok_or(QtyError::Overflow)
    }
}

pub fn paired_residual(a: QtyHundredths, b: QtyHundredths) -> (QtyHundredths, QtyHundredths) {
    let paired = a.0.min(b.0).max(0);
    let residual = (a.0 - b.0).max(0);
    (QtyHundredths(paired), QtyHundredths(residual))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn integer_and_fractional_and_residual() {
        let one = QtyHundredths::parse_count_fp("1.00").unwrap();
        assert_eq!(one.whole_contracts().unwrap(), 1);
        let frac = QtyHundredths::parse_count_fp("1.50").unwrap();
        assert_eq!(frac.hundredths(), 150);
        assert!(frac.whole_contracts().is_err());
        let late = QtyHundredths::parse_count_fp("0.25").unwrap();
        let sum = one.saturating_add(late).unwrap();
        assert_eq!(sum.hundredths(), 125);
        let (paired, residual) = paired_residual(
            QtyHundredths::from_hundredths(150),
            QtyHundredths::from_hundredths(50),
        );
        assert_eq!(paired.hundredths(), 50);
        assert_eq!(residual.hundredths(), 100);
        assert!(QtyHundredths::parse_count_fp("x").is_err());
    }
}
