//! Kalshi WebSocket market-data client: `orderbook_delta` + `trade` channels, OBSERVATION ONLY (no order commands exist in this module).
//! Pure frame handling (`Feed`) is separated from the socket thread so sequencing, resync and book maintenance are unit-tested without a network.
//! Venue facts (verified on the demo host by the archive collector and by `nhl-h2 ws-check`): one `orderbook_delta` sid per connection; `seq` is per sid and every
//! frame on that sid (including `ok` replies to update_subscription) consumes one; `update_subscription get_snapshot` is answered with `orderbook_snapshot` frames.
use crate::book::{parse_price, parse_qty, Book, Top};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};

#[derive(Debug, Clone, PartialEq)]
pub enum WsEvent {
    Subscribed { channel: String, sid: u64 },
    Top { ticker: String, top: Option<Top>, seq: u64, exch_ts: Option<String>, snapshot: bool },
    Delta { ticker: String, yes_side: bool, price_e4: i64, delta_h: i64, seq: u64 },
    Trade { ticker: String, yes_price_e4: i64, count_h: i64, taker_side: String, exch_ts: Option<String> },
    Gap { sid: u64, expected: u64, got: u64 },
    Corrupt { ticker: String, why: String },
    Error(String),
}

#[derive(Default)]
pub struct Feed {
    pub books: HashMap<String, Book>,
    synced: HashSet<String>,
    sid_by_channel: HashMap<String, u64>,
    last_seq: HashMap<u64, u64>,
    last_top: HashMap<String, Option<Top>>,
}

fn levels(v: &Value) -> Option<Vec<(i64, i64)>> {
    if v.is_null() { return Some(vec![]); }          // an empty side is omitted by the venue
    v.as_array()?.iter().map(|l| Some((parse_price(l.get(0)?.as_str()?)?, parse_qty(l.get(1)?.as_str()?)?))).collect()
}

impl Feed {
    pub fn sid(&self, channel: &str) -> Option<u64> { self.sid_by_channel.get(channel).copied() }
    pub fn is_synced(&self, ticker: &str) -> bool { self.synced.contains(ticker) }
    pub fn top(&self, ticker: &str) -> Option<Top> { if self.is_synced(ticker) { self.books.get(ticker)?.top() } else { None } }
    /// connection lost: nothing is trustworthy until fresh snapshots arrive
    pub fn reset(&mut self) { self.synced.clear(); self.sid_by_channel.clear(); self.last_seq.clear(); for b in self.books.values_mut() { b.clear(); } self.last_top.clear(); }
    fn unsync_sid(&mut self) { self.synced.clear(); }

    fn check_seq(&mut self, sid: u64, seq: Option<u64>, out: &mut Vec<WsEvent>) -> bool {
        let Some(seq) = seq else { return true };
        match self.last_seq.get(&sid).copied() {
            Some(last) if seq != last + 1 => { out.push(WsEvent::Gap { sid, expected: last + 1, got: seq }); self.last_seq.insert(sid, seq); self.unsync_sid(); false }
            _ => { self.last_seq.insert(sid, seq); true }
        }
    }

    pub fn frame(&mut self, text: &str) -> Vec<WsEvent> {
        let mut out = vec![];
        let Ok(v) = serde_json::from_str::<Value>(text) else { return vec![WsEvent::Error("unparseable frame".into())] };
        let ty = v["type"].as_str().unwrap_or("");
        let sid = v["sid"].as_u64().or(v["msg"]["sid"].as_u64());
        let seq = v["seq"].as_u64();
        let msg = &v["msg"];
        match ty {
            "subscribed" => { if let (Some(ch), Some(s)) = (msg["channel"].as_str(), msg["sid"].as_u64()) { self.sid_by_channel.insert(ch.to_string(), s); out.push(WsEvent::Subscribed { channel: ch.into(), sid: s }); } }
            "ok" => { if let Some(s) = sid { self.check_seq(s, seq, &mut out); } }
            "error" => out.push(WsEvent::Error(msg.to_string())),
            "orderbook_snapshot" => {
                let (Some(t), Some(yes), Some(no)) = (msg["market_ticker"].as_str(), levels(&msg["yes_dollars_fp"]), levels(&msg["no_dollars_fp"])) else {
                    return vec![WsEvent::Error("bad snapshot".into())] };
                if let Some(s) = sid { self.check_seq(s, seq, &mut out); }
                let b = self.books.entry(t.to_string()).or_default();
                b.set_snapshot(&yes, &no);
                let top = b.top();
                self.synced.insert(t.to_string());
                self.last_top.insert(t.to_string(), top);
                out.push(WsEvent::Top { ticker: t.into(), top, seq: seq.unwrap_or(0), exch_ts: msg["ts"].as_str().map(String::from), snapshot: true });
            }
            "orderbook_delta" => {
                let ok = match sid { Some(s) => self.check_seq(s, seq, &mut out), None => true };
                let Some(t) = msg["market_ticker"].as_str() else { return out };
                if !ok || !self.synced.contains(t) { return out; }                       // gap: ignore deltas until a snapshot re-syncs the book
                let (Some(p), Some(d)) = (msg["price_dollars"].as_str().and_then(parse_price), msg["delta_fp"].as_str().and_then(parse_qty)) else {
                    out.push(WsEvent::Corrupt { ticker: t.into(), why: "bad delta".into() }); self.synced.remove(t); return out };
                let yes_side = match msg["side"].as_str() { Some("yes") => true, Some("no") => false, _ => { out.push(WsEvent::Corrupt { ticker: t.into(), why: "bad side".into() }); self.synced.remove(t); return out } };
                let b = self.books.entry(t.to_string()).or_default();
                if !b.apply_delta(yes_side, p, d) { out.push(WsEvent::Corrupt { ticker: t.into(), why: "negative level".into() }); self.synced.remove(t); return out; }
                let top = b.top();
                out.push(WsEvent::Delta { ticker: t.into(), yes_side, price_e4: p, delta_h: d, seq: seq.unwrap_or(0) });
                if self.last_top.get(t) != Some(&top) {
                    self.last_top.insert(t.to_string(), top);
                    out.push(WsEvent::Top { ticker: t.into(), top, seq: seq.unwrap_or(0), exch_ts: msg["ts"].as_str().map(String::from), snapshot: false });
                }
            }
            "trade" => {
                if let Some(s) = sid { self.check_seq(s, seq, &mut out); }
                if let (Some(t), Some(p), Some(c)) = (msg["market_ticker"].as_str(), msg["yes_price_dollars"].as_str().and_then(parse_price), msg["count_fp"].as_str().and_then(parse_qty)) {
                    out.push(WsEvent::Trade { ticker: t.into(), yes_price_e4: p, count_h: c, taker_side: msg["taker_side"].as_str().unwrap_or("").into(), exch_ts: msg["ts"].as_str().map(String::from) });
                }
            }
            _ => {}
        }
        out
    }
}

pub fn subscribe_cmd(id: u64, channel: &str, tickers: &[String]) -> String {
    json!({"id": id, "cmd": "subscribe", "params": {"channels": [channel], "market_tickers": tickers}}).to_string()
}
pub fn update_cmd(id: u64, sid: u64, action: &str, tickers: &[String]) -> String {
    json!({"id": id, "cmd": "update_subscription", "params": {"sids": [sid], "market_tickers": tickers, "action": action}}).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    fn snap(sid: u64, seq: u64, t: &str, yes: &[(&str, &str)], no: &[(&str, &str)]) -> String {
        json!({"type": "orderbook_snapshot", "sid": sid, "seq": seq, "msg": {"market_ticker": t, "yes_dollars_fp": yes, "no_dollars_fp": no}}).to_string()
    }
    fn delta(sid: u64, seq: u64, t: &str, price: &str, d: &str, side: &str) -> String {
        json!({"type": "orderbook_delta", "sid": sid, "seq": seq, "msg": {"market_ticker": t, "price_dollars": price, "delta_fp": d, "side": side}}).to_string()
    }
    fn tops(v: Vec<WsEvent>) -> Vec<WsEvent> { v.into_iter().filter(|e| matches!(e, WsEvent::Top { .. })).collect() }
    const A: &str = "KXNHLGAME-26NOV11TBBUF-BUF";
    fn ready() -> Feed {
        let mut f = Feed::default();
        f.frame(&json!({"id": 1, "type": "subscribed", "msg": {"channel": "orderbook_delta", "sid": 7}}).to_string());
        f.frame(&snap(7, 1, A, &[("0.7400", "5.00")], &[("0.2300", "4.00")]));
        f
    }
    #[test] fn snapshot_then_deltas_update_top_and_convert_yes_no() {
        let mut f = ready();
        assert_eq!(f.sid("orderbook_delta"), Some(7));
        let t = f.top(A).unwrap(); assert_eq!((t.yes_bid_e4, t.yes_ask_e4), (7400, 7700));
        let ev = tops(f.frame(&delta(7, 2, A, "0.7500", "2.00", "yes")));                       // new better YES bid
        assert!(matches!(&ev[0], WsEvent::Top { top: Some(t), snapshot: false, .. } if t.yes_bid_e4 == 7500));
        let ev = tops(f.frame(&delta(7, 3, A, "0.2400", "1.00", "no")));                        // better NO bid -> YES ask falls to 76
        assert!(matches!(&ev[0], WsEvent::Top { top: Some(t), .. } if t.yes_ask_e4 == 7600));
        assert!(tops(f.frame(&delta(7, 4, A, "0.5000", "1.00", "yes"))).is_empty());            // deep level: top unchanged -> no Top event (a Delta event is still emitted)
        assert_eq!(f.books[A].yes[&5000], 100);
    }
    #[test] fn sequence_gap_blocks_deltas_until_a_fresh_snapshot() {
        let mut f = ready();
        let ev = f.frame(&delta(7, 3, A, "0.7500", "1.00", "yes"));                        // seq 2 lost
        assert!(ev.iter().any(|e| matches!(e, WsEvent::Gap { expected: 2, got: 3, .. })));
        assert!(f.top(A).is_none());                                                       // stale book is not served
        assert!(f.frame(&delta(7, 4, A, "0.7500", "1.00", "yes")).is_empty());             // ignored while unsynced (no Delta, no Top)
        let ev = f.frame(&snap(7, 5, A, &[("0.7500", "1.00")], &[("0.2300", "4.00")]));    // get_snapshot reply
        assert!(matches!(&ev.last().unwrap(), WsEvent::Top { snapshot: true, .. })); assert!(f.top(A).is_some());
    }
    #[test] fn ok_replies_consume_sequence_numbers() {
        let mut f = ready();
        f.frame(&json!({"id": 9, "type": "ok", "sid": 7, "seq": 2, "msg": {"market_tickers": [A]}}).to_string());
        assert!(!f.frame(&delta(7, 3, A, "0.7500", "1.00", "yes")).iter().any(|e| matches!(e, WsEvent::Gap { .. })));
    }
    #[test] fn corrupt_delta_unsyncs_the_market() {
        let mut f = ready();
        let ev = f.frame(&delta(7, 2, A, "0.2300", "-9.00", "no"));
        assert!(ev.iter().any(|e| matches!(e, WsEvent::Corrupt { .. }))); assert!(f.top(A).is_none());
        let ev = f.frame(&delta(7, 3, A, "0.60001", "1.00", "yes")); assert!(ev.is_empty());   // already unsynced: ignored
    }
    #[test] fn reconnect_resets_everything() {
        let mut f = ready(); f.reset();
        assert!(f.top(A).is_none() && f.sid("orderbook_delta").is_none());
        f.frame(&snap(9, 1, A, &[("0.6000", "1.00")], &[("0.3000", "1.00")])); assert!(f.top(A).is_some());     // new sid, seq restarts at 1
    }
    #[test] fn empty_book_snapshot_has_no_levels() {
        let mut f = Feed::default();
        let ev = f.frame(&json!({"type": "orderbook_snapshot", "sid": 1, "seq": 1, "msg": {"market_ticker": A}}).to_string());
        assert!(matches!(&ev[0], WsEvent::Top { top: None, snapshot: true, .. })); assert!(f.is_synced(A) && f.top(A).is_none());
        let ev = f.frame(&delta(1, 2, A, "0.0100", "1.00", "yes"));      // our own resting bid appears: still no two-sided top
        assert!(tops(ev).is_empty());
    }
    #[test] fn trades_are_parsed() {
        let mut f = ready();
        let ev = f.frame(&json!({"type": "trade", "sid": 8, "seq": 1, "msg": {"market_ticker": A, "yes_price_dollars": "0.7500", "count_fp": "3.00", "taker_side": "yes"}}).to_string());
        assert_eq!(ev, vec![WsEvent::Trade { ticker: A.into(), yes_price_e4: 7500, count_h: 300, taker_side: "yes".into(), exch_ts: None }]);
    }
    #[test] fn commands_are_observation_only() {
        let s = subscribe_cmd(1, "orderbook_delta", &[A.to_string()]); assert!(s.contains("\"subscribe\"") && !s.contains("order\""));
        assert!(update_cmd(2, 7, "get_snapshot", &[A.to_string()]).contains("get_snapshot"));
    }
}
