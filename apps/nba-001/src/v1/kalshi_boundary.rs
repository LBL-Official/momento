//! The real venue boundary for the V1 pipeline: Kalshi Create/Cancel V2 and by-client-id reads,
//! through the existing `NbaVenue` adapter. It is only ever constructed with a transport for the
//! environment it was authorised for; the production constructor needs a `ProductionPermit`, which
//! `production_permit` only issues when every release gate holds.
//!
//! Outcome mapping is deliberately conservative: anything that is not a definite answer becomes
//! `Unknown`, which the pipeline resolves by reading the venue by client order id. An order is never
//! retried blind and a cancel the venue refused is never assumed to have worked.

use std::collections::BTreeMap;
use std::time::{Duration, Instant};

use momento_kalshi::KalshiTransport;
use momento_strategy_nba::{OrderEvent, OrderSpec};

use super::pipeline::{Boundary, VenueBoundary, VenueOrderView};
use crate::venue::{CancelOutcome, CreateOutcome, NbaVenue};

pub struct KalshiBoundary<T: KalshiTransport> {
    venue: NbaVenue<T>,
    /// client order id -> (venue order id, ticker), for orders this process created or found.
    known: BTreeMap<String, (String, String)>,
    /// When each order was acknowledged. The exchange's reads lag its writes (demo evidence: an
    /// acknowledged order is invisible to list and get for ~0.9 s), so an order this process just
    /// created is never reported absent.
    acked_at: BTreeMap<String, Instant>,
}

/// Longest an acknowledged order may stay invisible before that is treated as a real anomaly.
const READ_LAG_GRACE: Duration = Duration::from_secs(15);
/// Marker the pipeline recognises: skip this order for now, raise nothing.
pub const READ_LAG_AFTER_ACK: &str = "READ_LAG_AFTER_ACK";

impl<T: KalshiTransport> KalshiBoundary<T> {
    pub fn new(venue: NbaVenue<T>) -> Self {
        Self {
            venue,
            known: BTreeMap::new(),
            acked_at: BTreeMap::new(),
        }
    }

    pub fn venue(&self) -> &NbaVenue<T> {
        &self.venue
    }

    /// Mutations actually sent (never counts reads).
    pub fn mutations_sent(&self) -> usize {
        self.venue.mutations_sent
    }

    fn resolve(&mut self, cid: &str, ticker: &str) -> Result<Option<String>, String> {
        if let Some((vid, _)) = self.known.get(cid) {
            return Ok(Some(vid.clone()));
        }
        match self.venue.find_by_client_id(ticker, cid) {
            Ok(Some(o)) => {
                self.known
                    .insert(cid.into(), (o.venue_order_id.clone(), ticker.into()));
                Ok(Some(o.venue_order_id))
            }
            Ok(None) => Ok(None),
            Err(e) => Err(format!("{e:?}")),
        }
    }
}

impl<T: KalshiTransport> VenueBoundary for KalshiBoundary<T> {
    fn submit(&mut self, spec: &OrderSpec) -> Boundary {
        match self.venue.create(spec) {
            CreateOutcome::Acked {
                venue_order_id,
                fill_count,
                remaining_count,
            } => {
                self.known.insert(
                    spec.client_order_id.clone(),
                    (venue_order_id.clone(), spec.ticker.clone()),
                );
                self.acked_at
                    .insert(spec.client_order_id.clone(), Instant::now());
                // Fill details (price, fee, venue fill id) are not in the create response. The
                // pipeline reconciles them by client id right after; until then the order carries
                // the venue's own fill count.
                Boundary::Events(vec![OrderEvent::Acked {
                    venue_order_id,
                    fill_count,
                    remaining_count,
                }])
            }
            CreateOutcome::Rejected { http_status, code } => {
                Boundary::Events(vec![OrderEvent::Rejected { http_status, code }])
            }
            // The request was refused before it was built: provably never sent.
            CreateOutcome::NotSent { reason } => {
                Boundary::Events(vec![OrderEvent::LocalRefusal { reason }])
            }
            // Timeout, 409, 429, 5xx, transport failure, unparseable 2xx: outcome unknown.
            CreateOutcome::Ambiguous { reason } => {
                // It may have landed: until reads catch up, absence proves nothing.
                self.acked_at
                    .insert(spec.client_order_id.clone(), Instant::now());
                Boundary::Unknown(reason)
            }
        }
    }

    fn cancel(&mut self, client_order_id: &str, ticker: &str) -> Boundary {
        let vid = match self.resolve(client_order_id, ticker) {
            Ok(Some(v)) => v,
            // Not on the venue at all: nothing to cancel.
            Ok(None) => return Boundary::Events(vec![OrderEvent::CancelNotFound]),
            Err(e) => return Boundary::Unknown(format!("cancel lookup failed: {e}")),
        };
        match self.venue.cancel(&vid, ticker) {
            CancelOutcome::Cancelled { reduced_by } => {
                Boundary::Events(vec![OrderEvent::CancelAcked { reduced_by }])
            }
            CancelOutcome::NotFound => Boundary::Events(vec![OrderEvent::CancelNotFound]),
            // A refused or uncertain cancel is never assumed to have worked: read the venue.
            CancelOutcome::Rejected { http_status, code } => {
                Boundary::Unknown(format!("cancel rejected {http_status} {code}"))
            }
            CancelOutcome::Ambiguous { reason } | CancelOutcome::NotSent { reason } => {
                Boundary::Unknown(reason)
            }
        }
    }

    fn lookup(
        &mut self,
        client_order_id: &str,
        ticker: &str,
    ) -> Result<Option<VenueOrderView>, String> {
        let order = match self.venue.find_by_client_id(ticker, client_order_id) {
            Ok(Some(o)) => o,
            Ok(None) => {
                // Proof of absence only for an order this process never saw acknowledged. One it
                // did acknowledge is merely not readable yet (or, after the grace, an anomaly).
                return match self.acked_at.get(client_order_id) {
                    None => Ok(None),
                    Some(t) if t.elapsed() < READ_LAG_GRACE => Err(READ_LAG_AFTER_ACK.into()),
                    Some(_) if self.known.contains_key(client_order_id) => {
                        Err("ACKED_ORDER_NOT_VISIBLE_ON_VENUE".into())
                    }
                    // An ambiguous create that is still absent after the grace did not land.
                    Some(_) => Ok(None),
                };
            }
            Err(e) => return Err(format!("{e:?}")),
        };
        self.known.insert(
            client_order_id.into(),
            (order.venue_order_id.clone(), ticker.into()),
        );
        let fills = self
            .venue
            .fills_for_order(&order.venue_order_id)
            .map_err(|e| format!("{e:?}"))?;
        Ok(Some(VenueOrderView {
            venue_order_id: order.venue_order_id,
            status: order.status,
            fill_count: order.fill_count,
            remaining_count: order.remaining_count,
            fills,
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_kalshi::{KalshiHttpRequest, TransportOutcome};
    use momento_strategy_nba::{BookSide, OrderRole, TimeInForce};
    use std::collections::VecDeque;

    /// Scripted HTTP: responses are consumed in order; every request is recorded.
    struct Scripted {
        responses: VecDeque<TransportOutcome>,
        seen: Vec<(String, String)>,
        bodies: Vec<Option<String>>,
    }

    impl Scripted {
        fn new(r: Vec<TransportOutcome>) -> Self {
            Self {
                responses: r.into(),
                seen: vec![],
                bodies: vec![],
            }
        }
    }

    impl KalshiTransport for Scripted {
        fn execute(&mut self, req: KalshiHttpRequest) -> TransportOutcome {
            self.seen.push((req.method.clone(), req.path.clone()));
            self.bodies.push(req.body.clone());
            self.responses
                .pop_front()
                .unwrap_or(TransportOutcome::Timeout)
        }
    }

    fn http(status: u16, body: &str) -> TransportOutcome {
        TransportOutcome::Http {
            status,
            body: body.into(),
        }
    }

    fn spec(
        role: OrderRole,
        side: BookSide,
        tif: TimeInForce,
        post_only: bool,
        reduce_only: bool,
    ) -> OrderSpec {
        OrderSpec {
            client_order_id: "v1-g-0".into(),
            role,
            ticker: "KXNBAGAME-26OCT03MIATOR-MIA".into(),
            side,
            price_cents: 78,
            count: 4,
            tif,
            post_only,
            reduce_only,
            expiration_ts: None,
            cancel_order_on_pause: true,
            subaccount: None,
        }
    }

    fn entry() -> OrderSpec {
        spec(
            OrderRole::Entry,
            BookSide::Bid,
            TimeInForce::GoodTillCanceled,
            true,
            false,
        )
    }

    fn boundary(r: Vec<TransportOutcome>) -> KalshiBoundary<Scripted> {
        KalshiBoundary::new(NbaVenue::fixture(Scripted::new(r)))
    }

    const ACK: &str =
        r#"{"order":{"order_id":"vo-1","fill_count":"0.00","remaining_count":"4.00"}}"#;

    #[test]
    fn acked_create_becomes_an_ack_event_and_is_remembered() {
        let mut b = boundary(vec![http(201, ACK)]);
        let out = b.submit(&entry());
        assert_eq!(
            out,
            Boundary::Events(vec![OrderEvent::Acked {
                venue_order_id: "vo-1".into(),
                fill_count: 0,
                remaining_count: 4
            }])
        );
        assert_eq!(b.mutations_sent(), 1);
        assert!(
            b.venue().transport().seen[0].1.ends_with("/orders"),
            "{:?}",
            b.venue().transport().seen
        );
    }

    #[test]
    fn every_uncertain_create_outcome_is_unknown_never_a_reject_or_a_retry() {
        for outcome in [
            TransportOutcome::Timeout,
            http(409, r#"{"error":{"code":"order_already_exists"}}"#),
            http(429, "{}"),
            http(500, "{}"),
            http(502, "{}"),
            http(0, "tls failure"),
            http(201, "not json"),
        ] {
            let mut b = boundary(vec![outcome.clone()]);
            assert!(
                matches!(b.submit(&entry()), Boundary::Unknown(_)),
                "{outcome:?}"
            );
            assert_eq!(b.mutations_sent(), 1, "exactly one attempt, no retry");
        }
    }

    #[test]
    fn definite_rejections_are_rejections() {
        for status in [400u16, 401, 403, 404] {
            let mut b = boundary(vec![http(status, r#"{"error":{"code":"invalid_order"}}"#)]);
            assert_eq!(
                b.submit(&entry()),
                Boundary::Events(vec![OrderEvent::Rejected {
                    http_status: status,
                    code: "invalid_order".into()
                }])
            );
        }
    }

    #[test]
    fn production_order_is_refused_before_any_request_unless_compiled_in() {
        // A production venue in a build without production orders never reaches the transport.
        #[cfg(not(feature = "production-orders"))]
        {
            // The only way to build a production venue needs a permit, which cannot be issued here.
            assert!(crate::venue::production_permit(&[], true, true, true, true).is_err());
        }
    }

    #[test]
    fn invalid_orders_never_reach_the_wire() {
        let mut b = boundary(vec![http(201, ACK)]);
        let mut bad = entry();
        bad.price_cents = 0; // not a legal price
        let out = b.submit(&bad);
        assert!(
            matches!(out, Boundary::Events(ref v) if matches!(v[0], OrderEvent::LocalRefusal { .. })),
            "{out:?}"
        );
        assert_eq!(b.mutations_sent(), 0);
    }

    #[test]
    fn the_wire_bodies_pin_post_only_entries_and_reduce_only_ioc_exits() {
        let mut b = boundary(vec![http(201, ACK), http(201, ACK), http(201, ACK)]);
        let ioc = spec(
            OrderRole::Emergency,
            BookSide::Ask,
            TimeInForce::ImmediateOrCancel,
            false,
            true,
        );
        let mut hedge = entry();
        hedge.role = OrderRole::Hedge;
        hedge.client_order_id = "v1-g-1".into();
        hedge.ticker = "KXNBAGAME-26OCT03MIATOR-TOR".into();
        hedge.price_cents = 37;
        b.submit(&entry());
        b.submit(&hedge);
        b.submit(&ioc);
        let t = b.venue().transport();
        assert!(
            t.seen
                .iter()
                .all(|(m, p)| m == "POST" && p.ends_with("/orders")),
            "{:?}",
            t.seen
        );
        let body = |i: usize| -> serde_json::Value {
            serde_json::from_str(t.bodies[i].as_ref().unwrap()).unwrap()
        };
        // entry: post-only maker bid, never reduce-only
        let e = body(0);
        assert_eq!(
            (
                e["post_only"].clone(),
                e["reduce_only"].clone(),
                e["side"].clone()
            ),
            (true.into(), false.into(), "bid".into())
        );
        assert_eq!(e["time_in_force"], "good_till_canceled");
        assert_eq!(e["price"], "0.7800");
        assert_eq!(e["count"], "4.00");
        // hedge: post-only B YES bid
        let h = body(1);
        assert_eq!(
            (
                h["post_only"].clone(),
                h["ticker"].clone(),
                h["price"].clone()
            ),
            (
                true.into(),
                "KXNBAGAME-26OCT03MIATOR-TOR".into(),
                "0.3700".into()
            )
        );
        // direct exit: reduce-only IOC sell, never post-only, never an increase of exposure
        let x = body(2);
        assert_eq!(
            (
                x["reduce_only"].clone(),
                x["post_only"].clone(),
                x["side"].clone()
            ),
            (true.into(), false.into(), "ask".into())
        );
        assert_eq!(x["time_in_force"], "immediate_or_cancel");
        for i in 0..3 {
            assert_eq!(body(i)["self_trade_prevention_type"], "taker_at_cross");
        }
    }

    #[test]
    fn cancel_flows_map_to_evidence_and_never_assume_success() {
        // known order: cancelled
        let mut b = boundary(vec![http(201, ACK), http(200, r#"{"reduced_by":"4.00"}"#)]);
        b.submit(&entry());
        assert_eq!(
            b.cancel("v1-g-0", "T"),
            Boundary::Events(vec![OrderEvent::CancelAcked { reduced_by: 4 }])
        );
        // 404 means no longer resting
        let mut b = boundary(vec![http(201, ACK), http(404, "{}")]);
        b.submit(&entry());
        assert_eq!(
            b.cancel("v1-g-0", "T"),
            Boundary::Events(vec![OrderEvent::CancelNotFound])
        );
        // a refused or uncertain cancel is UNKNOWN, to be read back
        for out in [
            http(403, r#"{"error":{"code":"forbidden"}}"#),
            TransportOutcome::Timeout,
            http(500, "{}"),
        ] {
            let mut b = boundary(vec![http(201, ACK), out.clone()]);
            b.submit(&entry());
            assert!(
                matches!(b.cancel("v1-g-0", "T"), Boundary::Unknown(_)),
                "{out:?}"
            );
        }
    }

    #[test]
    fn after_a_restart_cancel_finds_the_order_by_client_id() {
        let listing = r#"{"orders":[{"order_id":"vo-9","client_order_id":"v1-g-0","ticker":"T","status":"resting","fill_count":"0.00","remaining_count":"4.00"}],"cursor":""}"#;
        let mut b = boundary(vec![
            http(200, listing),
            http(200, r#"{"reduced_by":"4.00"}"#),
        ]);
        assert_eq!(
            b.cancel("v1-g-0", "T"),
            Boundary::Events(vec![OrderEvent::CancelAcked { reduced_by: 4 }])
        );
        let seen = &b.venue().transport().seen;
        assert!(seen[0].1.contains("ticker=T"), "{seen:?}");
        assert!(
            seen[1].1.contains("vo-9"),
            "cancelled the order it found, by its venue id: {seen:?}"
        );
    }

    #[test]
    fn lookup_proves_absence_only_from_a_complete_listing_and_errors_on_unreadable() {
        let mut b = boundary(vec![http(200, r#"{"orders":[],"cursor":""}"#)]);
        assert!(b.lookup("v1-g-0", "T").unwrap().is_none());
        let mut b = boundary(vec![http(500, "{}")]);
        assert!(
            b.lookup("v1-g-0", "T").is_err(),
            "an unreadable venue is not proof of absence"
        );
        let mut b = boundary(vec![TransportOutcome::Timeout]);
        assert!(b.lookup("v1-g-0", "T").is_err());
    }

    #[test]
    fn an_order_just_acknowledged_is_never_reported_absent_by_a_lagging_read() {
        let empty = r#"{"orders":[],"cursor":""}"#;
        let mut b = boundary(vec![http(201, ACK), http(200, empty)]);
        b.submit(&entry());
        assert_eq!(
            b.lookup("v1-g-0", "KXNBAGAME-26OCT03MIATOR-MIA")
                .unwrap_err(),
            READ_LAG_AFTER_ACK
        );
        // after the grace the same absence is an anomaly (an error), never silent proof of absence
        let mut b = boundary(vec![http(201, ACK), http(200, empty)]);
        b.submit(&entry());
        b.acked_at
            .insert("v1-g-0".into(), Instant::now() - Duration::from_secs(60));
        let e = b
            .lookup("v1-g-0", "KXNBAGAME-26OCT03MIATOR-MIA")
            .unwrap_err();
        assert!(e.starts_with("ACKED_ORDER_NOT_VISIBLE"));
    }

    #[test]
    fn lookup_returns_venue_fills_with_their_own_ids_and_fees() {
        let listing = r#"{"orders":[{"order_id":"vo-1","client_order_id":"v1-g-0","ticker":"T","status":"executed","fill_count":"4.00","remaining_count":"0.00"}],"cursor":""}"#;
        let fills = r#"{"fills":[{"fill_id":"f-a","order_id":"vo-1","count_fp":"3.00","yes_price_dollars":"0.7800","fee_cost":"0.0100","is_taker":false,"ts":1},{"fill_id":"f-b","order_id":"vo-1","count_fp":"1.00","yes_price_dollars":"0.7800","fee_cost":"0.0100","is_taker":false,"ts":2}],"cursor":""}"#;
        let mut b = boundary(vec![http(200, listing), http(200, fills)]);
        let v = b.lookup("v1-g-0", "T").unwrap().unwrap();
        assert_eq!((v.fill_count, v.remaining_count), (4, 0));
        assert_eq!(
            v.fills
                .iter()
                .map(|f| f.fill_id.as_str())
                .collect::<Vec<_>>(),
            ["f-a", "f-b"]
        );
        assert_eq!(v.fills.iter().map(|f| f.count).sum::<u32>(), 4);
        assert_eq!(v.fills[0].yes_price_centicents, 7800);
        assert!(
            v.fills.iter().all(|f| f.fee_centicents.is_some()),
            "fees are never guessed"
        );
    }
}
