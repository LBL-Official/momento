//! Persistent, bounded high-frequency tapes (WebSocket top-of-book, REST observations,
//! classification events) and the daily WS-vs-REST report built from them.
//!
//! Files live under `<state>/feedtape/` as one JSON object per line, one file per UTC day and
//! source. They are market-data evidence only: nothing here is a fill or a position.

use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::io::{BufRead, BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};

use serde_json::Value;

use super::feedcmp::{
    CadenceResult, Class, Classification, Counters, SidePath, Source, TapeRow, Touch,
    simulate_cadence,
};

/// Stop writing WebSocket rows for the day past this size; the shortfall is counted, never silent.
pub const MAX_DAY_BYTES: u64 = 120 * 1024 * 1024;
/// Prune the oldest day files when the directory grows past this.
pub const MAX_DIR_BYTES: u64 = 450 * 1024 * 1024;
pub const CADENCES_MS: [i64; 5] = [0, 1_000, 2_000, 5_000, 10_000];

pub fn utc_day(ms: i64) -> String {
    use chrono::TimeZone;
    chrono::Utc
        .timestamp_millis_opt(ms)
        .single()
        .map(|d| d.format("%Y%m%d").to_string())
        .unwrap_or_else(|| "19700101".into())
}

struct Sink {
    day: String,
    out: BufWriter<File>,
    bytes: u64,
}

pub struct FeedTapes {
    dir: PathBuf,
    ws: Option<Sink>,
    rest: Option<Sink>,
    events: Option<Sink>,
    pub rows_written: u64,
    pub rows_dropped: u64,
    pub last_error: Option<String>,
}

impl FeedTapes {
    pub fn open(state_dir: &Path) -> Self {
        let dir = state_dir.join("feedtape");
        let _ = std::fs::create_dir_all(&dir);
        Self {
            dir,
            ws: None,
            rest: None,
            events: None,
            rows_written: 0,
            rows_dropped: 0,
            last_error: None,
        }
    }

    fn sink<'a>(
        dir: &Path,
        slot: &'a mut Option<Sink>,
        name: &str,
        day: &str,
    ) -> std::io::Result<&'a mut Sink> {
        if slot.as_ref().is_none_or(|s| s.day != day) {
            let path = dir.join(format!("{name}_{day}.jsonl"));
            let bytes = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
            let f = OpenOptions::new().create(true).append(true).open(path)?;
            *slot = Some(Sink {
                day: day.to_string(),
                out: BufWriter::new(f),
                bytes,
            });
        }
        Ok(slot.as_mut().expect("just set"))
    }

    fn write(&mut self, which: u8, t_ms: i64, line: String) {
        let day = utc_day(t_ms);
        let dir = self.dir.clone();
        let res = match which {
            0 => Self::sink(&dir, &mut self.ws, "ws", &day),
            1 => Self::sink(&dir, &mut self.rest, "rest", &day),
            _ => Self::sink(&dir, &mut self.events, "events", &day),
        };
        match res {
            Ok(s) => {
                if which == 0 && s.bytes > MAX_DAY_BYTES {
                    self.rows_dropped += 1;
                    return;
                }
                let n = line.len() as u64 + 1;
                if writeln!(s.out, "{line}").is_ok() {
                    s.bytes += n;
                    self.rows_written += 1;
                } else {
                    self.rows_dropped += 1;
                }
            }
            Err(e) => {
                self.rows_dropped += 1;
                self.last_error = Some(e.to_string());
            }
        }
    }

    pub fn row(&mut self, r: &TapeRow) {
        let which = if r.src == Source::Ws { 0 } else { 1 };
        if let Ok(line) = serde_json::to_string(r) {
            self.write(which, r.t, line);
        }
    }

    pub fn event(&mut self, t_ms: i64, v: &Value) {
        self.write(2, t_ms, v.to_string());
    }

    pub fn flush(&mut self) {
        for s in [&mut self.ws, &mut self.rest, &mut self.events]
            .into_iter()
            .flatten()
        {
            let _ = s.out.flush();
        }
    }

    /// Keep the directory bounded: drop whole day files, oldest first.
    pub fn prune(&self) {
        let Ok(rd) = std::fs::read_dir(&self.dir) else {
            return;
        };
        let mut files: Vec<(String, PathBuf, u64)> = rd
            .flatten()
            .filter_map(|e| {
                let name = e.file_name().to_string_lossy().to_string();
                let size = e.metadata().ok()?.len();
                Some((name, e.path(), size))
            })
            .collect();
        files.sort_by(|a, b| a.0.rsplit('_').next().cmp(&b.0.rsplit('_').next()));
        let mut total: u64 = files.iter().map(|f| f.2).sum();
        for (_, path, size) in files {
            if total <= MAX_DIR_BYTES {
                break;
            }
            if std::fs::remove_file(path).is_ok() {
                total = total.saturating_sub(size);
            }
        }
    }
}

fn read_lines(path: &Path) -> Vec<Value> {
    let Ok(f) = File::open(path) else {
        return Vec::new();
    };
    BufReader::new(f)
        .lines()
        .map_while(Result::ok)
        .filter_map(|l| serde_json::from_str(&l).ok())
        .collect()
}

/// Per-game, per-side WebSocket step functions plus the game's first and last tape time.
pub fn read_ws_paths(dir: &Path, day: &str) -> BTreeMap<String, ([SidePath; 2], i64, i64)> {
    let mut out: BTreeMap<String, ([SidePath; 2], i64, i64)> = BTreeMap::new();
    for row in read_lines(&dir.join(format!("ws_{day}.jsonl"))) {
        let (Some(t), Some(g), Some(side), Some(b), Some(a)) = (
            row["t"].as_i64(),
            row["game"].as_str(),
            row["side"].as_u64(),
            row["bid_cc"].as_i64(),
            row["ask_cc"].as_i64(),
        ) else {
            continue;
        };
        if row["synced"].as_bool() != Some(true) || side > 1 {
            continue;
        }
        let e = out.entry(g.to_string()).or_insert_with(|| {
            (
                [SidePath { points: vec![] }, SidePath { points: vec![] }],
                t,
                t,
            )
        });
        e.0[side as usize].points.push((t, b, a));
        e.2 = e.2.max(t);
    }
    out
}

pub fn read_events(dir: &Path, day: &str) -> Vec<Classification> {
    read_lines(&dir.join(format!("events_{day}.jsonl")))
        .into_iter()
        .filter(|v| v.get("kind").and_then(Value::as_str) == Some("FIRST78_CLASSIFICATION"))
        .filter_map(|v| serde_json::from_value(v["classification"].clone()).ok())
        .collect()
}

pub fn cadence_table(
    dir: &Path,
    day: &str,
    rows: &[Classification],
) -> BTreeMap<i64, Vec<CadenceResult>> {
    let paths = read_ws_paths(dir, day);
    let mut table: BTreeMap<i64, Vec<CadenceResult>> = BTreeMap::new();
    for c in rows.iter().filter(|c| c.class != Class::HistoryUncertain) {
        let Some((sides, from, to)) = paths.get(&c.game) else {
            continue;
        };
        for cad in CADENCES_MS {
            let first: &Touch = &c.ws_first;
            table
                .entry(cad)
                .or_default()
                .push(simulate_cadence(sides, *from, *to, cad, first));
        }
    }
    table
}

/// Write the day's report (markdown, CSV, JSON). Returns the markdown path.
pub fn generate_report(
    state_dir: &Path,
    day: &str,
    games_monitored: usize,
    games_trusted: usize,
) -> std::io::Result<PathBuf> {
    let tapes = state_dir.join("feedtape");
    let rows = read_events(&tapes, day);
    let mut c = Counters::default();
    for r in &rows {
        c.add(r);
    }
    let cadence = cadence_table(&tapes, day, &rows);
    let out_dir = state_dir.join("reports");
    std::fs::create_dir_all(&out_dir)?;
    let md = out_dir.join(format!("WS_VS_REST_FIRST78_REPORT_{day}.md"));
    std::fs::write(
        &md,
        super::feedcmp::report_markdown(day, &c, &rows, &cadence, games_monitored, games_trusted),
    )?;
    std::fs::write(
        out_dir.join(format!("WS_VS_REST_FIRST78_REPORT_{day}.csv")),
        super::feedcmp::report_csv(&rows),
    )?;
    let json = serde_json::json!({
        "day": day, "games_monitored": games_monitored, "games_trusted": games_trusted,
        "counters": c, "events": rows, "cadence_simulation": cadence,
    });
    std::fs::write(
        out_dir.join(format!("WS_VS_REST_FIRST78_REPORT_{day}.json")),
        serde_json::to_vec_pretty(&json).unwrap_or_default(),
    )?;
    Ok(md)
}

/// `momento-nba-001 v1-feed-report YYYYMMDD [STATE_DIR]`
pub fn report_cli(args: &[String]) -> Result<(), (i32, String)> {
    let day = args
        .first()
        .ok_or((2, "usage: v1-feed-report YYYYMMDD [STATE_DIR]".to_string()))?;
    let state = args
        .get(1)
        .cloned()
        .or_else(|| std::env::var("MOMENTO_NBA_STATE_DIR").ok())
        .unwrap_or_else(|| "/var/lib/momento/nba-001".into());
    let path = generate_report(Path::new(&state), day, 0, 0).map_err(|e| (1, e.to_string()))?;
    println!("{}", path.display());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v1::feedcmp::GameCmp;

    fn tmp(n: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("ft-{n}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn ws_row(t: i64, game: &str, side: usize, b: i64, a: i64) -> TapeRow {
        TapeRow {
            t,
            src: Source::Ws,
            game: game.into(),
            side,
            bid_cc: Some(b),
            ask_cc: Some(a),
            mid2: Some((b + a) / 100),
            seq: Some(1),
            synced: true,
            period: Some(3),
            clock: Some(600),
            status: Some("in".into()),
            history: None,
        }
    }

    #[test]
    fn tapes_round_trip_into_a_report_with_a_cadence_table() {
        let d = tmp("a");
        let mut t = FeedTapes::open(&d);
        let day_ms = 1_791_000_000_000i64;
        // one game: touches 78c at +10s on side 0 for good
        for (dt, b, a) in [
            (0, 6_900, 7_100),
            (10_000, 7_700, 7_900),
            (50_000, 7_900, 8_100),
        ] {
            t.row(&ws_row(day_ms + dt, "G", 0, b, a));
        }
        t.row(&ws_row(day_ms, "G", 1, 2_800, 3_100));
        let mut g = GameCmp::new("G", true);
        g.on_sports("pre", 0, 0);
        g.on_ws(day_ms, 0, Some(6_900), Some(7_100), true);
        g.on_ws(day_ms, 1, Some(2_800), Some(3_100), true);
        g.on_sports("in", 3, 600);
        g.on_ws(day_ms + 10_000, 0, Some(7_700), Some(7_900), true);
        g.on_rest(day_ms + 10_400, 0, 77, 79);
        let c = g.poll(day_ms + 10_400, 1, Some(1_000)).unwrap();
        t.event(
            day_ms + 10_400,
            &serde_json::json!({"kind": "FIRST78_CLASSIFICATION", "classification": c}),
        );
        t.flush();
        let day = utc_day(day_ms);
        let md = generate_report(&d, &day, 1, 1).unwrap();
        let text = std::fs::read_to_string(md).unwrap();
        assert!(text.contains("EXACT") || text.contains("Exact"));
        assert!(text.contains("event-driven WS"));
        assert!(text.contains("10 s REST"));
        assert!(
            d.join("reports")
                .join(format!("WS_VS_REST_FIRST78_REPORT_{day}.json"))
                .exists()
        );
        let rows = read_events(&d.join("feedtape"), &day);
        assert_eq!(rows.len(), 1);
        assert_eq!(
            read_ws_paths(&d.join("feedtape"), &day)["G"].0[0]
                .points
                .len(),
            3
        );
    }

    #[test]
    fn uncertain_rows_are_not_part_of_the_replay_paths() {
        let d = tmp("b");
        let mut t = FeedTapes::open(&d);
        let mut r = ws_row(1_791_000_000_000, "G", 0, 7_000, 7_200);
        r.synced = false;
        t.row(&r);
        t.flush();
        assert!(read_ws_paths(&d.join("feedtape"), &utc_day(1_791_000_000_000)).is_empty());
    }

    #[test]
    fn the_tape_directory_is_bounded() {
        let d = tmp("c");
        let t = FeedTapes::open(&d);
        let dir = d.join("feedtape");
        std::fs::write(dir.join("ws_20260101.jsonl"), vec![b'x'; 10]).unwrap();
        t.prune(); // far below the cap: nothing removed
        assert!(dir.join("ws_20260101.jsonl").exists());
    }
}
