//! Shared counters, the `health/collector.json` heartbeat, power state (`pmset`) and disk-free
//! probing. Everything here is observation only.

use std::fs::{self, File};
use std::io::Write;
use std::path::Path;
use std::process::Command;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use serde_json::{Value, json};

use crate::core::{Counters, Summary};
use crate::queue::QueueShared;
use crate::timeutil::format_rfc3339;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Power {
    pub source: String,
    pub percent: Option<u32>,
}

#[derive(Clone, Debug, Default)]
pub struct WsSnapshot {
    pub summary: Summary,
    pub counters: Counters,
}

pub struct SharedStats {
    pub pid: u32,
    pub incarnation_hex: String,
    pub started_wall_ns: i64,
    pub recovery_start: String,
    pub subscription_mode: String,
    pub queue: Arc<QueueShared>,
    pub frames_received: AtomicU64,
    /// Wall ns of the last data frame, 0 = none yet.
    pub last_frame_wall_ns: AtomicI64,
    pub records_total: AtomicU64,
    pub bytes_today: AtomicU64,
    pub segment_seq: AtomicU64,
    pub writer_buffered: AtomicUsize,
    pub degraded: AtomicBool,
    pub writer_error: Mutex<String>,
    pub ws: Mutex<WsSnapshot>,
    pub power: Mutex<Option<Power>>,
    /// `u64::MAX` = unknown.
    pub disk_free_bytes: AtomicU64,
}

impl SharedStats {
    pub fn new(
        incarnation_hex: String,
        started_wall_ns: i64,
        recovery_start: &str,
        subscription_mode: &str,
        queue: Arc<QueueShared>,
    ) -> Self {
        Self {
            pid: std::process::id(),
            incarnation_hex,
            started_wall_ns,
            recovery_start: recovery_start.to_string(),
            subscription_mode: subscription_mode.to_string(),
            queue,
            frames_received: AtomicU64::new(0),
            last_frame_wall_ns: AtomicI64::new(0),
            records_total: AtomicU64::new(0),
            bytes_today: AtomicU64::new(0),
            segment_seq: AtomicU64::new(0),
            writer_buffered: AtomicUsize::new(0),
            degraded: AtomicBool::new(false),
            writer_error: Mutex::new(String::new()),
            ws: Mutex::new(WsSnapshot::default()),
            power: Mutex::new(None),
            disk_free_bytes: AtomicU64::new(u64::MAX),
        }
    }

    pub fn health_json(&self, now_wall_ns: i64) -> Value {
        let ws = self.ws.lock().map(|g| g.clone()).unwrap_or_default();
        let last = self.last_frame_wall_ns.load(Ordering::Relaxed);
        let age = if last == 0 {
            Value::Null
        } else {
            json!(((now_wall_ns - last).max(0) as f64) / 1e9)
        };
        let power = self
            .power
            .lock()
            .ok()
            .and_then(|g| g.clone())
            .map(|p| json!({"source": p.source, "percent": p.percent}))
            .unwrap_or(Value::Null);
        let disk = self.disk_free_bytes.load(Ordering::Relaxed);
        let err = self
            .writer_error
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default();
        json!({
            "pid": self.pid,
            "version": env!("CARGO_PKG_VERSION"),
            "incarnation_id": self.incarnation_hex,
            "started_at": format_rfc3339(self.started_wall_ns.div_euclid(1_000_000_000)),
            "now": format_rfc3339(now_wall_ns.div_euclid(1_000_000_000)),
            "conn_gen": ws.summary.conn_gen,
            "ws_connected": ws.summary.connected,
            "desired_markets": ws.summary.desired_markets,
            "subscribed_markets": ws.summary.subscribed_markets,
            "markets_healthy": ws.summary.healthy,
            "markets_degraded": ws.summary.degraded,
            "markets_recovering": ws.summary.recovering,
            "last_event_age_s": age,
            "queue_depth": self.queue.depth.load(Ordering::Relaxed),
            "queue_max_depth": self.queue.max_depth.load(Ordering::Relaxed),
            "drops_total": self.queue.drops_total.load(Ordering::Relaxed),
            "frames_received": self.frames_received.load(Ordering::Relaxed),
            "records_total": self.records_total.load(Ordering::Relaxed),
            "bytes_today": self.bytes_today.load(Ordering::Relaxed),
            "disk_free_bytes": if disk == u64::MAX { Value::Null } else { json!(disk) },
            "segment_seq": self.segment_seq.load(Ordering::Relaxed),
            "power": power,
            "degraded": self.degraded.load(Ordering::Relaxed),
            "writer_error": if err.is_empty() { Value::Null } else { json!(err) },
            "recovery_start": self.recovery_start,
            "subscription_mode": self.subscription_mode,
            "seq": {
                "gaps": ws.counters.gaps, "duplicates": ws.counters.duplicates,
                "reorders": ws.counters.reorders, "malformed": ws.counters.malformed,
                "quarantines": ws.counters.quarantines, "reconnects": ws.counters.reconnects,
            },
        })
    }
}

/// Write `health/collector.json` atomically (temp file in the same directory, fsync, rename).
pub fn write_health_atomic(root: &Path, v: &Value) -> std::io::Result<()> {
    let dir = root.join("health");
    fs::create_dir_all(&dir)?;
    let tmp = dir.join("collector.json.tmp");
    let mut f = File::create(&tmp)?;
    f.write_all(v.to_string().as_bytes())?;
    f.sync_all()?;
    drop(f);
    fs::rename(&tmp, dir.join("collector.json"))
}

/// Parse `pmset -g batt` output.
pub fn parse_pmset(out: &str) -> Option<Power> {
    let first = out.lines().next()?;
    let source = if first.contains("AC Power") {
        "ac"
    } else if first.contains("Battery Power") {
        "battery"
    } else if first.contains("UPS Power") {
        "ups"
    } else {
        "unknown"
    };
    let percent = out.find('%').and_then(|i| {
        let digits: String = out[..i]
            .chars()
            .rev()
            .take_while(char::is_ascii_digit)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        digits.parse().ok()
    });
    Some(Power {
        source: source.to_string(),
        percent,
    })
}

/// Power state on macOS (`pmset -g batt`), `None` elsewhere or on failure.
pub fn read_power() -> Option<Power> {
    if !cfg!(target_os = "macos") {
        return None;
    }
    let out = Command::new("/usr/bin/pmset")
        .args(["-g", "batt"])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    parse_pmset(&String::from_utf8_lossy(&out.stdout))
}

/// Parse `df -Pk <path>` output into free bytes.
pub fn parse_df(out: &str) -> Option<u64> {
    let line = out.lines().rfind(|l| !l.trim().is_empty())?;
    let avail_kb: u64 = line.split_whitespace().nth(3)?.parse().ok()?;
    Some(avail_kb * 1024)
}

pub fn disk_free_bytes(path: &Path) -> Option<u64> {
    let out = Command::new("df").arg("-Pk").arg(path).output().ok()?;
    if !out.status.success() {
        return None;
    }
    parse_df(&String::from_utf8_lossy(&out.stdout))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pmset_battery_and_ac() {
        let b = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1234)\t87%; discharging; 4:12 remaining present: true\n";
        assert_eq!(
            parse_pmset(b),
            Some(Power {
                source: "battery".into(),
                percent: Some(87)
            })
        );
        let a = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true\n";
        assert_eq!(parse_pmset(a).unwrap().source, "ac");
        assert_eq!(parse_pmset(a).unwrap().percent, Some(100));
        let desktop = "Now drawing from 'AC Power'\n";
        assert_eq!(parse_pmset(desktop).unwrap().percent, None);
        assert_eq!(parse_pmset(""), None);
    }

    #[test]
    fn df_parsing() {
        let out = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk3s5 971350180 800000000 126834304 87% /System/Volumes/Data\n";
        assert_eq!(parse_df(out), Some(126_834_304 * 1024));
        assert_eq!(parse_df("garbage"), None);
    }

    #[test]
    fn health_json_has_every_documented_field() {
        let q = Arc::new(QueueShared::default());
        let s = SharedStats::new(
            "ab".into(),
            1_790_000_000_000_000_000,
            "reconnect",
            "shared",
            q,
        );
        let v = s.health_json(1_790_000_005_000_000_000);
        for k in [
            "pid",
            "incarnation_id",
            "started_at",
            "now",
            "conn_gen",
            "ws_connected",
            "desired_markets",
            "subscribed_markets",
            "markets_healthy",
            "markets_degraded",
            "last_event_age_s",
            "queue_depth",
            "drops_total",
            "records_total",
            "bytes_today",
            "disk_free_bytes",
            "segment_seq",
            "power",
        ] {
            assert!(v.get(k).is_some(), "missing {k}");
        }
        assert!(v["last_event_age_s"].is_null());
        s.last_frame_wall_ns
            .store(1_790_000_003_000_000_000, Ordering::Relaxed);
        let v = s.health_json(1_790_000_005_000_000_000);
        assert_eq!(v["last_event_age_s"], 2.0);
        assert_eq!(v["started_at"], "2026-09-21T14:13:20Z");
    }
}
