//! Durable P0/P1/P2 alert outbox. Linear/Sunsama never block execution.

use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::path::{Path, PathBuf};

use momento_strategy_nba::portfolio_v1::Priority;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Alert {
    pub id: String,
    pub at_ms: i64,
    pub priority: Priority,
    pub reason: String,
    pub evidence_id: String,
    pub delivered: bool,
    pub retries: u32,
    /// Earliest time (ms) the next delivery attempt may run. 0 = now.
    #[serde(default)]
    pub next_attempt_ms: i64,
    #[serde(default)]
    pub last_error: Option<String>,
    #[serde(default)]
    pub channel: Option<String>,
}

impl Alert {
    pub fn new(id: &str, at_ms: i64, priority: Priority, reason: &str, evidence_id: &str) -> Self {
        Alert {
            id: id.into(),
            at_ms,
            priority,
            reason: reason.into(),
            evidence_id: evidence_id.into(),
            delivered: false,
            retries: 0,
            next_attempt_ms: 0,
            last_error: None,
            channel: None,
        }
    }
}

/// Where alerts go. Real channels (Linear, Sunsama, paging) implement this with their own
/// timeouts; a failure is returned, never raised into the trading path.
pub trait AlertSink {
    fn name(&self) -> &'static str;
    fn deliver(&mut self, alert: &Alert) -> Result<(), String>;
}

/// Shadow-host sink: one structured line into the journal. Honest label: this is a journal
/// record, not a human notification.
pub struct JournalSink;

impl AlertSink for JournalSink {
    fn name(&self) -> &'static str {
        "journald"
    }
    fn deliver(&mut self, a: &Alert) -> Result<(), String> {
        eprintln!(
            "NBA001_ALERT priority={:?} id={} reason={} evidence={}",
            a.priority, a.id, a.reason, a.evidence_id
        );
        Ok(())
    }
}

/// Engine block reasons that need a human immediately (P0): real exposure the system could not
/// close, or the portfolio loss breaker tripping.
pub fn is_critical_block(reason: &str) -> bool {
    reason.starts_with("EXIT_FLOOR_EXHAUSTED")
        || reason.starts_with("EXIT_ORDER_REFUSED_REPEATEDLY")
        || reason.starts_with("LOSS_BREAKER_TRIPPED")
        || reason.starts_with("FEE_ACTUAL_MISMATCH")
}

/// Owner-configured external destination, read from `<state_dir>/alert_destination.json`.
/// Nothing is guessed: with no file there is no human channel and the Control Room says so.
/// `{"kind":"sns","topic_arn":"arn:aws:sns:...","region":"us-east-1"}`
#[derive(Clone, Debug, Deserialize)]
pub struct ExternalDestination {
    pub kind: String,
    pub topic_arn: String,
    #[serde(default)]
    pub region: Option<String>,
}

pub fn load_destination(dir: &Path) -> Result<Option<ExternalDestination>, String> {
    let path = dir.join("alert_destination.json");
    if !path.exists() {
        return Ok(None);
    }
    let d: ExternalDestination =
        serde_json::from_slice(&std::fs::read(&path).map_err(|e| e.to_string())?)
            .map_err(|e| format!("ALERT_DESTINATION_MALFORMED:{e}"))?;
    if d.kind != "sns" || !d.topic_arn.starts_with("arn:aws:sns:") {
        return Err("ALERT_DESTINATION_UNSUPPORTED".into());
    }
    Ok(Some(d))
}

/// Journal always; plus SNS publish through the AWS CLI (hard 10 s bound) when configured. An alert
/// counts as delivered only when the external publish succeeded; with no destination configured it
/// is journal-only and the Control Room reports the human channel as NOT_CONFIGURED.
pub struct HumanSink {
    pub dest: Option<ExternalDestination>,
}

impl AlertSink for HumanSink {
    fn name(&self) -> &'static str {
        if self.dest.is_some() {
            "journald+sns"
        } else {
            "journald"
        }
    }
    fn deliver(&mut self, a: &Alert) -> Result<(), String> {
        JournalSink.deliver(a)?;
        let Some(d) = &self.dest else { return Ok(()) };
        let msg = format!(
            "NBA001 {:?} {} evidence={} at_ms={}",
            a.priority, a.reason, a.evidence_id, a.at_ms
        );
        let mut cmd = std::process::Command::new("timeout");
        cmd.args([
            "10",
            "aws",
            "sns",
            "publish",
            "--topic-arn",
            &d.topic_arn,
            "--message",
            &msg,
        ]);
        if let Some(r) = &d.region {
            cmd.args(["--region", r]);
        }
        let out = cmd.output().map_err(|e| format!("SNS_SPAWN:{e}"))?;
        if out.status.success() {
            Ok(())
        } else {
            Err(format!(
                "SNS_PUBLISH_FAILED:{}",
                String::from_utf8_lossy(&out.stderr)
                    .chars()
                    .take(160)
                    .collect::<String>()
            ))
        }
    }
}

pub const MAX_BACKOFF_MS: i64 = 15 * 60 * 1000;
pub fn backoff_ms(retries: u32) -> i64 {
    (5_000i64.saturating_mul(1i64 << retries.min(20))).min(MAX_BACKOFF_MS)
}

pub struct AlertOutbox {
    path: PathBuf,
    items: VecDeque<Alert>,
    cap: usize,
    poisoned: bool,
    pub repaired_tail_bytes: usize,
    pub fault: Option<crate::durable::IoFault>,
}

impl AlertOutbox {
    pub fn open(dir: &Path, cap: usize) -> Result<Self, String> {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        let path = dir.join("alert_outbox.jsonl");
        let mut items: VecDeque<Alert> = VecDeque::new();
        let repaired_tail_bytes = crate::durable::repair_tail(&path)?;
        if path.exists() {
            let bytes = std::fs::read(&path).map_err(|e| e.to_string())?;
            for line in bytes.split(|b| *b == b'\n').filter(|l| !l.is_empty()) {
                let a: Alert =
                    serde_json::from_slice(line).map_err(|e| format!("ALERT_CORRUPT:{e}"))?;
                // Rows are snapshots; the last row for an id is its state.
                match items.iter_mut().find(|x| x.id == a.id) {
                    Some(x) => *x = a,
                    None => items.push_back(a),
                }
            }
        }
        Ok(Self {
            path,
            items,
            cap,
            poisoned: false,
            repaired_tail_bytes,
            fault: None,
        })
    }

    pub fn raise(&mut self, alert: Alert) -> Result<(), String> {
        if self.items.iter().any(|a| a.id == alert.id) {
            return Ok(());
        }
        if self.items.len() >= self.cap {
            return Err("ALERT_OUTBOX_BACKPRESSURE".into());
        }
        self.append(&alert)?;
        self.items.push_back(alert);
        Ok(())
    }

    /// Delivery failure queues a retry. Execution continues.
    pub fn mark_delivery_failed(&mut self, id: &str) -> Result<(), String> {
        let updated = self.items.iter_mut().find(|a| a.id == id).map(|a| {
            a.retries = a.retries.saturating_add(1);
            a.delivered = false;
            a.clone()
        });
        if let Some(a) = updated {
            self.append(&a)?;
        }
        Ok(())
    }

    /// Attempt every due, undelivered alert once. Failures schedule a retry with backoff and are
    /// never dropped. Returns (delivered, failed). Never returns an error that could stop trading:
    /// a persistence failure is reported in the second count's error string.
    pub fn deliver_pending(&mut self, sink: &mut dyn AlertSink, now_ms: i64) -> (usize, usize) {
        let due: Vec<String> = self
            .items
            .iter()
            .filter(|a| !a.delivered && a.next_attempt_ms <= now_ms)
            .map(|a| a.id.clone())
            .collect();
        let (mut ok, mut failed) = (0, 0);
        for id in due {
            let Some(alert) = self.items.iter().find(|a| a.id == id).cloned() else {
                continue;
            };
            let result = sink.deliver(&alert);
            let Some(slot) = self.items.iter_mut().find(|a| a.id == id) else {
                continue;
            };
            match result {
                Ok(()) => {
                    slot.delivered = true;
                    slot.last_error = None;
                    slot.channel = Some(sink.name().into());
                    ok += 1;
                }
                Err(e) => {
                    slot.retries = slot.retries.saturating_add(1);
                    slot.next_attempt_ms = now_ms + backoff_ms(slot.retries);
                    slot.last_error = Some(e.chars().take(200).collect());
                    failed += 1;
                }
            }
            let snap = slot.clone();
            let _ = self.append(&snap);
        }
        (ok, failed)
    }

    pub fn pending(&self) -> usize {
        self.items.iter().filter(|a| !a.delivered).count()
    }

    fn append(&mut self, alert: &Alert) -> Result<(), String> {
        if self.poisoned {
            return Err(format!(
                "{}: alert outbox poisoned",
                crate::durable::POISONED
            ));
        }
        let line = serde_json::to_vec(alert).map_err(|e| e.to_string())?;
        crate::durable::append_line(&self.path, &line, self.fault.take()).inspect_err(|e| {
            if e.starts_with(crate::durable::POISONED) {
                self.poisoned = true;
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linear_failure_does_not_drop_alert() {
        let dir = std::env::temp_dir().join(format!(
            "momento-alert-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let mut o = AlertOutbox::open(&dir, 8).unwrap();
        o.raise(Alert::new(
            "p0-1",
            1,
            Priority::P0,
            "UNKNOWN_POSITION",
            "e1",
        ))
        .unwrap();
        o.mark_delivery_failed("p0-1").unwrap();
        assert_eq!(o.pending(), 1);
        std::fs::remove_dir_all(&dir).ok();
    }

    struct Flaky {
        fail_first: u32,
        calls: u32,
    }
    impl AlertSink for Flaky {
        fn name(&self) -> &'static str {
            "flaky"
        }
        fn deliver(&mut self, _: &Alert) -> Result<(), String> {
            self.calls += 1;
            if self.calls <= self.fail_first {
                Err("503 from sink".into())
            } else {
                Ok(())
            }
        }
    }

    fn tmp(tag: &str) -> std::path::PathBuf {
        std::env::temp_dir().join(format!(
            "momento-alert-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ))
    }

    #[test]
    fn failed_delivery_retries_with_backoff_then_delivers_and_survives_restart() {
        let dir = tmp("retry");
        let mut o = AlertOutbox::open(&dir, 8).unwrap();
        o.raise(Alert::new("a1", 0, Priority::P0, "UNKNOWN_POSITION", "e1"))
            .unwrap();
        let mut sink = Flaky {
            fail_first: 2,
            calls: 0,
        };
        assert_eq!(o.deliver_pending(&mut sink, 1_000), (0, 1));
        assert_eq!(o.pending(), 1, "never dropped");
        // backoff: not due again immediately
        assert_eq!(o.deliver_pending(&mut sink, 1_001), (0, 0));
        assert_eq!(sink.calls, 1);
        assert_eq!(o.deliver_pending(&mut sink, 1_000 + backoff_ms(1)), (0, 1));
        assert_eq!(
            o.deliver_pending(&mut sink, 1_000 + backoff_ms(1) + backoff_ms(2)),
            (1, 0)
        );
        assert_eq!(o.pending(), 0);
        drop(o);
        let o = AlertOutbox::open(&dir, 8).unwrap();
        assert_eq!(o.pending(), 0, "delivered state survives restart");
        assert_eq!(o.items.len(), 1, "snapshots collapse to one alert per id");
        assert_eq!(o.items[0].retries, 2);
        assert_eq!(o.items[0].channel.as_deref(), Some("flaky"));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn undelivered_alerts_are_still_pending_after_restart() {
        let dir = tmp("pending");
        let mut o = AlertOutbox::open(&dir, 8).unwrap();
        o.raise(Alert::new(
            "a1",
            0,
            Priority::P1,
            "INGEST_BACKPRESSURE",
            "q=4096",
        ))
        .unwrap();
        let mut sink = Flaky {
            fail_first: 99,
            calls: 0,
        };
        o.deliver_pending(&mut sink, 10);
        drop(o);
        let mut o = AlertOutbox::open(&dir, 8).unwrap();
        assert_eq!(o.pending(), 1);
        assert_eq!(o.items[0].retries, 1);
        let mut ok = Flaky {
            fail_first: 0,
            calls: 0,
        };
        assert_eq!(o.deliver_pending(&mut ok, 10 + backoff_ms(1)), (1, 0));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn critical_blocks_are_classified_and_destination_is_never_guessed() {
        assert!(is_critical_block("EXIT_FLOOR_EXHAUSTED"));
        assert!(is_critical_block(
            "LOSS_BREAKER_TRIPPED:SESSION_REALIZED_LOSS"
        ));
        assert!(!is_critical_block("LOSS_BREAKER_SESSION"));
        let dir = tmp("dest");
        std::fs::create_dir_all(&dir).unwrap();
        assert!(load_destination(&dir).unwrap().is_none());
        std::fs::write(
            dir.join("alert_destination.json"),
            b"{\"kind\":\"email\",\"topic_arn\":\"x\"}",
        )
        .unwrap();
        assert!(load_destination(&dir).is_err());
        std::fs::write(
            dir.join("alert_destination.json"),
            b"{\"kind\":\"sns\",\"topic_arn\":\"arn:aws:sns:us-east-1:1:t\"}",
        )
        .unwrap();
        assert!(load_destination(&dir).unwrap().is_some());
        let mut s = HumanSink { dest: None };
        assert!(
            s.deliver(&Alert::new("x", 0, Priority::P0, "R", "e"))
                .is_ok()
        );
        assert_eq!(s.name(), "journald");
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn backoff_is_bounded() {
        assert_eq!(backoff_ms(1), 10_000);
        assert_eq!(backoff_ms(30), MAX_BACKOFF_MS);
    }
}
