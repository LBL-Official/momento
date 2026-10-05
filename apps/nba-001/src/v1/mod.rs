//! Isolated replay runner plus supervised V1 runtime. It never calls a
//! production order transport from this module.
pub mod alerts;
pub mod authz;
pub mod availability;
#[cfg(test)]
mod bench;
pub mod convergence;
pub mod discovery;
pub mod espn;
pub mod evidence;
pub mod fastpoll;
pub mod feedcmp;
pub mod feedtape;
pub mod feeverify;
pub mod ingest;
pub mod kalshi;
pub mod kalshi_boundary;
pub mod mapping;
pub mod outbox;
pub mod pipeline;
pub mod runtime;
pub mod settlement;
#[cfg(test)]
pub mod testkit;
pub mod venue_switch;
mod wal;
pub mod writegov;
pub mod ws_book;
#[cfg(test)]
mod ws_path_tests;
pub mod ws_shadow;
pub mod wsauth;
use momento_strategy_nba::live_v1::{Engine, Input, Policy};
use serde::{Deserialize, Serialize};
use std::io::BufRead;
use std::path::Path;
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Envelope {
    pub at_ms: i64,
    pub input: Input,
}
/// v1-replay POLICY_JSON INPUT_JSONL STATE_DIR
pub fn replay(args: &[String]) -> Result<(), (i32, String)> {
    let run = || -> Result<(), String> {
        if args.len() != 3 {
            return Err("usage: v1-replay POLICY_JSON INPUT_JSONL STATE_DIR".into());
        }
        let policy: Policy =
            serde_json::from_slice(&std::fs::read(&args[0]).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        let engine = Engine::new(policy, 0)?;
        let mut wal = wal::ReplayLog::open(Path::new(&args[2]), engine)?;
        let f = std::fs::File::open(&args[1]).map_err(|e| e.to_string())?;
        for line in std::io::BufReader::new(f).lines() {
            let line = line.map_err(|e| e.to_string())?;
            let event: Envelope = serde_json::from_str(&line).map_err(|e| e.to_string())?;
            let actions = wal.apply(event)?;
            // Explicitly labeled hypothetical; no fabricated fills.
            println!(
                "{}",
                serde_json::json!({"mode":"REPLAY_ONLY","actions":actions})
            );
        }
        Ok(())
    };
    run().map_err(|e| (78, e))
}

#[cfg(test)]
mod event_driven_tests;

pub mod migration;

#[cfg(test)]
mod dwell_sweep;
#[cfg(test)]
mod equivalence_tests;
#[cfg(test)]
mod first79_soak_tests;
#[cfg(test)]
mod incident_replay_tests;
#[cfg(test)]
mod soak_tests;
