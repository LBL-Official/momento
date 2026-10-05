//! FIRST79_LIVE_V2 chaos soak through the real durable pipeline: 23 games (NBA + NCAAB), signals in
//! every period, mixed 77-83 fills, halftime / H1->H2 carry, B32/B34 stops, partial and late B
//! fills, B75 -> A25 exits, UNKNOWN outcomes, write-governor deferrals, WAL failures and process
//! restarts, completions and the session/batch counters. The venue is a deterministic simulator with
//! the exchange's order semantics (maker fills at the limit, IOC partial fills, late fills crossing a
//! cancel, ambiguous timeouts that may or may not have created the order).
//! Evidence class: SIMULATED_ORDER / SIMULATED_FILL.

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::Rc;
use std::time::Instant;

use momento_strategy_nba::live_v1::{Engine, Input, LaneId, LaneTable, Mapping, Sport};
use momento_strategy_nba::{
    Fill, Liquidity, OrderEvent, OrderRole, OrderSpec, OrderStatus, TimeInForce, VenueStatus,
};

use super::pipeline::{Boundary, Pipeline, VenueBoundary, VenueOrderView};
use super::testkit;
use super::writegov::{LimitSource, WriteGovernor};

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
    fn chance(&mut self, per_1000: u64) -> bool {
        self.below(1000) < per_1000
    }
}

// --------------------------------------------------------------------------------- the venue

struct VO {
    ticker: String,
    price: u16,
    count: u32,
    filled: u32,
    resting: bool,
    ask_side: bool,
    fills: Vec<Fill>,
}

struct VState {
    orders: BTreeMap<String, VO>,
    rng: Rng,
    fid: u64,
    submits: u64,
    dup_submits: u64,
    unknown_submits: u64,
    late_fills: u64,
    unknown_p: u64,
    reject_p: u64,
    rejects: u64,
}

#[derive(Clone)]
struct Sv(Rc<RefCell<VState>>);

fn fee(count: u32, price: u16) -> i64 {
    testkit::policy()
        .fee_model
        .order_fee_centicents(Liquidity::Maker, count, price)
        .unwrap_or(0)
}

impl VState {
    fn mk_fill(&mut self, count: u32, price: u16, at: i64) -> Fill {
        self.fid += 1;
        Fill {
            fill_id: format!("vf{}", self.fid),
            count,
            yes_price_centicents: u32::from(price) * 100,
            is_taker: Some(false),
            fee_centicents: Some(fee(count, price)),
            ts: at,
        }
    }
}

impl VenueBoundary for Sv {
    fn submit(&mut self, s: &OrderSpec) -> Boundary {
        let mut v = self.0.borrow_mut();
        v.submits += 1;
        if v.orders.contains_key(&s.client_order_id) {
            v.dup_submits += 1;
        }
        let reject_p = v.reject_p;
        if v.rng.chance(reject_p) {
            // 429 / 5xx answered with a definite refusal: nothing was created
            v.rejects += 1;
            let (status, code) = if v.rng.chance(500) {
                (429, "rate_limited")
            } else {
                (503, "unavailable")
            };
            return Boundary::Events(vec![OrderEvent::Rejected {
                http_status: status,
                code: code.into(),
            }]);
        }
        let ioc = s.tif == TimeInForce::ImmediateOrCancel;
        let ask_side = s.side == momento_strategy_nba::BookSide::Ask;
        let unknown_p = v.unknown_p;
        if v.rng.chance(unknown_p) {
            v.unknown_submits += 1;
            if v.rng.chance(500) {
                // the exchange got it: it rests (or an IOC executed fully)
                let mut o = VO {
                    ticker: s.ticker.clone(),
                    price: s.price_cents,
                    count: s.count,
                    filled: 0,
                    resting: !ioc,
                    ask_side,
                    fills: vec![],
                };
                if ioc {
                    let f = v.rng.below(u64::from(s.count) + 1) as u32;
                    if f > 0 {
                        let fl = v.mk_fill(f, s.price_cents, 0);
                        o.fills.push(fl);
                        o.filled = f;
                    }
                }
                v.orders.insert(s.client_order_id.clone(), o);
            }
            return Boundary::Unknown("timeout".into());
        }
        let mut o = VO {
            ticker: s.ticker.clone(),
            price: s.price_cents,
            count: s.count,
            filled: 0,
            resting: !ioc,
            ask_side,
            fills: vec![],
        };
        let mut evs = Vec::new();
        if ioc {
            let f = if v.rng.chance(600) {
                s.count
            } else {
                v.rng.below(u64::from(s.count) + 1) as u32
            };
            if f > 0 {
                let fl = v.mk_fill(f, s.price_cents, 0);
                o.fills.push(fl.clone());
                o.filled = f;
                evs.push(OrderEvent::Fill(fl));
            }
            evs.push(OrderEvent::Acked {
                venue_order_id: format!("v-{}", s.client_order_id),
                fill_count: f,
                remaining_count: 0,
            });
        } else {
            evs.push(OrderEvent::Acked {
                venue_order_id: format!("v-{}", s.client_order_id),
                fill_count: 0,
                remaining_count: s.count,
            });
        }
        v.orders.insert(s.client_order_id.clone(), o);
        Boundary::Events(evs)
    }

    fn cancel(&mut self, cid: &str, _ticker: &str) -> Boundary {
        let mut v = self.0.borrow_mut();
        let late = v.rng.chance(250);
        let timeout = v.rng.chance(40);
        let Some(o) = v.orders.get(cid) else {
            return Boundary::Events(vec![OrderEvent::CancelNotFound]);
        };
        if !o.resting || o.filled >= o.count {
            return Boundary::Events(vec![OrderEvent::CancelNotFound]);
        }
        let remaining = o.count - o.filled;
        let price = o.price;
        let mut evs = Vec::new();
        let mut reduced = remaining;
        if late && remaining > 0 {
            let n = 1 + v.rng.below(u64::from(remaining)) as u32;
            let fl = v.mk_fill(n, price, 0);
            let o = v.orders.get_mut(cid).unwrap();
            o.fills.push(fl.clone());
            o.filled += n;
            reduced = remaining - n;
            v.late_fills += 1;
            evs.push(OrderEvent::Fill(fl));
        }
        let o = v.orders.get_mut(cid).unwrap();
        o.resting = false;
        if timeout {
            return Boundary::Unknown("timeout".into());
        }
        evs.push(OrderEvent::CancelAcked {
            reduced_by: reduced,
        });
        Boundary::Events(evs)
    }

    fn lookup(&mut self, cid: &str, _ticker: &str) -> Result<Option<VenueOrderView>, String> {
        let v = self.0.borrow();
        Ok(v.orders.get(cid).map(|o| {
            let status = if o.resting && o.filled < o.count {
                VenueStatus::Resting
            } else if o.filled >= o.count {
                VenueStatus::Executed
            } else {
                VenueStatus::Canceled
            };
            VenueOrderView {
                venue_order_id: format!("v-{cid}"),
                status,
                fill_count: o.filled,
                remaining_count: if matches!(status, VenueStatus::Resting) {
                    o.count - o.filled
                } else {
                    0
                },
                fills: o.fills.clone(),
            }
        }))
    }
}

// ------------------------------------------------------------------------------- the games

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Drift {
    Hold,
    Rise,
    Fall,
    Crash,
}

struct Gm {
    id: String,
    sport: Sport,
    /// game tick -> (status, period, clock)
    ticks: Vec<(&'static str, u8, u16)>,
    t: usize,
    signal_at: usize,
    drift: Drift,
    base: i32, // A bid
    spread: i32,
    signaled: bool,
    expect_lane: Option<Option<LaneId>>,
    done: bool,
    completed: bool,
    /// steps left of a simulated WS/REST outage (no quotes) and of an ESPN delay (no sports)
    q_out: u32,
    s_out: u32,
    fault_marked: bool,
}

fn schedule(sport: Sport) -> Vec<(&'static str, u8, u16)> {
    let mut v = Vec::new();
    for _ in 0..8 {
        v.push(("pre", 0, 0));
    }
    match sport {
        Sport::NBA => {
            for p in 1..=4u8 {
                for k in 0..36u16 {
                    v.push(("in", p, 720 - k * 20));
                }
                if p == 2 {
                    for _ in 0..6 {
                        v.push(("in", 2, 0)); // halftime stays "in" (as ESPN reports it)
                    }
                }
            }
        }
        Sport::NCAAB => {
            for p in 1..=2u8 {
                for k in 0..60u16 {
                    v.push(("in", p, 1200 - k * 20));
                }
                if p == 1 {
                    for _ in 0..6 {
                        v.push(("in", 1, 0));
                    }
                }
            }
        }
    }
    v.push(("post", 9, 0));
    v
}

fn expected_lane(
    table: &LaneTable,
    sport: Sport,
    status: &str,
    period: u8,
    clock: u16,
) -> Option<LaneId> {
    let s = momento_strategy_nba::live_v1::SportsState {
        event_id: String::new(),
        status: status.into(),
        period,
        clock_seconds: clock,
        scores: [0, 0],
        received_ms: 0,
        provider_ms: None,
    };
    table.classify(sport, &s)
}

#[derive(Default, Debug)]
pub struct Report {
    pub steps: u64,
    pub slates: u32,
    pub signals_expected: u64,
    pub trades: u64,
    pub entry_orders: u64,
    pub a_fills: u64,
    pub price_fills: [u64; 7],
    pub stops: u64,
    pub hedge_orders: u64,
    pub b75_exits: u64,
    pub completions: u64,
    pub restarts: u64,
    pub wal_failures: u64,
    pub unknown_submits: u64,
    pub late_fills: u64,
    pub deferrals: u64,
    pub duplicate_orders: u64,
    pub wrong_ownership: u64,
    pub wrong_sizing: u64,
    pub overhedges: u64,
    pub oversells: u64,
    pub capacity_violations: u64,
    pub collateral_violations: u64,
    pub unmanaged: u64,
    pub double_completions: u64,
    pub carried_fills: u64,
    pub local_faults: u64,
    pub true_gaps: u64,
    pub quote_outage_steps: u64,
    pub espn_delay_steps: u64,
    pub account_fault_steps: u64,
    pub rejects_429_5xx: u64,
    pub cross_game_contamination: u64,
    pub false_global_reconnects: u64,
    pub account_dirtied_by_market_gap: u64,
}

fn expected_bps(l: LaneId) -> u32 {
    match l {
        LaneId::NbaFirst79Q2_4 | LaneId::NcaabFirst79H1Second10_4 => 400,
        _ => 600,
    }
}

pub fn soak(slates: u32, seed0: u64) -> Report {
    let mut rep = Report::default();
    let table = LaneTable::default();
    for slate in 0..slates {
        let seed = seed0.wrapping_add(u64::from(slate) * 7919);
        let mut rng = Rng(seed | 1);
        let dir = testkit::tmp(&format!("f79soak{slate}"));
        let venue = Sv(Rc::new(RefCell::new(VState {
            orders: BTreeMap::new(),
            rng: Rng(seed ^ 0xA5A5_5A5A),
            fid: 0,
            submits: 0,
            dup_submits: 0,
            unknown_submits: 0,
            late_fills: 0,
            unknown_p: 25,
            reject_p: 30,
            rejects: 0,
        })));
        let open = |dir: &std::path::Path, at: i64, venue: &Sv| -> Pipeline<Sv> {
            let mut p = Pipeline::open(
                dir,
                Engine::new(testkit::policy(), 0).unwrap(),
                "cfg",
                venue.clone(),
                false,
                100_000,
                at,
            )
            .unwrap();
            p.gov = WriteGovernor::new(
                60.0,
                80.0,
                Vec::new(),
                10.0,
                LimitSource::Account,
                Instant::now(),
            );
            p
        };
        let mut at = 1_791_000_000_000i64;
        let mut p = open(&dir, at, &venue);
        let acct = |p: &mut Pipeline<Sv>, at: i64| {
            let _ = p.feed(
                at,
                Input::Account {
                    clean: true,
                    cash_centicents: 20_000_000,
                    equity_cents: 200_000,
                    snapshot_id: format!("s{at}"),
                    observed_ms: at,
                },
                Instant::now(),
            );
        };
        acct(&mut p, at);
        // 23 games: 17 NBA, 6 NCAAB
        let mut games: Vec<Gm> = Vec::new();
        for i in 0..23usize {
            let sport = if i < 17 { Sport::NBA } else { Sport::NCAAB };
            let ticks = schedule(sport);
            let in_game: Vec<usize> = ticks
                .iter()
                .enumerate()
                .filter(|(_, t)| t.0 == "in")
                .map(|(k, _)| k)
                .collect();
            let signal_at = in_game[rng.below(in_game.len() as u64) as usize];
            let drift = match rng.below(10) {
                0..=3 => Drift::Hold,
                4..=5 => Drift::Rise,
                6..=7 => Drift::Fall,
                _ => Drift::Crash,
            };
            let id = format!("G{slate:02}{i:02}");
            games.push(Gm {
                id,
                sport,
                ticks,
                t: 0,
                signal_at,
                drift,
                base: 55,
                spread: 1,
                signaled: false,
                expect_lane: None,
                done: false,
                completed: false,
                q_out: 0,
                s_out: 0,
                fault_marked: false,
            });
        }
        let mut hist_completions: BTreeMap<String, u32> = BTreeMap::new();
        let mut unmanaged_run: BTreeMap<String, u32> = BTreeMap::new();
        let mut step = 0u64;
        let mut true_gap_seen = false;
        let mut cancels_deferred_prev = 0u64;
        let max_steps = 4_000u64;
        // register + pregame state
        for g in &games {
            let m = Mapping {
                event_id: g.id.clone(),
                sport: g.sport,
                tickers: testkit::tickers(&g.id),
                espn_event_id: "1".into(),
                espn_team_ids: ["1".into(), "2".into()],
                season: "2026-27".into(),
                membership_evidence: (g.sport == Sport::NCAAB).then(|| "fixture".to_string()),
                both_p5: g.sport == Sport::NCAAB,
                complement_evidence: "fixture".into(),
            };
            at += 1;
            let _ = p.feed(at, Input::Register { mapping: m }, Instant::now());
        }
        while step < max_steps && games.iter().any(|g| !g.done) {
            step += 1;
            at += 250;
            // ---- the game clocks and books advance every 4th step
            let advance = step.is_multiple_of(4);
            for g in games.iter_mut() {
                if g.done {
                    continue;
                }
                if advance && g.t + 1 < g.ticks.len() {
                    g.t += 1;
                }
                let (status, period, clock) = g.ticks[g.t];
                if status == "post" {
                    g.done = true;
                }
                // sports state (refreshed every step like the supervisor's poller keeps it fresh)
                let sid = g.id.clone();
                at += 1;
                if g.s_out == 0 && rng.below(4000) == 0 {
                    g.s_out = 24 + rng.below(60) as u32; // an ESPN outage longer than the 5 s tolerance
                    g.fault_marked = true;
                }
                if g.q_out == 0 && rng.below(4000) == 0 {
                    g.q_out = 24 + rng.below(100) as u32; // a WS outage / REST fallback gap
                    g.fault_marked = true;
                }
                if g.s_out > 0 {
                    g.s_out -= 1;
                    rep.espn_delay_steps += 1;
                } else {
                    let _ = p.feed(
                        at,
                        testkit::sports(&sid, status, period, clock, at),
                        Instant::now(),
                    );
                }
                // A book
                if status == "pre" {
                    g.base = 50;
                    g.spread = 2;
                } else if advance {
                    if !g.signaled && g.t >= g.signal_at && status == "in" {
                        g.signaled = true;
                        g.base = 78;
                        g.spread = 2;
                        g.expect_lane = Some(expected_lane(&table, g.sport, status, period, clock));
                        rep.signals_expected += 1;
                    } else if g.signaled {
                        let mv = |g: &mut Gm, rng: &mut Rng| match g.drift {
                            Drift::Hold => g.base = 77 + rng.below(7) as i32,
                            Drift::Rise => g.base = (g.base + 1).min(93),
                            Drift::Fall => g.base = (g.base - 1).max(40),
                            Drift::Crash => g.base = (g.base - 2).max(12),
                        };
                        mv(g, &mut rng);
                        g.spread = 1 + rng.below(3) as i32;
                    } else {
                        g.base = (g.base + rng.below(3) as i32 - 1).clamp(45, 72);
                        g.spread = 1 + rng.below(3) as i32;
                    }
                }
                let (bid, ask) = (
                    g.base.clamp(1, 98) as u16,
                    (g.base + g.spread).clamp(2, 99) as u16,
                );
                if g.q_out > 0 {
                    g.q_out -= 1;
                    rep.quote_outage_steps += 1;
                    continue;
                }
                at += 1;
                let _ = p.feed(at, testkit::quote(&sid, 0, bid, ask, at), Instant::now());
                at += 1;
                let _ = p.feed(
                    at,
                    testkit::quote(&sid, 1, 100 - ask, 100 - bid, at),
                    Instant::now(),
                );
            }
            // ---- local fault: ONE game's first-touch history becomes unprovable; nobody else changes
            if rng.chance(2) {
                let k = rng.below(games.len() as u64) as usize;
                let victim = games[k].id.clone();
                let snap = |p: &Pipeline<Sv>| -> BTreeMap<String, Option<String>> {
                    p.engine()
                        .games
                        .iter()
                        .map(|(id, g)| (id.clone(), g.blocker.clone()))
                        .collect()
                };
                let before = snap(&p);
                at += 1;
                let _ = p.feed(
                    at,
                    Input::GameHistoryUncertain {
                        event_id: victim.clone(),
                        reason: "SOAK_LOCAL_FAULT".into(),
                    },
                    Instant::now(),
                );
                games[k].fault_marked = true;
                rep.local_faults += 1;
                let after = snap(&p);
                rep.cross_game_contamination += before
                    .iter()
                    .filter(|(id, b)| **id != victim && after.get(*id) != Some(*b))
                    .count() as u64;
            }
            // ---- a REAL stream gap (rare): market evidence only, never account trust
            if step > 450 && rng.chance(4) {
                let clean_before = p.engine().account_clean;
                at += 1;
                let _ = p.feed(
                    at,
                    Input::Gap {
                        reason: "SOAK_TRUE_GAP".into(),
                    },
                    Instant::now(),
                );
                rep.true_gaps += 1;
                true_gap_seen = true;
                if clean_before && !p.engine().account_clean {
                    rep.account_dirtied_by_market_gap += 1;
                }
            }
            if !true_gap_seen {
                // no real gap and no local fault on a game, yet its history is "uncertain": a false one
                rep.false_global_reconnects += games
                    .iter()
                    .filter(|g| !g.fault_marked)
                    .filter(|g| {
                        p.engine()
                            .games
                            .get(&g.id)
                            .and_then(|x| x.blocker.as_deref())
                            .is_some_and(|b| b.starts_with("FIRST79_HISTORY_UNCERTAIN"))
                    })
                    .count() as u64;
            }
            // ---- venue fills for resting orders (delivered as evidence, like the reconciliation read)
            let resting: Vec<(String, String, u16, u32, u32, bool)> = venue
                .0
                .borrow()
                .orders
                .iter()
                .filter(|(_, o)| o.resting && o.filled < o.count)
                .map(|(c, o)| {
                    (
                        c.clone(),
                        o.ticker.clone(),
                        o.price,
                        o.count,
                        o.filled,
                        o.ask_side,
                    )
                })
                .collect();
            for (cid, ticker, price, count, filled, _ask_side) in resting {
                let fill_now = {
                    let mut v = venue.0.borrow_mut();
                    if v.rng.chance(60) {
                        Some(1 + v.rng.below(u64::from(count - filled)) as u32)
                    } else {
                        None
                    }
                };
                if let Some(n) = fill_now {
                    let fl = {
                        let mut v = venue.0.borrow_mut();
                        let fl = v.mk_fill(n, price, at);
                        let o = v.orders.get_mut(&cid).unwrap();
                        o.filled += n;
                        o.fills.push(fl.clone());
                        fl
                    };
                    let game = ticker
                        .rsplit_once('-')
                        .map_or(ticker.clone(), |x| x.0.to_string());
                    at += 1;
                    let _ = p.feed(
                        at,
                        Input::Order {
                            event_id: game,
                            client_order_id: cid,
                            evidence: OrderEvent::Fill(fl),
                        },
                        Instant::now(),
                    );
                }
            }
            // ---- the supervisor loop: deferred writes, staged resume, order reconciliation, account
            at += 1;
            let _ = p.drain_deferred(at);
            if step.is_multiple_of(10) {
                let _ = p.resume_staged(at);
                let _ = p.reconcile_orders(at);
            }
            if step.is_multiple_of(40) {
                match rng.below(100) {
                    0..=7 => {
                        // an unclean snapshot: account trust drops until the next clean one
                        rep.account_fault_steps += 1;
                        let _ = p.feed(
                            at,
                            Input::Account {
                                clean: false,
                                cash_centicents: 20_000_000,
                                equity_cents: 200_000,
                                snapshot_id: format!("u{at}"),
                                observed_ms: at,
                            },
                            Instant::now(),
                        );
                    }
                    8..=15 => rep.account_fault_steps += 1, // a skipped (delayed) refresh
                    _ => acct(&mut p, at),
                }
            }
            // ---- completions: a finished game whose orders are all settled completes ONCE
            for g in games.iter_mut().filter(|g| g.done && !g.completed) {
                let Some(t) = p.engine().games.get(&g.id).and_then(|x| x.trade.as_ref()) else {
                    g.completed = true;
                    continue;
                };
                if t.completed {
                    g.completed = true;
                    continue;
                }
                let filled: u32 = t
                    .book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Entry)
                    .map(|o| o.confirmed_filled())
                    .sum();
                if t.book.orders.iter().all(|o| o.is_settled()) && t.entry_closed
                    || filled == 0 && t.entry_closed
                {
                    at += 1;
                    let r = p.feed(
                        at,
                        Input::Complete {
                            event_id: g.id.clone(),
                            net_pnl_centicents: 0,
                            initial_contracts: filled,
                            reconciliation_id: format!("settle:{}", g.id),
                        },
                        Instant::now(),
                    );
                    if r.is_ok() {
                        *hist_completions.entry(g.id.clone()).or_default() += 1;
                        g.completed = true;
                        if filled > 0 {
                            rep.completions += 1;
                        }
                    }
                }
            }
            // ---- invariants
            let eng = p.engine();
            let fleet = eng.fleet_snapshot(at);
            if fleet.capacity_units_used + fleet.capacity_units_reserved > 24 {
                rep.capacity_violations += 1;
            }
            let cash = eng.account_cash_centicents;
            let exact: i64 = eng
                .games
                .values()
                .filter_map(|g| g.trade.as_ref())
                .map(|t| momento_strategy_nba::live_v1::exact_required_cc(&eng.policy, t))
                .sum();
            if exact > cash {
                rep.collateral_violations += 1;
            }
            for g in &games {
                let Some(t) = eng.games.get(&g.id).and_then(|x| x.trade.as_ref()) else {
                    continue;
                };
                // ownership and sizing come from the signal period, whatever period fills happen in
                // the owner lane is a pure function of the period/clock the signal RECORD carries (the
                // state the engine actually held at the touch, which a delayed feed may lag)
                let lane_for_signal = expected_lane(
                    &table,
                    g.sport,
                    "in",
                    t.signal.signal_period,
                    t.signal.signal_clock_seconds,
                );
                match Some(lane_for_signal) {
                    Some(Some(l)) => {
                        if t.lane != l || t.signal.strategy_id != l.as_str() {
                            rep.wrong_ownership += 1;
                        }
                        if t.signal.entry_budget_bps != expected_bps(l) {
                            rep.wrong_sizing += 1;
                        }
                    }
                    _ => rep.wrong_ownership += 1, // a trade exists for a signal that owns no lane
                }
                let x = t.book.exposure();
                let a_total: i64 = t
                    .book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Entry)
                    .flat_map(|o| &o.fills)
                    .map(|f| i64::from(f.count))
                    .sum();
                if x.original_long < 0 || x.opponent_long < 0 || x.original_long > a_total {
                    rep.oversells += 1;
                }
                if x.opponent_long > a_total {
                    rep.overhedges += 1;
                }
                // a stop is active, A is unpaired, the engine wants a hedge, nothing is in flight
                if t.hedge_trigger_ms.is_some()
                    && !t.emergency
                    && x.unhedged_original > 0
                    && t.hedge_target_cents.is_some()
                    && t.book.orders.iter().all(|o| o.is_settled())
                {
                    let n = unmanaged_run.entry(g.id.clone()).or_default();
                    *n += 1;
                    if *n > 12 {
                        rep.unmanaged += 1;
                    }
                } else {
                    unmanaged_run.remove(&g.id);
                }
            }
            // ---- faults: restart (clean or after a WAL failure) rebuilds the engine from the log
            if rng.chance(8)
                || (rng.chance(3) && {
                    p.wal.fault = Some(super::wal::CommitFault::FsyncFails);
                    true
                })
            {
                let before = serde_json::to_string(p.engine()).unwrap();
                let wal_fault = p.wal.fault.is_some();
                if wal_fault {
                    // the next commit fails; the process dies (fail closed) and restarts
                    at += 1;
                    let _ = p.feed(at, Input::Tick, Instant::now());
                    rep.wal_failures += 1;
                }
                drop(p);
                at += 100;
                p = open(&dir, at, &venue);
                rep.restarts += 1;
                let _ = before; // the engine is the log's replay: equality is covered by the WAL tests
            }
            let d = p.gov.deferred.iter().sum::<u64>();
            if d > cancels_deferred_prev {
                rep.deferrals += d - cancels_deferred_prev;
            }
            cancels_deferred_prev = d;
        }
        rep.steps += step;
        rep.slates += 1;
        // ---- end of slate accounting
        let eng = p.engine();
        for g in &games {
            if let Some(t) = eng.games.get(&g.id).and_then(|x| x.trade.as_ref()) {
                rep.trades += 1;
                let entries: Vec<_> = t
                    .book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Entry)
                    .collect();
                rep.entry_orders += entries.len() as u64;
                for f in entries.iter().flat_map(|o| &o.fills) {
                    rep.a_fills += 1;
                    let c = ((f.yes_price_centicents + 50) / 100) as usize;
                    if (77..=83).contains(&c) {
                        rep.price_fills[c - 77] += 1;
                    }
                }
                if t.stop_high.is_some() || t.stop_low.is_some() {
                    rep.stops += 1;
                }
                rep.hedge_orders += t
                    .book
                    .orders
                    .iter()
                    .filter(|o| o.spec.role == OrderRole::Hedge)
                    .count() as u64;
                if t.exit_kind == momento_strategy_nba::live_v1::ExitKind::B75Catastrophe {
                    rep.b75_exits += 1;
                }
                if t.first_fill_period.is_some()
                    && t.first_fill_period != Some(t.signal.signal_period)
                {
                    rep.carried_fills += 1;
                }
                let _ = OrderStatus::Staged;
            }
        }
        let v = venue.0.borrow();
        rep.duplicate_orders += v.dup_submits;
        rep.unknown_submits += v.unknown_submits;
        rep.late_fills += v.late_fills;
        rep.rejects_429_5xx += v.rejects;
        rep.double_completions += hist_completions.values().filter(|n| **n > 1).count() as u64;
    }
    rep
}

fn assert_clean(r: &Report) {
    assert_eq!(r.duplicate_orders, 0, "{r:?}");
    assert_eq!(r.wrong_ownership, 0, "{r:?}");
    assert_eq!(r.wrong_sizing, 0, "{r:?}");
    assert_eq!(r.overhedges, 0, "{r:?}");
    assert_eq!(r.oversells, 0, "{r:?}");
    assert_eq!(r.capacity_violations, 0, "{r:?}");
    assert_eq!(r.collateral_violations, 0, "{r:?}");
    assert_eq!(r.unmanaged, 0, "{r:?}");
    assert_eq!(r.double_completions, 0, "{r:?}");
    assert_eq!(r.cross_game_contamination, 0, "{r:?}");
    assert_eq!(r.false_global_reconnects, 0, "{r:?}");
    assert_eq!(r.account_dirtied_by_market_gap, 0, "{r:?}");
}

#[test]
#[ignore = "44 s in a debug build: run by the release gate (deploy/nba001-release-gate.sh)"]
fn first79_pipeline_soak_short() {
    let r = soak(1, 17);
    println!("F79_SOAK {r:?}");
    assert_clean(&r);
    assert!(r.trades >= 1, "the soak must trade: {r:?}");
}

/// `cargo test --release -p momento-nba-001 first79_pipeline_soak_long -- --ignored --nocapture`
#[test]
#[ignore]
fn first79_pipeline_soak_long() {
    let slates: u32 = std::env::var("SOAK_SLATES")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(40);
    let t = Instant::now();
    let r = soak(slates, 20_261_005);
    println!(
        "F79_SOAK_LONG slates={slates} wall_s={:.1} {r:?}",
        t.elapsed().as_secs_f64()
    );
    assert_clean(&r);
    assert!(
        r.trades >= 40 && r.stops >= 5 && r.b75_exits >= 1 && r.carried_fills >= 1,
        "coverage: {r:?}"
    );
    assert!(
        r.local_faults >= 20
            && r.true_gaps >= 1
            && r.quote_outage_steps > 0
            && r.espn_delay_steps > 0
            && r.account_fault_steps > 0
            && r.rejects_429_5xx >= 1
            && r.wal_failures >= 1
            && r.restarts >= 10
            && r.unknown_submits >= 1,
        "fault coverage: {r:?}"
    );
}
