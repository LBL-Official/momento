//! Registry watcher (`schemas/registry_v1.md`): the only interface from the Python agent.
//!
//! Every poll it re-reads `<root>/registry/games/*.json` whose date is within +/- 2 days of
//! now, and computes the desired ticker set: `subscribe_from_utc <= now <= subscribe_until_utc`
//! and `state != cancelled`. A malformed or unreadable file is ignored (its last good content
//! keeps contributing) and reported once; it never clears the desired set.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

use serde_json::{Value, json};

use crate::core::Desired;
use crate::timeutil::{parse_date, parse_rfc3339};

const DAY: i64 = 86_400;

#[derive(Clone, Debug, PartialEq)]
struct GameWindow {
    game_key: String,
    tickers: Vec<String>,
    from: i64,
    until: i64,
    state: String,
}

#[derive(Clone, Debug, Default)]
struct FileState {
    games: Vec<GameWindow>,
    generation: Option<u64>,
    /// Signature of the last reported problem, so a bad file is reported once, not every poll.
    reported: Option<String>,
}

#[derive(Debug, Default)]
pub struct PollResult {
    pub desired: Desired,
    /// True when the desired ticker set differs from the previous poll.
    pub changed: bool,
    /// New problems to record as QUALITY `REGISTRY_UNREADABLE`.
    pub unreadable: Vec<Value>,
    /// REGISTRY record payload (set when `changed`).
    pub record: Option<Value>,
}

pub struct RegistryWatcher {
    dir: PathBuf,
    files: BTreeMap<String, FileState>,
    prev: Option<BTreeSet<String>>,
    pub polls: u64,
}

impl RegistryWatcher {
    pub fn new(root: &Path) -> Self {
        Self {
            dir: root.join("registry").join("games"),
            files: BTreeMap::new(),
            prev: None,
            polls: 0,
        }
    }

    pub fn poll(&mut self, now_secs: i64) -> PollResult {
        self.polls += 1;
        let mut unreadable = Vec::new();
        let mut seen: BTreeSet<String> = BTreeSet::new();
        if let Ok(rd) = fs::read_dir(&self.dir) {
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().to_string();
                let Some(stem) = name.strip_suffix(".json") else {
                    continue;
                };
                // Cheap prefilter on the file-name date (the agent names files by schedule date).
                let name_day = parse_date(stem);
                if name_day.is_some_and(|d| (d - now_secs.div_euclid(DAY) * DAY).abs() > 3 * DAY) {
                    continue;
                }
                seen.insert(name.clone());
                match read_file(&e.path()) {
                    Ok(parsed) => {
                        let sched = parsed.schedule_date.or(name_day);
                        let in_window = sched
                            .is_none_or(|d| (d - now_secs.div_euclid(DAY) * DAY).abs() <= 2 * DAY);
                        let st = self.files.entry(name.clone()).or_default();
                        st.reported = None;
                        if in_window {
                            st.generation = parsed.generation;
                            st.games = parsed.games;
                        } else {
                            st.games.clear();
                        }
                        for bad in parsed.skipped {
                            unreadable.push(
                                json!({"ev": "REGISTRY_UNREADABLE", "file": name, "reason": bad}),
                            );
                        }
                    }
                    Err(reason) => {
                        let st = self.files.entry(name.clone()).or_default();
                        let sig = reason.clone();
                        if st.reported.as_deref() != Some(sig.as_str()) {
                            st.reported = Some(sig);
                            unreadable.push(
                                json!({"ev": "REGISTRY_UNREADABLE", "file": name, "reason": reason,
                                                   "keeping_previous": !st.games.is_empty()}),
                            );
                        }
                    }
                }
            }
        }
        // A file that disappeared stops contributing.
        self.files.retain(|k, _| seen.contains(k));
        let mut desired = Desired::default();
        let mut gens = BTreeMap::new();
        for (name, st) in &self.files {
            if let Some(g) = st.generation {
                gens.insert(name.clone(), g);
            }
            for g in &st.games {
                if g.state != "cancelled" && g.from <= now_secs && now_secs <= g.until {
                    desired
                        .games
                        .entry(g.game_key.clone())
                        .or_default()
                        .extend(g.tickers.iter().cloned());
                }
            }
        }
        let set = desired.tickers();
        let changed = self.prev.as_ref() != Some(&set) && !(self.prev.is_none() && set.is_empty());
        let record = if changed {
            let (added, removed): (Vec<&String>, Vec<&String>) = match &self.prev {
                Some(p) => (set.difference(p).collect(), p.difference(&set).collect()),
                None => (set.iter().collect(), Vec::new()),
            };
            Some(json!({
                "registry_version": 1,
                "generations": gens,
                "tickers": set,
                "added": added,
                "removed": removed,
                "games": desired.games.keys().collect::<Vec<_>>(),
            }))
        } else {
            None
        };
        self.prev = Some(set);
        PollResult {
            desired,
            changed,
            unreadable,
            record,
        }
    }
}

struct Parsed {
    games: Vec<GameWindow>,
    schedule_date: Option<i64>,
    generation: Option<u64>,
    skipped: Vec<String>,
}

fn read_file(path: &Path) -> Result<Parsed, String> {
    let bytes = fs::read(path).map_err(|e| format!("read: {e}"))?;
    let v: Value = serde_json::from_slice(&bytes).map_err(|e| format!("json: {e}"))?;
    let obj = v.as_object().ok_or("top level is not an object")?;
    let games = obj
        .get("games")
        .and_then(Value::as_array)
        .ok_or("missing games array")?;
    let schedule_date = obj
        .get("schedule_date")
        .and_then(Value::as_str)
        .and_then(parse_date);
    let generation = obj.get("generation").and_then(Value::as_u64);
    let mut out = Vec::new();
    let mut skipped = Vec::new();
    for g in games {
        match game_window(g) {
            Ok(w) => out.push(w),
            Err(why) => skipped.push(why),
        }
    }
    Ok(Parsed {
        games: out,
        schedule_date,
        generation,
        skipped,
    })
}

fn game_window(g: &Value) -> Result<GameWindow, String> {
    let key = g
        .get("game_key")
        .and_then(Value::as_str)
        .ok_or("game without game_key")?
        .to_string();
    let tickers: Vec<String> = g
        .get("tickers")
        .and_then(Value::as_array)
        .ok_or_else(|| format!("{key}: missing tickers"))?
        .iter()
        .filter_map(|t| t.as_str().map(str::to_string))
        .filter(|t| !t.is_empty())
        .collect();
    let ts = |k: &str| -> Result<i64, String> {
        g.get(k)
            .and_then(Value::as_str)
            .and_then(parse_rfc3339)
            .ok_or_else(|| format!("{key}: bad or missing {k}"))
    };
    Ok(GameWindow {
        from: ts("subscribe_from_utc")?,
        until: ts("subscribe_until_utc")?,
        state: g
            .get("state")
            .and_then(Value::as_str)
            .unwrap_or("scheduled")
            .to_string(),
        game_key: key,
        tickers,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::timeutil::parse_rfc3339 as t;
    use std::sync::atomic::{AtomicU64, Ordering};

    static N: AtomicU64 = AtomicU64::new(0);

    fn root(tag: &str) -> PathBuf {
        let d = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("test-tmp")
            .join(format!(
                "reg-{tag}-{}-{}",
                std::process::id(),
                N.fetch_add(1, Ordering::Relaxed)
            ));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(d.join("registry").join("games")).unwrap();
        d
    }

    fn game(key: &str, a: &str, from: &str, until: &str, state: &str) -> Value {
        json!({"game_key": key, "tickers": [format!("{key}-{a}"), format!("{key}-X")],
               "subscribe_from_utc": from, "subscribe_until_utc": until, "state": state})
    }

    fn write(root: &Path, name: &str, date: &str, generation: u64, games: Vec<Value>) {
        let v = json!({"registry_version": 1, "generation": generation, "schedule_date": date, "games": games});
        fs::write(root.join("registry/games").join(name), v.to_string()).unwrap();
    }

    #[test]
    fn window_and_state_decide_the_desired_set() {
        let r = root("win");
        write(
            &r,
            "2026-10-06.json",
            "2026-10-06",
            17,
            vec![
                game(
                    "G1",
                    "A",
                    "2026-10-06T21:30:00Z",
                    "2026-10-07T07:00:00Z",
                    "scheduled",
                ),
                game(
                    "G2",
                    "B",
                    "2026-10-06T23:30:00Z",
                    "2026-10-07T07:00:00Z",
                    "scheduled",
                ),
                game(
                    "G3",
                    "C",
                    "2026-10-06T21:30:00Z",
                    "2026-10-07T07:00:00Z",
                    "cancelled",
                ),
                game(
                    "G4",
                    "D",
                    "2026-10-06T10:00:00Z",
                    "2026-10-06T12:00:00Z",
                    "final",
                ),
            ],
        );
        let mut w = RegistryWatcher::new(&r);
        let p = w.poll(t("2026-10-06T22:00:00Z").unwrap());
        assert_eq!(
            p.desired.tickers(),
            ["G1-A", "G1-X"].map(String::from).into_iter().collect()
        );
        assert!(p.changed);
        assert_eq!(p.record.as_ref().unwrap()["added"], json!(["G1-A", "G1-X"]));
        assert_eq!(
            p.record.as_ref().unwrap()["generations"]["2026-10-06.json"],
            17
        );
        // later: G2's window opens, G1 stays
        let p = w.poll(t("2026-10-06T23:45:00Z").unwrap());
        assert_eq!(p.desired.tickers().len(), 4);
        assert_eq!(p.record.as_ref().unwrap()["added"], json!(["G2-B", "G2-X"]));
        // unchanged poll: no record
        let p = w.poll(t("2026-10-06T23:46:00Z").unwrap());
        assert!(!p.changed && p.record.is_none());
        // everything expired
        let p = w.poll(t("2026-10-07T08:00:00Z").unwrap());
        assert!(p.desired.tickers().is_empty());
        assert_eq!(
            p.record.as_ref().unwrap()["removed"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
    }

    #[test]
    fn games_are_grouped_for_per_game_mode() {
        let r = root("grp");
        write(
            &r,
            "2026-10-06.json",
            "2026-10-06",
            1,
            vec![
                game(
                    "G1",
                    "A",
                    "2026-10-06T00:00:00Z",
                    "2026-10-08T00:00:00Z",
                    "live",
                ),
                game(
                    "G2",
                    "B",
                    "2026-10-06T00:00:00Z",
                    "2026-10-08T00:00:00Z",
                    "live",
                ),
            ],
        );
        let mut w = RegistryWatcher::new(&r);
        let p = w.poll(t("2026-10-06T22:00:00Z").unwrap());
        assert_eq!(p.desired.games.len(), 2);
        assert_eq!(p.desired.games["G1"].len(), 2);
    }

    #[test]
    fn malformed_file_keeps_previous_set_and_reports_once() {
        let r = root("bad");
        write(
            &r,
            "2026-10-06.json",
            "2026-10-06",
            1,
            vec![game(
                "G1",
                "A",
                "2026-10-06T00:00:00Z",
                "2026-10-08T00:00:00Z",
                "live",
            )],
        );
        let mut w = RegistryWatcher::new(&r);
        let now = t("2026-10-06T22:00:00Z").unwrap();
        assert_eq!(w.poll(now).desired.tickers().len(), 2);
        fs::write(r.join("registry/games/2026-10-06.json"), b"{ truncated").unwrap();
        let p = w.poll(now);
        assert_eq!(
            p.desired.tickers().len(),
            2,
            "previous set must survive a bad file"
        );
        assert!(!p.changed);
        assert_eq!(p.unreadable.len(), 1);
        assert_eq!(p.unreadable[0]["ev"], "REGISTRY_UNREADABLE");
        assert_eq!(p.unreadable[0]["file"], "2026-10-06.json");
        assert_eq!(p.unreadable[0]["keeping_previous"], true);
        // same defect again: not re-reported every 30 s
        assert!(w.poll(now).unreadable.is_empty());
        // fixed file: back to normal
        write(
            &r,
            "2026-10-06.json",
            "2026-10-06",
            2,
            vec![game(
                "G9",
                "Z",
                "2026-10-06T00:00:00Z",
                "2026-10-08T00:00:00Z",
                "live",
            )],
        );
        let p = w.poll(now);
        assert_eq!(
            p.desired.tickers(),
            ["G9-X", "G9-Z"].map(String::from).into_iter().collect()
        );
    }

    #[test]
    fn bad_game_entry_is_skipped_and_reported_other_games_survive() {
        let r = root("badgame");
        write(
            &r,
            "2026-10-06.json",
            "2026-10-06",
            1,
            vec![
                json!({"game_key": "BAD", "tickers": ["BAD-A"], "subscribe_from_utc": "yesterday"}),
                game(
                    "G1",
                    "A",
                    "2026-10-06T00:00:00Z",
                    "2026-10-08T00:00:00Z",
                    "live",
                ),
            ],
        );
        let mut w = RegistryWatcher::new(&r);
        let p = w.poll(t("2026-10-06T22:00:00Z").unwrap());
        assert_eq!(p.desired.tickers().len(), 2);
        assert_eq!(p.unreadable.len(), 1);
    }

    #[test]
    fn only_files_within_two_days_count_and_missing_dir_is_empty() {
        let r = root("old");
        write(
            &r,
            "2026-09-01.json",
            "2026-09-01",
            1,
            vec![game(
                "OLD",
                "A",
                "2026-09-01T00:00:00Z",
                "2026-12-01T00:00:00Z",
                "live",
            )],
        );
        write(
            &r,
            "2026-10-08.json",
            "2026-10-08",
            1,
            vec![game(
                "NEAR",
                "A",
                "2026-10-01T00:00:00Z",
                "2026-12-01T00:00:00Z",
                "live",
            )],
        );
        let mut w = RegistryWatcher::new(&r);
        let p = w.poll(t("2026-10-06T22:00:00Z").unwrap());
        assert!(p.desired.tickers().iter().all(|x| x.starts_with("NEAR")));
        assert_eq!(p.desired.tickers().len(), 2);
        let empty = RegistryWatcher::new(&r.join("nope")).poll(0);
        assert!(empty.desired.tickers().is_empty() && !empty.changed);
    }
}
