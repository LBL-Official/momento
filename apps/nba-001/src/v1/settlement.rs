//! Authoritative trade completion from exchange evidence.
//!
//! A trade completes only when Kalshi's own account data says so:
//! - every ticker the engine holds has a settlement row whose counts equal the engine's holdings
//!   and whose revenue equals the payout implied by `market_result`; and
//! - every ticker the engine does not hold shows no position on the account.
//!
//! Never inferred from: a closed market, a 99/1 price, ESPN `post`, or the strategy's belief that
//! the game ended. Anything ambiguous becomes an incident (unknown/manual position, correction,
//! malformed response, unsupported precision) and never a completion.
//!
//! Net P&L is cash flow: fills (price, fee) + settlement revenue - settlement fee. All integer
//! centicents; no floating point.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use momento_strategy_nba::live_v1::{Engine, Input};
use momento_strategy_nba::money_v1::dollar_string_to_centicents;
use momento_strategy_nba::quantity::QtyHundredths;
use momento_strategy_nba::{BookSide, OrderRole};
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::wal;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MarketResult {
    Yes,
    No,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row {
    pub ticker: String,
    pub event_ticker: String,
    pub result: MarketResult,
    pub yes_count: i64, // hundredths
    pub no_count: i64,  // hundredths
    pub yes_cost_cc: i64,
    pub no_cost_cc: i64,
    pub revenue_cc: i64,
    pub fee_cc: i64,
    pub settled_time: String,
}

fn text<'a>(v: &'a Value, k: &str) -> Result<&'a str, String> {
    v.get(k)
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| format!("SETTLEMENT_FIELD_MISSING:{k}"))
}

fn one(v: &Value) -> Result<Row, String> {
    let result = match text(v, "market_result")? {
        "yes" => MarketResult::Yes,
        "no" => MarketResult::No,
        other => return Err(format!("SETTLEMENT_RESULT_UNSUPPORTED:{other}")),
    };
    let qty = |k: &str| -> Result<i64, String> {
        QtyHundredths::parse_count_fp(text(v, k)?)
            .map(QtyHundredths::hundredths)
            .map_err(|e| format!("SETTLEMENT_FIELD_BAD:{k}:{e:?}"))
    };
    let usd = |k: &str| -> Result<i64, String> {
        dollar_string_to_centicents(text(v, k)?)
            .map_err(|e| format!("SETTLEMENT_FIELD_BAD:{k}:{e:?}"))
    };
    let revenue_cents = v
        .get("revenue")
        .and_then(Value::as_i64)
        .ok_or("SETTLEMENT_FIELD_MISSING:revenue")?;
    Ok(Row {
        ticker: text(v, "ticker")?.into(),
        event_ticker: text(v, "event_ticker")?.into(),
        result,
        yes_count: qty("yes_count_fp")?,
        no_count: qty("no_count_fp")?,
        yes_cost_cc: usd("yes_total_cost_dollars")?,
        no_cost_cc: usd("no_total_cost_dollars")?,
        revenue_cc: revenue_cents
            .checked_mul(100)
            .ok_or("SETTLEMENT_REVENUE_OVERFLOW")?,
        fee_cc: usd("fee_cost")?,
        settled_time: text(v, "settled_time")?.into(),
    })
}

/// Strict. One malformed row rejects the whole page set: a partial reading must not look complete.
/// Identical repeated rows (a repeated API page) collapse; conflicting rows are an error.
pub fn parse_rows(rows: &[Value]) -> Result<Vec<Row>, String> {
    let mut by_key: BTreeMap<(String, String), Row> = BTreeMap::new();
    for raw in rows {
        let r = one(raw)?;
        let key = (r.ticker.clone(), r.settled_time.clone());
        match by_key.get(&key) {
            Some(prev) if *prev == r => {}
            Some(_) => return Err(format!("SETTLEMENT_CONFLICT:{}", r.ticker)),
            None => {
                by_key.insert(key, r);
            }
        }
    }
    Ok(by_key.into_values().collect())
}

#[derive(Clone, Debug)]
pub enum Verdict {
    /// Feed `input` to the engine.
    Complete { event_id: String, input: Input },
    /// Not yet provable. Carries why, for the Control Room.
    Pending { event_id: String, reason: String },
    /// Needs a human. Never a completion.
    Incident {
        id: String,
        reason: String,
        p0: bool,
    },
}

pub struct Evidence<'a> {
    pub rows: &'a [Row],
    pub positions: &'a [(String, i64)],
    /// Rows settled before the bot existed are not this bot's concern.
    pub genesis_ms: i64,
    /// Tickers whose market the exchange reports as finalized (authoritative expiration).
    pub finalized: &'a BTreeSet<String>,
}

fn fingerprint(rows: &[&Row]) -> String {
    let mut sorted: Vec<_> = rows.to_vec();
    sorted.sort_by(|a, b| a.ticker.cmp(&b.ticker));
    let mut h = Sha256::new();
    for r in sorted {
        h.update(
            format!(
                "{}|{}|{:?}|{}|{}|{}|{}|{}|{}|{}",
                r.ticker,
                r.event_ticker,
                r.result,
                r.yes_count,
                r.no_count,
                r.yes_cost_cc,
                r.no_cost_cc,
                r.revenue_cc,
                r.fee_cc,
                r.settled_time
            )
            .as_bytes(),
        );
    }
    h.finalize()
        .iter()
        .take(8)
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn settled_ms(s: &str) -> Option<i64> {
    chrono::DateTime::parse_from_rfc3339(s)
        .ok()
        .map(|d| d.timestamp_millis())
}

/// Engine completions already recorded, as `event_id -> settlement fingerprint`, read from the WAL
/// so a restart cannot forget them and a later correction is detectable.
pub fn completed_fingerprints(dir: &Path) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    let rows =
        wal::read_rows_matching(dir, |l| l.contains("\"kind\":\"Complete\"")).unwrap_or_default();
    for (_, env, _) in rows {
        if let Input::Complete {
            event_id,
            reconciliation_id,
            ..
        } = env.input
        {
            // The first completion is the one that counted; a later repeat is a no-op in the engine
            // and must not replace the fingerprint used to detect corrections.
            if let Some(fp) = reconciliation_id.rsplit(':').next() {
                out.entry(event_id).or_insert_with(|| fp.to_string());
            }
        }
    }
    out
}

/// Pure. Decides, for every game the engine knows and every settlement row seen, whether the
/// evidence completes a trade, is still pending, or is an incident.
pub fn evaluate(
    engine: &Engine,
    ev: &Evidence,
    completed: &BTreeMap<String, String>,
) -> Vec<Verdict> {
    let mut out = Vec::new();
    let known: BTreeSet<&str> = engine
        .games
        .values()
        .flat_map(|g| g.mapping.tickers.iter().map(String::as_str))
        .collect();
    let recent = |r: &&Row| settled_ms(&r.settled_time).is_none_or(|t| t >= ev.genesis_ms);

    // Settled positions in markets this bot never traded: someone else traded them.
    for r in ev.rows.iter().filter(recent) {
        let nba_like = r.ticker.starts_with("KXNBAGAME") || r.ticker.starts_with("KXNCAAMBGAME");
        if !known.contains(r.ticker.as_str()) && nba_like && (r.yes_count > 0 || r.no_count > 0) {
            out.push(Verdict::Incident {
                id: format!("settle-unknown-{}", r.ticker),
                reason: "UNKNOWN_SETTLED_POSITION: settlement in an unregistered NBA/NCAAB market"
                    .into(),
                p0: true,
            });
        }
    }

    for (event_id, game) in &engine.games {
        let rows: Vec<&Row> = ev
            .rows
            .iter()
            .filter(recent)
            .filter(|r| game.mapping.tickers.iter().any(|t| *t == r.ticker))
            .collect();
        let Some(trade) = game.trade.as_ref() else {
            // Positions or settlements in a registered market the engine never traded.
            if rows.iter().any(|r| r.yes_count > 0 || r.no_count > 0) {
                out.push(Verdict::Incident {
                    id: format!("settle-manual-{event_id}"),
                    reason: "MANUAL_POSITION: settlement in a market with no engine trade".into(),
                    p0: true,
                });
            }
            continue;
        };
        if let Some(done) = completed.get(event_id) {
            // Already complete. Any change to the settlement evidence is a correction to review.
            if !rows.is_empty() && fingerprint(&rows) != *done {
                out.push(Verdict::Incident {
                    id: format!("settle-correction-{event_id}"),
                    reason: "SETTLEMENT_CORRECTION: evidence changed after completion".into(),
                    p0: false,
                });
            }
            continue;
        }
        if trade.completed {
            continue;
        }
        let pending = |reason: &str| Verdict::Pending {
            event_id: event_id.clone(),
            reason: reason.into(),
        };
        let exp = trade.book.exposure();
        let entry_filled: u32 = trade
            .book
            .orders
            .iter()
            .filter(|o| o.spec.role == OrderRole::Entry)
            .map(|o| o.confirmed_filled())
            .sum();
        if entry_filled == 0 {
            continue; // no economics, nothing to complete (never counted)
        }
        if trade.book.orders.iter().any(|o| !o.is_settled()) {
            out.push(pending("ORDERS_NOT_SETTLED"));
            continue;
        }
        let held = [
            (trade.book.original.as_str(), exp.original_long),
            (trade.book.opponent.as_str(), exp.opponent_long),
        ];
        // Precision / unit sanity before anything else.
        if rows
            .iter()
            .any(|r| r.yes_count % 100 != 0 || r.no_count % 100 != 0)
        {
            out.push(Verdict::Incident {
                id: format!("settle-precision-{event_id}"),
                reason: "UNSUPPORTED_PRECISION: fractional settlement counts".into(),
                p0: true,
            });
            continue;
        }
        let mut bad = None;
        let mut cash: i64 = 0;
        for o in &trade.book.orders {
            for f in &o.fills {
                let gross = i64::from(f.count) * i64::from(f.yes_price_centicents);
                let fee = f.fee_centicents.unwrap_or(0);
                cash += match o.spec.side {
                    BookSide::Bid => -gross - fee,
                    BookSide::Ask => gross - fee,
                };
            }
        }
        if trade
            .book
            .orders
            .iter()
            .flat_map(|o| o.fills.iter())
            .any(|f| f.fee_centicents.is_none())
        {
            out.push(pending("FILL_FEES_UNREAD"));
            continue;
        }
        let mut awaiting = None;
        for (ticker, qty) in held {
            let row = rows.iter().find(|r| r.ticker == ticker);
            let on_account = ev
                .positions
                .iter()
                .find(|(t, _)| t == ticker)
                .map_or(0, |(_, q)| *q);
            match (qty > 0, row) {
                (true, None) => awaiting = Some(format!("AWAITING_SETTLEMENT:{ticker}")),
                (true, Some(r)) => {
                    let held_h = qty * 100;
                    let payout = match r.result {
                        MarketResult::Yes => r.yes_count,
                        MarketResult::No => 0,
                    };
                    if r.yes_count != held_h || r.no_count != 0 {
                        bad = Some(format!(
                            "UNKNOWN_POSITION: {ticker} settled yes={} no={} but engine holds {qty}",
                            r.yes_count, r.no_count
                        ));
                    } else if r.revenue_cc != payout * 100 {
                        bad = Some(format!(
                            "SETTLEMENT_REVENUE_MISMATCH: {ticker} revenue {} != {}",
                            r.revenue_cc,
                            payout * 100
                        ));
                    } else {
                        cash += r.revenue_cc - r.fee_cc;
                    }
                }
                (false, Some(r)) if r.yes_count > 0 || r.no_count > 0 => {
                    bad = Some(format!(
                        "UNKNOWN_POSITION: {ticker} settled with a position but the engine is flat in it"
                    ));
                }
                (false, _) if on_account > 0 => {
                    bad = Some(format!(
                        "UNKNOWN_POSITION: account holds {on_account}/100 of {ticker} but the engine is flat"
                    ));
                }
                (false, _) => {}
            }
        }
        if let Some(reason) = bad {
            out.push(Verdict::Incident {
                id: format!("settle-mismatch-{event_id}"),
                reason,
                p0: true,
            });
            continue;
        }
        if let Some(reason) = awaiting {
            out.push(pending(&reason));
            continue;
        }
        // A trade that is flat (exited, or never held one side) has no settlement row for that
        // side, so the exchange's own finalization of the market is the completion evidence.
        // Being flat, paired, exited, or ESPN-final never completes a trade by itself.
        let unfinalized: Vec<&str> = held
            .iter()
            .filter(|(ticker, qty)| {
                *qty == 0
                    && !rows.iter().any(|r| r.ticker == *ticker)
                    && !ev.finalized.contains(*ticker)
            })
            .map(|(t, _)| *t)
            .collect();
        if !unfinalized.is_empty() {
            out.push(pending(&format!(
                "AWAITING_MARKET_FINALIZATION:{}",
                unfinalized.join(",")
            )));
            continue;
        }
        let fp = fingerprint(&rows);
        out.push(Verdict::Complete {
            event_id: event_id.clone(),
            input: Input::Complete {
                event_id: event_id.clone(),
                net_pnl_centicents: cash,
                initial_contracts: entry_filled,
                reconciliation_id: format!("settle:{event_id}:{fp}"),
            },
        });
    }
    out
}

/// Overnight promotion. Only ever inside 01:00–03:00 America/Los_Angeles with 10 completions, a
/// clean fresh reconciliation, and no entry under construction. The engine re-checks all of it;
/// this guard exists so a refused resize can never stop the supervisor.
pub fn resize_due(
    engine: &Engine,
    now_ms: i64,
    equity_cents: u64,
    snapshot_id: &str,
    observed_ms: i64,
    clean: bool,
) -> Option<Input> {
    use momento_strategy_nba::sizing_epoch::SizingEpochs;
    let epochs = engine.epochs.as_ref()?;
    if !clean || snapshot_id.is_empty() || !epochs.resize_pending() {
        return None;
    }
    let now = chrono::DateTime::from_timestamp_millis(now_ms)?;
    if !SizingEpochs::in_resize_window(now)
        || now_ms < observed_ms
        || now_ms - observed_ms > engine.policy.account_max_age_ms
        || now < epochs.active().effective_at
    {
        return None;
    }
    let constructing = engine
        .games
        .values()
        .filter_map(|g| g.trade.as_ref())
        .any(|t| {
            t.book
                .orders
                .iter()
                .any(|o| o.spec.role == OrderRole::Entry && !o.is_settled())
        });
    if constructing {
        return None;
    }
    Some(Input::Resize {
        equity_cents,
        snapshot_id: snapshot_id.into(),
        observed_ms,
        clean,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v1::testkit::*;
    use serde_json::json;

    const WHEN: &str = "2026-10-04T05:00:00Z";

    fn rows_for(game: &str, result: &str, n: u32, revenue_cents: i64, fee: &str) -> Vec<Value> {
        vec![settle_json(
            &format!("{game}-A"),
            game,
            result,
            &format!("{n}.00"),
            revenue_cents,
            fee,
            WHEN,
        )]
    }

    fn eval(
        p: &crate::v1::pipeline::Pipeline<Rests>,
        dir: &std::path::Path,
        rows: &[Value],
        positions: &[(String, i64)],
    ) -> Vec<Verdict> {
        let parsed = parse_rows(rows).unwrap();
        // Once a game has settled the exchange reports its markets as finalized.
        let finalized: BTreeSet<String> = p
            .engine()
            .games
            .values()
            .flat_map(|g| g.mapping.tickers.iter().cloned())
            .collect();
        evaluate(
            p.engine(),
            &Evidence {
                rows: &parsed,
                positions,
                genesis_ms: 0,
                finalized: &finalized,
            },
            &completed_fingerprints(dir),
        )
    }

    fn complete(
        p: &mut crate::v1::pipeline::Pipeline<Rests>,
        at: &mut i64,
        verdicts: Vec<Verdict>,
    ) -> usize {
        let mut n = 0;
        for v in verdicts {
            if let Verdict::Complete { input, .. } = v {
                feed(p, at, input).unwrap();
                n += 1;
            }
        }
        n
    }

    fn setup(
        tag: &str,
        game: &str,
    ) -> (
        std::path::PathBuf,
        crate::v1::pipeline::Pipeline<Rests>,
        i64,
        u32,
    ) {
        let dir = tmp(tag);
        let mut p = open(&dir, 1);
        let mut at = 1_000i64;
        let (cid, n) = open_trade(&mut p, game, &mut at, 200_000, "snap-1");
        fill(&mut p, &mut at, game, &cid, "f1", n, 78, 7);
        (dir, p, at, n)
    }

    #[test]
    fn winning_settlement_completes_with_exact_cash_flow_pnl() {
        let (dir, mut p, mut at, n) = setup("sw", "G1");
        let v = eval(
            &p,
            &dir,
            &rows_for("G1", "yes", n, i64::from(n) * 100, "0.0000"),
            &[],
        );
        let Verdict::Complete {
            input:
                Input::Complete {
                    net_pnl_centicents,
                    initial_contracts,
                    reconciliation_id,
                    ..
                },
            ..
        } = &v[0]
        else {
            panic!("{v:?}")
        };
        assert_eq!(*initial_contracts, n);
        assert_eq!(
            *net_pnl_centicents,
            i64::from(n) * (10_000 - 7_800) - 7,
            "revenue - cost - fee, centicents"
        );
        assert!(reconciliation_id.starts_with("settle:G1:"));
        assert_eq!(complete(&mut p, &mut at, v), 1);
        let t = p.engine().games["G1"].trade.as_ref().unwrap();
        assert!(t.completed);
        assert_eq!(
            p.engine()
                .epochs
                .as_ref()
                .unwrap()
                .active()
                .completions
                .len(),
            1
        );
    }

    #[test]
    fn losing_settlement_realizes_the_loss() {
        let (dir, mut p, mut at, n) = setup("sl", "G2");
        let v = eval(&p, &dir, &rows_for("G2", "no", n, 0, "0.0000"), &[]);
        let Verdict::Complete {
            input: Input::Complete {
                net_pnl_centicents, ..
            },
            ..
        } = &v[0]
        else {
            panic!("{v:?}")
        };
        assert_eq!(*net_pnl_centicents, -(i64::from(n) * 7_800) - 7);
        assert_eq!(complete(&mut p, &mut at, v), 1);
    }

    #[test]
    fn espn_final_or_a_closed_market_never_completes_without_exchange_evidence() {
        let (dir, mut p, mut at, n) = setup("sd", "G3");
        let t = at + 1;
        feed(&mut p, &mut at, sports("G3", "post", 4, 0, t)).unwrap();
        feed(&mut p, &mut at, quote("G3", 0, 99, 100, t)).unwrap();
        let v = eval(&p, &dir, &[], &[]);
        assert!(v.iter().all(|x| matches!(x, Verdict::Pending { reason, .. } if reason.starts_with("AWAITING_SETTLEMENT"))), "{v:?}");
        assert!(!p.engine().games["G3"].trade.as_ref().unwrap().completed);
        // the row arrives later
        let v = eval(
            &p,
            &dir,
            &rows_for("G3", "yes", n, i64::from(n) * 100, "0.0000"),
            &[],
        );
        assert_eq!(complete(&mut p, &mut at, v), 1);
    }

    #[test]
    fn duplicate_settlement_cannot_complete_twice_even_across_restart() {
        let (dir, mut p, mut at, n) = setup("sdup", "G4");
        let rows = rows_for("G4", "yes", n, i64::from(n) * 100, "0.0000");
        let v = eval(&p, &dir, &rows, &[]);
        assert_eq!(complete(&mut p, &mut at, v), 1);
        assert!(
            eval(&p, &dir, &rows, &[]).is_empty(),
            "already complete: nothing to do"
        );
        // the engine itself also treats a repeated Complete as a no-op
        let again = Input::Complete {
            event_id: "G4".into(),
            net_pnl_centicents: 1,
            initial_contracts: n,
            reconciliation_id: "x".into(),
        };
        feed(&mut p, &mut at, again).unwrap();
        assert_eq!(
            p.engine()
                .epochs
                .as_ref()
                .unwrap()
                .active()
                .completions
                .len(),
            1
        );
        drop(p);
        let p = open(&dir, at + 1);
        assert!(
            p.engine().games["G4"].trade.as_ref().unwrap().completed,
            "completion survives restart"
        );
        assert_eq!(
            p.engine()
                .epochs
                .as_ref()
                .unwrap()
                .active()
                .completions
                .len(),
            1
        );
        assert!(
            eval(&p, &dir, &rows, &[]).is_empty(),
            "restart cannot forget it was completed"
        );
    }

    #[test]
    fn a_fee_correction_after_completion_is_an_incident_not_a_second_completion() {
        let (dir, mut p, mut at, n) = setup("sfee", "G5");
        let v = eval(
            &p,
            &dir,
            &rows_for("G5", "yes", n, i64::from(n) * 100, "0.0000"),
            &[],
        );
        complete(&mut p, &mut at, v);
        let v = eval(
            &p,
            &dir,
            &rows_for("G5", "yes", n, i64::from(n) * 100, "0.0700"),
            &[],
        );
        assert!(
            matches!(&v[..], [Verdict::Incident { reason, p0: false, .. }] if reason.starts_with("SETTLEMENT_CORRECTION")),
            "{v:?}"
        );
        assert_eq!(
            p.engine()
                .epochs
                .as_ref()
                .unwrap()
                .active()
                .completions
                .len(),
            1
        );
    }

    #[test]
    fn unknown_and_manual_positions_are_p0_incidents_never_completions() {
        let (dir, p, _, n) = setup("sunk", "G6");
        // settlement in a market the bot never registered
        let rows = vec![settle_json(
            "KXNBAGAME-26OCT04ZZZYYY-ZZZ",
            "KXNBAGAME-26OCT04ZZZYYY",
            "yes",
            "3.00",
            300,
            "0.0000",
            WHEN,
        )];
        let v = eval(&p, &dir, &rows, &[]);
        assert!(v.iter().any(|x| matches!(x, Verdict::Incident { id, p0: true, .. } if id.starts_with("settle-unknown"))), "{v:?}");
        // settlement count differs from engine holdings
        let rows = rows_for("G6", "yes", n + 1, i64::from(n + 1) * 100, "0.0000");
        let v = eval(&p, &dir, &rows, &[]);
        assert!(v.iter().any(|x| matches!(x, Verdict::Incident { reason, .. } if reason.starts_with("UNKNOWN_POSITION"))), "{v:?}");
        assert!(!v.iter().any(|x| matches!(x, Verdict::Complete { .. })));
        // revenue that does not match the stated result
        let v = eval(&p, &dir, &rows_for("G6", "yes", n, 1, "0.0000"), &[]);
        assert!(v.iter().any(|x| matches!(x, Verdict::Incident { reason, .. } if reason.starts_with("SETTLEMENT_REVENUE_MISMATCH"))), "{v:?}");
        // a B position the engine never took (manual trade) while A settles cleanly
        let v = eval(
            &p,
            &dir,
            &rows_for("G6", "yes", n, i64::from(n) * 100, "0.0000"),
            &[("G6-B".into(), 500)],
        );
        assert!(v.iter().any(|x| matches!(x, Verdict::Incident { reason, .. } if reason.contains("account holds"))), "{v:?}");
    }

    #[test]
    fn manual_activity_in_a_registered_but_untraded_market_is_flagged() {
        let dir = tmp("sman");
        let mut p = open(&dir, 1);
        let mut at = 1_000i64;
        let t = at + 1;
        feed(
            &mut p,
            &mut at,
            Input::Register {
                mapping: momento_strategy_nba::live_v1::Mapping {
                    event_id: "G7".into(),
                    sport: momento_strategy_nba::live_v1::Sport::NBA,
                    tickers: tickers("G7"),
                    espn_event_id: "1".into(),
                    espn_team_ids: ["1".into(), "2".into()],
                    season: "x".into(),
                    membership_evidence: None,
                    both_p5: false,
                    complement_evidence: "f".into(),
                },
            },
        )
        .unwrap();
        let _ = t;
        let v = eval(&p, &dir, &rows_for("G7", "yes", 2, 200, "0.0000"), &[]);
        assert!(
            matches!(&v[..], [Verdict::Incident { id, p0: true, .. }] if id == "settle-manual-G7"),
            "{v:?}"
        );
    }

    #[test]
    fn repeated_pages_collapse_and_malformed_or_conflicting_responses_are_rejected() {
        let good = settle_json("A", "E", "yes", "3.00", 300, "0.0000", WHEN);
        assert_eq!(
            parse_rows(&[good.clone(), good.clone(), good.clone()])
                .unwrap()
                .len(),
            1
        );
        let mut conflict = good.clone();
        conflict["revenue"] = json!(299);
        assert!(
            parse_rows(&[good.clone(), conflict])
                .unwrap_err()
                .starts_with("SETTLEMENT_CONFLICT")
        );
        let mut missing = good.clone();
        missing.as_object_mut().unwrap().remove("revenue");
        assert!(
            parse_rows(&[good.clone(), missing])
                .unwrap_err()
                .contains("revenue")
        );
        let mut bad = good.clone();
        bad["fee_cost"] = json!("0.07x");
        assert!(parse_rows(&[bad]).is_err());
        let mut scalar = good.clone();
        scalar["market_result"] = json!("scalar");
        assert!(
            parse_rows(&[scalar])
                .unwrap_err()
                .starts_with("SETTLEMENT_RESULT_UNSUPPORTED")
        );
        let mut frac = good;
        frac["yes_count_fp"] = json!("3.50");
        let rows = parse_rows(&[frac]).unwrap();
        assert_eq!(
            rows[0].yes_count, 350,
            "fractional counts parse exactly, then block as UNSUPPORTED_PRECISION"
        );
    }

    #[test]
    fn fractional_settlement_is_blocked_not_rounded() {
        let (dir, p, _, n) = setup("sfrac", "G8");
        let mut r = settle_json("G8-A", "G8", "yes", &format!("{n}.50"), 1, "0.0000", WHEN);
        r["revenue"] = json!(i64::from(n) * 100);
        let v = eval(&p, &dir, &[r], &[]);
        assert!(
            matches!(&v[..], [Verdict::Incident { reason, .. }] if reason.starts_with("UNSUPPORTED_PRECISION")),
            "{v:?}"
        );
    }

    #[test]
    fn flat_after_exit_completes_only_when_the_exchange_has_finalized_the_markets() {
        let (e, game, n) = flat_engine();
        let none: BTreeMap<String, String> = BTreeMap::new();
        let both: BTreeSet<String> = [format!("{game}-A"), format!("{game}-B")].into();
        let ev = |pos: &[(String, i64)], fin: &BTreeSet<String>| {
            evaluate(
                &e,
                &Evidence {
                    rows: &[],
                    positions: pos,
                    genesis_ms: 0,
                    finalized: fin,
                },
                &none,
            )
        };
        // a leftover account position contradicts the engine: false-flat guard
        let v = ev(&[(format!("{game}-A"), 300)], &both);
        assert!(
            matches!(&v[..], [Verdict::Incident { p0: true, reason, .. }] if reason.starts_with("UNKNOWN_POSITION")),
            "{v:?}"
        );
        // flat, but the exchange has not finalized the markets: the slot is NOT released
        let v = ev(&[], &BTreeSet::new());
        assert!(
            matches!(&v[..], [Verdict::Pending { reason, .. }] if reason.starts_with("AWAITING_MARKET_FINALIZATION")),
            "exiting/flat is not completion: {v:?}"
        );
        // only one side finalized is still not enough
        let one: BTreeSet<String> = [format!("{game}-A")].into();
        assert!(matches!(&ev(&[], &one)[..], [Verdict::Pending { .. }]));
        // flat and both markets finalized: completes with exit proceeds in the cash flow
        let v = ev(&[], &both);
        let Verdict::Complete {
            input:
                Input::Complete {
                    net_pnl_centicents,
                    initial_contracts,
                    ..
                },
            ..
        } = &v[0]
        else {
            panic!("{v:?}")
        };
        assert_eq!(*initial_contracts, n);
        assert_eq!(*net_pnl_centicents, i64::from(n) * (2_500 - 7_800) - 7 - 11);
    }

    // ---------------- ten-completion epoch path, end to end ----------------

    /// 2026-10-04 18:00Z is 11:00 America/Los_Angeles (PDT). Returns the base for LA day `d`.
    fn day(d: i64) -> i64 {
        chrono::DateTime::parse_from_rfc3339("2026-10-04T18:00:00Z")
            .unwrap()
            .timestamp_millis()
            + d * 86_400_000
    }

    fn finish_trade(
        p: &mut crate::v1::pipeline::Pipeline<Rests>,
        dir: &std::path::Path,
        game: &str,
        at: &mut i64,
        equity: u64,
        snap: &str,
    ) {
        let (cid, n) = open_trade(p, game, at, equity, snap);
        fill(p, at, game, &cid, &format!("{game}-f"), n, 78, 7);
        let v = eval(
            p,
            dir,
            &rows_for(game, "yes", n, i64::from(n) * 100, "0.0000"),
            &[],
        );
        assert_eq!(complete(p, at, v), 1, "{game}");
    }

    fn completions(p: &crate::v1::pipeline::Pipeline<Rests>) -> usize {
        p.engine()
            .epochs
            .as_ref()
            .unwrap()
            .active()
            .completions
            .len()
    }

    #[test]
    fn nine_ten_eleven_completions_and_the_overnight_window() {
        let dir = tmp("epoch");
        let mut p = open(&dir, 1);
        // Day 0: 8 trades (daily admission cap). Day 1: trades 9, 10 (and later an 11th).
        let mut at = day(0);
        for i in 0..8 {
            finish_trade(
                &mut p,
                &dir,
                &format!("D0G{i}"),
                &mut at,
                200_000,
                &format!("s0-{i}"),
            );
            at += 10_000;
        }
        let mut at = day(1);
        finish_trade(&mut p, &dir, "D1G0", &mut at, 200_000, "s1-0");
        assert_eq!(completions(&p), 9);
        assert!(
            !p.engine().epochs.as_ref().unwrap().resize_pending(),
            "9 completions: no promotion"
        );

        // restart after 9: nothing lost, still not pending
        drop(p);
        let mut p = open(&dir, at + 1);
        assert_eq!(completions(&p), 9);

        at += 10_000;
        finish_trade(&mut p, &dir, "D1G1", &mut at, 200_000, "s1-1");
        assert_eq!(completions(&p), 10);
        assert!(p.engine().epochs.as_ref().unwrap().resize_pending());

        // duplicate delivery of the 10th completion cannot change the count
        let dup = Input::Complete {
            event_id: "D1G1".into(),
            net_pnl_centicents: 0,
            initial_contracts: 1,
            reconciliation_id: "dup".into(),
        };
        feed(&mut p, &mut at, dup).unwrap();
        assert_eq!(completions(&p), 10);

        // restart after 10
        drop(p);
        let mut p = open(&dir, at + 1);
        assert_eq!(completions(&p), 10);
        assert!(p.engine().epochs.as_ref().unwrap().resize_pending());

        // No intraday promotion: 11:00 LA, with a clean fresh snapshot, is refused by the guard AND the engine.
        let noon = day(1) + 3_600_000;
        assert!(resize_due(p.engine(), noon, 250_000, "r-noon", noon, true).is_none());
        let forced = Input::Resize {
            equity_cents: 250_000,
            snapshot_id: "r-noon".into(),
            observed_ms: noon,
            clean: true,
        };
        let mut t = noon;
        assert!(
            feed(&mut p, &mut t, forced).is_err(),
            "engine refuses outside 01:00-03:00 LA"
        );
        assert_eq!(p.engine().epochs.as_ref().unwrap().active().number, 1);

        // 11th trade completes before the window and stays in epoch 1 (trade 11 -> epoch 1 count 11).
        let mut a2 = day(1) + 7_200_000;
        finish_trade(&mut p, &dir, "D1G2", &mut a2, 200_000, "s1-2");
        assert_eq!(completions(&p), 11);
        assert_eq!(
            p.engine().epochs.as_ref().unwrap().active().number,
            1,
            "still epoch 1 until the window"
        );

        // Exact LA boundaries. 2026-10-05 07:59:59Z = 00:59:59 PDT (closed); 08:00:00Z = 01:00:00 (open).
        let la = |s: &str| {
            chrono::DateTime::parse_from_rfc3339(s)
                .unwrap()
                .timestamp_millis()
        };
        for (when, open_expected) in [
            ("2026-10-06T07:59:59Z", false),
            ("2026-10-06T08:00:00Z", true),
            ("2026-10-06T09:59:59Z", true),
            ("2026-10-06T10:00:00Z", false),
        ] {
            let ms = la(when);
            assert_eq!(
                resize_due(p.engine(), ms, 250_000, "r", ms, true).is_some(),
                open_expected,
                "{when}"
            );
        }
        // A deposit shows up as higher equity; the promotion uses reconciled equity, inside the window.
        let ms = la("2026-10-06T08:30:00Z");
        let resize =
            resize_due(p.engine(), ms, 250_000, "recon-night", ms, true).expect("inside window");
        assert!(
            resize_due(p.engine(), ms, 250_000, "recon-night", ms, false).is_none(),
            "unclean recon never promotes"
        );
        assert!(
            resize_due(p.engine(), ms, 250_000, "recon-night", ms - 130_000, true).is_none(),
            "a snapshot older than two reconciliation cycles never promotes"
        );
        assert!(
            resize_due(p.engine(), ms, 250_000, "recon-night", ms - 60_000, true).is_some(),
            "a snapshot one cycle old is acceptable (the account is read every 60 s)"
        );
        let mut t = ms;
        feed(&mut p, &mut t, resize).unwrap();
        let ep = p.engine().epochs.as_ref().unwrap();
        assert_eq!(ep.active().number, 2);
        assert_eq!(ep.active().starting_equity_cents, 250_000);
        assert_eq!(
            ep.active().trade_budget_cents,
            15_000,
            "6% of the reconciled equity"
        );
        assert_eq!(
            ep.active().completions.len(),
            0,
            "new epoch counts from zero"
        );

        // restart after promotion keeps epoch 2 and does not promote again
        drop(p);
        let p = open(&dir, t + 1);
        assert_eq!(p.engine().epochs.as_ref().unwrap().active().number, 2);
        assert!(
            resize_due(p.engine(), ms + 1000, 300_000, "again", ms + 1000, true).is_none(),
            "needs 10 new completions"
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_deposit_before_the_threshold_does_not_promote_early() {
        let dir = tmp("epoch-dep");
        let mut p = open(&dir, 1);
        let mut at = day(0);
        for i in 0..8 {
            finish_trade(
                &mut p,
                &dir,
                &format!("P{i}"),
                &mut at,
                200_000,
                &format!("s-{i}"),
            );
            at += 10_000;
        }
        // 8 completions, deposit makes equity 10x higher, inside the window: still no promotion.
        let ms = chrono::DateTime::parse_from_rfc3339("2026-10-05T08:30:00Z")
            .unwrap()
            .timestamp_millis();
        assert!(resize_due(p.engine(), ms, 2_000_000, "dep", ms, true).is_none());
        let mut t = ms;
        let forced = Input::Resize {
            equity_cents: 2_000_000,
            snapshot_id: "dep".into(),
            observed_ms: ms,
            clean: true,
        };
        assert!(feed(&mut p, &mut t, forced).is_err());
        assert_eq!(
            p.engine()
                .epochs
                .as_ref()
                .unwrap()
                .active()
                .trade_budget_cents,
            12_000
        );
        std::fs::remove_dir_all(&dir).ok();
    }
}
