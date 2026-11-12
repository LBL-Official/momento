//! Integer order book for one Kalshi binary market, fed by `orderbook_snapshot` / `orderbook_delta` frames (pure, no I/O).
//! Units: price_e4 = USD x 10 000, qty_h = hundredths of a contract (same convention as the archive collector's `book.rs`; strings with more precision are refused).
//! The venue publishes BIDS only: YES bids and NO bids. YES ask = 1 - best NO bid; NO ask = 1 - best YES bid.
use std::collections::BTreeMap;

pub const ONE_E4: i64 = 10_000;

pub fn parse_fp(raw: &str, scale: usize) -> Option<i64> {
    let (neg, body) = match raw.strip_prefix('-') { Some(b) => (true, b), None => (false, raw) };
    let (i, f) = body.split_once('.').unwrap_or((body, ""));
    if (i.is_empty() && f.is_empty()) || !i.bytes().all(|b| b.is_ascii_digit()) || !f.bytes().all(|b| b.is_ascii_digit()) || f.len() > scale || i.len() > 13 { return None; }
    let mut v: i64 = 0;
    for b in i.bytes().chain(f.bytes()) { v = v * 10 + i64::from(b - b'0'); }
    for _ in f.len()..scale { v *= 10; }
    Some(if neg { -v } else { v })
}
pub fn parse_price(raw: &str) -> Option<i64> { parse_fp(raw, 4).filter(|p| (0..=ONE_E4).contains(p)) }
pub fn parse_qty(raw: &str) -> Option<i64> { parse_fp(raw, 2) }

#[derive(Default, Clone, Debug)]
pub struct Book { pub yes: BTreeMap<i64, i64>, pub no: BTreeMap<i64, i64> }

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Top { pub yes_bid_e4: i64, pub yes_ask_e4: i64, pub yes_bid_qty_h: i64, pub yes_ask_qty_h: i64 }

impl Book {
    pub fn clear(&mut self) { self.yes.clear(); self.no.clear(); }
    pub fn set_snapshot(&mut self, yes: &[(i64, i64)], no: &[(i64, i64)]) {
        self.clear();
        for (p, q) in yes { if *q > 0 { self.yes.insert(*p, *q); } }
        for (p, q) in no { if *q > 0 { self.no.insert(*p, *q); } }
    }
    /// Apply a signed quantity change at a price level on one side. Returns false if the level would go negative (book corrupt: caller must resync).
    pub fn apply_delta(&mut self, yes_side: bool, price_e4: i64, delta_h: i64) -> bool {
        let m = if yes_side { &mut self.yes } else { &mut self.no };
        let cur = m.get(&price_e4).copied().unwrap_or(0) + delta_h;
        if cur < 0 { return false; }
        if cur == 0 { m.remove(&price_e4); } else { m.insert(price_e4, cur); }
        true
    }
    /// Top of the YES book: best YES bid, and the YES ask implied by the best NO bid. None when either side is empty.
    pub fn top(&self) -> Option<Top> {
        let (yb, yq) = self.yes.iter().next_back().map(|(p, q)| (*p, *q))?;
        let (nb, nq) = self.no.iter().next_back().map(|(p, q)| (*p, *q))?;
        Some(Top { yes_bid_e4: yb, yes_ask_e4: ONE_E4 - nb, yes_bid_qty_h: yq, yes_ask_qty_h: nq })
    }
    pub fn crossed(&self) -> bool { self.top().map_or(false, |t| t.yes_bid_e4 >= t.yes_ask_e4) }
}

impl Top {
    /// whole-cent view for the strategy; None when a price is not on the cent grid (flagged, never silently rounded into a trade)
    pub fn cents(&self) -> Option<(i64, i64)> { if self.yes_bid_e4 % 100 == 0 && self.yes_ask_e4 % 100 == 0 { Some((self.yes_bid_e4 / 100, self.yes_ask_e4 / 100)) } else { None } }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn fixed_point() {
        assert_eq!(parse_price("0.6000"), Some(6000)); assert_eq!(parse_price("0.01"), Some(100)); assert_eq!(parse_price("1.0000"), Some(10000));
        assert_eq!(parse_price("1.0001"), None); assert_eq!(parse_price("0.60001"), None); assert_eq!(parse_price("abc"), None); assert_eq!(parse_price(""), None);
        assert_eq!(parse_qty("12.00"), Some(1200)); assert_eq!(parse_qty("-4.00"), Some(-400)); assert_eq!(parse_qty("1.005"), None);
    }
    #[test] fn yes_no_conversion() {
        let mut b = Book::default();
        b.set_snapshot(&[(7400, 500), (7300, 900)], &[(2300, 400), (2200, 100)]);        // YES bids 74/73, NO bids 23/22
        let t = b.top().unwrap();
        assert_eq!((t.yes_bid_e4, t.yes_ask_e4), (7400, 7700));                          // YES ask = 100 - best NO bid(23) = 77
        assert_eq!(t.cents(), Some((74, 77))); assert_eq!((t.yes_bid_qty_h, t.yes_ask_qty_h), (500, 400));
        // NO side of the same market: NO bid 23 / NO ask = 100 - YES bid = 26
        assert_eq!(100 - t.yes_bid_e4 / 100, 26); assert_eq!(100 - t.yes_ask_e4 / 100, 23);
    }
    #[test] fn deltas_and_removal() {
        let mut b = Book::default();
        b.set_snapshot(&[(7400, 500)], &[(2300, 400)]);
        assert!(b.apply_delta(true, 7400, -200)); assert_eq!(b.yes[&7400], 300);
        assert!(b.apply_delta(true, 7400, -300)); assert!(b.yes.is_empty()); assert!(b.top().is_none());     // level removed at zero
        assert!(b.apply_delta(true, 7500, 100)); assert_eq!(b.top().unwrap().yes_bid_e4, 7500);
        assert!(!b.apply_delta(false, 2300, -1000));                                      // would go negative -> resync signal
        assert_eq!(b.no[&2300], 400);                                                      // unchanged on refusal
    }
    #[test] fn crossed_book_is_detected_and_off_grid_is_not_cents() {
        let mut b = Book::default(); b.set_snapshot(&[(8000, 100)], &[(2500, 100)]); assert!(b.crossed());     // bid 80, ask 75
        let mut b = Book::default(); b.set_snapshot(&[(7450, 100)], &[(2300, 100)]); assert_eq!(b.top().unwrap().cents(), None);
    }
}
