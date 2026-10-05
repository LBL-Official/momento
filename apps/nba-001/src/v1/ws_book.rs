//! Canonical order books built from Kalshi's `orderbook_delta` stream, with mandatory sequence
//! validation. Pure state machine: no sockets, no clocks, no floating point.
//!
//! Units: prices are integers in 1/10,000 of a dollar ("centicents": `0.0800` = 800, one cent =
//! 100); quantities are integers in hundredths of a contract (`300.00` = 30,000).
//!
//! A book is trusted only while `Synced`. Any sequence anomaly (gap, duplicate, reorder), malformed
//! message, unknown market, snapshot/delta mismatch or reconnect makes every affected book
//! `Uncertain`; nothing derived from an uncertain book may be used for FIRST79 eligibility, and a
//! resync snapshot never fills in what happened during the gap.

use std::collections::{BTreeMap, BTreeSet};

use momento_kalshi::WsEnvelope;

pub const ONE_DOLLAR: i64 = 10_000;

/// Parse a non-negative-or-negative fixed-point decimal string into integer units of
/// `10^-scale`, refusing anything that would lose precision.
pub fn parse_fp(raw: &str, scale: u32) -> Result<i64, String> {
    let raw = raw.trim();
    let (neg, body) = match raw.strip_prefix('-') {
        Some(b) => (true, b),
        None => (false, raw),
    };
    if body.is_empty() {
        return Err("empty number".into());
    }
    let (int_part, frac_part) = body.split_once('.').unwrap_or((body, ""));
    if int_part.is_empty() && frac_part.is_empty() {
        return Err("empty number".into());
    }
    if !int_part.bytes().all(|b| b.is_ascii_digit())
        || !frac_part.bytes().all(|b| b.is_ascii_digit())
    {
        return Err(format!("not a decimal: {raw}"));
    }
    let scale = scale as usize;
    let (kept, extra) = if frac_part.len() > scale {
        frac_part.split_at(scale)
    } else {
        (frac_part, "")
    };
    if extra.bytes().any(|b| b != b'0') {
        return Err(format!("more precision than supported: {raw}"));
    }
    let mut digits = String::from(if int_part.is_empty() { "0" } else { int_part });
    digits.push_str(kept);
    for _ in kept.len()..scale {
        digits.push('0');
    }
    let v: i64 = digits.parse().map_err(|_| format!("out of range: {raw}"))?;
    Ok(if neg { -v } else { v })
}

pub fn parse_price(raw: &str) -> Result<i64, String> {
    let p = parse_fp(raw, 4)?;
    if !(0..=ONE_DOLLAR).contains(&p) {
        return Err(format!("price out of range: {raw}"));
    }
    Ok(p)
}

pub fn parse_qty(raw: &str) -> Result<i64, String> {
    parse_fp(raw, 2)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sync {
    /// No snapshot applied since the last (re)connect.
    Unsynced,
    Synced,
    Uncertain,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct CanonBook {
    yes: BTreeMap<i64, i64>,
    no: BTreeMap<i64, i64>,
}

impl CanonBook {
    pub fn from_snapshot(yes: &[(i64, i64)], no: &[(i64, i64)]) -> Self {
        let mut b = Self::default();
        for (p, q) in yes {
            if *q > 0 {
                *b.yes.entry(*p).or_insert(0) += q;
            }
        }
        for (p, q) in no {
            if *q > 0 {
                *b.no.entry(*p).or_insert(0) += q;
            }
        }
        b
    }

    pub fn apply_delta(&mut self, yes_side: bool, price: i64, delta: i64) -> Result<(), String> {
        let side = if yes_side {
            &mut self.yes
        } else {
            &mut self.no
        };
        let cur = side.get(&price).copied().unwrap_or(0);
        let next = cur + delta;
        if next < 0 {
            return Err(format!("delta {delta} at {price} exceeds resting {cur}"));
        }
        if next == 0 {
            side.remove(&price);
        } else {
            side.insert(price, next);
        }
        Ok(())
    }

    pub fn best_yes_bid(&self) -> Option<i64> {
        self.yes.keys().next_back().copied()
    }

    /// Best YES ask is `$1.00 - best NO bid`.
    pub fn best_yes_ask(&self) -> Option<i64> {
        self.no.keys().next_back().map(|p| ONE_DOLLAR - p)
    }

    pub fn bid_qty(&self) -> i64 {
        self.best_yes_bid()
            .and_then(|p| self.yes.get(&p))
            .copied()
            .unwrap_or(0)
    }

    pub fn ask_qty(&self) -> i64 {
        self.no
            .keys()
            .next_back()
            .and_then(|p| self.no.get(p))
            .copied()
            .unwrap_or(0)
    }

    /// Depth levels on the YES bid side, best first (price, qty).
    pub fn yes_depth(&self, n: usize) -> Vec<(i64, i64)> {
        self.yes
            .iter()
            .rev()
            .take(n)
            .map(|(p, q)| (*p, *q))
            .collect()
    }

    pub fn levels(&self) -> (usize, usize) {
        (self.yes.len(), self.no.len())
    }
}

/// Midpoint in half-cents (the unit the strategy uses): `(bid + ask) / 2` in cents, doubled.
pub fn mid2(bid_cc: i64, ask_cc: i64) -> i64 {
    (bid_cc + ask_cc) / 100
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Snapshot,
    Delta,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BookUpdate {
    pub ticker: String,
    pub sid: u64,
    pub seq: u64,
    pub kind: Kind,
    pub exch_ts_ms: Option<i64>,
    pub bid_cc: Option<i64>,
    pub ask_cc: Option<i64>,
    pub bid_qty: i64,
    pub ask_qty: i64,
    pub synced: bool,
    /// The best bid or ask changed (or a snapshot replaced the book).
    pub top_changed: bool,
    /// A snapshot arrived for a book we thought was in sync and it disagreed.
    pub mismatch: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Out {
    Update(BookUpdate),
    /// Sequence continuity is broken on this subscription: books on it are now uncertain and the
    /// connection must be rebuilt from fresh snapshots.
    Gap {
        sid: u64,
        expected: u64,
        got: u64,
        reason: &'static str,
        tickers: Vec<String>,
    },
    Malformed {
        ticker: Option<String>,
        why: String,
    },
    UnknownMarket {
        ticker: String,
    },
    Subscribed {
        sid: u64,
        channel: String,
    },
    SubscribeError {
        why: String,
    },
}

#[derive(Clone, Debug, Default)]
pub struct FeedStats {
    pub messages: u64,
    pub snapshots: u64,
    pub deltas: u64,
    pub duplicates: u64,
    pub gaps: u64,
    pub out_of_order: u64,
    pub malformed: u64,
    pub unknown_market: u64,
    pub mismatches: u64,
    pub delta_before_snapshot: u64,
    /// Deltas ignored because their market is quarantined awaiting a snapshot.
    pub delta_while_quarantined: u64,
    pub resyncs: u64,
}

#[derive(Default)]
pub struct Feed {
    books: BTreeMap<String, (CanonBook, Sync)>,
    /// Which subscription each ticker's snapshot arrived on.
    ticker_sid: BTreeMap<String, u64>,
    last_seq: BTreeMap<u64, u64>,
    broken_sids: BTreeSet<u64>,
    expected: BTreeSet<String>,
    pub stats: FeedStats,
    /// Incremented on every (re)connect; evidence from an old generation is never reused.
    pub generation: u64,
}

fn str_field<'a>(v: &'a serde_json::Value, k: &str) -> Option<&'a str> {
    v.get(k).and_then(|x| x.as_str())
}

impl Feed {
    pub fn new<I: IntoIterator<Item = String>>(tickers: I) -> Self {
        let mut f = Self::default();
        f.set_expected(tickers);
        f
    }

    pub fn set_expected<I: IntoIterator<Item = String>>(&mut self, tickers: I) {
        self.expected = tickers.into_iter().collect();
        for t in &self.expected {
            self.books
                .entry(t.clone())
                .or_insert_with(|| (CanonBook::default(), Sync::Unsynced));
        }
    }

    pub fn expected(&self) -> &BTreeSet<String> {
        &self.expected
    }

    pub fn sync_of(&self, ticker: &str) -> Option<Sync> {
        self.books.get(ticker).map(|b| b.1)
    }

    pub fn synced_count(&self) -> usize {
        self.books.values().filter(|b| b.1 == Sync::Synced).count()
    }

    pub fn uncertain_count(&self) -> usize {
        self.books
            .values()
            .filter(|b| b.1 == Sync::Uncertain)
            .count()
    }

    pub fn book(&self, ticker: &str) -> Option<&CanonBook> {
        self.books.get(ticker).map(|b| &b.0)
    }

    /// A new socket: nothing from the old one may be applied to a new book, and every market is
    /// unsynced until its fresh snapshot arrives. Markets that were synced become `Uncertain`
    /// first so the outage itself is visible to history tracking.
    pub fn reconnect(&mut self) {
        self.generation += 1;
        self.last_seq.clear();
        self.broken_sids.clear();
        self.ticker_sid.clear();
        for (book, sync) in self.books.values_mut() {
            *book = CanonBook::default();
            *sync = Sync::Unsynced;
        }
        self.stats.resyncs += 1;
    }

    /// The socket died. Books keep their last values for inspection but are no longer trusted.
    pub fn disconnect(&mut self) {
        for (_, sync) in self.books.values_mut() {
            if *sync == Sync::Synced {
                *sync = Sync::Uncertain;
            }
        }
    }

    fn mark_sid_uncertain(&mut self, sid: u64) -> Vec<String> {
        let tickers: Vec<String> = self
            .ticker_sid
            .iter()
            .filter(|(_, s)| **s == sid)
            .map(|(t, _)| t.clone())
            .collect();
        for t in &tickers {
            if let Some(b) = self.books.get_mut(t) {
                b.1 = Sync::Uncertain;
            }
        }
        self.broken_sids.insert(sid);
        tickers
    }

    /// Check continuity for one message. `None` = apply it; `Some(out)` = refused.
    fn check_seq(&mut self, sid: u64, seq: u64) -> Option<Vec<Out>> {
        if self.broken_sids.contains(&sid) {
            return Some(Vec::new());
        }
        match self.last_seq.get(&sid).copied() {
            None => {
                self.last_seq.insert(sid, seq);
                None
            }
            Some(last) if seq == last + 1 => {
                self.last_seq.insert(sid, seq);
                None
            }
            Some(last) if seq == last => {
                self.stats.duplicates += 1;
                Some(Vec::new())
            }
            Some(last) => {
                let (reason, expected) = if seq < last {
                    self.stats.out_of_order += 1;
                    ("OUT_OF_ORDER", last + 1)
                } else {
                    ("GAP", last + 1)
                };
                self.stats.gaps += 1;
                let tickers = self.mark_sid_uncertain(sid);
                Some(vec![Out::Gap {
                    sid,
                    expected,
                    got: seq,
                    reason,
                    tickers,
                }])
            }
        }
    }

    pub fn on_message(&mut self, env: &WsEnvelope) -> Vec<Out> {
        self.stats.messages += 1;
        match env.msg_type.as_str() {
            "subscribed" => {
                let msg = env.msg.as_ref();
                let sid = msg
                    .and_then(|m| m.get("sid"))
                    .and_then(|x| x.as_u64())
                    .or(env.sid);
                match sid {
                    Some(sid) => vec![Out::Subscribed {
                        sid,
                        channel: msg
                            .and_then(|m| str_field(m, "channel"))
                            .unwrap_or("")
                            .into(),
                    }],
                    None => vec![Out::SubscribeError {
                        why: "subscribed without sid".into(),
                    }],
                }
            }
            "error" => vec![Out::SubscribeError {
                why: env
                    .msg
                    .as_ref()
                    .map(|m| m.to_string())
                    .unwrap_or_default()
                    .chars()
                    .take(200)
                    .collect(),
            }],
            "orderbook_snapshot" => self.on_snapshot(env),
            "orderbook_delta" => self.on_delta(env),
            _ => Vec::new(),
        }
    }

    fn malformed(&mut self, ticker: Option<String>, why: impl Into<String>) -> Vec<Out> {
        self.stats.malformed += 1;
        if let Some(t) = &ticker
            && let Some(b) = self.books.get_mut(t)
        {
            b.1 = Sync::Uncertain;
        }
        vec![Out::Malformed {
            ticker,
            why: why.into(),
        }]
    }

    fn on_snapshot(&mut self, env: &WsEnvelope) -> Vec<Out> {
        let (Some(sid), Some(seq), Some(msg)) = (env.sid, env.seq, env.msg.as_ref()) else {
            return self.malformed(None, "snapshot missing sid/seq/msg");
        };
        let Some(ticker) = str_field(msg, "market_ticker").map(str::to_string) else {
            return self.malformed(None, "snapshot missing market_ticker");
        };
        if !self.expected.contains(&ticker) {
            self.stats.unknown_market += 1;
            return vec![Out::UnknownMarket { ticker }];
        }
        if let Some(out) = self.check_seq(sid, seq) {
            return out;
        }
        let side = |key: &str| -> Result<Vec<(i64, i64)>, String> {
            let Some(arr) = msg.get(key) else {
                return Ok(Vec::new());
            };
            let arr = arr
                .as_array()
                .ok_or_else(|| format!("{key} not an array"))?;
            arr.iter()
                .map(|lv| {
                    let p = lv.get(0).and_then(|x| x.as_str()).ok_or("level price")?;
                    let q = lv.get(1).and_then(|x| x.as_str()).ok_or("level qty")?;
                    Ok((parse_price(p)?, parse_qty(q)?))
                })
                .collect()
        };
        let (yes, no) = match (side("yes_dollars_fp"), side("no_dollars_fp")) {
            (Ok(y), Ok(n)) => (y, n),
            (Err(e), _) | (_, Err(e)) => return self.malformed(Some(ticker), e),
        };
        let fresh = CanonBook::from_snapshot(&yes, &no);
        self.stats.snapshots += 1;
        self.ticker_sid.insert(ticker.clone(), sid);
        let entry = self
            .books
            .get_mut(&ticker)
            .expect("expected tickers have books");
        let mismatch = entry.1 == Sync::Synced && entry.0 != fresh;
        if mismatch {
            self.stats.mismatches += 1;
        }
        let top_changed = mismatch
            || entry.1 != Sync::Synced
            || entry.0.best_yes_bid() != fresh.best_yes_bid()
            || entry.0.best_yes_ask() != fresh.best_yes_ask();
        entry.0 = fresh;
        entry.1 = Sync::Synced;
        let upd = BookUpdate {
            ticker,
            sid,
            seq,
            kind: Kind::Snapshot,
            exch_ts_ms: None,
            bid_cc: entry.0.best_yes_bid(),
            ask_cc: entry.0.best_yes_ask(),
            bid_qty: entry.0.bid_qty(),
            ask_qty: entry.0.ask_qty(),
            synced: true,
            top_changed,
            mismatch,
        };
        vec![Out::Update(upd)]
    }

    fn on_delta(&mut self, env: &WsEnvelope) -> Vec<Out> {
        let (Some(sid), Some(seq), Some(msg)) = (env.sid, env.seq, env.msg.as_ref()) else {
            return self.malformed(None, "delta missing sid/seq/msg");
        };
        let Some(ticker) = str_field(msg, "market_ticker").map(str::to_string) else {
            return self.malformed(None, "delta missing market_ticker");
        };
        if !self.expected.contains(&ticker) {
            self.stats.unknown_market += 1;
            return vec![Out::UnknownMarket { ticker }];
        }
        if let Some(out) = self.check_seq(sid, seq) {
            return out;
        }
        self.stats.deltas += 1;
        let (price, delta, yes_side) = match (
            str_field(msg, "price_dollars").map(parse_price),
            str_field(msg, "delta_fp").map(parse_qty),
            str_field(msg, "side"),
        ) {
            (Some(Ok(p)), Some(Ok(d)), Some(s)) if s == "yes" || s == "no" => (p, d, s == "yes"),
            _ => return self.malformed(Some(ticker), "delta fields invalid"),
        };
        let entry = self
            .books
            .get_mut(&ticker)
            .expect("expected tickers have books");
        if entry.1 == Sync::Uncertain {
            // This market is already quarantined (its fault was reported once): deltas for it are
            // ignored until a fresh snapshot arrives. Reporting every message would be a flood, and
            // no other market is affected.
            self.stats.delta_while_quarantined += 1;
            return Vec::new();
        }
        if entry.1 != Sync::Synced {
            // A delta for a book we hold no valid snapshot of: nothing to apply it to.
            self.stats.delta_before_snapshot += 1;
            entry.1 = Sync::Uncertain;
            return vec![Out::Malformed {
                ticker: Some(ticker),
                why: "delta before snapshot".into(),
            }];
        }
        let before = (entry.0.best_yes_bid(), entry.0.best_yes_ask());
        if let Err(e) = entry.0.apply_delta(yes_side, price, delta) {
            entry.1 = Sync::Uncertain;
            self.stats.malformed += 1;
            return vec![Out::Malformed {
                ticker: Some(ticker),
                why: e,
            }];
        }
        let after = (entry.0.best_yes_bid(), entry.0.best_yes_ask());
        vec![Out::Update(BookUpdate {
            ticker,
            sid,
            seq,
            kind: Kind::Delta,
            exch_ts_ms: msg.get("ts_ms").and_then(|x| x.as_i64()),
            bid_cc: after.0,
            ask_cc: after.1,
            bid_qty: entry.0.bid_qty(),
            ask_qty: entry.0.ask_qty(),
            synced: true,
            top_changed: before != after,
            mismatch: false,
        })]
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn env(v: serde_json::Value) -> WsEnvelope {
        serde_json::from_value(v).unwrap()
    }

    fn snap(sid: u64, seq: u64, t: &str, yes: &[(&str, &str)], no: &[(&str, &str)]) -> WsEnvelope {
        env(
            json!({"type": "orderbook_snapshot", "sid": sid, "seq": seq, "msg": {
            "market_ticker": t, "yes_dollars_fp": yes, "no_dollars_fp": no}}),
        )
    }

    fn delta(sid: u64, seq: u64, t: &str, side: &str, price: &str, d: &str) -> WsEnvelope {
        env(
            json!({"type": "orderbook_delta", "sid": sid, "seq": seq, "msg": {
            "market_ticker": t, "price_dollars": price, "delta_fp": d, "side": side, "ts_ms": 1000 + seq}}),
        )
    }

    fn feed() -> Feed {
        Feed::new(["A".to_string(), "B".to_string()])
    }

    fn top(f: &Feed, t: &str) -> (Option<i64>, Option<i64>) {
        let b = f.book(t).unwrap();
        (b.best_yes_bid(), b.best_yes_ask())
    }

    fn run(f: &mut Feed, msgs: &[WsEnvelope]) -> Vec<Out> {
        msgs.iter().flat_map(|m| f.on_message(m)).collect()
    }

    #[test]
    fn fixed_point_is_exact_and_refuses_lost_precision() {
        assert_eq!(parse_price("0.0800"), Ok(800));
        assert_eq!(
            parse_price("0.785"),
            Ok(7850),
            "half-cent and sub-cent levels are exact"
        );
        assert_eq!(parse_price("1"), Ok(10_000));
        assert_eq!(parse_qty("300.00"), Ok(30_000));
        assert_eq!(parse_qty("-54.00"), Ok(-5_400));
        assert_eq!(parse_qty("0.5"), Ok(50));
        assert!(
            parse_price("0.78001").is_err(),
            "extra non-zero precision is refused, never truncated"
        );
        assert_eq!(
            parse_price("0.780000"),
            Ok(7800),
            "extra zeros are harmless"
        );
        assert!(parse_price("1.0001").is_err());
        assert!(
            parse_price("abc").is_err() && parse_price("").is_err() && parse_price("-0.1").is_err()
        );
    }

    #[test]
    fn snapshot_then_deltas_build_the_book_and_derive_the_ask_from_no_bids() {
        let mut f = feed();
        let out = run(
            &mut f,
            &[
                snap(
                    1,
                    1,
                    "A",
                    &[("0.7600", "10.00"), ("0.7700", "5.00")],
                    &[("0.2100", "8.00")],
                ),
                delta(1, 2, "A", "yes", "0.7800", "4.00"),
                delta(1, 3, "A", "no", "0.2100", "-8.00"),
                delta(1, 4, "A", "no", "0.2000", "3.00"),
            ],
        );
        assert_eq!(out.len(), 4);
        assert_eq!(
            top(&f, "A"),
            (Some(7800), Some(8000)),
            "ask = $1 - best NO bid (0.20)"
        );
        assert_eq!(mid2(7800, 8000), 158);
        let Out::Update(u) = &out[1] else { panic!() };
        assert!(u.top_changed && u.synced && u.exch_ts_ms == Some(1002));
        assert_eq!(f.sync_of("A"), Some(Sync::Synced));
        assert_eq!(f.sync_of("B"), Some(Sync::Unsynced));
    }

    #[test]
    fn duplicate_delta_is_applied_once() {
        let mut f = feed();
        run(
            &mut f,
            &[
                snap(1, 1, "A", &[("0.7000", "10.00")], &[("0.2800", "10.00")]),
                delta(1, 2, "A", "yes", "0.7100", "5.00"),
            ],
        );
        let before = f.book("A").unwrap().clone();
        let out = f.on_message(&delta(1, 2, "A", "yes", "0.7100", "5.00"));
        assert!(out.is_empty());
        assert_eq!(
            f.book("A").unwrap(),
            &before,
            "a replayed message must not double-apply"
        );
        assert_eq!(f.stats.duplicates, 1);
        assert_eq!(f.sync_of("A"), Some(Sync::Synced));
    }

    #[test]
    fn a_missing_sequence_makes_every_book_on_the_subscription_uncertain_and_refuses_the_message() {
        let mut f = feed();
        run(
            &mut f,
            &[
                snap(1, 1, "A", &[("0.7000", "1.00")], &[("0.2800", "1.00")]),
                snap(1, 2, "B", &[("0.2700", "1.00")], &[("0.7000", "1.00")]),
            ],
        );
        let out = f.on_message(&delta(1, 4, "A", "yes", "0.7900", "1.00"));
        assert!(matches!(
            &out[0],
            Out::Gap {
                reason: "GAP",
                expected: 3,
                got: 4,
                ..
            }
        ));
        assert_eq!(
            (f.sync_of("A"), f.sync_of("B")),
            (Some(Sync::Uncertain), Some(Sync::Uncertain))
        );
        assert_eq!(
            top(&f, "A").0,
            Some(7000),
            "the message after the gap was not applied"
        );
        // everything after the gap on that subscription is ignored until the connection is rebuilt
        assert!(
            f.on_message(&delta(1, 5, "A", "yes", "0.8000", "1.00"))
                .is_empty()
        );
        assert_eq!(top(&f, "A").0, Some(7000));
    }

    #[test]
    fn a_reordered_message_is_a_gap_not_a_silent_fix() {
        let mut f = feed();
        run(
            &mut f,
            &[
                snap(1, 1, "A", &[("0.7000", "1.00")], &[("0.2800", "1.00")]),
                delta(1, 2, "A", "yes", "0.7100", "1.00"),
                delta(1, 3, "A", "yes", "0.7200", "1.00"),
            ],
        );
        // sequence 3 was already applied; an older 1 arriving now proves reordering
        let out = f.on_message(&delta(1, 1, "A", "yes", "0.7500", "1.00"));
        assert!(matches!(
            &out[0],
            Out::Gap {
                reason: "OUT_OF_ORDER",
                ..
            }
        ));
        assert_eq!(f.sync_of("A"), Some(Sync::Uncertain));
        assert_eq!(f.stats.out_of_order, 1);
    }

    #[test]
    fn reconnect_discards_the_old_book_and_needs_a_fresh_snapshot() {
        let mut f = feed();
        run(
            &mut f,
            &[snap(
                1,
                1,
                "A",
                &[("0.7000", "1.00")],
                &[("0.2800", "1.00")],
            )],
        );
        f.reconnect();
        assert_eq!(f.sync_of("A"), Some(Sync::Unsynced));
        assert_eq!(f.book("A").unwrap().best_yes_bid(), None);
        // a stale delta from the new socket before its snapshot has nothing to apply to
        let out = f.on_message(&delta(7, 1, "A", "yes", "0.7100", "1.00"));
        assert!(matches!(&out[0], Out::Malformed { why, .. } if why == "delta before snapshot"));
        assert_eq!(f.sync_of("A"), Some(Sync::Uncertain));
        // fresh sid and sequence after the reconnect work normally
        run(
            &mut f,
            &[snap(
                8,
                1,
                "A",
                &[("0.8000", "2.00")],
                &[("0.1900", "2.00")],
            )],
        );
        assert_eq!(f.sync_of("A"), Some(Sync::Synced));
        assert_eq!(top(&f, "A"), (Some(8000), Some(8100)));
        assert_eq!(f.generation, 1);
    }

    #[test]
    fn a_snapshot_that_disagrees_with_a_synced_book_is_flagged() {
        let mut f = feed();
        run(
            &mut f,
            &[snap(
                1,
                1,
                "A",
                &[("0.7000", "1.00")],
                &[("0.2800", "1.00")],
            )],
        );
        let out = f.on_message(&snap(
            1,
            2,
            "A",
            &[("0.8000", "1.00")],
            &[("0.1800", "1.00")],
        ));
        let Out::Update(u) = &out[0] else { panic!() };
        assert!(u.mismatch && u.top_changed);
        assert_eq!(f.stats.mismatches, 1);
    }

    #[test]
    fn malformed_and_unknown_messages_are_contained() {
        let mut f = feed();
        run(
            &mut f,
            &[snap(
                1,
                1,
                "A",
                &[("0.7000", "1.00")],
                &[("0.2800", "1.00")],
            )],
        );
        // bad price: that book becomes uncertain, B is untouched
        let out = f.on_message(&delta(1, 2, "A", "yes", "9.99", "1.00"));
        assert!(matches!(&out[0], Out::Malformed { ticker: Some(t), .. } if t == "A"));
        assert_eq!(f.sync_of("A"), Some(Sync::Uncertain));
        // negative resting quantity (delta larger than the level) is a snapshot/delta mismatch
        let mut g = feed();
        run(
            &mut g,
            &[snap(
                1,
                1,
                "A",
                &[("0.7000", "1.00")],
                &[("0.2800", "1.00")],
            )],
        );
        let out = g.on_message(&delta(1, 2, "A", "yes", "0.7000", "-5.00"));
        assert!(matches!(&out[0], Out::Malformed { .. }));
        assert_eq!(g.sync_of("A"), Some(Sync::Uncertain));
        // unknown market is ignored and counted
        let out = g.on_message(&snap(1, 3, "ZZZ", &[], &[]));
        assert_eq!(
            out,
            vec![Out::UnknownMarket {
                ticker: "ZZZ".into()
            }]
        );
        assert_eq!(g.stats.unknown_market, 1);
        // garbage envelope
        let out = g.on_message(&env(json!({"type": "orderbook_delta", "sid": 1, "seq": 9})));
        assert!(matches!(&out[0], Out::Malformed { .. }));
    }

    #[test]
    fn subscription_acknowledgement_and_errors_are_surfaced() {
        let mut f = feed();
        let out = f.on_message(&env(
            json!({"type": "subscribed", "id": 1, "msg": {"channel": "orderbook_delta", "sid": 5}}),
        ));
        assert_eq!(
            out,
            vec![Out::Subscribed {
                sid: 5,
                channel: "orderbook_delta".into()
            }]
        );
        let out = f.on_message(&env(
            json!({"type": "error", "id": 1, "msg": {"code": 6, "msg": "Already subscribed"}}),
        ));
        assert!(matches!(&out[0], Out::SubscribeError { .. }));
    }

    #[test]
    fn simultaneous_updates_to_both_markets_and_a_stalled_complement() {
        let mut f = feed();
        run(
            &mut f,
            &[
                snap(1, 1, "A", &[("0.7700", "1.00")], &[("0.2200", "1.00")]),
                snap(1, 2, "B", &[("0.2200", "1.00")], &[("0.7700", "1.00")]),
            ],
        );
        let out = run(
            &mut f,
            &[
                delta(1, 3, "A", "yes", "0.7800", "1.00"),
                delta(1, 4, "B", "no", "0.7800", "1.00"),
                delta(1, 5, "A", "yes", "0.7900", "1.00"),
            ],
        );
        assert_eq!(out.len(), 3);
        // A moved twice while B's yes bid never changed: both are still individually consistent
        assert_eq!(top(&f, "A").0, Some(7900));
        assert_eq!(top(&f, "B").0, Some(2200));
        assert_eq!(top(&f, "B").1, Some(2200), "B ask = 1 - best NO bid 0.78");
        assert_eq!((f.synced_count(), f.uncertain_count()), (2, 0));
    }

    #[test]
    fn a_very_high_message_burst_stays_exact_and_deterministic() {
        // A long ordered stream replays to the same final book every time.
        let build = || {
            let mut f = feed();
            let mut msgs = vec![snap(
                1,
                1,
                "A",
                &[("0.5000", "100.00")],
                &[("0.4900", "100.00")],
            )];
            for i in 0..5000u64 {
                let price = format!("0.{:04}", 4000 + (i * 7) % 900);
                let d = if i % 3 == 0 { "-1.00" } else { "2.00" };
                // only ever remove what exists: add first, then optionally remove it
                msgs.push(delta(1, 2 + 2 * i, "A", "yes", &price, "3.00"));
                msgs.push(delta(
                    1,
                    3 + 2 * i,
                    "A",
                    "yes",
                    &price,
                    if d == "-1.00" { "-1.00" } else { "1.00" },
                ));
            }
            run(&mut f, &msgs);
            (
                f.book("A").unwrap().clone(),
                f.stats.messages,
                f.sync_of("A"),
            )
        };
        let (a, n, s) = build();
        let (b, _, _) = build();
        assert_eq!(a, b);
        assert_eq!(n, 10_001);
        assert_eq!(s, Some(Sync::Synced));
    }

    #[test]
    fn a_gap_can_never_yield_a_synced_update() {
        let mut f = feed();
        run(
            &mut f,
            &[snap(
                1,
                1,
                "A",
                &[("0.7700", "1.00")],
                &[("0.2200", "1.00")],
            )],
        );
        // price jumps to 80c inside a missing stretch of sequence numbers
        let out = f.on_message(&delta(1, 5, "A", "yes", "0.8000", "9.00"));
        assert!(out.iter().all(|o| !matches!(o, Out::Update(_))));
        assert!(
            f.on_message(&delta(1, 6, "A", "yes", "0.8100", "9.00"))
                .is_empty()
        );
        assert_eq!(f.sync_of("A"), Some(Sync::Uncertain));
    }
}
