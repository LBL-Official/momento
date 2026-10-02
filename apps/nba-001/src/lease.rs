//! Single-writer lease on the state directory. Held for the process life.
//! A lease protects this worker's state only, not shared collateral.

use std::fs::{File, OpenOptions};
use std::path::Path;

pub struct Lease {
    _file: File,
}

impl Lease {
    pub fn acquire(state_dir: &Path) -> Result<Self, String> {
        let path = state_dir.join("lease.lock");
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&path)
            .map_err(|e| format!("lease {}: {e}", path.display()))?;
        file.try_lock()
            .map_err(|_| "ALREADY_RUNNING: another momento-nba-001 holds the lease".to_string())?;
        Ok(Self { _file: file })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn second_writer_is_refused_until_the_first_releases() {
        let dir = std::env::temp_dir().join(format!("nba001-lease-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let first = Lease::acquire(&dir).unwrap();
        let second = Lease::acquire(&dir)
            .err()
            .expect("second writer must be refused");
        assert!(second.starts_with("ALREADY_RUNNING"), "{second}");
        drop(first);
        assert!(
            Lease::acquire(&dir).is_ok(),
            "lease is reacquirable after release (crash/restart)"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}
