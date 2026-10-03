//! Paginated V1 account reconciliation. GET-only. Never invents equity.

use std::path::Path;

use momento_kalshi::{
    BALANCE_PATH, FILLS_PATH, KalshiEnvironment, KalshiHttpRequest, KalshiTransport, ORDERS_PATH,
    POSITIONS_PATH, ProductionObserveTransport, TransportOutcome, credentials_from_secret_file,
    redact_secrets,
};
use momento_strategy_nba::money_v1::{MoneyParseError, reconcile_balance_centicents};
use momento_strategy_nba::portfolio_v1::AccountSnapshot;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::account::SHARDS;

const SETTLEMENTS_PATH: &str = "/trade-api/v2/portfolio/settlements";

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ShardCash {
    pub exchange_index: i64,
    pub cash_cents: Option<i64>,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ReconReport {
    pub observed_ms: i64,
    pub ok: bool,
    pub error: Option<String>,
    pub snapshot: Option<AccountSnapshot>,
    pub cash_cents: Option<i64>,
    pub cash_centicents: Option<i64>,
    pub portfolio_value_cents: Option<i64>,
    pub equity_cents: Option<i64>,
    pub equity_centicents: Option<i64>,
    pub equity_formula: &'static str,
    pub shard_cash: Vec<ShardCash>,
    pub position_rows: usize,
    pub resting_orders: usize,
    pub fills: usize,
    pub position_qty_hundredths: Option<i64>,
    pub fractional_holdings: bool,
    pub settlements: usize,
    pub pages_read: usize,
    pub non_get_sent: bool,
    /// True only when cash and portfolio_value were proven disjoint.
    pub fields_disjoint: bool,
    /// Raw evidence kept for settlement/flatness checks. Never serialized into ledgers.
    #[serde(skip)]
    pub positions: Vec<(String, i64)>,
    #[serde(skip)]
    pub settlement_rows: Vec<Value>,
}

pub struct Reconciler {
    transport: Option<ProductionObserveTransport>,
    load_error: Option<String>,
    /// Only settlements at or after this unix time are fetched (bounds the page count).
    pub settlement_min_ts: Option<i64>,
}

impl Reconciler {
    pub fn from_secret_file(path: Option<&Path>) -> Self {
        let Some(path) = path else {
            return Self {
                transport: None,
                load_error: Some("MOMENTO_KALSHI_SECRET_FILE unset".into()),
                settlement_min_ts: None,
            };
        };
        match credentials_from_secret_file(KalshiEnvironment::Production, path)
            .and_then(ProductionObserveTransport::production)
        {
            Ok(t) => Self {
                transport: Some(t),
                load_error: None,
                settlement_min_ts: None,
            },
            Err(e) => Self {
                transport: None,
                load_error: Some(redact_secrets(&e.to_string())),
                settlement_min_ts: None,
            },
        }
    }

    /// The account's real API tier and per-endpoint token costs (both GET, read-only).
    pub fn account_limits(&mut self) -> Result<(Value, Option<Value>), String> {
        let Some(t) = self.transport.as_mut() else {
            return Err(self
                .load_error
                .clone()
                .unwrap_or_else(|| "no transport".into()));
        };
        let limits = Self::get(t, "/trade-api/v2/account/limits")?;
        let costs = Self::get(t, "/trade-api/v2/account/endpoint_costs").ok();
        Ok((limits, costs))
    }

    fn get(t: &mut ProductionObserveTransport, path: &str) -> Result<Value, String> {
        match t.execute(KalshiHttpRequest {
            method: "GET".into(),
            path: path.into(),
            body: None,
        }) {
            TransportOutcome::Http { status: 200, body } => {
                serde_json::from_str(&body).map_err(|e| format!("json: {e}"))
            }
            TransportOutcome::Http { status, body } => Err(format!(
                "HTTP {status} {}: {}",
                path.split('?').next().unwrap_or(path),
                redact_secrets(&body.chars().take(120).collect::<String>())
            )),
            TransportOutcome::Timeout => Err(format!("timeout {path}")),
        }
    }

    fn paged(
        t: &mut ProductionObserveTransport,
        base: &str,
        key: &str,
        pages: &mut usize,
    ) -> Result<Vec<Value>, String> {
        Self::paged_with(&mut |path| Self::get(t, path), base, key, pages)
    }

    /// Any page failure, a repeated cursor, or too many pages is an error. Never a partial list.
    fn paged_with(
        fetch: &mut dyn FnMut(&str) -> Result<Value, String>,
        base: &str,
        key: &str,
        pages: &mut usize,
    ) -> Result<Vec<Value>, String> {
        let mut out = Vec::new();
        let mut cursor: Option<String> = None;
        let mut seen = std::collections::BTreeSet::new();
        for _ in 0..40 {
            *pages += 1;
            let path = match &cursor {
                Some(c) => {
                    if base.contains('?') {
                        format!("{base}&cursor={c}")
                    } else {
                        format!("{base}?cursor={c}")
                    }
                }
                None => base.to_string(),
            };
            let v = fetch(&path)?;
            match v.get(key) {
                Some(a) if a.is_array() => out.extend(a.as_array().unwrap().iter().cloned()),
                // Kalshi omits or nulls an empty list; anything else is a malformed page.
                Some(a) if !a.is_null() => return Err(format!("{base}: '{key}' is not a list")),
                _ => {}
            }
            match v
                .get("cursor")
                .and_then(|c| c.as_str())
                .filter(|c| !c.is_empty())
            {
                Some(next) => {
                    if !seen.insert(next.to_string()) {
                        return Err(format!("{base}: pagination cursor repeated"));
                    }
                    cursor = Some(next.to_string());
                }
                None => return Ok(out),
            }
        }
        Err(format!("{base}: pagination exceeded 40 pages"))
    }

    pub fn reconcile(&mut self, now_ms: i64, snapshot_id: String) -> ReconReport {
        let mut report = ReconReport {
            observed_ms: now_ms,
            ok: false,
            error: self.load_error.clone(),
            snapshot: None,
            cash_cents: None,
            cash_centicents: None,
            portfolio_value_cents: None,
            equity_cents: None,
            equity_centicents: None,
            equity_formula: "UNAVAILABLE_UNTIL_DISJOINT",
            shard_cash: Vec::new(),
            position_rows: 0,
            resting_orders: 0,
            fills: 0,
            position_qty_hundredths: None,
            fractional_holdings: false,
            settlements: 0,
            pages_read: 0,
            non_get_sent: false,
            fields_disjoint: false,
            positions: Vec::new(),
            settlement_rows: Vec::new(),
        };
        let Some(t) = self.transport.as_mut() else {
            return report;
        };
        let mut errors = Vec::new();
        match Self::get(t, &crate::account::trading_balance_path()) {
            Ok(v) => {
                let dollars = v.get("balance_dollars").and_then(|x| x.as_str());
                match v.get("balance").and_then(|x| x.as_i64()) {
                    Some(cents) => match reconcile_balance_centicents(cents, dollars) {
                        Ok(cc) => {
                            report.cash_centicents = Some(cc);
                            if cc % 100 == 0 {
                                report.cash_cents = Some(cc / 100);
                            }
                        }
                        Err(MoneyParseError::UnitMismatch {
                            cents,
                            dollars_cents,
                        }) => {
                            errors.push(format!(
                                "BALANCE_UNIT_MISMATCH cents={cents} dollars_cents={dollars_cents}"
                            ));
                        }
                        Err(e) => errors.push(format!("BALANCE_PARSE:{e:?}")),
                    },
                    None => errors.push("BALANCE_MISSING".into()),
                }
                report.portfolio_value_cents = v.get("portfolio_value").and_then(|x| x.as_i64());
            }
            Err(e) => errors.push(e),
        }
        for shard in SHARDS {
            match Self::get(t, &format!("{BALANCE_PATH}?exchange_index={shard}")) {
                Ok(v) => {
                    let cents = v.get("balance").and_then(|x| x.as_i64());
                    report.shard_cash.push(ShardCash {
                        exchange_index: shard,
                        cash_cents: cents,
                        error: None,
                    });
                }
                Err(e) => report.shard_cash.push(ShardCash {
                    exchange_index: shard,
                    cash_cents: None,
                    error: Some(e),
                }),
            }
        }
        if report.shard_cash.iter().any(|s| s.cash_cents.is_none()) {
            errors.push("SHARD_CASH_UNREAD".into());
        }
        match Self::paged(
            t,
            &format!("{POSITIONS_PATH}?limit=200"),
            "market_positions",
            &mut report.pages_read,
        ) {
            Ok(rows) => {
                report.position_rows = rows.len();
                let mut total = 0i64;
                let mut frac = false;
                for row in &rows {
                    if let (Some(tk), Some(raw)) = (
                        row.get("ticker").and_then(|x| x.as_str()),
                        row.get("position_fp")
                            .or_else(|| row.get("position"))
                            .and_then(|x| x.as_str()),
                    ) && let Ok(q) =
                        momento_strategy_nba::quantity::QtyHundredths::parse_count_fp(raw)
                    {
                        report.positions.push((tk.to_string(), q.hundredths()));
                    }
                    if let Some(raw) = row
                        .get("position_fp")
                        .or_else(|| row.get("position"))
                        .and_then(|x| x.as_str())
                    {
                        match momento_strategy_nba::quantity::QtyHundredths::parse_count_fp(raw) {
                            Ok(q) => {
                                if !q.is_whole() {
                                    frac = true;
                                }
                                total = total.saturating_add(q.hundredths());
                            }
                            Err(_) => errors.push(format!("POSITION_QTY_UNREAD:{raw}")),
                        }
                    }
                }
                report.position_qty_hundredths = Some(total);
                report.fractional_holdings = frac;
            }
            Err(e) => errors.push(e),
        }
        match Self::paged(
            t,
            &format!("{ORDERS_PATH}?status=resting&limit=200"),
            "orders",
            &mut report.pages_read,
        ) {
            Ok(rows) => report.resting_orders = rows.len(),
            Err(e) => errors.push(e),
        }
        match Self::paged(
            t,
            &format!("{FILLS_PATH}?limit=200"),
            "fills",
            &mut report.pages_read,
        ) {
            Ok(rows) => report.fills = rows.len(),
            Err(e) => errors.push(e),
        }
        let settle_path = match self.settlement_min_ts {
            Some(ts) => format!("{SETTLEMENTS_PATH}?limit=200&min_ts={ts}"),
            None => format!("{SETTLEMENTS_PATH}?limit=200"),
        };
        match Self::paged(t, &settle_path, "settlements", &mut report.pages_read) {
            Ok(rows) => {
                report.settlements = rows.len();
                report.settlement_rows = rows;
            }
            Err(e) => errors.push(format!("settlements:{e}")),
        }

        // Equity = cash + position value only after those fields are present
        // and not the same integer (which would imply double-counting a total).
        // Cash is exact centicents from balance_dollars; never a configured $20.
        if let (Some(cash_cc), Some(pv)) = (report.cash_centicents, report.portfolio_value_cents) {
            let pv_cc = pv.saturating_mul(100);
            if cash_cc == pv_cc && report.position_rows > 0 {
                errors.push("CASH_EQUALS_PORTFOLIO_VALUE_WHILE_POSITIONS_OPEN".into());
            } else if let Some(eq_cc) = cash_cc.checked_add(pv_cc) {
                report.fields_disjoint = true;
                report.equity_formula = "cash_centicents + portfolio_value_cents*100";
                report.equity_centicents = Some(eq_cc);
                report.equity_cents = Some(eq_cc.div_euclid(100));
            } else {
                errors.push("EQUITY_OVERFLOW".into());
            }
        } else if let Some(cash_cc) = report.cash_centicents {
            if report.position_rows == 0 && report.portfolio_value_cents.unwrap_or(0) == 0 {
                report.fields_disjoint = true;
                report.equity_formula = "cash_centicents_no_open_positions";
                report.equity_centicents = Some(cash_cc);
                report.equity_cents = Some(cash_cc.div_euclid(100));
            } else {
                errors.push("POSITION_VALUE_UNAVAILABLE".into());
            }
        }

        report.non_get_sent = t.non_get_was_sent();
        if report.non_get_sent {
            errors.push("NON_GET_SENT".into());
        }
        report.ok = errors.is_empty() && report.equity_centicents.is_some();
        report.error = if errors.is_empty() {
            None
        } else {
            Some(errors.join("; "))
        };
        if report.ok
            && let Some(eq_cc) = report.equity_centicents
        {
            // Reservations are not an exchange field. Keep 0 until the
            // local outbox supplies them. Do not invent a reserve.
            report.snapshot = Some(AccountSnapshot {
                id: snapshot_id,
                observed_ms: now_ms,
                cash: report.cash_centicents.unwrap_or(0),
                position_value: report
                    .portfolio_value_cents
                    .unwrap_or(0)
                    .saturating_mul(100),
                reconciled: true,
                net_external_flows: 0,
                reserved_cash: 0,
            });
            let _ = eq_cc;
        }
        report
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::money_v1::dollar_string_to_centicents;

    fn page(rows: &[u32], cursor: &str) -> Value {
        serde_json::json!({"fills": rows, "cursor": cursor})
    }

    #[test]
    fn pagination_reads_every_page_in_order() {
        let mut n = 0usize;
        let mut calls = Vec::new();
        let mut f = |p: &str| -> Result<Value, String> {
            calls.push(p.to_string());
            n += 1;
            Ok(match n {
                1 => page(&[1, 2], "c1"),
                2 => page(&[3], "c2"),
                _ => page(&[4], ""),
            })
        };
        let mut pages = 0;
        let rows = Reconciler::paged_with(&mut f, "/x?limit=2", "fills", &mut pages).unwrap();
        assert_eq!(rows.len(), 4);
        assert_eq!(pages, 3);
        assert_eq!(calls[1], "/x?limit=2&cursor=c1");
    }

    #[test]
    fn pagination_failure_never_returns_a_partial_list() {
        let mut n = 0;
        let mut f = |_: &str| -> Result<Value, String> {
            n += 1;
            if n == 2 {
                Err("HTTP 500".into())
            } else {
                Ok(page(&[1], "c"))
            }
        };
        let mut pages = 0;
        assert!(Reconciler::paged_with(&mut f, "/x", "fills", &mut pages).is_err());
    }

    #[test]
    fn repeated_cursor_and_malformed_page_are_errors() {
        let mut f = |_: &str| -> Result<Value, String> { Ok(page(&[1], "same")) };
        let mut pages = 0;
        let e = Reconciler::paged_with(&mut f, "/x", "fills", &mut pages).unwrap_err();
        assert!(e.contains("cursor repeated"), "{e}");
        assert_eq!(pages, 2, "stops at the first repeat, not after 40 pages");
        let mut g = |_: &str| -> Result<Value, String> { Ok(serde_json::json!({"fills": "oops"})) };
        assert!(Reconciler::paged_with(&mut g, "/x", "fills", &mut 0).is_err());
        let mut h = |_: &str| -> Result<Value, String> { Ok(serde_json::json!({"fills": null})) };
        assert!(
            Reconciler::paged_with(&mut h, "/x", "fills", &mut 0)
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn missing_secret_is_unread_not_zero() {
        let mut r = Reconciler::from_secret_file(None);
        let report = r.reconcile(1, "s".into());
        assert!(!report.ok);
        assert!(report.equity_cents.is_none());
        assert_eq!(report.cash_cents, None);
    }

    #[test]
    fn example_budgets_are_not_defaults() {
        assert_eq!(dollar_string_to_centicents("20.00").unwrap(), 200_000);
        assert_eq!(
            dollar_string_to_centicents("20000.00").unwrap(),
            200_000_000
        );
    }
}

#[cfg(test)]
mod shard_scope_tests {
    #[test]
    fn capital_is_read_only_from_the_trading_shard() {
        assert_eq!(crate::account::TRADING_SHARD, 3);
        assert!(
            crate::account::trading_balance_path().ends_with("?exchange_index=3"),
            "the authoritative balance must be shard-scoped"
        );
    }
}
