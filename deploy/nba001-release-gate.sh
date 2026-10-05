#!/usr/bin/env bash
# Release gate for the NBA bot: everything that must pass before a binary may be deployed.
# The long suites (incident-tape replay, chaos soaks) are #[ignore]d in the default `cargo test`
# because they take minutes in a debug build; THIS script runs them explicitly, in release mode.
set -euo pipefail
PKGS=(-p momento-nba-001 -p momento-strategy-nba -p momento-kalshi)
cargo fmt --all -- --check
cargo clippy "${PKGS[@]}" --all-targets -- -D warnings
cargo test "${PKGS[@]}"
cargo test "${PKGS[@]}"
# incident tape (GSW@LAC, UTA@DEN) + defect-injection, FIRST79 pipeline chaos soak, stream-trust soak
cargo test --release -p momento-nba-001 -- --ignored incident_replay_tests first79_pipeline_soak soak_long
echo RELEASE_GATE_OK
