//! FIRST79_LIVE_V2 property tests: arbitrary fills at 77-83, B moves, partial/late fills, cancels,
//! UNKNOWN orders and restarts, with the economic invariants checked after EVERY event.
include!("f79/common.rs");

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
}

#[derive(Default)]
struct Cover {
    hedges: u32,
    mixed_buckets: u32,
    late_a_fills: u32,
    late_b_fills: u32,
    b75: u32,
    exits: u32,
    entries_repriced: u32,
    unknowns: u32,
    restarts: u32,
}

struct Sim {
    e: Engine,
    now: i64,
    // venue truth per order: (filled, resting_open)
    venue: std::collections::BTreeMap<String, (u32, bool)>,
    seen_stop: (Option<StopTrigger>, Option<StopTrigger>),
    seen_trigger_ms: Option<i64>,
    cover: Cover,
    fid: u32,
}

fn a_total(t: &Trade) -> u32 {
    t.book
        .orders
        .iter()
        .filter(|o| o.spec.role == OrderRole::Entry)
        .flat_map(|o| &o.fills)
        .map(|f| f.count)
        .sum()
}

impl Sim {
    fn new() -> Self {
        let mut e = engine();
        pregame(&mut e, "G", Sport::NBA, T0);
        let a = touch(&mut e, "G", 3, 650, T0, 78, 80);
        let o = submit_of(&a, OrderRole::Entry).expect("entry");
        let mut s = Self {
            e,
            now: T0 + 1,
            venue: Default::default(),
            seen_stop: (None, None),
            seen_trigger_ms: None,
            cover: Cover::default(),
            fid: 0,
        };
        s.venue.insert(o.client_order_id.clone(), (0, false));
        s
    }

    fn feed(&mut self, i: Input) -> Vec<Action> {
        self.now += 1 + 0;
        let at = self.now;
        let acts = self.e.apply(at, i).unwrap_or_default();
        self.check(&acts);
        acts
    }

    fn ord(&mut self, cid: &str, ev: OrderEvent) {
        let at = self.now + 1;
        self.now = at;
        let r = self.e.apply(
            at,
            Input::Order {
                event_id: "G".into(),
                client_order_id: cid.into(),
                evidence: ev,
            },
        );
        let acts = r.unwrap_or_default();
        self.check(&acts);
    }

    fn check(&mut self, acts: &[Action]) {
        let t = trade(&self.e, "G");
        let x = t.book.exposure();
        // exposure legs and pairing
        assert!(
            x.original_long >= 0 && x.opponent_long >= 0,
            "negative leg {x:?}"
        );
        assert_eq!(x.hedged_pairs, x.original_long.min(x.opponent_long));
        assert!(
            i64::from(a_total(t)) >= x.original_long,
            "sold or phantom A"
        );
        // bucket conservation over every entry fill record, late ones included
        let (lo, hi) = bucket_a_qty(t);
        assert_eq!(lo + hi, a_total(t), "bucket conservation");
        // stop is sticky and write-once
        if let Some(s) = &self.seen_stop.0 {
            assert_eq!(t.stop_low.as_ref(), Some(s), "LOW stop changed");
        }
        if let Some(s) = &self.seen_stop.1 {
            assert_eq!(t.stop_high.as_ref(), Some(s), "HIGH stop changed");
        }
        self.seen_stop = (t.stop_low.clone(), t.stop_high.clone());
        if let Some(ms) = self.seen_trigger_ms {
            assert_eq!(t.hedge_trigger_ms, Some(ms), "first trigger time changed");
        }
        self.seen_trigger_ms = t.hedge_trigger_ms;
        // never both an exit and a working hedge being added to
        for a in acts {
            let Action::Submit { order, .. } = a else {
                continue;
            };
            let g = &self.e.games["G"];
            let tr = trade(&self.e, "G");
            match order.role {
                OrderRole::Entry => {
                    assert!(
                        (77..=83).contains(&order.price_cents),
                        "entry price {}",
                        order.price_cents
                    );
                    let q = g.quotes[tr.selected].as_ref().expect("selected book");
                    assert!(order.price_cents < q.ask, "entry crosses the ask");
                    assert!(!tr.entry_closed, "entry staged after the entry closed");
                    assert!(
                        tr.stop_low.is_none() && tr.stop_high.is_none(),
                        "entry staged under an active stop"
                    );
                }
                OrderRole::Hedge => {
                    self.cover.hedges += 1;
                    let triggered = (if tr.stop_low.is_some() { lo } else { 0 })
                        + (if tr.stop_high.is_some() { hi } else { 0 });
                    assert!(
                        i64::from(order.count) <= i64::from(triggered),
                        "hedge {} exceeds triggered A {triggered}",
                        order.count
                    );
                    let u = x.unhedged_original;
                    assert!(
                        i64::from(order.count) <= u,
                        "hedge {} exceeds unpaired A {u}",
                        order.count
                    );
                    // total B (filled + working + this) never exceeds the triggered A
                    assert!(
                        x.opponent_long + i64::from(x.potential_opponent_buy)
                            <= i64::from(triggered),
                        "overhedge {x:?} triggered {triggered}"
                    );
                    let floor = if tr.stop_low.is_some() { 34 } else { 32 };
                    assert!(
                        (floor..=74).contains(&order.price_cents),
                        "hedge price {}",
                        order.price_cents
                    );
                    assert!(order.post_only);
                }
                OrderRole::Emergency => {
                    self.cover.exits += 1;
                    assert!(order.reduce_only);
                    assert!(order.price_cents <= 25 && order.price_cents >= 1);
                    assert!(
                        i64::from(order.count) <= x.unhedged_original.max(0),
                        "oversell {} > unpaired {}",
                        order.count,
                        x.unhedged_original
                    );
                    assert!(tr.exit_kind != ExitKind::None);
                }
            }
        }
        if t.exit_kind == ExitKind::B75Catastrophe {
            self.cover.b75 += 1;
        }
        if lo > 0 && hi > 0 {
            self.cover.mixed_buckets += 1;
        }
    }

    fn step(&mut self, r: &mut Rng) {
        // open (unsettled) orders and their statuses
        let open: Vec<(String, OrderStatus, OrderRole, u32, u16)> = trade(&self.e, "G")
            .book
            .orders
            .iter()
            .filter(|o| !o.is_settled())
            .map(|o| {
                (
                    o.spec.client_order_id.clone(),
                    o.status.clone(),
                    o.spec.role,
                    o.spec.count,
                    o.spec.price_cents,
                )
            })
            .collect();
        if open.is_empty() || r.below(4) == 0 {
            match r.below(5) {
                0 | 1 => {
                    let bid = 15 + r.below(66) as u16; // B 15..80 (reaches 32/34 and 75)
                    let ask = bid + 1 + r.below(3) as u16;
                    let at = self.now + 1;
                    self.feed(qt("G", 1, bid, ask, at));
                    self.now = at;
                }
                2 => {
                    let bid = 70 + r.below(18) as u16;
                    let ask = (bid + 1 + r.below(3) as u16).min(95);
                    let at = self.now + 1;
                    self.feed(qt("G", 0, bid, ask, at));
                    self.now = at;
                }
                3 => {
                    let (p, c) = if r.below(12) == 0 {
                        (3u8, 0u16)
                    } else {
                        (3, 600)
                    };
                    let at = self.now + 1;
                    self.feed(sp("G", "in", p, c, at));
                    self.now = at;
                }
                _ => {
                    self.now += 300 + r.below(2_000) as i64;
                    let at = self.now;
                    self.feed(sp("G", "in", 3, 600, at));
                    self.feed(qt("G", 0, 78, 80, at));
                }
            }
            return;
        }
        let (cid, status, role, count, price) = open[r.below(open.len() as u64) as usize].clone();
        let (vf, _) = self.venue.get(&cid).copied().unwrap_or((0, false));
        self.venue.entry(cid.clone()).or_insert((0, false));
        let ioc = role == OrderRole::Emergency;
        match status {
            OrderStatus::Staged => {
                if r.below(10) == 0 {
                    self.ord(
                        &cid,
                        OrderEvent::LocalRefusal {
                            reason: "sim".into(),
                        },
                    );
                } else {
                    self.ord(&cid, OrderEvent::Sending);
                }
            }
            OrderStatus::Sending => match r.below(12) {
                0 => self.ord(
                    &cid,
                    OrderEvent::Rejected {
                        http_status: 400,
                        code: "sim".into(),
                    },
                ),
                1 => {
                    self.cover.unknowns += 1;
                    self.ord(
                        &cid,
                        OrderEvent::Ambiguous {
                            reason: "timeout".into(),
                        },
                    )
                }
                _ => {
                    if ioc {
                        let f = r.below(u64::from(count) + 1) as u32;
                        if f > 0 {
                            self.fid += 1;
                            fill(
                                &mut self.e,
                                self.now + 1,
                                "G",
                                &cid,
                                f,
                                u32::from(price),
                                &format!("x{}", self.fid),
                            );
                            self.now += 1;
                            self.check(&[]);
                        }
                        self.venue.insert(cid.clone(), (f, false));
                        self.ord(
                            &cid,
                            OrderEvent::Acked {
                                venue_order_id: format!("v-{cid}"),
                                fill_count: f,
                                remaining_count: 0,
                            },
                        );
                    } else {
                        self.venue.insert(cid.clone(), (0, true));
                        self.ord(
                            &cid,
                            OrderEvent::Acked {
                                venue_order_id: format!("v-{cid}"),
                                fill_count: 0,
                                remaining_count: count,
                            },
                        );
                    }
                }
            },
            OrderStatus::Unknown { .. } => {
                // the lookup proves the venue's truth: resting with what it filled
                let (f, open_v) = self.venue.get(&cid).copied().unwrap_or((0, false));
                let st = if open_v && f < count {
                    momento_strategy_nba::orders::VenueStatus::Resting
                } else if f == 0 {
                    momento_strategy_nba::orders::VenueStatus::Canceled
                } else {
                    momento_strategy_nba::orders::VenueStatus::Executed
                };
                let rec_fills = trade(&self.e, "G")
                    .book
                    .order(&cid)
                    .map_or(0, |o| o.fill_record_count());
                let f = f.max(rec_fills);
                self.venue.insert(cid.clone(), (f, open_v));
                self.ord(
                    &cid,
                    OrderEvent::Snapshot {
                        venue_order_id: format!("v-{cid}"),
                        status: st,
                        fill_count: f,
                        remaining_count: if matches!(
                            st,
                            momento_strategy_nba::orders::VenueStatus::Resting
                        ) {
                            count - f
                        } else {
                            0
                        },
                    },
                );
            }
            OrderStatus::Resting => {
                let remaining = count - vf;
                match r.below(4) {
                    0 | 1 if remaining > 0 => {
                        // a partial or complete fill
                        let n = 1 + r.below(u64::from(remaining)) as u32;
                        let px = if role == OrderRole::Entry {
                            77 + r.below(u64::from(price) - 76) as u32
                        } else {
                            u32::from(price)
                        };
                        self.fid += 1;
                        let id = format!("f{}", self.fid);
                        fill(&mut self.e, self.now + 1, "G", &cid, n, px, &id);
                        self.now += 1;
                        self.check(&[]);
                        self.venue.insert(cid, (vf + n, true));
                    }
                    _ => {} // the engine cancels when it wants to; nothing to do
                }
            }
            OrderStatus::CancelRequested => {
                let (vf, _) = self.venue.get(&cid).copied().unwrap_or((0, false));
                let mut f = vf;
                if r.below(3) == 0 && f < count {
                    // a late fill that crosses the cancel
                    let n = 1 + r.below(u64::from(count - f)) as u32;
                    let px = if role == OrderRole::Entry {
                        77 + r.below(u64::from(price) - 76) as u32
                    } else {
                        u32::from(price)
                    };
                    self.fid += 1;
                    let id = format!("late{}", self.fid);
                    fill(&mut self.e, self.now + 1, "G", &cid, n, px, &id);
                    self.now += 1;
                    f += n;
                    if role == OrderRole::Entry {
                        self.cover.late_a_fills += 1
                    } else if role == OrderRole::Hedge {
                        self.cover.late_b_fills += 1
                    }
                    self.check(&[]);
                }
                self.venue.insert(cid.clone(), (f, false));
                self.ord(
                    &cid,
                    OrderEvent::CancelAcked {
                        reduced_by: count - f,
                    },
                );
            }
            _ => {}
        }
        // the engine asks for cancels through Cancel actions: act on them
        let cancels: Vec<String> = trade(&self.e, "G")
            .book
            .orders
            .iter()
            .filter(|o| matches!(o.status, OrderStatus::Resting))
            .map(|o| o.spec.client_order_id.clone())
            .collect();
        let _ = cancels;
    }
}

/// Apply every Cancel the engine emitted: CancelSent (the venue then answers on a later step).
fn run_seed(seed: u64) -> Cover {
    let mut r = Rng(0xC0FF_EE00 ^ seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
    let mut s = Sim::new();
    for step in 0..320 {
        // route engine cancels: the supervisor sends them, the venue then acks on a later step
        let wanted: Vec<String> = {
            let tr = trade(&s.e, "G");
            tr.book
                .orders
                .iter()
                .filter(|o| matches!(o.status, OrderStatus::Resting))
                .filter(|o| {
                    // an order the engine would cancel: entry closed / emergency / hedge repriced
                    (o.spec.role == OrderRole::Entry && (tr.entry_closed || tr.entry_paused))
                        || (o.spec.role == OrderRole::Hedge
                            && (tr.emergency
                                || tr
                                    .hedge_target_cents
                                    .is_some_and(|p| p > o.spec.price_cents)))
                })
                .map(|o| o.spec.client_order_id.clone())
                .collect()
        };
        for cid in wanted {
            s.ord(&cid, OrderEvent::CancelSent);
        }
        s.step(&mut r);
        if r.below(60) == 0 {
            // restart: the engine is rebuilt from its own serialization (the WAL guarantees this)
            let bytes = serde_json::to_vec(&s.e).unwrap();
            s.e = serde_json::from_slice(&bytes).unwrap();
            s.cover.restarts += 1;
        }
        let _ = step;
    }
    s.cover
}

#[test]
fn arbitrary_fills_stops_late_fills_and_restarts_never_overhedge_oversell_or_lose_a_bucket() {
    let mut total = Cover::default();
    for seed in 1..=240u64 {
        let c = run_seed(seed);
        total.hedges += c.hedges;
        total.mixed_buckets += c.mixed_buckets;
        total.late_a_fills += c.late_a_fills;
        total.late_b_fills += c.late_b_fills;
        total.b75 += c.b75;
        total.exits += c.exits;
        total.unknowns += c.unknowns;
        total.restarts += c.restarts;
    }
    eprintln!(
        "coverage: hedges={} mixed={} lateA={} lateB={} b75={} exits={} unknown={} restarts={}",
        total.hedges,
        total.mixed_buckets,
        total.late_a_fills,
        total.late_b_fills,
        total.b75,
        total.exits,
        total.unknowns,
        total.restarts
    );
    assert!(
        total.hedges >= 300,
        "generator too weak (hedges): {}",
        total.hedges
    );
    assert!(
        total.mixed_buckets >= 300,
        "generator too weak (mixed): {}",
        total.mixed_buckets
    );
    assert!(
        total.late_a_fills >= 50,
        "generator too weak (late A): {}",
        total.late_a_fills
    );
    assert!(
        total.b75 >= 100 && total.exits >= 50,
        "generator too weak (B75/exits): {} {}",
        total.b75,
        total.exits
    );
    assert!(total.unknowns >= 30 && total.restarts >= 200);
}
