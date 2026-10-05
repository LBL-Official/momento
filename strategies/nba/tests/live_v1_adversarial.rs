//! Adversarial model-based test of the FIRST79 reducer. A seeded generator drives arbitrary
//! interleavings of feed, venue-evidence, completion, resize and restart events (including
//! duplicates, late fills, ambiguity and bogus input) against a small-cap policy, and every step
//! checks the owner's invariants. A failure prints the seed and step so it replays exactly.
//! Evidence class: FIXTURE / SIMULATED_FILL.
use momento_strategy_nba::portfolio_v1::{Incident, PortfolioState, Priority};
use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, Fill, Liquidity, OrderEvent, OrderRole, OrderStatus,
    VenueStatus, live_v1::*,
};
use std::collections::{BTreeMap, BTreeSet};

const T0: i64 = 1_791_165_600_000; // 2026-10-05T02:00:00Z

fn policy(cap: u32, slots: u32) -> Policy {
    Policy {
        quote_max_age_ms: 5000,
        sports_max_age_ms: 5000,
        account_max_age_ms: 120_000,
        max_filled_trades_per_session: cap,
        lanes: LaneTable::with_portfolio_units(slots * STANDARD_6_PERCENT_CAPACITY_UNITS),
        session_start_hour_la: 4,
        hedge_reserve_bps: 600,
        entry_abandon_mid2: 170,
        hedge_soft_timeout_ms: 15_000,
        hedge_hard_timeout_ms: 60_000,
        hedge_ceiling_cents: 74,
        max_quote_gap_ms: 30_000,
        hedge_reprice_ms: 50,
        hedge_stale_ms: 20_000,
        entry_reprice_ms: 250,
        emergency_start_cents: Some(25),
        emergency_floor_cents: Some(1),
        fee_model: FeeModel::new(
            FeeType::QuadraticWithMakerFees,
            1000,
            BalancePrecision::Cent,
        ),
        fee_version: "TEST_ONLY".into(),
        loss: Default::default(),
    }
}

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n.max(1)
    }
    fn chance(&mut self, pct: u64) -> bool {
        self.below(100) < pct
    }
}

fn is_ncaab(id: &str) -> bool {
    id.starts_with('C')
}

fn map(id: &str) -> Mapping {
    Mapping {
        event_id: id.into(),
        sport: if is_ncaab(id) {
            Sport::NCAAB
        } else {
            Sport::NBA
        },
        tickers: [format!("{id}-A"), format!("{id}-B")],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: is_ncaab(id).then(|| "fixture".to_string()),
        both_p5: is_ncaab(id),
        complement_evidence: "fixture".into(),
    }
}

fn sports(id: &str, status: &str, period: u8, clock: u16, at: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: id.into(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: at,
            provider_ms: None,
        },
    }
}

fn quote(id: &str, side: usize, bid: u16, ask: u16, at: i64) -> Input {
    Input::Quote {
        event_id: id.into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: at,
            exchange_ms: Some(at),
        },
    }
}

fn order_in(id: &str, cid: &str, ev: OrderEvent) -> Input {
    Input::Order {
        event_id: id.into(),
        client_order_id: cid.into(),
        evidence: ev,
    }
}

#[derive(Default)]
struct Track {
    digest: u64,
    lane_seen: BTreeMap<String, LaneId>,
    admitted: BTreeSet<String>,
    lanes_traded: BTreeMap<LaneId, u64>,
    cap: u32,
    slots: u32,
    advanced: BTreeSet<String>, // cids we have already moved past Staged
    completed_seen: BTreeSet<String>, // Action::Completed per event (never twice)
    completions_since_resize: u32,
    first_touch: BTreeMap<String, (u32, i64)>,
    entry_closed_seen: BTreeSet<String>,
    floor_submits: BTreeMap<String, usize>,
    submits: u64,
    entries: u64,
    hedges: u64,
    exits: u64,
    fills: u64,
    completions: u64,
    resizes: u64,
    emergencies: BTreeSet<(u64, String)>,
    triggers: BTreeSet<(u64, String)>,
    filled_trades: BTreeSet<(u64, String)>,
    restarts: u64,
}

fn la_hour(at: i64) -> u32 {
    use chrono::Timelike;
    chrono::DateTime::from_timestamp_millis(at)
        .unwrap()
        .with_timezone(&chrono_tz::America::Los_Angeles)
        .hour()
}

fn next_la_0130(at: i64) -> i64 {
    use chrono::{TimeZone, Timelike};
    let la = chrono_tz::America::Los_Angeles;
    let mut d = chrono::DateTime::from_timestamp_millis(at)
        .unwrap()
        .with_timezone(&la);
    loop {
        let cand = la
            .from_local_datetime(&d.date_naive().and_hms_opt(1, 30, 0).unwrap())
            .single();
        if let Some(c) = cand {
            if c.timestamp_millis() > at {
                let _ = c.hour();
                return c.timestamp_millis();
            }
        }
        d += chrono::Duration::days(1);
    }
}

fn filled_entry(g: &Game) -> u32 {
    g.trade
        .as_ref()
        .map(|t| {
            t.book
                .orders
                .iter()
                .filter(|o| o.spec.role == OrderRole::Entry)
                .map(|o| o.confirmed_filled())
                .sum()
        })
        .unwrap_or(0)
}

#[allow(clippy::too_many_lines, clippy::too_many_arguments)]
fn check_actions(
    seed: u64,
    step: usize,
    e: &Engine,
    at: i64,
    input_was_account: bool,
    acts: &[Action],
    tr: &mut Track,
    no_new_entries: bool,
    log: &[(i64, Input)],
) {
    let tail: Vec<String> = log
        .iter()
        .rev()
        .take(8)
        .map(|(t, i)| format!("{t}: {i:?}"))
        .collect();
    let ctx = |m: &str| {
        format!(
            "seed={seed} step={step}: {m}\nrecent inputs (newest first):\n{}",
            tail.join("\n")
        )
    };
    for a in acts {
        match a {
            Action::Resized { .. } => {
                assert!(
                    !input_was_account,
                    "{}",
                    ctx("22: a deposit/account update resized")
                );
                assert!(
                    tr.completions_since_resize >= 10,
                    "{}",
                    ctx("20: resize before 10 completions")
                );
                let h = la_hour(at);
                assert!(
                    (1..3).contains(&h),
                    "{}",
                    ctx(&format!("21: resize at LA hour {h}"))
                );
                tr.completions_since_resize = 0;
                tr.resizes += 1;
            }
            Action::Admitted {
                event_id,
                strategy_id,
                capacity_units,
                entry_budget_bps,
                ..
            } => {
                assert!(
                    tr.admitted.insert(event_id.clone()),
                    "{}",
                    ctx("ONE_PER_GAME: second admission for the same game")
                );
                let t = e.games[event_id].trade.as_ref().expect("admitted trade");
                assert_eq!(
                    strategy_id,
                    t.lane.as_str(),
                    "{}",
                    ctx("lane id on the admission record")
                );
                let spec = e.policy.lanes.spec(t.lane).unwrap();
                assert_eq!(
                    (*capacity_units, *entry_budget_bps),
                    (spec.capacity_units, spec.entry_budget_bps),
                    "{}",
                    ctx("integer capacity / budget of the lane")
                );
                // admission-time safety: conservative AND exact reservations fit the account
                let cons: i64 = e
                    .games
                    .values()
                    .filter_map(|g| g.trade.as_ref())
                    .map(|t| remaining_reservation_cc(&e.policy, t))
                    .sum();
                let exact: i64 = e
                    .games
                    .values()
                    .filter_map(|g| g.trade.as_ref())
                    .map(|t| exact_required_cc(&e.policy, t))
                    .sum();
                assert!(
                    cons <= e.account_cash_centicents,
                    "{}",
                    ctx("16: reservations exceed cash at admission")
                );
                assert!(
                    exact <= e.account_cash_centicents,
                    "{}",
                    ctx("exact hedge reserve exceeds cash at admission")
                );
                *tr.lanes_traded.entry(t.lane).or_default() += 1;
            }
            Action::Completed { event_id } => {
                assert!(
                    tr.completed_seen.insert(event_id.clone()),
                    "{}",
                    ctx("19: completion counted twice")
                );
                // 25: "flat" only from venue-settled evidence at the moment of completion (later
                // contradicting evidence legitimately flips an order to Inconsistent).
                let g = &e.games[event_id];
                let t = g.trade.as_ref().unwrap();
                assert!(
                    t.book.orders.iter().all(|o| o.is_settled()),
                    "{}",
                    ctx("25: completed with unsettled orders")
                );
                assert_eq!(
                    t.initial_contracts,
                    filled_entry(g),
                    "{}",
                    ctx("25: completed on unconfirmed fills")
                );
                tr.completions_since_resize += 1;
                tr.completions += 1;
            }
            Action::Submit { event_id, order } => {
                tr.submits += 1;
                let g = &e.games[event_id];
                let t = g.trade.as_ref().expect("submit without trade");
                let rec = t
                    .book
                    .orders
                    .iter()
                    .find(|o| o.spec.client_order_id == order.client_order_id)
                    .unwrap_or_else(|| panic!("{}", ctx("submit for an order not in the book")));
                // 11/12/13: only a Staged order is ever emitted, once, and never into an UNKNOWN game.
                assert!(
                    matches!(rec.status, OrderStatus::Staged),
                    "{}",
                    ctx(&format!(
                        "11: submit of a non-staged order {:?}",
                        rec.status
                    ))
                );
                assert!(
                    !tr.advanced.contains(&order.client_order_id),
                    "{}",
                    ctx("11: duplicate economic submit")
                );
                assert!(
                    !t.book.orders.iter().any(|o| matches!(
                        o.status,
                        OrderStatus::Unknown { .. } | OrderStatus::Inconsistent { .. }
                    ) && o.spec.client_order_id
                        != order.client_order_id),
                    "{}",
                    ctx(&format!(
                        "12: new order {:?} while another is UNKNOWN/INCONSISTENT: {:?}",
                        order,
                        t.book
                            .orders
                            .iter()
                            .map(|o| (&o.spec.client_order_id, o.spec.role, &o.status))
                            .collect::<Vec<_>>()
                    ))
                );
                let ex = t.book.exposure();
                match order.role {
                    OrderRole::Entry => {
                        tr.entries += 1;
                        assert!(
                            g.first_touch.as_ref().is_some_and(|f| f.reason.is_none()),
                            "{}",
                            ctx("1/2: entry without an accepted first touch")
                        );
                        assert!(
                            (ENTRY_MIN_CENTS..=ENTRY_MAX_CENTS).contains(&order.price_cents),
                            "{}",
                            ctx("4: entry outside 77-83c")
                        );
                        if let Some(q) = &g.quotes[t.selected] {
                            assert!(
                                order.price_cents < q.ask,
                                "{}",
                                ctx("5: entry at/crossing the ask")
                            );
                            assert!(
                                q.ask <= SIGNAL_DEAD_ASK_ABOVE,
                                "{}",
                                ctx("6: entry after ask > 86")
                            );
                        }
                        assert!(
                            g.sports
                                .as_ref()
                                .is_some_and(|s| t.lane.window().entry_open(s)),
                            "{}",
                            ctx("6: entry outside its signal's carry window")
                        );
                        assert!(
                            !tr.entry_closed_seen.contains(event_id),
                            "{}",
                            ctx("3: entry after terminal close")
                        );
                        assert!(!no_new_entries, "{}", ctx("23: entry under NoNewEntries"));
                        // 14/15: admission (the trade's first entry order) never exceeds the session
                        // cap or the concurrent-slot cap, counting every other trade. Later physical
                        // late fills on an already-released trade are venue facts, not admissions.
                        if t.book
                            .orders
                            .iter()
                            .filter(|o| o.spec.role == OrderRole::Entry)
                            .count()
                            == 1
                        {
                            let (mut slots, mut sess) = (lane_units(&e.policy, t), 0u32);
                            for (oid, og) in &e.games {
                                let Some(ot) = og.trade.as_ref() else {
                                    continue;
                                };
                                if oid == event_id {
                                    continue;
                                }
                                if holds_slot(ot) {
                                    slots += lane_units(&e.policy, ot);
                                }
                                if ot.session == t.session
                                    && (filled_entry(og) > 0 || holds_slot(ot))
                                {
                                    sess += 1;
                                }
                            }
                            assert!(
                                slots <= tr.slots * STANDARD_6_PERCENT_CAPACITY_UNITS,
                                "{}",
                                ctx(&format!("15: admitted into {slots} capacity units"))
                            );
                            assert!(
                                sess < tr.cap,
                                "{}",
                                ctx(&format!("14: admitted with {sess} other session trades"))
                            );
                        }
                    }
                    OrderRole::Hedge => {
                        tr.hedges += 1;
                        assert!(
                            filled_entry(g) > 0,
                            "{}",
                            ctx("7: hedge before a real original fill")
                        );
                        assert!(
                            ex.opponent_long + i64::from(ex.potential_opponent_buy)
                                <= ex.original_long,
                            "{}",
                            ctx(&format!("8/10: hedge exceeds unpaired A {ex:?}"))
                        );
                    }
                    OrderRole::Emergency => {
                        tr.exits += 1;
                        assert!(order.reduce_only, "{}", ctx("9: exit not reduce-only"));
                        assert!(
                            (1..=25).contains(&order.price_cents),
                            "{}",
                            ctx("17: ladder price outside 1..=25")
                        );
                        assert!(
                            i64::from(ex.potential_original_sell) <= ex.original_long.max(0),
                            "{}",
                            ctx(&format!("9: exit exceeds reconciled A {ex:?}"))
                        );
                        if order.price_cents == 1 {
                            let n = tr.floor_submits.entry(event_id.clone()).or_default();
                            *n += 1;
                            assert!(
                                *n <= MAX_UNSENT_EXIT_ATTEMPTS + 2,
                                "{}",
                                ctx("18: floor order spam")
                            );
                        }
                    }
                }
            }
            _ => {}
        }
    }
}

fn check_state(seed: u64, step: usize, e: &Engine, tr: &mut Track) {
    let ctx = |m: &str| format!("seed={seed} step={step}: {m}");
    let fleet = e.fleet_snapshot(0);
    assert!(
        fleet.capacity_units_used + fleet.capacity_units_reserved <= fleet.portfolio_capacity_units,
        "{}",
        ctx("capacity units exceed the portfolio")
    );
    for (id, g) in &e.games {
        if let Some(f) = &g.first_touch {
            assert!(
                f.sports.as_ref().is_none_or(|s| s.status != "pre"),
                "{}",
                ctx("a pregame state can never hold the FIRST79 touch")
            );
            let key = (f.quote.mid2(), f.quote.receive_ms);
            if !tr.first_touch.contains_key(id) && f.reason.is_none() {
                // The touch was accepted: its history must have been complete at that moment.
                assert!(
                    g.history_complete,
                    "{}",
                    ctx("1: first touch accepted with uncertain history")
                );
            }
            let prev = tr.first_touch.entry(id.clone()).or_insert(key);
            assert_eq!(*prev, key, "{}", ctx("2: the FIRST79 event changed"));
        }
        let Some(t) = &g.trade else { continue };
        let seen = tr.lane_seen.entry(id.clone()).or_insert(t.lane);
        assert_eq!(
            *seen,
            t.lane,
            "{}",
            ctx("15: strategy identity mutated after admission")
        );
        if let Some(ft) = &g.first_touch {
            assert_eq!(
                ft.lane,
                Some(t.lane),
                "{}",
                ctx("the trade's lane is the lane of the global first touch")
            );
            if let Some(s) = &ft.sports {
                assert_eq!(
                    e.policy.lanes.classify(g.mapping.sport, s),
                    Some(t.lane),
                    "{}",
                    ctx("lane matches the window of the first touch")
                );
            }
        }
        if t.emergency {
            tr.emergencies.insert((seed, id.clone()));
        }
        if t.hedge_trigger_ms.is_some() {
            tr.triggers.insert((seed, id.clone()));
        }
        if filled_entry(g) > 0 {
            tr.filled_trades.insert((seed, id.clone()));
        }
        if t.entry_closed {
            tr.entry_closed_seen.insert(id.clone());
        }
        if !t.completed {
            let live = t.book.orders.iter().any(|o| !o.status.is_terminal())
                || t.book.exposure().original_long != 0
                || t.book.exposure().opponent_long != 0;
            if live {
                assert!(
                    !e.exposure_report().flat,
                    "{}",
                    ctx("25: engine reports flat with live risk")
                );
            }
        }
    }
}

fn snap(e: &Engine, id: &str, cid: &str, full: bool) -> Option<OrderEvent> {
    let o = e.games[id]
        .trade
        .as_ref()?
        .book
        .orders
        .iter()
        .find(|o| o.spec.client_order_id == cid)?;
    let filled = o.fill_record_count();
    Some(OrderEvent::Snapshot {
        venue_order_id: o
            .venue_order_id
            .clone()
            .unwrap_or_else(|| format!("v-{cid}")),
        status: if full && filled >= o.max_count {
            VenueStatus::Executed
        } else {
            VenueStatus::Canceled
        },
        fill_count: filled,
        remaining_count: 0,
    })
}

/// Venue responder: the environment answers what the engine asked, with injected misbehaviour.
#[allow(clippy::too_many_arguments)]
fn respond(
    e: &mut Engine,
    rng: &mut Rng,
    at: i64,
    acts: &[Action],
    tr: &mut Track,
    log: &mut Vec<(i64, Input)>,
    hedge_fill_pct: u64,
    ctx: (u64, usize, bool),
) -> Vec<Action> {
    let mut emitted: Vec<Action> = Vec::new();
    let mut push = |e: &mut Engine,
                    tr: &mut Track,
                    id: &str,
                    cid: &str,
                    ev: OrderEvent,
                    log: &mut Vec<(i64, Input)>| {
        tr.advanced.insert(cid.to_string());
        let inp = order_in(id, cid, ev);
        let r = e.apply(at, inp.clone());
        log.push((at, inp));
        let r = r.unwrap_or_default();
        // Checked against the state right after THIS event, not after the whole reply burst.
        check_actions(ctx.0, ctx.1, e, at, false, &r, tr, ctx.2, log);
        emitted.extend(r);
    };
    for a in acts {
        match a {
            Action::Submit { event_id, order } => {
                let cid = order.client_order_id.clone();
                push(e, tr, event_id, &cid, OrderEvent::Sending, log);
                match rng.below(10) {
                    0 => push(
                        e,
                        tr,
                        event_id,
                        &cid,
                        OrderEvent::Rejected {
                            http_status: 400,
                            code: "x".into(),
                        },
                        log,
                    ),
                    1 => push(
                        e,
                        tr,
                        event_id,
                        &cid,
                        OrderEvent::Ambiguous {
                            reason: "timeout".into(),
                        },
                        log,
                    ),
                    2 => push(
                        e,
                        tr,
                        event_id,
                        &cid,
                        OrderEvent::LocalRefusal { reason: "r".into() },
                        log,
                    ),
                    _ => {
                        push(
                            e,
                            tr,
                            event_id,
                            &cid,
                            OrderEvent::Acked {
                                venue_order_id: format!("v-{cid}"),
                                fill_count: 0,
                                remaining_count: order.count,
                            },
                            log,
                        );
                        let pct = if order.role == OrderRole::Hedge {
                            hedge_fill_pct
                        } else {
                            70
                        };
                        if rng.chance(pct) {
                            let n = if rng.chance(60) {
                                order.count
                            } else {
                                1 + rng.below(u64::from(order.count)) as u32
                            };
                            let f = |id: &str| {
                                OrderEvent::Fill(Fill {
                                    fill_id: id.into(),
                                    count: n,
                                    yes_price_centicents: u32::from(order.price_cents) * 100,
                                    is_taker: Some(false),
                                    fee_centicents: Some(
                                        policy(0, 0)
                                            .fee_model
                                            .order_fee_centicents(
                                                Liquidity::Maker,
                                                n,
                                                order.price_cents,
                                            )
                                            .unwrap(),
                                    ),
                                    ts: at,
                                })
                            };
                            push(e, tr, event_id, &cid, f(&format!("{cid}-f1")), log);
                            tr.fills += 1;
                            if rng.chance(30) {
                                push(e, tr, event_id, &cid, f(&format!("{cid}-f1")), log); // duplicate
                            }
                        }
                        // IOC remainders and fully filled orders are final on the venue at once.
                        if order.reduce_only
                            || e.games[event_id].trade.as_ref().is_some_and(|t| {
                                t.book.orders.iter().any(|o| {
                                    o.spec.client_order_id == cid
                                        && o.confirmed_filled() >= o.max_count
                                })
                            })
                        {
                            if let Some(ev) = snap(e, event_id, &cid, true) {
                                push(e, tr, event_id, &cid, ev, log);
                            }
                        }
                    }
                }
            }
            Action::Cancel {
                event_id,
                client_order_id,
            } => {
                push(
                    e,
                    tr,
                    event_id,
                    client_order_id,
                    OrderEvent::CancelSent,
                    log,
                );
                match rng.below(4) {
                    0 => push(
                        e,
                        tr,
                        event_id,
                        client_order_id,
                        OrderEvent::CancelNotFound,
                        log,
                    ),
                    1 => {
                        // a late fill racing the cancel, then the ack
                        if let Some(o) = e.games[event_id].trade.as_ref().and_then(|t| {
                            t.book
                                .orders
                                .iter()
                                .find(|o| &o.spec.client_order_id == client_order_id)
                        }) {
                            let ev = OrderEvent::Fill(Fill {
                                fill_id: format!("{client_order_id}-late"),
                                count: 1,
                                yes_price_centicents: u32::from(o.spec.price_cents) * 100,
                                is_taker: Some(false),
                                fee_centicents: None,
                                ts: at,
                            });
                            push(e, tr, event_id, client_order_id, ev, log);
                        }
                        push(
                            e,
                            tr,
                            event_id,
                            client_order_id,
                            OrderEvent::CancelAcked { reduced_by: 0 },
                            log,
                        );
                    }
                    _ => push(
                        e,
                        tr,
                        event_id,
                        client_order_id,
                        OrderEvent::CancelAcked { reduced_by: 0 },
                        log,
                    ),
                }
                if let Some(ev) = snap(e, event_id, client_order_id, false) {
                    push(e, tr, event_id, client_order_id, ev, log);
                }
            }
            _ => {}
        }
    }
    emitted
}

fn run(seed: u64, steps: usize, tr: &mut Track, jumpy: bool, resize_focus: bool) {
    tr.digest = 0;
    tr.advanced.clear();
    tr.lane_seen.clear();
    tr.admitted.clear();
    tr.completed_seen.clear();
    tr.completions_since_resize = 0;
    tr.first_touch.clear();
    tr.entry_closed_seen.clear();
    tr.floor_submits.clear();
    let mut rng = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
    let mut e = Engine::new(policy(tr.cap, tr.slots), 0).unwrap();
    let all = [
        "G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9", "G10", "G11", "C0", "C1", "C2",
        "C3",
    ];
    // NBA games plus a few P5 NCAAB games, so all four lanes see traffic.
    let ids: Vec<&str> = if jumpy {
        all.to_vec()
    } else {
        vec!["G0", "G1", "G2", "C0"]
    };
    let ids_vec: Vec<String> = if resize_focus {
        (0..40).map(|i| format!("H{i}")).collect()
    } else {
        ids.iter().map(|s| s.to_string()).collect()
    };
    let ids: Vec<&str> = ids_vec.iter().map(String::as_str).collect();
    let mut at = T0;
    let mut no_new_entries = false;
    // Even seeds are 'calm': mostly well-formed flow with B rising through the hedge trigger, so the
    // hedge / exit / completion paths are exercised heavily; odd seeds are full chaos.
    let calm = seed % 2 == 0;
    let hedge_fill_pct = if jumpy && seed % 4 == 0 { 8 } else { 70 };
    let mut log: Vec<(i64, Input)> = Vec::new();
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: 900_000_000,
            equity_cents: 300_000,
            snapshot_id: "s0".into(),
            observed_ms: at,
        },
    )
    .unwrap();
    for id in ids.iter().copied() {
        // registered with established pregame history in Q3, as the live feed would present it
        e.apply(at, Input::Register { mapping: map(id) }).unwrap();
        e.apply(at, sports(id, "pre", 0, 0, at)).unwrap();
        e.apply(at, quote(id, 0, 50, 52, at)).unwrap();
        e.apply(at, quote(id, 1, 48, 50, at)).unwrap();
        e.apply(at, sports(id, "pre", 0, 0, at)).unwrap();
        // in-game window varies by game: NBA Q2 or Q3, NCAAB H1 second ten or H2 first ten
        let (period, clock) = match (is_ncaab(id), rng.chance(50)) {
            (false, true) => (2, 700),
            (false, false) => (3, 700),
            (true, true) => (1, 300),
            (true, false) => (2, 1100),
        };
        e.apply(at, sports(id, "in", period, clock, at)).unwrap();
    }
    for step in 0..steps {
        let mut force_resize = false;
        if resize_focus && step == steps - 60 {
            force_resize = true;
            at = next_la_0130(at);
        }
        if resize_focus && step > steps - 60 && step % 4 == 0 {
            force_resize = true;
        }
        at += if rng.chance(1) {
            3_600_000 * (1 + rng.below(6) as i64)
        } else if jumpy && rng.chance(2) {
            20_000 + rng.below(70_000) as i64 // long silences
        } else if jumpy && rng.chance(3) {
            force_resize = true; // jump into the next 01:30 LA and attempt a resize there
            next_la_0130(at) - at
        } else {
            rng.below(200) as i64
        };
        let id = ids[rng.below(ids.len() as u64) as usize];
        let mut was_account = false;
        let eq_cash: Option<u64>;
        let mut roll = rng.below(100);
        if force_resize {
            roll = 79;
        }
        if calm && (81..=84).contains(&roll) || calm && roll >= 90 && rng.chance(80) {
            roll = 65;
        }
        let input = match roll {
            0..=14 => {
                was_account = true;
                Input::Account {
                    clean: calm || rng.chance(95),
                    cash_centicents: {
                        // 60%..220% of equity in chaos (collateral gates bite), 150%+ when calm
                        let eq = 200_000 + rng.below(300_000);
                        let pct = if calm {
                            150 + rng.below(150)
                        } else {
                            60 + rng.below(160)
                        };
                        eq_cash = Some(eq);
                        i64::try_from(eq * 100 * pct / 100).unwrap()
                    },
                    equity_cents: eq_cash.unwrap(),
                    snapshot_id: format!("s{at}"),
                    observed_ms: at,
                }
            }
            15..=29 => {
                let status = ["in", "in", "in", "in", "in", "in", "in", "pre", "final"]
                    [rng.below(9) as usize];
                let (period, clock) = if status == "pre" {
                    (0, 0)
                } else if is_ncaab(id) {
                    match rng.below(4) {
                        0 => (1, 1 + rng.below(600) as u16),
                        1 => (2, 600 + rng.below(601) as u16),
                        2 => (1, rng.below(1201) as u16),
                        _ => (2, rng.below(1201) as u16),
                    }
                } else {
                    (
                        match rng.below(10) {
                            0..=3 => 3,
                            4..=6 => 2,
                            _ => 1 + rng.below(4) as u8,
                        },
                        rng.below(721) as u16,
                    )
                };
                sports(id, status, period, clock, at)
            }
            30..=59 => {
                let side = rng.below(2) as usize;
                let base = if calm {
                    if side == 0 {
                        76 + rng.below(8)
                    } else {
                        30 + rng.below(47) // reaches the stop buckets (32/34) and B75 without becoming a touch
                    }
                } else if side == 0 {
                    72 + rng.below(18)
                } else {
                    12 + rng.below(65)
                } as u16;
                let ask = (base + 1 + rng.below(3) as u16).min(99);
                let bid = base.min(ask);
                quote(id, side, bid, ask, at)
            }
            60..=64 => {
                let side = rng.below(2) as usize;
                let mut bids: Vec<(u16, u32)> = (0..rng.below(4))
                    .map(|k| {
                        (
                            1 + rng.below(60) as u16 + k as u16,
                            1 + rng.below(40) as u32,
                        )
                    })
                    .collect();
                bids.sort_by_key(|b| std::cmp::Reverse(b.0));
                Input::Depth {
                    event_id: id.into(),
                    side,
                    bids,
                    receive_ms: at,
                }
            }
            65..=69 => Input::Tick,
            70..=77 => {
                // completion attempts: sometimes exactly right, often bogus
                let g = &e.games[id];
                let n = if rng.chance(70) {
                    filled_entry(g)
                } else {
                    rng.below(40) as u32
                };
                Input::Complete {
                    event_id: id.into(),
                    net_pnl_centicents: rng.below(40_000) as i64 - 20_000,
                    initial_contracts: n,
                    reconciliation_id: format!("settle:{id}:{}", rng.below(2)),
                }
            }
            78..=80 => Input::Resize {
                equity_cents: 200_000 + rng.below(300_000),
                snapshot_id: format!("r{at}"),
                observed_ms: at,
                clean: rng.chance(90),
            },
            81..=82 => Input::Gap {
                reason: "fuzz gap".into(),
            },
            83..=84 => {
                no_new_entries = !no_new_entries;
                if no_new_entries {
                    Input::Incident {
                        incident: Incident {
                            id: "fuzz-nne".into(),
                            priority: Priority::P1,
                            state: PortfolioState::NoNewEntries,
                            evidence_id: "fuzz".into(),
                            first_seen_ms: at,
                        },
                    }
                } else {
                    Input::ResolveIncident {
                        id: "fuzz-nne".into(),
                        evidence_id: "fuzz".into(),
                    }
                }
            }
            85..=89 => {
                // restart/crash: state survives only through its serialized form
                tr.restarts += 1;
                let bytes = serde_json::to_vec(&e).unwrap();
                e = serde_json::from_slice(&bytes).unwrap();
                Input::Tick
            }
            _ => {
                // chaos evidence against an arbitrary existing order, including bogus ones
                let cids: Vec<(String, String)> = e
                    .games
                    .iter()
                    .filter_map(|(gid, g)| g.trade.as_ref().map(|t| (gid, t)))
                    .flat_map(|(gid, t)| {
                        t.book
                            .orders
                            .iter()
                            .map(move |o| (gid.clone(), o.spec.client_order_id.clone()))
                    })
                    .collect();
                if cids.is_empty() {
                    Input::Tick
                } else {
                    let (gid, cid) = cids[rng.below(cids.len() as u64) as usize].clone();
                    tr.advanced.insert(cid.clone());
                    let ev = match rng.below(6) {
                        0 => OrderEvent::Ambiguous {
                            reason: "chaos".into(),
                        },
                        1 => OrderEvent::CancelNotFound,
                        2 => OrderEvent::Rejected {
                            http_status: 500,
                            code: "chaos".into(),
                        },
                        3 => OrderEvent::Fill(Fill {
                            fill_id: format!("{cid}-chaos{}", rng.below(3)),
                            count: 1 + rng.below(5) as u32,
                            yes_price_centicents: 7_800,
                            is_taker: None,
                            fee_centicents: None,
                            ts: at,
                        }),
                        4 => OrderEvent::CancelAcked {
                            reduced_by: rng.below(3) as u32,
                        },
                        _ => OrderEvent::Sending,
                    };
                    order_in(&gid, &cid, ev)
                }
            }
        };
        log.push((at, input.clone()));
        let res = e.apply(at, input);
        // A rejected input must leave the state valid; check_state runs after it either way.
        let acts = res.unwrap_or_default();
        check_actions(
            seed,
            step,
            &e,
            at,
            was_account,
            &acts,
            tr,
            no_new_entries,
            &log,
        );
        {
            use std::hash::{Hash, Hasher};
            let mut h = std::collections::hash_map::DefaultHasher::new();
            tr.digest.hash(&mut h);
            serde_json::to_string(&acts).unwrap().hash(&mut h);
            tr.digest = h.finish();
        }
        let mut pending = respond(
            &mut e,
            &mut rng,
            at,
            &acts,
            tr,
            &mut log,
            hedge_fill_pct,
            (seed, step, no_new_entries),
        );
        for _ in 0..16 {
            if pending.is_empty() {
                break;
            }
            pending = respond(
                &mut e,
                &mut rng,
                at,
                &pending,
                tr,
                &mut log,
                hedge_fill_pct,
                (seed, step, no_new_entries),
            );
        }
        check_state(seed, step, &e, tr);
    }
    {
        use std::hash::{Hash, Hasher};
        let mut h = std::collections::hash_map::DefaultHasher::new();
        tr.digest.hash(&mut h);
        serde_json::to_string(&e.fleet_snapshot(0))
            .unwrap()
            .hash(&mut h);
        tr.digest = h.finish();
    }
}

fn drive(cap: u32, slots: u32, seeds: u64, steps: usize, jumpy: bool, resize_focus: bool) -> Track {
    let mut tr = Track {
        cap,
        slots,
        ..Track::default()
    };
    for seed in 1..=seeds {
        run(seed, steps, &mut tr, jumpy, resize_focus);
    }
    eprintln!("emergency trades={}", tr.emergencies.len());
    eprintln!("lanes traded: {:?}", tr.lanes_traded);
    eprintln!(
        "coverage(cap={cap},slots={slots},jumpy={jumpy}): triggers={} filled_trades={} submits={} entries={} hedges={} exits={} fills={} completions={} resizes={} restarts={}",
        tr.triggers.len(),
        tr.filled_trades.len(),
        tr.submits,
        tr.entries,
        tr.hedges,
        tr.exits,
        tr.fills,
        tr.completions,
        tr.resizes,
        tr.restarts
    );
    tr
}

#[test]
fn arbitrary_event_sequences_never_violate_the_owner_invariants() {
    // Small caps: the 14/15 admission races are hit constantly.
    let tr = drive(3, 2, 400, 500, false, false);
    // The generator must actually reach the dangerous states, or the property is vacuous.
    assert!(
        tr.entries > 100 && tr.fills > 50,
        "generator never reached entries/fills"
    );
    assert!(
        tr.hedges > 50 && tr.completions > 10,
        "generator never reached hedges/completions"
    );
    assert!(tr.restarts > 100);
}

#[test]
fn timeouts_exits_sessions_and_resizes_under_wide_caps_and_time_jumps() {
    let tr = drive(40, 8, 400, 600, true, false);
    assert!(tr.hedges > 50 && tr.completions > 10);
    assert!(tr.exits > 0, "emergency exits never reached");
}

#[test]
fn the_same_input_tape_twice_produces_identical_owners_lanes_capacity_and_actions() {
    for seed in [3u64, 8, 21, 64, 155] {
        let mut a = Track {
            cap: 40,
            slots: 8,
            ..Track::default()
        };
        let mut b = Track {
            cap: 40,
            slots: 8,
            ..Track::default()
        };
        run(seed, 400, &mut a, true, false);
        run(seed, 400, &mut b, true, false);
        assert_eq!(
            a.digest, b.digest,
            "seed {seed}: actions + final fleet state differ between runs"
        );
        assert_eq!(a.lanes_traded, b.lanes_traded, "seed {seed}");
    }
}
