// Shared fixture for the FIRST79_LIVE_V2 engine tests (`include!`d, not a test target itself).
use momento_strategy_nba::{
    BalancePrecision, FeeModel, FeeType, Fill, Liquidity, OrderEvent, OrderRecord, OrderRole,
    OrderSpec, OrderStatus, live_v1::*,
};

pub fn policy() -> Policy {
    Policy {
        quote_max_age_ms: 5000,
        sports_max_age_ms: 5000,
        account_max_age_ms: 120_000,
        max_filled_trades_per_session: 20,
        lanes: Default::default(),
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

pub const EQUITY: u64 = 200_000; // $2,000: 6% = $120 budget, 4% = $80
pub const T0: i64 = 1_791_000_000_000;

pub fn engine() -> Engine {
    let mut e = Engine::new(policy(), 0).unwrap();
    acct(&mut e, T0);
    e
}

pub fn acct(e: &mut Engine, at: i64) {
    e.apply(
        at,
        Input::Account {
            clean: true,
            cash_centicents: 1_000_000_000,
            equity_cents: EQUITY,
            snapshot_id: format!("s{at}"),
            observed_ms: at,
        },
    )
    .unwrap();
}

pub fn mapping(id: &str, sport: Sport) -> Mapping {
    let ncaab = sport == Sport::NCAAB;
    Mapping {
        event_id: id.into(),
        sport,
        tickers: [format!("{id}-A"), format!("{id}-B")],
        espn_event_id: "1".into(),
        espn_team_ids: ["1".into(), "2".into()],
        season: "2026-27".into(),
        membership_evidence: ncaab.then(|| "fixture".to_string()),
        both_p5: ncaab,
        complement_evidence: "fixture".into(),
    }
}

pub fn sp(id: &str, status: &str, period: u8, clock: u16, at: i64) -> Input {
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

pub fn qt(id: &str, side: usize, bid: u16, ask: u16, at: i64) -> Input {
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

/// Register a game with complete pregame history.
pub fn pregame(e: &mut Engine, id: &str, sport: Sport, at: i64) {
    e.apply(at, Input::Register { mapping: mapping(id, sport) }).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
    e.apply(at, qt(id, 0, 50, 52, at)).unwrap();
    e.apply(at, qt(id, 1, 48, 50, at)).unwrap();
    e.apply(at, sp(id, "pre", 0, 0, at)).unwrap();
}

/// In-game state, the opponent's book, then A's book `bid/ask` (a qualifying touch when mid >= 79).
pub fn touch(
    e: &mut Engine,
    id: &str,
    period: u8,
    clock: u16,
    at: i64,
    bid: u16,
    ask: u16,
) -> Vec<Action> {
    e.apply(at, sp(id, "in", period, clock, at)).unwrap();
    e.apply(at, qt(id, 1, 20, 22, at)).unwrap();
    e.apply(at, qt(id, 0, bid, ask, at)).unwrap()
}

pub fn submit_of(a: &[Action], role: OrderRole) -> Option<OrderSpec> {
    a.iter().find_map(|x| match x {
        Action::Submit { order, .. } if order.role == role => Some(order.clone()),
        _ => None,
    })
}

pub fn trade<'a>(e: &'a Engine, id: &str) -> &'a Trade {
    e.games[id].trade.as_ref().expect("trade")
}

pub fn ord(e: &mut Engine, at: i64, id: &str, cid: &str, ev: OrderEvent) -> Vec<Action> {
    e.apply(
        at,
        Input::Order {
            event_id: id.into(),
            client_order_id: cid.into(),
            evidence: ev,
        },
    )
    .unwrap()
}

/// Sending + Acked(resting).
pub fn rest(e: &mut Engine, at: i64, id: &str, o: &OrderSpec) {
    ord(e, at, id, &o.client_order_id, OrderEvent::Sending);
    ord(
        e,
        at,
        id,
        &o.client_order_id,
        OrderEvent::Acked {
            venue_order_id: format!("v-{}", o.client_order_id),
            fill_count: 0,
            remaining_count: o.count,
        },
    );
}

/// A venue fill of `n` at `price` cents (maker, exact model fee).
pub fn fill(e: &mut Engine, at: i64, id: &str, cid: &str, n: u32, price: u32, fid: &str) -> Vec<Action> {
    let fee = policy()
        .fee_model
        .order_fee_centicents(Liquidity::Maker, n, price as u16)
        .unwrap();
    ord(
        e,
        at,
        id,
        cid,
        OrderEvent::Fill(Fill {
            fill_id: fid.into(),
            count: n,
            yes_price_centicents: price * 100,
            is_taker: Some(false),
            fee_centicents: Some(fee),
            ts: at,
        }),
    )
}

/// CancelSent + CancelAcked reducing `reduced_by`; returns the actions of the ack.
pub fn cancel(e: &mut Engine, at: i64, id: &str, cid: &str, reduced_by: u32) -> Vec<Action> {
    ord(e, at, id, cid, OrderEvent::CancelSent);
    ord(e, at + 1, id, cid, OrderEvent::CancelAcked { reduced_by })
}

/// B's book with the consistent A book (A bid = 100 - B ask, A ask = 100 - B bid).
pub fn book_b(e: &mut Engine, id: &str, at: i64, bid: u16, ask: u16) -> Vec<Action> {
    e.apply(at, qt(id, 0, 100 - ask, 100 - bid, at)).unwrap();
    e.apply(at, qt(id, 1, bid, ask, at)).unwrap()
}

pub fn live_orders(t: &Trade, role: OrderRole) -> Vec<&OrderRecord> {
    t.book
        .orders
        .iter()
        .filter(|o| o.spec.role == role && !o.is_settled())
        .collect()
}

pub fn orders_of(t: &Trade, role: OrderRole) -> Vec<&OrderRecord> {
    t.book.orders.iter().filter(|o| o.spec.role == role).collect()
}

pub fn status_is_resting(o: &OrderRecord) -> bool {
    matches!(o.status, OrderStatus::Resting)
}
