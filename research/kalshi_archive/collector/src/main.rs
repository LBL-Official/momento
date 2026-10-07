//! `momento-tape`: Kalshi market-data tape collector. Records WebSocket frames verbatim.
//! Contains no order code and makes no REST calls.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

use momento_tape::core::{Rung, SubscriptionMode};
use momento_tape::runtime::{RunConfig, RunError, run};
use momento_tape::ws::Auth;

const USAGE: &str = "momento-tape — Kalshi WebSocket tape collector (market data only; no orders)

USAGE:
  momento-tape run [--root DIR] [--secret FILE] [--ws-url URL] [--no-auth] [--demo]
                   [--probe-get-snapshot-after-s N  (demo diagnostic)]
                   [--registry-poll-s N] [--recovery-start reconnect|get_snapshot|resubscribe]
                   [--subscription-mode shared|per_game] [--queue-capacity N]
                   [--rung-timeout-s N] [--no-caffeinate] [--stop-file PATH]
  momento-tape selftest-write --out DIR
  momento-tape --version

ENV:
  MOMENTO_ARCHIVE_ROOT   default for --root

A clean stop: SIGTERM, SIGINT (a second one forces exit) or creating <root>/health/STOP. The
collector flushes, seals the tape segment, removes STOP, and exits 0. After a hard kill the next
start recovers the open segment (torn tail truncated, QUALITY records, new incarnation).
On macOS `run` also spawns `/usr/bin/caffeinate -is -w <own pid>` (disable: --no-caffeinate).
";

fn arg_val(args: &mut Vec<String>, name: &str) -> Result<Option<String>, String> {
    if let Some(i) = args.iter().position(|a| a == name) {
        if i + 1 >= args.len() {
            return Err(format!("{name} needs a value"));
        }
        let v = args.remove(i + 1);
        args.remove(i);
        return Ok(Some(v));
    }
    Ok(None)
}

fn arg_flag(args: &mut Vec<String>, name: &str) -> bool {
    match args.iter().position(|a| a == name) {
        Some(i) => {
            args.remove(i);
            true
        }
        None => false,
    }
}

fn parse_run(mut args: Vec<String>) -> Result<RunConfig, String> {
    let root = arg_val(&mut args, "--root")?
        .or_else(|| std::env::var("MOMENTO_ARCHIVE_ROOT").ok())
        .ok_or("--root (or MOMENTO_ARCHIVE_ROOT) is required")?;
    let mut cfg = RunConfig::new(PathBuf::from(root));
    let secret = arg_val(&mut args, "--secret")?;
    let no_auth = arg_flag(&mut args, "--no-auth");
    let demo = arg_flag(&mut args, "--demo");
    if demo {
        cfg.ws_url = momento_tape::ws::KALSHI_WS_DEMO.to_string();
    }
    if let Some(u) = arg_val(&mut args, "--ws-url")? {
        cfg.ws_url = u;
    }
    cfg.auth = match (secret, no_auth) {
        (Some(_), true) => return Err("--secret and --no-auth are mutually exclusive".into()),
        (Some(p), false) if demo => Auth::KalshiDemo {
            secret_path: PathBuf::from(p),
        },
        (Some(p), false) => Auth::Kalshi {
            secret_path: PathBuf::from(p),
        },
        (None, true) if demo => return Err("--demo needs --secret FILE (a demo credential)".into()),
        (None, true) => Auth::None,
        (None, false) => {
            return Err(
                "credentials required: pass --secret FILE (or --no-auth for a loopback mock)"
                    .into(),
            );
        }
    };
    if let Some(n) = arg_val(&mut args, "--registry-poll-s")? {
        let s: u64 = n.parse().map_err(|_| "bad --registry-poll-s")?;
        cfg.registry_poll = Duration::from_secs(s.max(1));
    }
    if let Some(r) = arg_val(&mut args, "--recovery-start")? {
        cfg.core.recovery_start =
            Rung::parse(&r).ok_or("--recovery-start must be reconnect|get_snapshot|resubscribe")?;
    }
    if let Some(m) = arg_val(&mut args, "--subscription-mode")? {
        cfg.core.mode =
            SubscriptionMode::parse(&m).ok_or("--subscription-mode must be shared|per_game")?;
    }
    // Verified on the Kalshi demo exchange: there is ONE orderbook_delta sid per connection; a second
    // subscribe to the channel is answered with `ok` on the existing sid and extends it. Per-game
    // subscriptions therefore cannot exist on a real venue and would only confuse the book state.
    if cfg.core.mode == SubscriptionMode::PerGame && !matches!(cfg.auth, Auth::None) {
        return Err(
            "--subscription-mode per_game is a loopback-mock mode only: Kalshi allows one \
             orderbook_delta subscription per connection"
                .into(),
        );
    }
    if let Some(n) = arg_val(&mut args, "--probe-get-snapshot-after-s")? {
        if !demo {
            return Err("--probe-get-snapshot-after-s is a diagnostic and requires --demo".into());
        }
        let s: u64 = n.parse().map_err(|_| "bad --probe-get-snapshot-after-s")?;
        cfg.probe_snapshot_after = Some(Duration::from_secs(s.max(1)));
    }
    if let Some(n) = arg_val(&mut args, "--queue-capacity")? {
        cfg.queue_capacity = n.parse().map_err(|_| "bad --queue-capacity")?;
    }
    if let Some(n) = arg_val(&mut args, "--rung-timeout-s")? {
        let s: u64 = n.parse().map_err(|_| "bad --rung-timeout-s")?;
        cfg.core.rung_timeout_ns = s.max(1) * 1_000_000_000;
    }
    if let Some(p) = arg_val(&mut args, "--stop-file")? {
        cfg.stop_file = Some(PathBuf::from(p));
    }
    cfg.caffeinate = !arg_flag(&mut args, "--no-caffeinate");
    cfg.handle_signals = true;
    if let Some(extra) = args.first() {
        return Err(format!("unexpected argument: {extra}"));
    }
    Ok(cfg)
}

fn main() -> ExitCode {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || args.iter().any(|a| a == "--help" || a == "-h") {
        print!("{USAGE}");
        return ExitCode::from(if args.is_empty() { 2 } else { 0 });
    }
    if args.iter().any(|a| a == "--version" || a == "-V") {
        println!("momento-tape {}", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    }
    let cmd = args.remove(0);
    match cmd.as_str() {
        "run" => {
            let cfg = match parse_run(args) {
                Ok(c) => c,
                Err(e) => {
                    eprintln!("momento-tape: {e}");
                    return ExitCode::from(78);
                }
            };
            eprintln!(
                "momento-tape {} starting: root={} ws_url={} recovery_start={} mode={}",
                env!("CARGO_PKG_VERSION"),
                cfg.root.display(),
                cfg.ws_url,
                cfg.core.recovery_start.as_str(),
                cfg.core.mode.as_str()
            );
            match run(cfg, Arc::new(AtomicBool::new(false))) {
                Ok(rep) => {
                    eprintln!(
                        "momento-tape: stopped cleanly: frames={} drops={} records={} conn_gen={}",
                        rep.frames_received, rep.drops_total, rep.records_total, rep.conn_gen
                    );
                    ExitCode::SUCCESS
                }
                Err(RunError::Locked(s)) => {
                    eprintln!("momento-tape: {s}");
                    ExitCode::from(75)
                }
                Err(RunError::Config(s)) => {
                    eprintln!("momento-tape: configuration error: {s}");
                    ExitCode::from(78)
                }
                Err(RunError::Io(s)) => {
                    eprintln!("momento-tape: {s}");
                    ExitCode::from(1)
                }
            }
        }
        "selftest-write" => {
            let Some(out) = arg_val(&mut args, "--out").ok().flatten() else {
                eprintln!("momento-tape: selftest-write needs --out DIR");
                return ExitCode::from(2);
            };
            match momento_tape::selftest::selftest_write(&PathBuf::from(&out)) {
                Ok(()) => {
                    println!("selftest tape written under {out}/tape/kalshi");
                    ExitCode::SUCCESS
                }
                Err(e) => {
                    eprintln!("momento-tape: selftest-write failed: {e}");
                    ExitCode::from(1)
                }
            }
        }
        other => {
            eprintln!("momento-tape: unknown command {other}\n{USAGE}");
            ExitCode::from(2)
        }
    }
}
