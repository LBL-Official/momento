//! Durable append helper shared by the ledgers and outboxes.
//!
//! A failed append must leave the file exactly as it was: otherwise the next successful append is
//! glued onto torn bytes and the whole chain becomes unreadable. On failure the file is truncated
//! back to its prior length; if even that fails the caller is told the file is poisoned and must
//! refuse further writes. A partial row left by a crash is removed at open (`repair_tail`); rows
//! before it stay hash-verified by their owners.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::Path;

/// Injected failures for fault tests. `None` in production use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[allow(clippy::enum_variant_names)]
pub enum IoFault {
    /// write() fails before any byte lands (disk full).
    WriteFails,
    /// This many bytes land, then the write fails (disk fills mid-row / process dies mid-row).
    PartialThenFails(usize),
    /// All bytes land, fsync fails: durability unknown.
    FsyncFails,
}

pub const POISONED: &str = "DURABLE_POISONED";

pub fn append_line(path: &Path, line: &[u8], fault: Option<IoFault>) -> Result<(), String> {
    let before = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    let mut f = OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    let mut buf = Vec::with_capacity(line.len() + 1);
    buf.extend_from_slice(line);
    buf.push(b'\n');
    let result = match fault {
        Some(IoFault::WriteFails) => {
            Err(std::io::Error::other("injected: no space left on device"))
        }
        Some(IoFault::PartialThenFails(n)) => f
            .write_all(&buf[..n.min(buf.len().saturating_sub(1))])
            .and_then(|_| Err(std::io::Error::other("injected: write failed mid-row"))),
        Some(IoFault::FsyncFails) => f
            .write_all(&buf)
            .and_then(|_| Err(std::io::Error::other("injected: fsync failed"))),
        None => f.write_all(&buf).and_then(|_| f.sync_all()),
    };
    if let Err(e) = result {
        // Put the file back exactly as it was. If we cannot, nothing may be appended again.
        return match f.set_len(before).and_then(|_| f.sync_all()) {
            Ok(()) => Err(format!(
                "{}: append failed and was rolled back: {e}",
                path.display()
            )),
            Err(t) => Err(format!(
                "{POISONED}:{}: {e}; rollback failed: {t}",
                path.display()
            )),
        };
    }
    File::open(path.parent().unwrap_or(Path::new(".")))
        .and_then(|d| d.sync_all())
        .map_err(|e| format!("{}: directory fsync: {e}", path.display()))
}

/// Append without fsync. For projections whose source of truth is durable elsewhere (the order
/// outbox: the WAL holds every intent and recovery re-persists any intent missing here). The write
/// still reaches the OS before the caller proceeds, so a process crash loses nothing; only an OS
/// crash can lose the tail, and that tail is rebuilt from the WAL. A failed write is rolled back.
pub fn append_line_nosync(path: &Path, line: &[u8], fault: Option<IoFault>) -> Result<(), String> {
    let before = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    let mut f = OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    let mut buf = Vec::with_capacity(line.len() + 1);
    buf.extend_from_slice(line);
    buf.push(b'\n');
    let result = match fault {
        Some(IoFault::WriteFails) => {
            Err(std::io::Error::other("injected: no space left on device"))
        }
        Some(IoFault::PartialThenFails(n)) => f
            .write_all(&buf[..n.min(buf.len().saturating_sub(1))])
            .and_then(|_| Err(std::io::Error::other("injected: write failed mid-row"))),
        Some(IoFault::FsyncFails) | None => f.write_all(&buf),
    };
    if let Err(e) = result {
        return match f.set_len(before).and_then(|_| f.sync_all()) {
            Ok(()) => Err(format!(
                "{}: append failed and was rolled back: {e}",
                path.display()
            )),
            Err(t) => Err(format!(
                "{POISONED}:{}: {e}; rollback failed: {t}",
                path.display()
            )),
        };
    }
    Ok(())
}

/// A long-lived append handle: opened once, with the file length tracked so a failed write can be
/// rolled back without a `stat` and an `open` per row.
pub struct AppendHandle {
    file: File,
    len: u64,
}

/// Open (creating if needed) an append handle ahead of the first write, so file creation never
/// lands on the order path.
pub fn open_append_handle(path: &Path) -> Result<AppendHandle, String> {
    let len = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(AppendHandle { file, len })
}

/// As `append_line_nosync`, but through a handle kept open between rows (same bytes, same
/// rollback and poisoning behaviour; one `write` syscall instead of stat+open+write+close).
pub fn append_line_nosync_handle(
    path: &Path,
    handle: &mut Option<AppendHandle>,
    line: &[u8],
    fault: Option<IoFault>,
) -> Result<(), String> {
    if handle.is_none() {
        *handle = Some(open_append_handle(path)?);
    }
    let h = handle.as_mut().expect("opened above");
    let mut buf = Vec::with_capacity(line.len() + 1);
    buf.extend_from_slice(line);
    buf.push(b'\n');
    let result = match fault {
        Some(IoFault::WriteFails) => {
            Err(std::io::Error::other("injected: no space left on device"))
        }
        Some(IoFault::PartialThenFails(n)) => h
            .file
            .write_all(&buf[..n.min(buf.len().saturating_sub(1))])
            .and_then(|_| Err(std::io::Error::other("injected: write failed mid-row"))),
        Some(IoFault::FsyncFails) | None => h.file.write_all(&buf),
    };
    match result {
        Ok(()) => {
            h.len += buf.len() as u64;
            Ok(())
        }
        Err(e) => {
            let before = h.len;
            let rolled = h.file.set_len(before).and_then(|_| h.file.sync_all());
            // The handle's view of the file is suspect after a failed write: reopen next time.
            *handle = None;
            match rolled {
                Ok(()) => Err(format!(
                    "{}: append failed and was rolled back: {e}",
                    path.display()
                )),
                Err(t) => Err(format!(
                    "{POISONED}:{}: {e}; rollback failed: {t}",
                    path.display()
                )),
            }
        }
    }
}

/// Remove a partial final row (no trailing newline). Returns the bytes removed.
pub fn repair_tail(path: &Path) -> Result<usize, String> {
    let bytes = match std::fs::read(path) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(0),
        Err(e) => return Err(e.to_string()),
    };
    if bytes.is_empty() || bytes.last() == Some(&b'\n') {
        return Ok(0);
    }
    let keep = bytes.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
    let f = OpenOptions::new()
        .write(true)
        .open(path)
        .map_err(|e| e.to_string())?;
    f.set_len(keep as u64).map_err(|e| e.to_string())?;
    f.sync_all().map_err(|e| e.to_string())?;
    Ok(bytes.len() - keep)
}

#[cfg(test)]
mod tests {
    //! Storage-fault matrix for every durable component outside the engine WAL.
    //! Critical economic state (order outbox, execution ledger) must fail closed; projections and
    //! evidence degrade visibly. In every case a failed write leaves the file as it was.
    use super::*;
    use crate::ledger::Ledger;
    use crate::v1::alerts::{Alert, AlertOutbox};
    use crate::v1::outbox::OrderOutbox;
    use momento_strategy_nba::live_v1::Action;
    use momento_strategy_nba::portfolio_v1::Priority;

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "nba001-dur-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    /// Permission bits are not enforced for root (the ARM builder runs tests as root).
    fn permissions_enforced(d: &Path) -> bool {
        use std::os::unix::fs::PermissionsExt;
        let probe = d.join("probe");
        std::fs::create_dir_all(&probe).unwrap();
        std::fs::set_permissions(&probe, std::fs::Permissions::from_mode(0o555)).unwrap();
        let denied = std::fs::write(probe.join("x"), b"x").is_err();
        std::fs::set_permissions(&probe, std::fs::Permissions::from_mode(0o755)).unwrap();
        denied
    }

    fn lock_down(d: &Path, mode: u32) {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(d, std::fs::Permissions::from_mode(mode)).unwrap();
    }

    const FAULTS: [IoFault; 3] = [
        IoFault::WriteFails,
        IoFault::PartialThenFails(25),
        IoFault::FsyncFails,
    ];

    #[test]
    fn execution_ledger_failed_append_is_rolled_back_and_the_chain_stays_readable() {
        for f in FAULTS {
            let d = tmp("ledger");
            let mut l = Ledger::open(&d, "exec.jsonl").unwrap();
            l.append(1, "A", serde_json::json!({"n": 1}), "p", "c", "b")
                .unwrap();
            let before = std::fs::read(d.join("exec.jsonl")).unwrap();
            l.fault = Some(f);
            let e = l
                .append(2, "B", serde_json::json!({"n": 2}), "p", "c", "b")
                .unwrap_err();
            assert!(e.contains("rolled back"), "{f:?}: {e}");
            assert_eq!(
                std::fs::read(d.join("exec.jsonl")).unwrap(),
                before,
                "{f:?}: file must be unchanged"
            );
            // the next append continues the same chain (no glued/torn row)
            l.append(3, "C", serde_json::json!({"n": 3}), "p", "c", "b")
                .unwrap();
            drop(l);
            let l = Ledger::open(&d, "exec.jsonl").unwrap();
            assert_eq!(l.repaired_tail_bytes, 0);
            std::fs::remove_dir_all(&d).ok();
        }
    }

    #[test]
    fn crash_mid_append_leaves_a_partial_row_that_open_removes() {
        let d = tmp("ledger-crash");
        let mut l = Ledger::open(&d, "exec.jsonl").unwrap();
        l.append(1, "A", serde_json::json!({"n": 1}), "p", "c", "b")
            .unwrap();
        drop(l);
        use std::io::Write;
        std::fs::OpenOptions::new()
            .append(true)
            .open(d.join("exec.jsonl"))
            .unwrap()
            .write_all(b"{\"schema_ver")
            .unwrap();
        let mut l = Ledger::open(&d, "exec.jsonl").unwrap();
        assert_eq!(l.repaired_tail_bytes, 12);
        l.append(2, "B", serde_json::json!({"n": 2}), "p", "c", "b")
            .unwrap();
        std::fs::remove_dir_all(&d).ok();
    }

    #[test]
    fn alert_and_order_outboxes_roll_back_failed_appends_too() {
        for f in FAULTS {
            let d = tmp("outboxes");
            let mut a = AlertOutbox::open(&d.join("alerts"), 8).unwrap();
            a.raise(Alert::new("a1", 1, Priority::P0, "R", "e"))
                .unwrap();
            let before = std::fs::read(d.join("alerts/alert_outbox.jsonl")).unwrap();
            a.fault = Some(f);
            assert!(
                a.raise(Alert::new("a2", 2, Priority::P0, "R", "e"))
                    .is_err(),
                "{f:?}"
            );
            assert_eq!(
                std::fs::read(d.join("alerts/alert_outbox.jsonl")).unwrap(),
                before
            );
            assert_eq!(a.pending(), 1, "a failed raise is not remembered as raised");
            a.raise(Alert::new("a2", 3, Priority::P0, "R", "e"))
                .unwrap();

            // The order outbox is written without fsync (the WAL is the durable source of truth for
            // intents), so an fsync fault has nothing to fail there; write faults still roll back.
            if matches!(f, IoFault::FsyncFails) {
                std::fs::remove_dir_all(&d).ok();
                continue;
            }
            let mut o = OrderOutbox::open(&d.join("outbox"), 8).unwrap();
            let block = |r: &str| Action::Block {
                event_id: "g".into(),
                reason: r.into(),
            };
            o.enqueue(1, block("x")).unwrap();
            let before = std::fs::read(d.join("outbox/order_outbox.jsonl")).unwrap();
            o.fault = Some(f);
            assert!(
                o.enqueue(2, block("y")).is_err(),
                "{f:?}: an intent that is not durable must not be acknowledged"
            );
            assert_eq!(
                std::fs::read(d.join("outbox/order_outbox.jsonl")).unwrap(),
                before
            );
            assert_eq!(o.len(), 1, "{f:?}: in-memory view matches the file");
            o.enqueue(3, block("y")).unwrap();
            std::fs::remove_dir_all(&d).ok();
        }
    }

    #[test]
    fn corrupt_or_replaced_files_are_refused_not_trusted() {
        let d = tmp("corrupt");
        let mut l = Ledger::open(&d, "exec.jsonl").unwrap();
        l.append(1, "A", serde_json::json!({"n": 1}), "p", "c", "b")
            .unwrap();
        l.append(2, "B", serde_json::json!({"n": 2}), "p", "c", "b")
            .unwrap();
        drop(l);
        let p = d.join("exec.jsonl");
        std::fs::write(
            &p,
            std::fs::read_to_string(&p)
                .unwrap()
                .replacen("\"n\":1", "\"n\":7", 1),
        )
        .unwrap();
        assert!(Ledger::open(&d, "exec.jsonl").is_err(), "edited row");
        // the ledger path replaced by a directory
        std::fs::remove_file(&p).unwrap();
        std::fs::create_dir(&p).unwrap();
        assert!(
            Ledger::open(&d, "exec.jsonl").is_err(),
            "replaced by a directory"
        );
        // garbage alert outbox
        std::fs::create_dir_all(d.join("alerts")).unwrap();
        std::fs::write(d.join("alerts/alert_outbox.jsonl"), b"not json\n").unwrap();
        assert!(AlertOutbox::open(&d.join("alerts"), 8).is_err());
        std::fs::remove_dir_all(&d).ok();
    }

    #[test]
    fn permission_denied_and_read_only_directories_fail_without_corrupting_anything() {
        let d = tmp("perm");
        if !permissions_enforced(&d) {
            eprintln!("skipped: permissions are not enforced for this user (root)");
            return;
        }
        let mut l = Ledger::open(&d, "exec.jsonl").unwrap();
        l.append(1, "A", serde_json::json!({"n": 1}), "p", "c", "b")
            .unwrap();
        let before = std::fs::read(d.join("exec.jsonl")).unwrap();
        std::fs::set_permissions(
            d.join("exec.jsonl"),
            std::os::unix::fs::PermissionsExt::from_mode(0o444),
        )
        .unwrap();
        assert!(
            l.append(2, "B", serde_json::json!({"n": 2}), "p", "c", "b")
                .is_err()
        );
        assert_eq!(std::fs::read(d.join("exec.jsonl")).unwrap(), before);
        std::fs::set_permissions(
            d.join("exec.jsonl"),
            std::os::unix::fs::PermissionsExt::from_mode(0o644),
        )
        .unwrap();
        // read-only state directory: projections cannot be written, and say so
        let v = serde_json::json!({"a": 1});
        crate::journal::write_json_atomic(&d.join("room.json"), &v).unwrap();
        lock_down(&d, 0o555);
        assert!(
            crate::journal::write_json_atomic(&d.join("room.json"), &serde_json::json!({"a": 2}))
                .is_err()
        );
        lock_down(&d, 0o755);
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(
                &std::fs::read(d.join("room.json")).unwrap()
            )
            .unwrap(),
            v,
            "old projection intact"
        );
        std::fs::remove_dir_all(&d).ok();
    }

    #[test]
    fn projection_and_evidence_writes_never_overwrite_or_pretend() {
        let d = tmp("evid");
        // evidence: first write wins, a second is refused, and the bytes never change
        let p1 = serde_json::json!({"kind": "SIGNAL", "n": 1});
        let first = crate::v1::evidence::write_once(
            &d,
            "KXNBAGAME-X",
            crate::v1::evidence::Kind::Signal,
            &p1,
        )
        .unwrap();
        assert!(first.is_some());
        let again = crate::v1::evidence::write_once(
            &d,
            "KXNBAGAME-X",
            crate::v1::evidence::Kind::Signal,
            &serde_json::json!({"n": 2}),
        )
        .unwrap();
        assert!(again.is_none());
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&std::fs::read(first.unwrap()).unwrap())
                .unwrap()["n"],
            1
        );
        // a projection written to a missing directory fails loudly
        assert!(crate::journal::write_json_atomic(&d.join("missing/room.json"), &p1).is_err());
        if permissions_enforced(&d) {
            lock_down(&d.join("evidence"), 0o555);
            let denied = crate::v1::evidence::write_once(
                &d,
                "KXNBAGAME-Y",
                crate::v1::evidence::Kind::Signal,
                &p1,
            );
            lock_down(&d.join("evidence"), 0o755);
            assert!(
                denied.is_err(),
                "evidence write failure must be reported, not swallowed"
            );
        }
        std::fs::remove_dir_all(&d).ok();
    }
}
