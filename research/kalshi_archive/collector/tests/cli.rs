//! The real binary, end to end: argument handling and exit codes, clean seal on SIGTERM /
//! SIGINT, and the macOS caffeinate child. Loopback only; no credentials.

mod common;

use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use common::{scratch, wait_until};
use momento_tape::tape::{self, KIND_QUALITY, KIND_WS_CTL};
use serde_json::Value;

const BIN: &str = env!("CARGO_BIN_EXE_momento-tape");

fn spawn(root: &Path, extra: &[&str]) -> Child {
    Command::new(BIN)
        .args(["run", "--root"])
        .arg(root)
        .args([
            "--no-auth",
            "--ws-url",
            "ws://127.0.0.1:9/trade-api/ws/v2",
            "--registry-poll-s",
            "1",
        ])
        .args(extra)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap()
}

fn wait_exit(child: &mut Child, secs: u64) -> std::process::ExitStatus {
    let end = Instant::now() + Duration::from_secs(secs);
    loop {
        if let Some(s) = child.try_wait().unwrap() {
            return s;
        }
        assert!(Instant::now() < end, "collector did not exit");
        thread::sleep(Duration::from_millis(50));
    }
}

fn signal(child: &Child, name: &str) {
    let st = Command::new("kill")
        .args([&format!("-{name}"), &child.id().to_string()])
        .status()
        .unwrap();
    assert!(st.success());
}

fn records(root: &Path) -> Vec<tape::Record> {
    tape::read_all_records(&tape::list_segments(&root.join("tape/kalshi"), false))
        .unwrap()
        .into_iter()
        .map(|(_, r)| r)
        .collect()
}

fn assert_sealed_and_valid(root: &Path) {
    let dir = root.join("tape/kalshi");
    assert!(
        tape::list_segments(&dir, true)
            .iter()
            .all(|p| !p.to_string_lossy().ends_with(".open"))
    );
    let reps = tape::verify_stream(&dir);
    assert!(
        !reps.is_empty() && reps.iter().all(|r| r.ok && r.sealed),
        "{reps:?}"
    );
}

#[test]
fn version_help_and_argument_errors() {
    let v = Command::new(BIN).arg("--version").output().unwrap();
    assert!(v.status.success());
    assert!(String::from_utf8_lossy(&v.stdout).starts_with("momento-tape "));
    let h = Command::new(BIN).arg("--help").output().unwrap();
    assert!(h.status.success() && String::from_utf8_lossy(&h.stdout).contains("selftest-write"));
    // no credentials and no --no-auth: refused (EX_CONFIG)
    let root = scratch("cli-noauth");
    let o = Command::new(BIN)
        .args(["run", "--root"])
        .arg(&root)
        .output()
        .unwrap();
    assert_eq!(
        o.status.code(),
        Some(78),
        "{}",
        String::from_utf8_lossy(&o.stderr)
    );
    // --no-auth against a non-loopback URL: refused before any network use
    let o = Command::new(BIN)
        .args([
            "run",
            "--no-auth",
            "--ws-url",
            "wss://external-api-ws.kalshi.com/trade-api/ws/v2",
            "--root",
        ])
        .arg(&root)
        .output()
        .unwrap();
    assert_eq!(o.status.code(), Some(78));
    assert!(!root.join("tape").exists());
    // --secret together with --no-auth is contradictory
    let o = Command::new(BIN)
        .args([
            "run",
            "--no-auth",
            "--secret",
            "/nonexistent.json",
            "--root",
        ])
        .arg(&root)
        .output()
        .unwrap();
    assert_eq!(o.status.code(), Some(78));
    // a missing credentials file fails fast with a redacted, key-free message
    let o = Command::new(BIN)
        .args(["run", "--secret"])
        .arg(root.join("missing.json"))
        .arg("--root")
        .arg(&root)
        .output()
        .unwrap();
    assert_eq!(o.status.code(), Some(78));
    let err = String::from_utf8_lossy(&o.stderr);
    assert!(!err.contains("PRIVATE KEY"));
    let o = Command::new(BIN).arg("frobnicate").output().unwrap();
    assert_eq!(o.status.code(), Some(2));
}

#[test]
fn sigterm_flushes_and_seals_cleanly() {
    let root = scratch("cli-term");
    let mut child = spawn(&root, &["--no-caffeinate"]);
    wait_until("health file", Duration::from_secs(15), || {
        root.join("health/collector.json").exists()
    });
    thread::sleep(Duration::from_millis(600));
    signal(&child, "TERM");
    let status = wait_exit(&mut child, 20);
    assert_eq!(status.code(), Some(0));
    assert_sealed_and_valid(&root);
    let health: Value =
        serde_json::from_str(&std::fs::read_to_string(root.join("health/collector.json")).unwrap())
            .unwrap();
    assert_eq!(health["ws_connected"], false);
}

#[test]
fn sigint_also_seals_cleanly_and_a_hard_kill_is_recovered_on_restart() {
    let root = scratch("cli-int");
    let mut child = spawn(&root, &["--no-caffeinate"]);
    wait_until("health file", Duration::from_secs(15), || {
        root.join("health/collector.json").exists()
    });
    thread::sleep(Duration::from_millis(400));
    signal(&child, "INT");
    assert_eq!(wait_exit(&mut child, 20).code(), Some(0));
    assert_sealed_and_valid(&root);

    // now a hard kill (SIGKILL) mid-run, then a restart that recovers the open segment
    let mut child = spawn(&root, &["--no-caffeinate"]);
    wait_until("second incarnation up", Duration::from_secs(15), || {
        tape::list_segments(&root.join("tape/kalshi"), true)
            .iter()
            .any(|p| p.to_string_lossy().ends_with(".mkt.open"))
    });
    thread::sleep(Duration::from_millis(1500)); // let a block + fsync reach the disk
    signal(&child, "KILL");
    let _ = wait_exit(&mut child, 10);
    let mut child = spawn(&root, &["--no-caffeinate"]);
    wait_until("third incarnation up", Duration::from_secs(15), || {
        records(&root)
            .iter()
            .filter(|r| r.kind == KIND_QUALITY && r.json().unwrap()["ev"] == "UNSEALED_RECOVERED")
            .count()
            >= 1
    });
    signal(&child, "TERM");
    assert_eq!(wait_exit(&mut child, 20).code(), Some(0));
    assert_sealed_and_valid(&root);
    let evs: Vec<String> = records(&root)
        .iter()
        .filter(|r| r.kind == KIND_QUALITY)
        .map(|r| r.json().unwrap()["ev"].as_str().unwrap().to_string())
        .collect();
    assert!(
        evs.iter().filter(|e| *e == "PROCESS_RESTART").count() >= 2,
        "{evs:?}"
    );
}

#[test]
fn a_second_instance_is_refused_with_exit_75() {
    let root = scratch("cli-lock");
    let mut first = spawn(&root, &["--no-caffeinate"]);
    wait_until("first up", Duration::from_secs(15), || {
        root.join("health/collector.json").exists()
    });
    let second = Command::new(BIN)
        .args([
            "run",
            "--no-auth",
            "--no-caffeinate",
            "--ws-url",
            "ws://127.0.0.1:9/x",
            "--root",
        ])
        .arg(&root)
        .output()
        .unwrap();
    assert_eq!(
        second.status.code(),
        Some(75),
        "{}",
        String::from_utf8_lossy(&second.stderr)
    );
    signal(&first, "TERM");
    assert_eq!(wait_exit(&mut first, 20).code(), Some(0));
}

#[cfg(target_os = "macos")]
#[test]
fn caffeinate_child_is_spawned_recorded_and_released() {
    let root = scratch("cli-caff");
    let mut child = spawn(&root, &[]); // caffeinate is on by default on macOS
    wait_until("health file", Duration::from_secs(15), || {
        root.join("health/collector.json").exists()
    });
    // the child is `caffeinate -is -w <collector pid>`
    let pid = child.id().to_string();
    wait_until("caffeinate child", Duration::from_secs(10), || {
        let ps = Command::new("ps")
            .args(["-axo", "command="])
            .output()
            .unwrap();
        String::from_utf8_lossy(&ps.stdout)
            .lines()
            .any(|l| l.contains("caffeinate -is -w") && l.trim_end().ends_with(&pid))
    });
    signal(&child, "TERM");
    assert_eq!(wait_exit(&mut child, 20).code(), Some(0));
    thread::sleep(Duration::from_millis(300));
    let ps = Command::new("ps")
        .args(["-axo", "command="])
        .output()
        .unwrap();
    assert!(
        !String::from_utf8_lossy(&ps.stdout)
            .lines()
            .any(|l| l.contains("caffeinate -is -w") && l.trim_end().ends_with(&pid)),
        "caffeinate must not outlive the collector"
    );
    let ev = records(&root)
        .into_iter()
        .filter(|r| r.kind == KIND_WS_CTL)
        .filter_map(|r| r.json().ok())
        .find(|v| v["ev"] == "caffeinate")
        .expect("a WS_CTL caffeinate event is recorded");
    assert_eq!(ev["spawned"], true);
    assert_eq!(ev["watching_pid"].as_u64().unwrap().to_string(), pid);
}
