//! Anti-thrash dwell sweep for FIRST79 V2 (entry 0/25/50/100/250 ms, hedge 0/10/25/50/100 ms).
//!
//! The REAL reducer (`Engine`) is driven by synthetic A/B books whose event cadence (inter-arrival
//! times) and price steps are bootstrapped from the preserved 2026-10-04 WS tape (71k top-of-book
//! changes), with scenario drift (hold / rise / fall / crash) so stops, B follow and B75 occur. Every
//! dwell setting sees IDENTICAL paths (common random numbers). A deterministic venue simulator adds a
//! configurable submit/cancel round trip. Two fill models bound reality:
//!   L = lower bound: a resting bid fills only when the best ask trades down to it;
//!   M = middle: it also fills when the best bid falls below it (the level was consumed).
//! The tape has no sizes or prints, so QUEUE LOSS is counted structurally (every replace forfeits
//! time priority) and adverse selection is the book mid 60 s after a fill. This is
//! SIMULATED_FROM_TAPE_STATISTICS evidence: mechanical quantities (writes, replaces, completion
//! time under a latency) are reliable; fill probability and adverse selection are model-bound.
//! Run: `cargo test --release -p momento-nba-001 dwell_sweep -- --ignored --nocapture`

use std::cmp::Reverse;
use std::collections::{BTreeMap, BinaryHeap};
use std::io::Read;
use std::time::Instant;

use momento_strategy_nba::live_v1::{
    Action, Engine, Input, Mapping, Policy, Quote, Sport, SportsState, hedge_need,
};
use momento_strategy_nba::{
    BookSide, Fill, Liquidity, OrderEvent, OrderRole, OrderSpec, TimeInForce,
};

use crate::v1::testkit;

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
    fn unit(&mut self) -> f64 {
        (self.next() >> 11) as f64 / (1u64 << 53) as f64
    }
}

/// (dt_ms, d_bid, d_ask) of consecutive in-game top-of-book changes of one side of one game.
fn empirical() -> Vec<(i64, i32, i32)> {
    let gz = include_bytes!("testdata/incident_2026-10-04_gswlac_utaden_ws_tape.csv.gz");
    let mut s = String::new();
    flate2::read::GzDecoder::new(&gz[..])
        .read_to_string(&mut s)
        .unwrap();
    let mut last: BTreeMap<(String, String), (i64, i32, i32)> = BTreeMap::new();
    let mut out = Vec::new();
    for l in s.lines().filter(|l| !l.is_empty()) {
        let f: Vec<&str> = l.split(',').collect();
        if f[5] != "in" {
            continue;
        }
        let t: i64 = f[0].parse().unwrap();
        let bid = (f[3].parse::<i64>().unwrap() + 50) as i32 / 100;
        let ask = (f[4].parse::<i64>().unwrap() + 50) as i32 / 100;
        let k = (f[1].to_string(), f[2].to_string());
        if let Some(&(pt, pb, pa)) = last.get(&k) {
            let dt = (t - pt).clamp(1, 10_000);
            if (bid - pb).abs() <= 6 && (ask - pa).abs() <= 6 {
                out.push((dt, bid - pb, ask - pa));
            }
        }
        last.insert(k, (t, bid, ask));
    }
    out
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Scenario {
    Hold,
    Rise,
    Fall,
    Crash,
}

/// A's book over time; B is the exact complement.
struct Path {
    ev: Vec<(i64, i32, i32)>,
}

fn make_path(emp: &[(i64, i32, i32)], seed: u64, sc: Scenario, horizon_ms: i64) -> Path {
    let mut r = Rng(seed | 1);
    let (mut bid, mut ask) = (78i32, 80i32);
    let mut t = 0i64;
    let mut acc = 0.0f64;
    let mut ev = vec![(0, bid, ask)];
    while t < horizon_ms {
        let (dt, db, da) = emp[r.below(emp.len() as u64) as usize];
        t += dt;
        bid += db;
        ask += da;
        let rate = match sc {
            Scenario::Hold => 0.02 * f64::from(78 - bid),
            Scenario::Rise => 0.05,
            Scenario::Fall => -0.05,
            Scenario::Crash => {
                if bid > 40 {
                    -0.2
                } else {
                    0.0
                }
            }
        };
        acc += rate * (r.unit() + 0.5);
        while acc.abs() >= 1.0 {
            let s = if acc > 0.0 { 1 } else { -1 };
            bid += s;
            ask += s;
            acc -= f64::from(s);
        }
        bid = bid.clamp(2, 96);
        ask = ask.clamp(bid + 1, 98);
        ev.push((t, bid, ask));
    }
    Path { ev }
}

fn a_mid_at(p: &Path, t: i64) -> f64 {
    let i = p.ev.partition_point(|e| e.0 <= t).saturating_sub(1);
    f64::from(p.ev[i].1 + p.ev[i].2) / 2.0
}

#[derive(Default, Clone)]
struct Ep {
    signalled: bool,
    entry_filled: bool,
    ttf_ms: Option<i64>,
    entry_writes: u32,
    entry_replaces: u32,
    hedge_writes: u32,
    hedge_replaces: u32,
    other_writes: u32,
    stop: bool,
    stop_complete_ms: Option<i64>,
    unhedged_contract_s: f64,
    adverse_a: Vec<f64>,
    adverse_b: Vec<f64>,
    peak_1s_writes: u32,
    cpu_us: Vec<f32>,
}

struct VOrder {
    side: usize,
    price: u16,
    count: u32,
    filled: u32,
    resting: bool,
    rest_ms: i64,
    ioc_sell: bool,
}

#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Del {
    Ack(String),
    Cancel(String),
}

#[derive(Clone, Copy)]
struct Cfg {
    entry_ms: i64,
    hedge_ms: i64,
    lat_ms: i64,
    middle: bool,
}

fn run_episode(path: &Path, cfg: Cfg, ep_seed: u64) -> Ep {
    let id = "E";
    let t0 = 1_791_000_000_000i64;
    let mut pol: Policy = testkit::policy();
    pol.entry_reprice_ms = cfg.entry_ms.max(1);
    pol.hedge_reprice_ms = cfg.hedge_ms.max(1);
    let mut e = Engine::new(pol, 0).unwrap();
    let mut m = Ep::default();
    let cpu = |e: &mut Engine, at: i64, i: Input, m: &mut Ep| -> Vec<Action> {
        let s = Instant::now();
        let r = e.apply(at, i).unwrap_or_default();
        m.cpu_us.push(s.elapsed().as_secs_f32() * 1e6);
        r
    };
    let _ = ep_seed;
    let tk = testkit::tickers(id);
    let now = t0;
    let a = cpu(
        &mut e,
        now,
        Input::Account {
            clean: true,
            cash_centicents: 1_000_000_000,
            equity_cents: 200_000,
            snapshot_id: "s".into(),
            observed_ms: now,
        },
        &mut m,
    );
    drop(a);
    let reg = Mapping {
        event_id: id.into(),
        sport: Sport::NBA,
        tickers: tk.clone(),
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: None,
        both_p5: false,
        complement_evidence: "fixture".into(),
    };
    let _ = cpu(&mut e, now, Input::Register { mapping: reg }, &mut m);
    let sp = |st: &str, t: i64| Input::Sports {
        state: SportsState {
            event_id: id.into(),
            status: st.into(),
            period: if st == "pre" { 0 } else { 3 },
            clock_seconds: if st == "pre" { 0 } else { 600 },
            scores: [0, 0],
            received_ms: t,
            provider_ms: None,
        },
    };
    let q = |side: usize, bid: i32, ask: i32, t: i64| Input::Quote {
        event_id: id.into(),
        quote: Quote {
            side,
            bid: bid as u16,
            ask: ask as u16,
            receive_ms: t,
            exchange_ms: Some(t),
        },
    };
    let _ = cpu(&mut e, now, sp("pre", now), &mut m);
    let _ = cpu(&mut e, now, q(0, 50, 52, now), &mut m);
    let _ = cpu(&mut e, now, q(1, 48, 50, now), &mut m);
    let _ = cpu(&mut e, now, sp("pre", now), &mut m);
    // ----------------------------------------------------------------------------- the venue
    let mut orders: BTreeMap<String, VOrder> = BTreeMap::new();
    let mut heap: BinaryHeap<Reverse<(i64, u64, Del)>> = BinaryHeap::new();
    let mut seq = 0u64;
    let mut fid = 0u64;
    let mut writes: Vec<i64> = Vec::new();
    let mut book = (path.ev[0].1, path.ev[0].2);
    let mut idx = 0usize;
    let mut stop_t: Option<i64> = None;
    let mut last_t = t0 + 1;
    let mut a_fills: Vec<(i64, u16)> = Vec::new();
    let mut b_fills: Vec<(i64, u16)> = Vec::new();
    let mut first_submit: Option<i64> = None;
    let end_t = t0 + 1 + path.ev.last().unwrap().0;
    let mut pending: Vec<(i64, Input)> = Vec::new();
    let mut guard = 0u64;
    // handle actions emitted at `at`
    macro_rules! handle {
        ($at:expr, $acts:expr) => {{
            for act in $acts {
                match act {
                    Action::Submit { order, .. } => {
                        let side = if order.ticker == tk[0] { 0 } else { 1 };
                        let o: &OrderSpec = &order;
                        writes.push($at);
                        match o.role {
                            OrderRole::Entry => {
                                m.entry_writes += 1;
                                m.signalled = true;
                                first_submit.get_or_insert($at);
                            }
                            OrderRole::Hedge => m.hedge_writes += 1,
                            OrderRole::Emergency => m.other_writes += 1,
                        }
                        let ioc = o.tif == TimeInForce::ImmediateOrCancel;
                        orders.insert(
                            o.client_order_id.clone(),
                            VOrder {
                                side,
                                price: o.price_cents,
                                count: o.count,
                                filled: 0,
                                resting: false,
                                rest_ms: i64::MAX,
                                ioc_sell: ioc && o.side == BookSide::Ask,
                            },
                        );
                        pending.push((
                            $at,
                            Input::Order {
                                event_id: id.into(),
                                client_order_id: o.client_order_id.clone(),
                                evidence: OrderEvent::Sending,
                            },
                        ));
                        seq += 1;
                        heap.push(Reverse((
                            $at + cfg.lat_ms,
                            seq,
                            Del::Ack(o.client_order_id.clone()),
                        )));
                    }
                    Action::Cancel {
                        client_order_id, ..
                    } => {
                        // the pipeline's rule: Staged -> local refusal (no venue write); Resting ->
                        // CancelSent + venue cancel; anything else is left to reconciliation
                        let found = e
                            .games
                            .get(id)
                            .and_then(|g| g.trade.as_ref())
                            .and_then(|t| t.book.order(&client_order_id))
                            .map(|r| (r.status.clone(), r.spec.role));
                        match found {
                            Some((momento_strategy_nba::OrderStatus::Staged, _)) => {
                                pending.push((
                                    $at,
                                    Input::Order {
                                        event_id: id.into(),
                                        client_order_id: client_order_id.clone(),
                                        evidence: OrderEvent::LocalRefusal {
                                            reason: "CANCELLED_BEFORE_SEND".into(),
                                        },
                                    },
                                ));
                            }
                            Some((momento_strategy_nba::OrderStatus::Resting, role)) => {
                                writes.push($at);
                                match role {
                                    OrderRole::Entry => {
                                        m.entry_writes += 1;
                                        m.entry_replaces += 1;
                                    }
                                    OrderRole::Hedge => {
                                        m.hedge_writes += 1;
                                        m.hedge_replaces += 1;
                                    }
                                    OrderRole::Emergency => m.other_writes += 1,
                                }
                                pending.push((
                                    $at,
                                    Input::Order {
                                        event_id: id.into(),
                                        client_order_id: client_order_id.clone(),
                                        evidence: OrderEvent::CancelSent,
                                    },
                                ));
                                seq += 1;
                                heap.push(Reverse((
                                    $at + cfg.lat_ms,
                                    seq,
                                    Del::Cancel(client_order_id),
                                )));
                            }
                            _ => {}
                        }
                    }
                    _ => {}
                }
            }
        }};
    }
    // feed everything queued (Sending/CancelSent evidence) and any cascades
    macro_rules! drain {
        () => {{
            while let Some((at, inp)) = pending.pop() {
                guard += 1;
                assert!(
                    guard < 3_000_000,
                    "runaway: orders={} writes={} t={}",
                    orders.len(),
                    writes.len(),
                    at - t0
                );
                let acts = cpu(&mut e, at.max(last_t), inp, &mut m);
                last_t = last_t.max(at);
                handle!(at, acts);
            }
        }};
    }
    let mut ev_i = 0usize;
    loop {
        let next_path = path.ev.get(idx).map(|x| t0 + 1 + x.0);
        let next_del = heap.peek().map(|Reverse((t, _, _))| *t);
        let (is_path, t) = match (next_path, next_del) {
            (None, None) => break,
            (Some(p), None) => (true, p),
            (None, Some(d)) => (false, d),
            (Some(p), Some(d)) => {
                if d <= p {
                    (false, d)
                } else {
                    (true, p)
                }
            }
        };
        if t > end_t + 60_000 {
            break;
        }
        // contract-seconds unhedged while a stop is active
        if let Some(tr) = e.games.get(id).and_then(|g| g.trade.as_ref()) {
            if tr.hedge_trigger_ms.is_some() && t > last_t {
                let x = tr.book.exposure();
                let need = hedge_need(tr, &x).max(0);
                m.unhedged_contract_s += need as f64 * (t - last_t) as f64 / 1000.0;
            }
        }
        if is_path {
            let (_, bid, ask) = path.ev[idx];
            idx += 1;
            book = (bid, ask);
            let at = t.max(last_t);
            last_t = at;
            let mut acts = cpu(&mut e, at, sp("in", at), &mut m);
            acts.extend(cpu(&mut e, at, q(1, 100 - ask, 100 - bid, at), &mut m));
            acts.extend(cpu(&mut e, at, q(0, bid, ask, at), &mut m));
            handle!(at, acts);
            drain!();
            // fills of resting bids against the new books
            let ids: Vec<String> = orders
                .iter()
                .filter(|(_, o)| o.resting && o.filled < o.count && o.rest_ms <= at)
                .map(|(c, _)| c.clone())
                .collect();
            for cid in ids {
                let o = orders.get_mut(&cid).unwrap();
                let (sb, sa) = if o.side == 0 {
                    book
                } else {
                    (100 - book.1, 100 - book.0)
                };
                let hit = if o.ioc_sell {
                    false
                } else if cfg.middle {
                    i32::from(o.price) >= sa || i32::from(o.price) > sb
                } else {
                    i32::from(o.price) >= sa
                };
                if hit {
                    let n = o.count - o.filled;
                    o.filled += n;
                    fid += 1;
                    let price = o.price;
                    let side = o.side;
                    let fee = momento_strategy_nba::live_v1::Policy::clone(&e.policy)
                        .fee_model
                        .order_fee_centicents(Liquidity::Maker, n, price)
                        .unwrap_or(0);
                    let is_entry = e
                        .games
                        .get(id)
                        .and_then(|g| g.trade.as_ref())
                        .and_then(|t| t.book.order(&cid))
                        .is_some_and(|r| r.spec.role == OrderRole::Entry);
                    if is_entry {
                        m.entry_filled = true;
                        if m.ttf_ms.is_none() {
                            m.ttf_ms = Some(at - first_submit.unwrap_or(at));
                        }
                        a_fills.push((at, price));
                    } else {
                        b_fills.push((at, price));
                    }
                    let _ = side;
                    pending.push((
                        at,
                        Input::Order {
                            event_id: id.into(),
                            client_order_id: cid.clone(),
                            evidence: OrderEvent::Fill(Fill {
                                fill_id: format!("f{fid}"),
                                count: n,
                                yes_price_centicents: u32::from(price) * 100,
                                is_taker: Some(false),
                                fee_centicents: Some(fee),
                                ts: at,
                            }),
                        },
                    ));
                    drain!();
                }
            }
        } else {
            let Reverse((dt, _, d)) = heap.pop().unwrap();
            let at = dt.max(last_t);
            last_t = at;
            match d {
                Del::Ack(cid) => {
                    let o = orders.get_mut(&cid).unwrap();
                    let ioc = o.ioc_sell;
                    let (n, price, side) = (o.count, o.price, o.side);
                    if ioc {
                        // an A exit: fills if A's bid is at or above the limit
                        let a_bid = i32::from(book.0);
                        let fill_n = if a_bid >= i32::from(price) { n } else { 0 };
                        o.filled = fill_n;
                        let mut evs = Vec::new();
                        if fill_n > 0 {
                            fid += 1;
                            evs.push(OrderEvent::Fill(Fill {
                                fill_id: format!("f{fid}"),
                                count: fill_n,
                                yes_price_centicents: u32::from(price) * 100,
                                is_taker: Some(true),
                                fee_centicents: Some(0),
                                ts: at,
                            }));
                        }
                        evs.push(OrderEvent::Acked {
                            venue_order_id: format!("v{cid}"),
                            fill_count: fill_n,
                            remaining_count: 0,
                        });
                        for ev in evs {
                            let acts = cpu(
                                &mut e,
                                at,
                                Input::Order {
                                    event_id: id.into(),
                                    client_order_id: cid.clone(),
                                    evidence: ev,
                                },
                                &mut m,
                            );
                            handle!(at, acts);
                        }
                    } else {
                        o.resting = true;
                        o.rest_ms = at;
                        let _ = side;
                        let acts = cpu(
                            &mut e,
                            at,
                            Input::Order {
                                event_id: id.into(),
                                client_order_id: cid.clone(),
                                evidence: OrderEvent::Acked {
                                    venue_order_id: format!("v{cid}"),
                                    fill_count: 0,
                                    remaining_count: n,
                                },
                            },
                            &mut m,
                        );
                        handle!(at, acts);
                    }
                    drain!();
                }
                Del::Cancel(cid) => {
                    let o = orders.get_mut(&cid).unwrap();
                    let ev = if o.filled >= o.count || !o.resting {
                        OrderEvent::CancelNotFound
                    } else {
                        o.resting = false;
                        OrderEvent::CancelAcked {
                            reduced_by: o.count - o.filled,
                        }
                    };
                    let acts = cpu(
                        &mut e,
                        at,
                        Input::Order {
                            event_id: id.into(),
                            client_order_id: cid,
                            evidence: ev,
                        },
                        &mut m,
                    );
                    handle!(at, acts);
                    drain!();
                }
            }
        }
        // stop bookkeeping
        if let Some(tr) = e.games.get(id).and_then(|g| g.trade.as_ref()) {
            if let Some(tms) = tr.hedge_trigger_ms {
                m.stop = true;
                stop_t.get_or_insert(tms);
                if m.stop_complete_ms.is_none() {
                    let x = tr.book.exposure();
                    if hedge_need(tr, &x) == 0
                        && tr
                            .book
                            .orders
                            .iter()
                            .all(|o| o.is_settled() || o.spec.role != OrderRole::Hedge)
                    {
                        m.stop_complete_ms = Some(last_t - tms);
                    }
                }
            }
        }
        ev_i += 1;
    }
    let _ = ev_i;
    // adverse selection: A mid 60 s after each A fill vs price; B likewise (B mid = 100 - A mid)
    for (t, p) in &a_fills {
        m.adverse_a
            .push(a_mid_at(path, t - t0 - 1 + 60_000) - f64::from(*p));
    }
    for (t, p) in &b_fills {
        m.adverse_b
            .push((100.0 - a_mid_at(path, t - t0 - 1 + 60_000)) - f64::from(*p));
    }
    // peak writes in any 1 s
    writes.sort_unstable();
    let mut j = 0;
    for i in 0..writes.len() {
        while writes[i] - writes[j] >= 1000 {
            j += 1;
        }
        m.peak_1s_writes = m.peak_1s_writes.max((i - j + 1) as u32);
    }
    m
}

fn pct(v: &mut [f64], p: f64) -> f64 {
    if v.is_empty() {
        return f64::NAN;
    }
    v.sort_by(|a, b| a.partial_cmp(b).unwrap());
    v[((v.len() - 1) as f64 * p).round() as usize]
}

fn summarize(eps: &[Ep]) -> serde_json::Value {
    let n = eps.len() as f64;
    let sig = eps.iter().filter(|e| e.signalled).count() as f64;
    let filled = eps.iter().filter(|e| e.entry_filled).count() as f64;
    let mut ttf: Vec<f64> = eps
        .iter()
        .filter_map(|e| e.ttf_ms)
        .map(|x| x as f64)
        .collect();
    let stops: Vec<&Ep> = eps.iter().filter(|e| e.stop).collect();
    let done: Vec<f64> = stops
        .iter()
        .filter_map(|e| e.stop_complete_ms)
        .map(|x| x as f64)
        .collect();
    let mut done_s = done.clone();
    let within =
        |ms: f64| done.iter().filter(|x| **x <= ms).count() as f64 / (stops.len().max(1)) as f64;
    let mut cpu: Vec<f64> = eps
        .iter()
        .flat_map(|e| e.cpu_us.iter().map(|x| f64::from(*x)))
        .collect();
    let mut peak: Vec<f64> = eps.iter().map(|e| f64::from(e.peak_1s_writes)).collect();
    let mean = |it: Vec<f64>| {
        if it.is_empty() {
            f64::NAN
        } else {
            it.iter().sum::<f64>() / it.len() as f64
        }
    };
    serde_json::json!({
        "episodes": n,
        "entry_fill_rate": filled / sig.max(1.0),
        "entry_ttf_ms_p50": pct(&mut ttf, 0.5),
        "entry_ttf_ms_p90": pct(&mut ttf, 0.9),
        "entry_writes_mean": mean(eps.iter().map(|e| f64::from(e.entry_writes)).collect()),
        "entry_replaces_mean": mean(eps.iter().map(|e| f64::from(e.entry_replaces)).collect()),
        "hedge_writes_mean_per_stop": mean(stops.iter().map(|e| f64::from(e.hedge_writes)).collect()),
        "hedge_replaces_mean_per_stop": mean(stops.iter().map(|e| f64::from(e.hedge_replaces)).collect()),
        "stops": stops.len(),
        "stop_complete_rate": done.len() as f64 / (stops.len().max(1)) as f64,
        "stop_complete_ms_p50": pct(&mut done_s, 0.5),
        "stop_complete_ms_p90": pct(&mut done_s, 0.9),
        "stop_complete_within_1s": within(1000.0),
        "stop_complete_within_5s": within(5000.0),
        "stop_complete_within_30s": within(30000.0),
        "unhedged_contract_s_mean_per_stop": mean(stops.iter().map(|e| e.unhedged_contract_s).collect()),
        "adverse_a_cents_mean": mean(eps.iter().flat_map(|e| e.adverse_a.clone()).collect()),
        "adverse_b_cents_mean": mean(eps.iter().flat_map(|e| e.adverse_b.clone()).collect()),
        "peak_1s_writes_p50": pct(&mut peak.clone(), 0.5),
        "peak_1s_writes_p99": pct(&mut peak, 0.99),
        "cpu_us_p50": pct(&mut cpu, 0.5),
        "cpu_us_p99": pct(&mut cpu, 0.99),
    })
}

#[test]
#[ignore = "minutes in release: run explicitly (see the module doc)"]
fn dwell_sweep() {
    let n: usize = std::env::var("DWELL_N")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(300);
    let emp = empirical();
    println!("empirical steps: {}", emp.len());
    let scen = [
        Scenario::Hold,
        Scenario::Rise,
        Scenario::Fall,
        Scenario::Crash,
        Scenario::Crash,
    ];
    let paths: Vec<Path> = (0..n)
        .map(|i| {
            make_path(
                &emp,
                0xC0FFEE + i as u64 * 7919,
                scen[i % scen.len()],
                600_000,
            )
        })
        .collect();
    let mut configs: Vec<(String, Cfg)> = Vec::new();
    for lat in [25i64] {
        for middle in [false, true] {
            for entry in [0i64, 25, 50, 100, 250] {
                configs.push((
                    format!(
                        "entry={entry} hedge=50 lat={lat} model={}",
                        if middle { "M" } else { "L" }
                    ),
                    Cfg {
                        entry_ms: entry,
                        hedge_ms: 50,
                        lat_ms: lat,
                        middle,
                    },
                ));
            }
            for hedge in [0i64, 10, 25, 50, 100] {
                if hedge == 50 {
                    continue;
                }
                configs.push((
                    format!(
                        "entry=250 hedge={hedge} lat={lat} model={}",
                        if middle { "M" } else { "L" }
                    ),
                    Cfg {
                        entry_ms: 250,
                        hedge_ms: hedge,
                        lat_ms: lat,
                        middle,
                    },
                ));
            }
        }
    }
    // latency sensitivity for the hedge dwell
    for lat in [10i64, 60, 120] {
        for hedge in [0i64, 10, 25, 50, 100] {
            configs.push((
                format!("entry=250 hedge={hedge} lat={lat} model=M"),
                Cfg {
                    entry_ms: 250,
                    hedge_ms: hedge,
                    lat_ms: lat,
                    middle: true,
                },
            ));
        }
    }
    let results: Vec<(String, serde_json::Value)> = std::thread::scope(|s| {
        let hs: Vec<_> = configs
            .chunks(configs.len().div_ceil(10))
            .map(|chunk| {
                let paths = &paths;
                s.spawn(move || {
                    chunk
                        .iter()
                        .map(|(name, cfg)| {
                            let eps: Vec<Ep> = paths
                                .iter()
                                .enumerate()
                                .map(|(i, p)| run_episode(p, *cfg, i as u64))
                                .collect();
                            (name.clone(), summarize(&eps))
                        })
                        .collect::<Vec<_>>()
                })
            })
            .collect();
        hs.into_iter().flat_map(|h| h.join().unwrap()).collect()
    });
    let mut obj = serde_json::Map::new();
    for (k, v) in results {
        obj.insert(k, v);
    }
    let s = serde_json::to_string_pretty(&serde_json::Value::Object(obj)).unwrap();
    let out = std::env::var("DWELL_OUT").unwrap_or_else(|_| "/tmp/dwell_sweep.json".into());
    std::fs::write(&out, &s).unwrap();
    println!("{s}");
}
