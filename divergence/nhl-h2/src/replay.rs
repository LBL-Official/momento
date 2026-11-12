//! Deterministic tick-level replay of recorded events (`bot/events/*.jsonl`) through the SAME decision code as the live engine:
//! rules::{shock, evaluate, cancel_reason}, policy::{quote policies, exit targets, net P&L} and lifecycle::Pos. Latency is injected explicitly (signal -> order effective,
//! cancel -> acknowledgment, exit post -> resting), all fills are SHADOW fills from recorded trade prints (queue ignored: optimistic), and nothing here talks to an exchange.
//! Event rows (local receipt clocks):
//!   {"src":"pre","key","home","away","p_home","recv"}          frozen pregame line        {"src":"espn","key","home","away","state","hs","as","period","clk","recv"}
//!   {"src":"pin","key","p_home","rt"}                            Pinnacle sample           {"src":"kbook","ticker","bid_c","ask_c","bq","aq","recv"}  {"src":"ktrade","ticker","yes_e4","taker","count_h","recv"}
use crate::lifecycle::{Act, Ev, Pos, Stage};
use crate::policy::{Opp, EXIT_POLICIES};
use crate::rules::*;
use serde_json::{json, Value};
use std::collections::HashMap;

pub const LATENCIES_MS: [u64; 5] = [100, 300, 500, 1000, 2000];
pub const THRESHOLDS_PP: [f64; 3] = [0.03, 0.05, 0.07];

#[derive(Debug, Clone)]
pub struct Row {
    pub game: String, pub thr_pp: f64, pub latency_ms: u64, pub policy: &'static str, pub signal_t: f64, pub decision: String, pub bid_c: Option<i64>, pub count: i64,
    pub first_fill_s: Option<f64>, pub filled: i64, pub exit_filled: i64, pub cancel: Option<&'static str>, pub pnl_c: Option<f64>, pub kalshi_caught_up_before_order: bool,
}

pub fn time_of(e: &Value) -> f64 { e["recv"].as_f64().or(e["rt"].as_f64()).unwrap_or(0.0) }

fn split_ticker(t: &str) -> Option<(&str, &str)> { t.rsplit_once('-') }

struct Order { pos: Pos, eff: f64, ticker: String, ycut: i64, dog: Side, signal_t: f64, first_fill: Option<f64>, cancel_at: Option<f64>, ack_at: Option<f64>, cancel: Option<&'static str>,
               exits: Vec<(f64, i64, i64, i64)>, /* (eff_t, price_c, qty_open, qty) */ lead_at_post: i64, posted: f64 }

#[derive(Default, Clone)]
struct GameSt { home: String, away: String, pre: Option<f64>, hist: Vec<(f64, f64)>, espn: Option<(f64, i64, i64, i64, f64, String)>, last_pin_rt: f64, state: String }

pub fn simulate(events: &[Value], thr: f64, latency_ms: u64, policy_idx: usize, params: &Params) -> Vec<Row> {
    let lat = latency_ms as f64 / 1000.0;
    let policy = &EXIT_POLICIES[policy_idx];
    let mut order: Vec<&Value> = events.iter().collect();
    order.sort_by(|a, b| time_of(a).partial_cmp(&time_of(b)).unwrap());          // stable: ties keep recorded order
    let mut games: HashMap<String, GameSt> = HashMap::new();
    let mut tops: HashMap<String, (i64, i64)> = HashMap::new();
    let mut pending: Vec<(f64, String, f64)> = vec![];                          // (due_t, key, signal_t)
    let mut orders: HashMap<String, Order> = HashMap::new();
    let mut done: HashMap<String, bool> = HashMap::new();
    let mut rows: Vec<Row> = vec![];

    macro_rules! decide { ($t:expr, $key:expr, $sig:expr) => {{
        let (t, key, sig): (f64, String, f64) = ($t, $key, $sig);
        let g = games.get(&key).cloned().unwrap_or_default();
        let mut row = Row { game: key.clone(), thr_pp: thr, latency_ms, policy: policy.name, signal_t: sig, decision: String::new(), bid_c: None, count: 0, first_fill_s: None, filled: 0, exit_filled: 0,
                            cancel: None, pnl_c: None, kalshi_caught_up_before_order: false };
        match (g.pre.and_then(underdog), g.espn.clone()) {
            (Some(dog), Some((et, hs, as_, per, clk, _st))) => {
                let opp_code = if dog == Side::Home { &g.away } else { &g.home };
                let ticker = format!("{}-{}", key, opp_code);
                let opp = tops.get(&ticker).map(|(b, a)| Opp { yes_bid_c: *b, yes_ask_c: *a });
                let fair = g.hist.last().map(|(_, p)| if dog == Side::Home { *p } else { 1.0 - *p });
                let inp = Inputs { period: per, remaining_s: clk, pre_p_home: g.pre, hs, as_, shock_side: Some(dog), shock_delta: Some(thr), espn_age_s: Some(t - et), pin_score_lead: None,
                                   fair_underdog: fair, pin_age_s: Some(t - g.last_pin_rt), opp };
                let ev = evaluate(&inp, params);
                row.decision = ev.reason.clone();
                row.kalshi_caught_up_before_order = ev.reason == "ALREADY_ADJUSTED";
                if ev.ok {
                    let bid = ev.bid_c.unwrap();
                    row.bid_c = Some(bid); row.count = ev.count;
                    orders.insert(key.clone(), Order { pos: { let mut p = Pos::new(ev.count, bid, (params.usd * 100.0) as i64); p.step(Ev::EntrySent, policy, ev.fair_no.unwrap()); p.step(Ev::Accepted, policy, ev.fair_no.unwrap()); p },
                        eff: t, ticker, ycut: order_yes_price_c(bid), dog, signal_t: sig, first_fill: None, cancel_at: None, ack_at: None, cancel: None, exits: vec![],
                        lead_at_post: lead(dog, hs, as_), posted: t });
                    row.decision = "ORDER".into();
                }
            }
            _ => row.decision = "NO_STATE".into(),
        }
        rows.push(row);
    }}; }

    for e in order {
        let t = time_of(e);
        // decisions whose latency has elapsed run against the state as it was at their due time (state only changes at events)
        let mut due: Vec<(f64, String, f64)> = pending.iter().filter(|p| p.0 <= t).cloned().collect();
        pending.retain(|p| p.0 > t);
        due.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap());
        for (dt, key, sig) in due { decide!(dt, key, sig); }
        // cancel acknowledgments / exit postings that matured
        for o in orders.values_mut() {
            if let Some(a) = o.ack_at { if a <= t && o.pos.cancel_pending { let fair = 0.5; o.pos.step(Ev::CancelAck, policy, fair); } }
        }
        match e["src"].as_str().unwrap_or("") {
            "pre" => { let g = games.entry(e["key"].as_str().unwrap_or("").into()).or_default(); g.home = e["home"].as_str().unwrap_or("").into(); g.away = e["away"].as_str().unwrap_or("").into(); g.pre = e["p_home"].as_f64(); }
            "espn" => {
                let key = e["key"].as_str().unwrap_or("").to_string();
                let g = games.entry(key.clone()).or_default();
                if let Some(h) = e["home"].as_str() { g.home = h.into(); } if let Some(a) = e["away"].as_str() { g.away = a.into(); }
                g.espn = Some((t, e["hs"].as_i64().unwrap_or(0), e["as"].as_i64().unwrap_or(0), e["period"].as_i64().unwrap_or(0), e["clk"].as_f64().unwrap_or(0.0), e["state"].as_str().unwrap_or("in").into()));
                g.state = e["state"].as_str().unwrap_or("in").into();
                if g.state == "post" {
                    if let (Some(o), Some(dog)) = (orders.get_mut(&key), g.pre.and_then(underdog)) {
                        let (hs, as_) = (e["hs"].as_i64().unwrap_or(0), e["as"].as_i64().unwrap_or(0));
                        o.pos.step(Ev::Settle { underdog_won: if dog == Side::Home { hs > as_ } else { as_ > hs } }, policy, 0.5);
                    }
                }
            }
            "pin" => {
                let key = e["key"].as_str().unwrap_or("").to_string();
                let p = e["p_home"].as_f64().unwrap_or(0.5);
                let g = games.entry(key.clone()).or_default();
                let pos = g.hist.iter().rposition(|x| x.0 <= t).map_or(0, |i| i + 1);
                g.hist.insert(pos, (t, p)); g.last_pin_rt = g.last_pin_rt.max(t);
                while g.hist.first().map_or(false, |x| t - x.0 > 180.0) { g.hist.remove(0); }
                if let Some(dog) = g.pre.and_then(underdog) {
                    if !done.contains_key(&key) && !orders.contains_key(&key) && !pending.iter().any(|p| p.1 == key) && shock(&g.hist, dog, thr).is_some() {
                        done.insert(key.clone(), true);                      // one candidate per game per run, as the live engine
                        pending.push((t + lat, key, t));
                    }
                }
            }
            "kbook" => { if let (Some(tk), Some(b), Some(a)) = (e["ticker"].as_str(), e["bid_c"].as_i64(), e["ask_c"].as_i64()) { tops.insert(tk.to_string(), (b, a)); } }
            "ktrade" => {
                let (Some(tk), Some(yp), Some(n)) = (e["ticker"].as_str(), e["yes_e4"].as_i64().map(|x| x / 100), e["count_h"].as_i64()) else { continue };
                let taker = e["taker"].as_str().unwrap_or("");
                let mut posts: Vec<(String, i64, i64)> = vec![];
                for (key, o) in orders.iter_mut() {
                    if o.ticker != tk { continue; }
                    // entry: a taker BUYING YES at >= our YES-ask equivalent hits the resting NO bid, only while the order is alive (cancel ack not yet matured)
                    let alive = o.pos.entry_open && t >= o.eff && o.ack_at.map_or(true, |a| t < a);
                    if alive && taker == "yes" && yp >= o.ycut {
                        let q = (n / 100).min(o.pos.target_qty - o.pos.filled);
                        if q > 0 {
                            if o.first_fill.is_none() { o.first_fill = Some(t); }
                            for a in o.pos.step(Ev::Fill(q), policy, games.get(key).and_then(|g| g.hist.last()).map_or(0.5, |(_, p)| if o.dog == Side::Home { *p } else { 1.0 - *p })) {
                                if let Act::PostExit { qty, price_c } = a { posts.push((key.clone(), price_c, qty)); }
                            }
                        }
                    }
                    // exits: a taker SELLING YES (buying NO) at <= our exit YES price hits the resting exit bid, once the exit order is effective
                    if taker == "no" {
                        for x in o.exits.iter_mut() {
                            if x.0 <= t && x.2 > 0 && yp <= order_yes_price_c(x.1) {
                                let q = (n / 100).min(x.2);
                                if q > 0 { x.2 -= q; o.pos.step(Ev::ExitFill(q), policy, 0.5); }
                            }
                        }
                    }
                }
                for (key, price, qty) in posts { if let Some(o) = orders.get_mut(&key) { o.exits.push((t + lat, price, qty, qty)); o.pos.step(Ev::ExitAccepted(qty), policy, 0.5); } }
            }
            _ => {}
        }
        // live-order management on every event of that game: cancel reasons, with injected cancel latency
        let keys: Vec<String> = orders.keys().cloned().collect();
        for key in keys {
            let g = games.get(&key).cloned().unwrap_or_default();
            let o = orders.get_mut(&key).unwrap();
            if !o.pos.entry_open || o.pos.cancel_pending { continue; }
            if let Some((_, hs, as_, per, clk, _)) = g.espn.clone() {
                let opp_code = if o.dog == Side::Home { &g.away } else { &g.home };
                let opp = tops.get(&format!("{}-{}", key, opp_code)).map(|(b, a)| Opp { yes_bid_c: *b, yes_ask_c: *a });
                let m = ManageInputs { now: t, posted_ts: o.posted, game_state: g.state.clone(), period: per, remaining_s: clk, lead_now: lead(o.dog, hs, as_), lead_at_post: o.lead_at_post,
                    confirmed_ts: if lead(o.dog, hs, as_) == 2 { Some(t) } else { None }, fair_underdog: g.hist.last().map(|(_, p)| if o.dog == Side::Home { *p } else { 1.0 - *p }),
                    pin_age_s: Some(t - g.last_pin_rt), kalshi_age_s: Some(0.0), opp };
                if let Some(r) = cancel_reason(&m) { o.cancel = Some(r); o.cancel_at = Some(t); o.ack_at = Some(t + lat); o.pos.step(Ev::CancelRequested, policy, 0.5); }
            }
        }
    }
    // finalize rows with order outcomes
    for r in rows.iter_mut() {
        if let Some(o) = orders.get(&r.game) {
            r.first_fill_s = o.first_fill.map(|f| f - o.signal_t); r.filled = o.pos.filled; r.exit_filled = o.pos.exit_filled; r.cancel = o.cancel;
            r.pnl_c = if o.pos.filled > 0 { o.pos.pnl_c.or(Some(0.0)) } else { None };
            if o.pos.stage != Stage::Settled && o.pos.filled > 0 { r.pnl_c = None; }          // unsettled inventory: no P&L is invented
        }
    }
    rows
}

pub fn run_all(events: &[Value], params: &Params) -> Vec<Row> {
    let mut out = vec![];
    for thr in THRESHOLDS_PP { for l in LATENCIES_MS { for pi in 0..EXIT_POLICIES.len() { out.extend(simulate(events, thr, l, pi, params)); } } }
    out
}

pub fn to_json(r: &Row) -> Value {
    json!({"game": r.game, "threshold_pp": r.thr_pp * 100.0, "latency_ms": r.latency_ms, "exit_policy": r.policy, "signal_t": r.signal_t, "decision": r.decision, "bid_c": r.bid_c, "count": r.count,
        "first_fill_after_signal_s": r.first_fill_s, "filled": r.filled, "exit_filled": r.exit_filled, "cancel": r.cancel, "net_pnl_c": r.pnl_c, "kalshi_caught_up_before_order": r.kalshi_caught_up_before_order,
        "fills": "SHADOW (recorded prints, queue ignored)"})
}

#[cfg(test)]
mod tests {
    use super::*;
    const K: &str = "KXNHLGAME-26NOV11TBBUF";
    fn ev() -> Vec<Value> {
        // BUF (home) pregame 62% => TB (away) is the underdog and leads 1-0 on a fresh ESPN poll; Pinnacle reprices TB 60% -> 80% at t=100.0;
        // Kalshi's opponent (BUF) market is stale at YES 21/24 until t=100.8, when it catches up to 12/15
        let mut v = vec![
            json!({"src": "pre", "key": K, "home": "BUF", "away": "TB", "p_home": 0.62, "recv": 1.0}),
            json!({"src": "kbook", "ticker": format!("{K}-BUF"), "bid_c": 21, "ask_c": 24, "bq": 900, "aq": 900, "recv": 2.0}),
            json!({"src": "espn", "key": K, "home": "BUF", "away": "TB", "state": "in", "hs": 0, "as": 1, "period": 2, "clk": 400.0, "recv": 95.0}),
            json!({"src": "espn", "key": K, "home": "BUF", "away": "TB", "state": "in", "hs": 0, "as": 1, "period": 2, "clk": 396.0, "recv": 99.0}),
        ];
        for t in [80.0, 90.0, 99.5] { v.push(json!({"src": "pin", "key": K, "p_home": 0.40, "rt": t})); }
        v.push(json!({"src": "pin", "key": K, "p_home": 0.20, "rt": 100.0}));                                      // the Pinnacle shock: TB 60 -> 80
        v.push(json!({"src": "ktrade", "ticker": format!("{K}-BUF"), "yes_e4": 2400, "taker": "yes", "count_h": 5000, "recv": 100.6}));   // a taker lifts the stale YES ask (24c)
        v.push(json!({"src": "kbook", "ticker": format!("{K}-BUF"), "bid_c": 12, "ask_c": 15, "bq": 900, "aq": 900, "recv": 100.8}));       // Kalshi catches up
        v.push(json!({"src": "ktrade", "ticker": format!("{K}-BUF"), "yes_e4": 2000, "taker": "no", "count_h": 5000, "recv": 105.0}));      // later a NO taker would hit a resting exit bid
        v.push(json!({"src": "espn", "key": K, "home": "BUF", "away": "TB", "state": "post", "hs": 1, "as": 3, "period": 3, "clk": 0.0, "recv": 3000.0}));
        v
    }
    fn p() -> Params { Params::default() }
    fn one(l: u64, pol: usize) -> Row { simulate(&ev(), 0.05, l, pol, &p()).into_iter().next().expect("a candidate") }

    #[test] fn replay_is_deterministic() {
        let a: Vec<Value> = run_all(&ev(), &p()).iter().map(to_json).collect(); let b: Vec<Value> = run_all(&ev(), &p()).iter().map(to_json).collect();
        assert_eq!(a, b); assert!(!a.is_empty());
    }
    #[test] fn fast_latency_posts_into_the_stale_book_and_slow_latency_finds_kalshi_caught_up() {
        for l in [100, 300, 500] { let r = one(l, 1); assert_eq!(r.decision, "ORDER", "latency {l}"); assert_eq!(r.bid_c, Some(76)); assert!(r.filled > 0, "latency {l} should fill on the 100.6 print"); }
        for l in [1000, 2000] { let r = one(l, 1); assert_eq!(r.decision, "ALREADY_ADJUSTED", "latency {l}"); assert!(r.kalshi_caught_up_before_order); assert_eq!(r.filled, 0); }
    }
    #[test] fn fills_are_shadow_prints_and_exits_need_their_own_print() {
        let r = one(100, 1);                                                // GAIN_2C: entry 76 -> exit NO 78 -> exit bid at YES 22; the 105.0 NO taker at YES 20 hits it
        assert_eq!(r.exit_filled, r.filled); assert!(r.pnl_c.unwrap() > 0.0 && r.pnl_c.unwrap() < 2.1 * r.filled as f64);
        let no_exit_print: Vec<Value> = ev().into_iter().filter(|e| e["src"] != "ktrade" || e["taker"] != "no").collect();
        let q = simulate(&no_exit_print, 0.05, 100, 1, &p()).remove(0);
        assert_eq!(q.exit_filled, 0);                                       // no print, no exit: the inventory is carried to settlement
        assert!(q.pnl_c.unwrap() > 100.0);                                  // TB (underdog) won 3-1: NO of BUF pays 100c, scored at settlement, not assumed
    }
    #[test] fn a_losing_underdog_is_a_real_loss_when_the_exit_never_fills() {
        let mut e: Vec<Value> = ev().into_iter().filter(|x| x["src"] != "ktrade" || x["taker"] != "no").collect();
        let last = e.len() - 1; e[last] = json!({"src": "espn", "key": K, "home": "BUF", "away": "TB", "state": "post", "hs": 3, "as": 2, "period": 3, "clk": 0.0, "recv": 3000.0});
        let r = simulate(&e, 0.05, 100, 1, &p()).remove(0); assert!(r.pnl_c.unwrap() < -500.0);
    }
    #[test] fn the_threshold_cohorts_are_separate() {
        assert!(!simulate(&ev(), 0.03, 100, 1, &p()).is_empty() && !simulate(&ev(), 0.07, 100, 1, &p()).is_empty());         // a 20pp shock exceeds every cohort
        let small: Vec<Value> = ev().into_iter().map(|mut e| { if e["src"] == "pin" && e["rt"] == json!(100.0) { e["p_home"] = json!(0.36); } e }).collect();   // a 4pp shock
        assert!(!simulate(&small, 0.03, 100, 1, &p()).is_empty()); assert!(simulate(&small, 0.05, 100, 1, &p()).is_empty());
    }
    #[test] fn nothing_is_decided_before_the_signal_plus_latency() {
        // the decision must not see the 100.8 catch-up when latency is 300 ms (due 100.3) but must see it at 1000 ms (due 101.0): causality
        assert_eq!(one(300, 1).decision, "ORDER"); assert_eq!(one(1000, 1).decision, "ALREADY_ADJUSTED");
    }
}
