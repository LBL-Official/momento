//! Fee-model verification against the live series metadata. The pairing-vs-exit economics and
//! every reservation depend on the fee model, so a fee type or multiplier the binary does not
//! model blocks new entries; it is never estimated.

use crate::public::SeriesInfo;
use momento_strategy_nba::fees::multiplier_milli;
use momento_strategy_nba::{FeeModel, FeeType};

/// Longest the metadata may go unread (after one good read) before entries are blocked.
pub const MAX_UNVERIFIED_MS: i64 = 6 * 3_600_000;
pub const VERIFY_EVERY_MS: i64 = 600_000;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FeeVerdict {
    Verified,
    Mismatch(String),
}

pub fn verify(model: &FeeModel, series: &SeriesInfo) -> FeeVerdict {
    let Some(raw) = series.fee_type.as_deref() else {
        return FeeVerdict::Mismatch("FEE_TYPE_MISSING".into());
    };
    let Some(published) = FeeType::parse(raw) else {
        return FeeVerdict::Mismatch(format!("FEE_TYPE_UNSUPPORTED:{raw}"));
    };
    let Some(milli) = multiplier_milli(&series.fee_multiplier_raw) else {
        return FeeVerdict::Mismatch(format!(
            "FEE_MULTIPLIER_UNREADABLE:{}",
            series.fee_multiplier_raw
        ));
    };
    if published != model.fee_type || milli != model.multiplier_milli {
        return FeeVerdict::Mismatch(format!(
            "FEE_MODEL_MISMATCH: published {published:?} x{milli}/1000, binary models {:?} x{}/1000",
            model.fee_type, model.multiplier_milli
        ));
    }
    FeeVerdict::Verified
}

/// What the supervisor tracks between reads.
#[derive(Clone, Debug, Default)]
pub struct FeeVerifier {
    pub last_ok_ms: Option<i64>,
    pub last_attempt_ms: i64,
    pub last_error: Option<String>,
    pub mismatch: Option<String>,
}

/// What the supervisor must do about the engine's portfolio state.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FeeAction {
    None,
    /// P0 NoNewEntries: the published fee schedule is not the one the binary models.
    RaiseMismatch(String),
    /// P1 NoNewEntries: the schedule has not been verified recently enough.
    RaiseUnverified(String),
    /// Verified again: clear both incidents.
    Clear,
}

impl FeeVerifier {
    pub fn due(&self, now: i64) -> bool {
        self.last_attempt_ms == 0 || now - self.last_attempt_ms >= VERIFY_EVERY_MS
    }

    pub fn observe(
        &mut self,
        now: i64,
        model: &FeeModel,
        read: Result<SeriesInfo, String>,
    ) -> FeeAction {
        self.last_attempt_ms = now;
        match read {
            Ok(series) => match verify(model, &series) {
                FeeVerdict::Verified => {
                    self.last_ok_ms = Some(now);
                    self.last_error = None;
                    self.mismatch = None;
                    FeeAction::Clear
                }
                FeeVerdict::Mismatch(why) => {
                    self.last_error = None;
                    self.mismatch = Some(why.clone());
                    FeeAction::RaiseMismatch(why)
                }
            },
            Err(e) => {
                self.last_error = Some(e.chars().take(160).collect());
                let stale = self.last_ok_ms.is_none_or(|t| now - t > MAX_UNVERIFIED_MS);
                if stale && self.mismatch.is_none() {
                    FeeAction::RaiseUnverified("FEE_UNVERIFIED: metadata unreadable".into())
                } else {
                    FeeAction::None
                }
            }
        }
    }

    pub fn status(&self, now: i64) -> serde_json::Value {
        serde_json::json!({
            "state": if self.mismatch.is_some() { "MISMATCH" } else if self.last_ok_ms.is_some() { "VERIFIED" } else { "UNVERIFIED" },
            "mismatch": self.mismatch,
            "last_verified_age_ms": self.last_ok_ms.map_or(serde_json::json!("UNAVAILABLE"), |t| serde_json::json!(now - t)),
            "last_error": self.last_error,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::public::parse_series;
    use momento_strategy_nba::{BalancePrecision, Liquidity};

    /// KXNBAGAME series metadata as published by the exchange (read 2026-10-03, last_updated_ts
    /// 2026-10-01T21:46:09Z), trimmed to the fee-relevant fields.
    const LIVE_SERIES: &str = r#"{"series":{"category":"Sports","exchange_index":3,"fee_multiplier":1,
        "fee_type":"quadratic_with_maker_fees","frequency":"custom","last_updated_ts":"2026-10-01T21:46:09.531729Z",
        "product_metadata":{"scope":"Game"},"ticker":"KXNBAGAME","title":"NBA Game"}}"#;

    fn model() -> FeeModel {
        FeeModel::new(
            FeeType::QuadraticWithMakerFees,
            1000,
            BalancePrecision::Cent,
        )
    }

    fn series(json: &str) -> SeriesInfo {
        parse_series("KXNBAGAME", &serde_json::from_str(json).unwrap()).unwrap()
    }

    #[test]
    fn the_live_kxnbagame_metadata_matches_the_binary_model() {
        assert_eq!(verify(&model(), &series(LIVE_SERIES)), FeeVerdict::Verified);
    }

    #[test]
    fn a_changed_unknown_or_unreadable_schedule_never_verifies() {
        for (json, why) in [
            (
                LIVE_SERIES.replace("\"fee_multiplier\":1", "\"fee_multiplier\":0.5"),
                "MISMATCH",
            ),
            (
                LIVE_SERIES.replace("quadratic_with_maker_fees", "quadratic"),
                "MISMATCH",
            ),
            (
                LIVE_SERIES.replace("quadratic_with_maker_fees", "dynamic_surge"),
                "UNSUPPORTED",
            ),
            (
                LIVE_SERIES.replace("\"fee_multiplier\":1", "\"fee_multiplier\":\"abc\""),
                "UNREADABLE",
            ),
            (
                LIVE_SERIES.replace("\"fee_type\":\"quadratic_with_maker_fees\",", ""),
                "MISSING",
            ),
        ] {
            match verify(&model(), &series(&json)) {
                FeeVerdict::Mismatch(m) => assert!(m.contains(why), "{m} should contain {why}"),
                FeeVerdict::Verified => panic!("must not verify: {json}"),
            }
        }
    }

    #[test]
    fn the_model_reproduces_the_exchange_fee_on_a_recorded_fill() {
        // Fill recorded from the exchange (kalshi_boundary fixture): 3 contracts, maker, 78c,
        // fee_cost 0.0100 dollars = 100 centicents.
        let m = model();
        assert_eq!(
            m.order_fee_centicents(Liquidity::Maker, 3, 78).unwrap(),
            100
        );
        // Taker coefficient is 4x the maker coefficient: 1 contract at 50c = ceil(0.07*0.25) = 2c.
        assert_eq!(
            m.order_fee_centicents(Liquidity::Taker, 1, 50).unwrap(),
            200
        );
        assert_eq!(
            m.order_fee_centicents(Liquidity::Maker, 1, 50).unwrap(),
            100
        );
    }

    #[test]
    fn verifier_blocks_on_mismatch_blocks_when_stale_and_clears_on_recovery() {
        let mut v = FeeVerifier::default();
        let good = || Ok(series(LIVE_SERIES));
        assert_eq!(v.observe(1_000, &model(), good()), FeeAction::Clear);
        // a transient read failure after a good read does not block
        assert_eq!(
            v.observe(2_000, &model(), Err("timeout".into())),
            FeeAction::None
        );
        // unreadable for longer than the bound blocks
        let late = 1_000 + MAX_UNVERIFIED_MS + 1;
        assert!(matches!(
            v.observe(late, &model(), Err("timeout".into())),
            FeeAction::RaiseUnverified(_)
        ));
        // a published change blocks as a mismatch
        let changed = series(&LIVE_SERIES.replace("\"fee_multiplier\":1", "\"fee_multiplier\":2"));
        assert!(matches!(
            v.observe(late + 1, &model(), Ok(changed)),
            FeeAction::RaiseMismatch(_)
        ));
        assert_eq!(v.status(late + 2)["state"], "MISMATCH");
        // verified again clears
        assert_eq!(v.observe(late + 3, &model(), good()), FeeAction::Clear);
        assert_eq!(v.status(late + 4)["state"], "VERIFIED");
        // never verified + unreadable at start: blocked
        let mut fresh = FeeVerifier::default();
        assert!(matches!(
            fresh.observe(5, &model(), Err("dns".into())),
            FeeAction::RaiseUnverified(_)
        ));
    }
}
