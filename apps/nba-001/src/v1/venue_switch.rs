//! The venue the supervisor hands the pipeline: shadow behaviour for everything, real Kalshi for
//! exactly the trades that were opened while ARMED.
//!
//! * A trade becomes **live** at its first entry submission made while `entries_armed`; that fact is
//!   persisted (fsync) *before* the order leaves, so a restart can never treat a real position as a
//!   shadow one (or the reverse).
//! * Every later order of a live trade (more entry rungs, hedge, emergency exit, cancels, reads) goes
//!   to the exchange for as long as the *management* authority holds. Disarming only blocks new
//!   entries and further entry rungs; it never strands exits.
//! * Trades opened while not armed are shadow trades for their whole life: nothing of theirs is sent.
//!
//! In a default build there is no way to obtain the permit, so `live` stays `None` forever.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use momento_kalshi::{
    KalshiEnvironment, ProductionTradingTransport, credentials_from_secret_file, redact_secrets,
};
use momento_strategy_nba::{OrderEvent, OrderRole, OrderSpec};

use super::kalshi_boundary::KalshiBoundary;
use super::pipeline::{Boundary, VenueBoundary, VenueOrderView};
use crate::venue::{NbaVenue, ProductionPermit};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Authority {
    pub manage_live: bool,
    pub entries_armed: bool,
}

pub struct VenueSwitch {
    pub authority: Authority,
    live_trades: BTreeSet<String>,
    path: PathBuf,
    live: Option<KalshiBoundary<ProductionTradingTransport>>,
    secret: Option<PathBuf>,
    pub live_load_error: Option<String>,
    pub shadow_refusals: u64,
}

fn trade_key(cid: &str) -> &str {
    cid.rsplit_once('-').map(|(k, _)| k).unwrap_or(cid)
}

impl VenueSwitch {
    pub fn open(state_dir: &Path, secret: Option<&Path>) -> Self {
        let path = state_dir.join("live_trades.json");
        let live_trades = std::fs::read(&path)
            .ok()
            .and_then(|b| serde_json::from_slice::<BTreeSet<String>>(&b).ok())
            .unwrap_or_default();
        Self {
            authority: Authority::default(),
            live_trades,
            path,
            live: None,
            secret: secret.map(Path::to_path_buf),
            live_load_error: None,
            shadow_refusals: 0,
        }
    }

    pub fn set_secret(&mut self, secret: Option<&Path>) {
        self.secret = secret.map(Path::to_path_buf);
    }

    pub fn live_trade_count(&self) -> usize {
        self.live_trades.len()
    }

    pub fn has_live_trades(&self) -> bool {
        !self.live_trades.is_empty()
    }

    pub fn live_ready(&self) -> bool {
        self.live.is_some()
    }

    pub fn mutations_sent(&self) -> usize {
        self.live.as_ref().map_or(0, |l| l.mutations_sent())
    }

    /// Build the real boundary. The permit is the only way to get here.
    pub fn connect_live(&mut self, permit: ProductionPermit) {
        if self.live.is_some() {
            return;
        }
        let Some(path) = &self.secret else {
            self.live_load_error = Some("MOMENTO_KALSHI_SECRET_FILE unset".into());
            return;
        };
        match credentials_from_secret_file(KalshiEnvironment::Production, path)
            .and_then(ProductionTradingTransport::production)
        {
            Ok(t) => {
                self.live = Some(KalshiBoundary::new(NbaVenue::production(t, permit)));
                self.live_load_error = None;
            }
            Err(e) => self.live_load_error = Some(redact_secrets(&e.to_string())),
        }
    }

    fn persist(&self) -> Result<(), String> {
        let tmp = self.path.with_extension("tmp");
        let body = serde_json::to_vec(&self.live_trades).map_err(|e| e.to_string())?;
        {
            let mut f = std::fs::File::create(&tmp).map_err(|e| e.to_string())?;
            std::io::Write::write_all(&mut f, &body).map_err(|e| e.to_string())?;
            f.sync_all().map_err(|e| e.to_string())?;
        }
        std::fs::rename(&tmp, &self.path).map_err(|e| e.to_string())?;
        if let Some(dir) = self.path.parent() {
            if let Ok(d) = std::fs::File::open(dir) {
                let _ = d.sync_all();
            }
        }
        Ok(())
    }

    fn refusal(&mut self, reason: &str) -> Boundary {
        self.shadow_refusals += 1;
        Boundary::Events(vec![OrderEvent::LocalRefusal {
            reason: reason.into(),
        }])
    }
}

impl VenueBoundary for VenueSwitch {
    fn submit(&mut self, spec: &OrderSpec) -> Boundary {
        let key = trade_key(&spec.client_order_id).to_string();
        let is_live = self.live_trades.contains(&key);
        match spec.role {
            OrderRole::Entry => {
                if !self.authority.entries_armed || self.live.is_none() {
                    return self.refusal(if is_live {
                        "ENTRIES_NOT_ARMED"
                    } else {
                        "SHADOW_WOULD_SUBMIT"
                    });
                }
                if !is_live {
                    self.live_trades.insert(key.clone());
                    // Durable before the first live order can leave the process.
                    if let Err(e) = self.persist() {
                        self.live_trades.remove(&key);
                        return self.refusal(&format!("LIVE_TRADE_MARK_NOT_DURABLE:{e}"));
                    }
                }
            }
            OrderRole::Hedge | OrderRole::Emergency => {
                if !is_live {
                    return self.refusal("SHADOW_WOULD_SUBMIT");
                }
                if !self.authority.manage_live || self.live.is_none() {
                    return self.refusal("LIVE_BOUNDARY_NOT_AUTHORIZED");
                }
            }
        }
        match self.live.as_mut() {
            Some(l) => l.submit(spec),
            None => self.refusal("LIVE_BOUNDARY_UNAVAILABLE"),
        }
    }

    fn cancel(&mut self, cid: &str, ticker: &str) -> Boundary {
        if !self.live_trades.contains(trade_key(cid)) {
            return Boundary::WouldSubmit;
        }
        match self.live.as_mut() {
            Some(l) if self.authority.manage_live => l.cancel(cid, ticker),
            _ => Boundary::Unknown("LIVE_BOUNDARY_NOT_AUTHORIZED_FOR_CANCEL".into()),
        }
    }

    fn lookup(&mut self, cid: &str, ticker: &str) -> Result<Option<VenueOrderView>, String> {
        if !self.live_trades.contains(trade_key(cid)) {
            return Ok(None);
        }
        match self.live.as_mut() {
            Some(l) => l.lookup(cid, ticker),
            None => Err("LIVE_BOUNDARY_UNAVAILABLE".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::{BookSide, TimeInForce};

    fn spec(cid: &str, role: OrderRole) -> OrderSpec {
        OrderSpec {
            client_order_id: cid.into(),
            role,
            ticker: "KXNBAGAME-X-A".into(),
            side: BookSide::Bid,
            price_cents: 78,
            count: 4,
            tif: TimeInForce::GoodTillCanceled,
            post_only: true,
            reduce_only: false,
            expiration_ts: None,
            cancel_order_on_pause: true,
            subaccount: None,
        }
    }

    fn dir(n: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("vs-{n}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn refused(b: &Boundary, why: &str) -> bool {
        matches!(b, Boundary::Events(v) if matches!(&v[0], OrderEvent::LocalRefusal{reason} if reason == why))
    }

    #[test]
    fn nothing_is_ever_sent_without_a_live_boundary_and_no_trade_turns_live() {
        let d = dir("a");
        let mut s = VenueSwitch::open(&d, None);
        s.authority = Authority {
            manage_live: true,
            entries_armed: true,
        };
        // armed on paper, but no permit-built boundary exists
        let o = s.submit(&spec("v1-g1-0", OrderRole::Entry));
        assert!(refused(&o, "SHADOW_WOULD_SUBMIT"));
        assert!(!s.has_live_trades());
        assert!(refused(
            &s.submit(&spec("v1-g1-1", OrderRole::Hedge)),
            "SHADOW_WOULD_SUBMIT"
        ));
        assert_eq!(s.cancel("v1-g1-0", "T"), Boundary::WouldSubmit);
        assert!(s.lookup("v1-g1-0", "T").unwrap().is_none());
        assert_eq!(s.mutations_sent(), 0);
    }

    #[test]
    fn the_live_marking_survives_a_restart_and_is_read_back() {
        let d = dir("b");
        let mut s = VenueSwitch::open(&d, None);
        s.live_trades.insert("v1-g9".into());
        s.persist().unwrap();
        let s2 = VenueSwitch::open(&d, None);
        assert!(s2.live_trades.contains("v1-g9"));
        // a live trade with no boundary: reads are errors (never "proof of absence"), cancels unknown
        let mut s2 = s2;
        assert!(s2.lookup("v1-g9-0", "T").is_err());
        assert!(matches!(s2.cancel("v1-g9-0", "T"), Boundary::Unknown(_)));
        s2.authority.manage_live = true;
        assert!(refused(
            &s2.submit(&spec("v1-g9-3", OrderRole::Emergency)),
            "LIVE_BOUNDARY_NOT_AUTHORIZED"
        ));
    }

    #[test]
    fn trade_key_strips_only_the_order_index() {
        assert_eq!(
            trade_key("v1-KXNBAGAME-26OCT03MIATOR-4"),
            "v1-KXNBAGAME-26OCT03MIATOR"
        );
    }
}
