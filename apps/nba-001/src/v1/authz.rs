//! Production authorization. ARMED is derived, never set.
//!
//! `/etc/momento/nba-001/authorization.json` is written by the owner (root) and read here every
//! tick. It is bound to the exact binary, policy, config and contract hashes, so an authorization
//! for one build can never arm another. Two separate authorities come out of it:
//!
//! * `live_boundary_allowed`: real orders may be sent *to manage* what exists (cancel, hedge,
//!   direct exit). Needs a production-capable build, a valid file bound to this build, runtime and
//!   Orchestra authorization, the live confirmation, and the repository's `production_permit`.
//! * `entries_armed`: new entries are allowed. Needs all of the above AND the armed flag, an
//!   unexpired authorization, no kill switch, resolved owner policy, a clean reconciled account
//!   that matches the engine (no foreign orders/positions), healthy feeds and storage, and no
//!   unknown orders.
//!
//! Disarming (flag, expiry, kill switch, any failed gate) therefore stops new entries but keeps
//! managing open positions: authority to manage is never withdrawn by a gate failing.

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const SCHEMA: &str = "nba001_authorization_v1";
pub const CONFIRMATION: &str = "ENABLE_LIVE_TRADING";
pub const DEFAULT_PATH: &str = "/etc/momento/nba-001/authorization.json";
pub const KILL_SWITCH_PATH: &str = "/etc/momento/nba-001/DISARM";

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct AuthorizationFile {
    pub schema: String,
    pub binary_sha256: String,
    pub policy_hash: String,
    pub config_hash: String,
    pub contract_sha256: String,
    pub runtime_authorized: bool,
    pub orchestra_authorized: bool,
    pub armed: bool,
    pub live_confirmation: String,
    pub authorized_by: String,
    pub authorized_at: String,
    pub expires_at: String,
    #[serde(default)]
    pub note: Option<String>,
    /// `"WS"` makes the Kalshi WebSocket the market-data authority (REST becomes the fallback and
    /// the verifier). Anything else, or a file that is not bound to this build, means REST.
    #[serde(default)]
    pub feed_authority: Option<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct Gate {
    pub name: &'static str,
    pub pass: bool,
    pub detail: String,
    /// Needed to *manage* existing exposure (vs. only to open new entries).
    pub required_for_management: bool,
}

#[derive(Clone, Debug, Serialize)]
pub struct Authorization {
    pub production_capable_build: bool,
    pub production_adapter_present: bool,
    pub runtime_authorized: bool,
    pub orchestra_authorized: bool,
    pub armed_requested: bool,
    pub live_boundary_allowed: bool,
    pub entries_armed: bool,
    /// "REST" or "WS": which feed drives the model. Derived, never a config flag.
    pub feed_authority: &'static str,
    pub gates: Vec<Gate>,
}

/// Everything the gates look at. Plain data so the whole table is unit-testable.
pub struct Inputs {
    pub now_ms: i64,
    pub production_capable_build: bool,
    pub binary_sha256: String,
    pub policy_hash: String,
    pub config_hash: String,
    pub contract_sha256: String,
    pub contract: Value,
    pub file: Result<Option<AuthorizationFile>, String>,
    pub kill_switch: bool,
    pub owner_blanks: Vec<String>,
    pub account_clean: bool,
    pub recon_age_ms: Option<i64>,
    pub recon_ok: bool,
    /// Account orders/positions that the engine does not know about.
    pub foreign_account_state: Vec<String>,
    pub feeds_ok: bool,
    pub feeds_detail: String,
    pub wal_healthy: bool,
    pub storage_faults: Vec<String>,
    pub unknown_orders: usize,
    pub blocking_incidents: Vec<String>,
    pub emergency_ladder: (Option<u16>, Option<u16>),
    pub fee_version: String,
}

fn gate(name: &'static str, pass: bool, detail: impl Into<String>, mgmt: bool) -> Gate {
    Gate {
        name,
        pass,
        detail: detail.into(),
        required_for_management: mgmt,
    }
}

fn ts(s: &str) -> Option<i64> {
    chrono::DateTime::parse_from_rfc3339(s)
        .ok()
        .map(|d| d.timestamp_millis())
}

/// The repository's own production gate, fed with what this process can actually establish.
fn permit_reasons(i: &Inputs, file: Option<&AuthorizationFile>) -> Vec<String> {
    let enabled = i
        .contract
        .get("production_submission_enabled")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let live_gates_set = file.is_some_and(|f| {
        f.runtime_authorized && f.orchestra_authorized && f.live_confirmation == CONFIRMATION
    });
    let fees_verified = i.fee_version.starts_with("KXNBAGAME_M1_VERIFIED");
    // The shared credential is accounted for by evidence, not assertion: nothing on the account
    // may be unknown to this engine (checked as its own gate).
    let collateral_accounted = i.foreign_account_state.is_empty() && i.recon_ok;
    match crate::venue::production_permit(
        &i.owner_blanks,
        enabled,
        fees_verified,
        live_gates_set,
        collateral_accounted,
    ) {
        Ok(_) => Vec::new(),
        Err(why) => why,
    }
}

pub fn evaluate(i: &Inputs) -> Authorization {
    let mut gates: Vec<Gate> = Vec::new();
    gates.push(gate(
        "PRODUCTION_CAPABLE_BUILD",
        i.production_capable_build,
        if i.production_capable_build {
            "built with production-orders"
        } else {
            "default build: production orders compiled out"
        },
        true,
    ));
    let (file, file_err): (Option<AuthorizationFile>, Option<String>) = match &i.file {
        Ok(Some(f)) => (Some(f.clone()), None),
        Ok(None) => (None, Some("authorization file absent".into())),
        Err(e) => (None, Some(e.clone())),
    };
    gates.push(gate(
        "AUTHORIZATION_FILE",
        file.as_ref().is_some_and(|f| f.schema == SCHEMA),
        file_err
            .clone()
            .unwrap_or_else(|| "present, schema ok".into()),
        true,
    ));
    let bound = |name: &'static str, want: &str, have: &str| {
        gate(
            name,
            file.is_some() && want == have,
            if file.is_none() {
                "no file".to_string()
            } else if want == have {
                "bound".to_string()
            } else {
                format!("authorization is for {want}, running {have}")
            },
            true,
        )
    };
    if let Some(f) = &file {
        gates.push(bound("BOUND_TO_BINARY", &f.binary_sha256, &i.binary_sha256));
        gates.push(bound("BOUND_TO_POLICY", &f.policy_hash, &i.policy_hash));
        gates.push(bound("BOUND_TO_CONFIG", &f.config_hash, &i.config_hash));
        gates.push(bound(
            "BOUND_TO_CONTRACT",
            &f.contract_sha256,
            &i.contract_sha256,
        ));
    } else {
        for n in [
            "BOUND_TO_BINARY",
            "BOUND_TO_POLICY",
            "BOUND_TO_CONFIG",
            "BOUND_TO_CONTRACT",
        ] {
            gates.push(gate(n, false, "no file", true));
        }
    }
    let runtime_authorized = file.as_ref().is_some_and(|f| f.runtime_authorized);
    let orchestra_authorized = file.as_ref().is_some_and(|f| f.orchestra_authorized);
    gates.push(gate(
        "RUNTIME_AUTHORIZED",
        runtime_authorized,
        "authorization.runtime_authorized",
        true,
    ));
    gates.push(gate(
        "ORCHESTRA_AUTHORIZED",
        orchestra_authorized,
        "authorization.orchestra_authorized",
        true,
    ));
    gates.push(gate(
        "LIVE_CONFIRMATION",
        file.as_ref()
            .is_some_and(|f| f.live_confirmation == CONFIRMATION),
        format!("must equal {CONFIRMATION}"),
        true,
    ));
    let reasons = permit_reasons(i, file.as_ref());
    gates.push(gate(
        "PRODUCTION_PERMIT",
        reasons.is_empty(),
        if reasons.is_empty() {
            "issued".into()
        } else {
            reasons.join(",")
        },
        // The permit's own account/collateral/contract checks are about opening risk; the
        // management authority only needs the structural ones, enforced by the gates above.
        false,
    ));
    // ---- entries only
    let expiry_ok = file.as_ref().is_some_and(|f| {
        matches!((ts(&f.authorized_at), ts(&f.expires_at)), (Some(a), Some(e)) if a <= i.now_ms && i.now_ms < e)
    });
    gates.push(gate(
        "AUTHORIZATION_UNEXPIRED",
        expiry_ok,
        "authorized_at <= now < expires_at",
        false,
    ));
    gates.push(gate(
        "ARMED_FLAG",
        file.as_ref().is_some_and(|f| f.armed),
        "authorization.armed",
        false,
    ));
    gates.push(gate(
        "NO_KILL_SWITCH",
        !i.kill_switch,
        KILL_SWITCH_PATH,
        false,
    ));
    gates.push(gate(
        "OWNER_POLICY_RESOLVED",
        i.owner_blanks.is_empty(),
        if i.owner_blanks.is_empty() {
            "none unresolved".into()
        } else {
            i.owner_blanks.join(",")
        },
        false,
    ));
    gates.push(gate(
        "EMERGENCY_25_TO_1",
        i.emergency_ladder == (Some(25), Some(1)),
        format!("{:?}", i.emergency_ladder),
        false,
    ));
    gates.push(gate(
        "ACCOUNT_RECONCILED",
        i.account_clean && i.recon_ok && i.recon_age_ms.is_some_and(|a| a <= 120_000),
        format!(
            "clean={} ok={} age_ms={:?}",
            i.account_clean, i.recon_ok, i.recon_age_ms
        ),
        false,
    ));
    gates.push(gate(
        "SOLE_WRITER_NO_FOREIGN_STATE",
        i.foreign_account_state.is_empty(),
        if i.foreign_account_state.is_empty() {
            "account matches engine".into()
        } else {
            i.foreign_account_state.join(";")
        },
        false,
    ));
    gates.push(gate(
        "FEEDS_HEALTHY",
        i.feeds_ok,
        i.feeds_detail.clone(),
        false,
    ));
    gates.push(gate(
        "WAL_HEALTHY",
        i.wal_healthy,
        "replay log committing",
        false,
    ));
    gates.push(gate(
        "STORAGE_FAULT_FREE",
        i.storage_faults.is_empty(),
        i.storage_faults.join(","),
        false,
    ));
    gates.push(gate(
        "NO_UNKNOWN_ORDERS",
        i.unknown_orders == 0,
        format!("{}", i.unknown_orders),
        false,
    ));
    gates.push(gate(
        "NO_BLOCKING_INCIDENTS",
        i.blocking_incidents.is_empty(),
        i.blocking_incidents.join(","),
        false,
    ));
    // Time: signed exchange requests are only accepted within the exchange's tolerance, so a clean
    // recent reconciliation is the exchange-validated proof the clock is right.
    gates.push(gate(
        "CLOCK_VALIDATED_BY_EXCHANGE",
        i.recon_ok && i.recon_age_ms.is_some_and(|a| a <= 120_000),
        "signed requests accepted within 120 s",
        false,
    ));

    let live_boundary_allowed = gates
        .iter()
        .filter(|g| g.required_for_management)
        .all(|g| g.pass)
        && file.is_some()
        // the permit's structural reasons: only the build/contract/fee/live-gate ones matter here
        && !reasons.iter().any(|r| {
            r.starts_with("PRODUCTION_ORDERS_NOT_COMPILED")
                || r.starts_with("CONTRACT_PRODUCTION_SUBMISSION_DISABLED")
                || r.starts_with("FEE_UNVERIFIED")
                || r.starts_with("LIVE_GATES_UNSET")
                || r.starts_with("CONTRACT_UNRESOLVED")
                || r.starts_with("FRACTIONAL")
        });
    let entries_armed = live_boundary_allowed && gates.iter().all(|g| g.pass);
    let bound = gates
        .iter()
        .filter(|g| g.name.starts_with("BOUND_"))
        .all(|g| g.pass);
    // Fleet V3: the event-driven WebSocket is the production decision authority (entry AND hedge,
    // every lane) for any authorization bound to this exact binary/policy/config/contract. The
    // file may still pin `"feed_authority": "REST"` to force the polled path. Without a bound file
    // authority is REST. The stream must additionally be WS_SYNCED at run time (see wsauth.rs).
    let feed_authority = if bound
        && file
            .as_ref()
            .is_some_and(|f| f.feed_authority.as_deref() != Some("REST"))
        && i.production_capable_build
    {
        "WS"
    } else {
        "REST"
    };
    Authorization {
        production_capable_build: i.production_capable_build,
        production_adapter_present: i.production_capable_build,
        runtime_authorized,
        orchestra_authorized,
        armed_requested: file.as_ref().is_some_and(|f| f.armed),
        live_boundary_allowed,
        entries_armed,
        feed_authority,
        gates,
    }
}

/// A real permit, or the reasons there is none. `for_entries` includes the account-accounting
/// condition; keeping already-open live trades managed must not depend on a transient read.
pub fn issue_permit(
    i: &Inputs,
    for_entries: bool,
) -> Result<crate::venue::ProductionPermit, Vec<String>> {
    let file = i.file.as_ref().ok().and_then(|f| f.as_ref());
    let enabled = i
        .contract
        .get("production_submission_enabled")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let live = file.is_some_and(|f| {
        f.runtime_authorized && f.orchestra_authorized && f.live_confirmation == CONFIRMATION
    });
    let collateral = !for_entries || (i.foreign_account_state.is_empty() && i.recon_ok);
    crate::venue::production_permit(
        &i.owner_blanks,
        enabled,
        i.fee_version.starts_with("KXNBAGAME_M1_VERIFIED"),
        live,
        collateral,
    )
}

pub fn read_file(path: &std::path::Path) -> Result<Option<AuthorizationFile>, String> {
    match std::fs::read(path) {
        Ok(b) => serde_json::from_slice(&b)
            .map(Some)
            .map_err(|e| format!("authorization file unreadable: {e}")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("authorization file: {e}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const NOW: i64 = 1_790_000_000_000;

    fn contract(enabled: bool) -> Value {
        json!({"production_submission_enabled": enabled})
    }

    fn file() -> AuthorizationFile {
        AuthorizationFile {
            schema: SCHEMA.into(),
            binary_sha256: "bin".into(),
            policy_hash: "pol".into(),
            config_hash: "cfg".into(),
            contract_sha256: "con".into(),
            runtime_authorized: true,
            orchestra_authorized: true,
            armed: true,
            live_confirmation: CONFIRMATION.into(),
            authorized_by: "owner".into(),
            authorized_at: "2026-09-01T00:00:00Z".into(),
            expires_at: "2099-01-01T00:00:00Z".into(),
            note: None,
            feed_authority: None,
        }
    }

    fn ok_inputs(c: &Value, blanks: &[String]) -> Inputs {
        Inputs {
            now_ms: NOW,
            production_capable_build: cfg!(feature = "production-orders"),
            binary_sha256: "bin".into(),
            policy_hash: "pol".into(),
            config_hash: "cfg".into(),
            contract_sha256: "con".into(),
            contract: c.clone(),
            file: Ok(Some(file())),
            kill_switch: false,
            owner_blanks: blanks.to_vec(),
            account_clean: true,
            recon_age_ms: Some(10_000),
            recon_ok: true,
            foreign_account_state: vec![],
            feeds_ok: true,
            feeds_detail: "24/24".into(),
            wal_healthy: true,
            storage_faults: vec![],
            unknown_orders: 0,
            blocking_incidents: vec![],
            emergency_ladder: (Some(25), Some(1)),
            fee_version: "KXNBAGAME_M1_VERIFIED_2026-09-27".into(),
        }
    }

    fn failing(a: &Authorization) -> Vec<&'static str> {
        a.gates.iter().filter(|g| !g.pass).map(|g| g.name).collect()
    }

    /// In a default build nothing can ever arm, whatever the file says.
    #[cfg(not(feature = "production-orders"))]
    #[test]
    fn a_default_build_can_never_arm_whatever_the_file_says() {
        let c = contract(true);
        let a = evaluate(&ok_inputs(&c, &[]));
        assert!(!a.production_capable_build && !a.live_boundary_allowed && !a.entries_armed);
        assert!(failing(&a).contains(&"PRODUCTION_CAPABLE_BUILD"));
    }

    #[cfg(feature = "production-orders")]
    mod armed_build {
        use super::*;

        #[test]
        fn every_gate_green_arms_and_each_gate_alone_disarms() {
            let c = contract(true);
            let a = evaluate(&ok_inputs(&c, &[]));
            assert!(
                a.live_boundary_allowed && a.entries_armed,
                "{:?}",
                failing(&a)
            );
            // knock out each input one at a time
            type Mutate = fn(&mut Inputs);
            let cases: Vec<(&str, Mutate)> = vec![
                ("kill", |i| i.kill_switch = true),
                ("account", |i| i.account_clean = false),
                ("stale recon", |i| i.recon_age_ms = Some(500_000)),
                ("foreign", |i| {
                    i.foreign_account_state = vec!["manual order".into()]
                }),
                ("feeds", |i| i.feeds_ok = false),
                ("wal", |i| i.wal_healthy = false),
                ("faults", |i| i.storage_faults = vec!["evidence".into()]),
                ("unknown", |i| i.unknown_orders = 1),
                ("incident", |i| i.blocking_incidents = vec!["x".into()]),
                ("ladder", |i| i.emergency_ladder = (None, None)),
            ];
            for (name, f) in cases {
                let c = contract(true);
                let mut i = ok_inputs(&c, &[]);
                f(&mut i);
                let a = evaluate(&i);
                assert!(!a.entries_armed, "{name}");
                // none of those withdraws authority to manage what is already open
                assert!(
                    a.live_boundary_allowed || name == "foreign",
                    "{name} must keep management authority"
                );
            }
        }

        #[test]
        fn ws_feed_authority_needs_a_file_bound_to_this_exact_build() {
            let c = contract(true);
            let mut f = file();
            f.feed_authority = Some("WS".into());
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f.clone()));
            assert_eq!(evaluate(&i).feed_authority, "WS");
            // no file or a wrong binary: REST; an unset value defaults to WS (bound file)
            let mut unset = f.clone();
            unset.feed_authority = None;
            i.file = Ok(Some(unset));
            assert_eq!(
                evaluate(&i).feed_authority,
                "WS",
                "WS is the default for a bound authorization"
            );
            i.file = Ok(None);
            assert_eq!(evaluate(&i).feed_authority, "REST");
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f.clone()));
            i.binary_sha256 = "other".into();
            assert_eq!(evaluate(&i).feed_authority, "REST");
            let mut g = f;
            g.feed_authority = Some("REST".into());
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(g));
            assert_eq!(evaluate(&i).feed_authority, "REST");
            // authority is independent of arming: disarmed, WS may still drive the model
            let mut f2 = file();
            f2.feed_authority = Some("WS".into());
            f2.armed = false;
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f2));
            let a = evaluate(&i);
            assert!(!a.entries_armed && a.feed_authority == "WS");
        }

        #[test]
        fn owner_policy_unresolved_blocks_arming_and_the_permit() {
            let c = contract(true);
            let blanks = vec!["hedge_timeout_retry_limits".to_string()];
            let a = evaluate(&ok_inputs(&c, &blanks));
            assert!(!a.entries_armed);
            assert!(
                !a.live_boundary_allowed,
                "the permit itself refuses unresolved owner fields"
            );
        }

        #[test]
        fn an_authorization_for_another_build_policy_config_or_contract_is_void() {
            for (name, f) in [
                (
                    "binary",
                    (|i: &mut Inputs| i.binary_sha256 = "other".into()) as fn(&mut Inputs),
                ),
                ("policy", |i| i.policy_hash = "other".into()),
                ("config", |i| i.config_hash = "other".into()),
                ("contract", |i| i.contract_sha256 = "other".into()),
            ] {
                let c = contract(true);
                let mut i = ok_inputs(&c, &[]);
                f(&mut i);
                let a = evaluate(&i);
                assert!(!a.live_boundary_allowed && !a.entries_armed, "{name}");
            }
        }

        #[test]
        fn missing_corrupt_or_wrongly_confirmed_files_do_not_authorize() {
            let c = contract(true);
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(None);
            assert!(!evaluate(&i).live_boundary_allowed);
            let mut i = ok_inputs(&c, &[]);
            i.file = Err("garbage".into());
            assert!(!evaluate(&i).live_boundary_allowed);
            let mut f = file();
            f.live_confirmation = "yes".into();
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f));
            assert!(!evaluate(&i).live_boundary_allowed);
            let mut f = file();
            f.schema = "something_else".into();
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f));
            assert!(!evaluate(&i).live_boundary_allowed);
        }

        #[test]
        fn disarming_by_flag_expiry_or_contract_flag_never_strands_management() {
            // armed flag off: entries blocked, management authority intact
            let c = contract(true);
            let mut f = file();
            f.armed = false;
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f));
            let a = evaluate(&i);
            assert!(a.live_boundary_allowed && !a.entries_armed && !a.armed_requested);
            // expired: same
            let mut f = file();
            f.expires_at = "2026-09-02T00:00:00Z".into();
            let mut i = ok_inputs(&c, &[]);
            i.file = Ok(Some(f));
            let a = evaluate(&i);
            assert!(a.live_boundary_allowed && !a.entries_armed);
            // runtime or orchestra revoked: explicit revocation does remove authority
            for which in 0..2 {
                let mut f = file();
                if which == 0 {
                    f.runtime_authorized = false
                } else {
                    f.orchestra_authorized = false
                }
                let mut i = ok_inputs(&c, &[]);
                i.file = Ok(Some(f));
                assert!(!evaluate(&i).live_boundary_allowed);
            }
            // the repository contract flag still disabled: no production orders at all
            let c0 = contract(false);
            let a = evaluate(&ok_inputs(&c0, &[]));
            assert!(!a.live_boundary_allowed && !a.entries_armed);
        }
    }
}
