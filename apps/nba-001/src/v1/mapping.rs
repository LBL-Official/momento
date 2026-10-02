//! Pregame Kalshi↔ESPN join. Structured abbrev + ESPN ID + start. No name fuzzy.

use chrono::{Datelike, NaiveDate, NaiveDateTime, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::Path;

use crate::journal::write_json_atomic;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct TeamRow {
    pub momento_id: String,
    pub espn_id: String,
    pub kalshi_abbrev: String,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct ParsedKalshiEvent {
    pub event_ticker: String,
    pub date: NaiveDate,
    pub abbrevs: [String; 2],
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MappingStatus {
    Proposed,
    Verified,
    Ambiguous,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PersistedMapping {
    pub event_id: String,
    pub sport: String,
    pub espn_event_id: String,
    pub espn_team_ids: [String; 2],
    pub espn_home_id: Option<String>,
    pub espn_away_id: Option<String>,
    pub kalshi_tickers: [String; 2],
    pub momento_team_ids: [String; 2],
    pub scheduled_start: Option<String>,
    pub season_type: Option<String>,
    pub season: String,
    pub status: MappingStatus,
    pub confidence: String,
    pub mapping_method: String,
    pub evidence: Value,
    pub created_ms: i64,
    pub updated_ms: i64,
}

#[derive(Clone, Debug, Default)]
pub struct TeamCatalog {
    by_abbrev: BTreeMap<String, TeamRow>,
    by_espn: BTreeMap<String, TeamRow>,
}

impl TeamCatalog {
    pub fn parse(raw: &str) -> Result<Self, String> {
        let v: Value = serde_json::from_str(raw).map_err(|e| e.to_string())?;
        let mut cat = Self::default();
        for t in v
            .get("teams")
            .and_then(|x| x.as_array())
            .ok_or("TEAM_CATALOG_MISSING")?
        {
            let row = TeamRow {
                momento_id: t
                    .get("momento_id")
                    .and_then(|x| x.as_str())
                    .ok_or("TEAM_ROW")?
                    .into(),
                espn_id: t
                    .get("espn_id")
                    .and_then(|x| x.as_str())
                    .ok_or("TEAM_ROW")?
                    .into(),
                kalshi_abbrev: t
                    .get("kalshi_abbrev")
                    .and_then(|x| x.as_str())
                    .ok_or("TEAM_ROW")?
                    .into(),
            };
            cat.by_abbrev.insert(row.kalshi_abbrev.clone(), row.clone());
            cat.by_espn.insert(row.espn_id.clone(), row);
        }
        Ok(cat)
    }

    /// Host installs the catalog beside the contract; a source checkout keeps it in the repo.
    pub const SEARCH_PATHS: [&'static str; 2] = [
        "/etc/momento/nba-001/nba_teams_v1.json",
        "research/vital/bots/nba-001/strategy/nba_teams_v1.json",
    ];

    pub fn load() -> Result<Self, String> {
        Self::load_from(&Self::SEARCH_PATHS.map(Path::new))
    }

    pub fn load_from(paths: &[&Path]) -> Result<Self, String> {
        let mut errs = Vec::new();
        for p in paths {
            match std::fs::read_to_string(p) {
                Ok(raw) => return Self::parse(&raw),
                Err(e) => errs.push(format!("{}: {e}", p.display())),
            }
        }
        Err(format!("TEAM_CATALOG_UNREADABLE: {}", errs.join("; ")))
    }

    pub fn espn_id(&self, abbrev: &str) -> Option<&TeamRow> {
        self.by_abbrev.get(abbrev)
    }
}

pub fn parse_kxnbagame_ticker(event_ticker: &str) -> Result<ParsedKalshiEvent, String> {
    let rest = event_ticker
        .strip_prefix("KXNBAGAME-")
        .ok_or("TICKER_NOT_KXNBAGAME")?;
    if rest.len() != 13 || !rest.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err("TICKER_SHAPE".into());
    }
    let yy: i32 = rest[0..2].parse().map_err(|_| "TICKER_YEAR")?;
    let mon = &rest[2..5];
    let dd: u32 = rest[5..7].parse().map_err(|_| "TICKER_DAY")?;
    let a = rest[7..10].to_string();
    let b = rest[10..13].to_string();
    if a == b {
        return Err("TICKER_SAME_TEAM".into());
    }
    let month = match mon {
        "JAN" => 1,
        "FEB" => 2,
        "MAR" => 3,
        "APR" => 4,
        "MAY" => 5,
        "JUN" => 6,
        "JUL" => 7,
        "AUG" => 8,
        "SEP" => 9,
        "OCT" => 10,
        "NOV" => 11,
        "DEC" => 12,
        _ => return Err("TICKER_MONTH".into()),
    };
    let date = NaiveDate::from_ymd_opt(2000 + yy, month, dd).ok_or("TICKER_DATE")?;
    Ok(ParsedKalshiEvent {
        event_ticker: event_ticker.into(),
        date,
        abbrevs: [a, b],
    })
}

pub fn scoreboard_date(d: NaiveDate) -> String {
    format!("{:04}{:02}{:02}", d.year(), d.month(), d.day())
}

#[derive(Clone, Debug)]
pub struct EspnGame {
    pub event_id: String,
    pub home_id: String,
    pub away_id: String,
    pub start_utc: Option<String>,
    pub season_type: Option<String>,
}

pub fn parse_scoreboard(raw: &Value) -> Result<Vec<EspnGame>, String> {
    let events = raw
        .get("events")
        .and_then(|e| e.as_array())
        .ok_or("ESPN_SCOREBOARD_EVENTS")?;
    let mut out = Vec::new();
    for ev in events {
        let event_id = ev
            .get("id")
            .and_then(|x| x.as_str())
            .ok_or("ESPN_EVENT_ID")?
            .to_string();
        let competitions = ev
            .get("competitions")
            .and_then(|c| c.as_array())
            .ok_or("ESPN_COMP")?;
        if competitions.len() != 1 {
            continue;
        }
        let c = &competitions[0];
        let comps = c
            .get("competitors")
            .and_then(|x| x.as_array())
            .ok_or("ESPN_TEAMS")?;
        if comps.len() != 2 {
            continue;
        }
        let mut home = None;
        let mut away = None;
        for t in comps {
            let id = t
                .pointer("/team/id")
                .and_then(|x| x.as_str())
                .ok_or("ESPN_TEAM_ID")?
                .to_string();
            match t.get("homeAway").and_then(|x| x.as_str()) {
                Some("home") => home = Some(id),
                Some("away") => away = Some(id),
                _ => return Err("ESPN_HOME_AWAY".into()),
            }
        }
        let (Some(home_id), Some(away_id)) = (home, away) else {
            continue;
        };
        let season_type = raw
            .pointer("/leagues/0/season/type/type")
            .and_then(|x| x.as_u64())
            .or_else(|| ev.pointer("/season/type").and_then(|x| x.as_u64()))
            .map(|n| match n {
                1 => "PRESEASON",
                2 => "REGULAR",
                3 => "POSTSEASON",
                _ => "UNKNOWN",
            })
            .map(str::to_string);
        out.push(EspnGame {
            event_id,
            home_id,
            away_id,
            start_utc: c
                .get("date")
                .or_else(|| ev.get("date"))
                .and_then(|x| x.as_str())
                .map(str::to_string),
            season_type,
        });
    }
    Ok(out)
}

pub fn propose(
    parsed: &ParsedKalshiEvent,
    tickers: [String; 2],
    catalog: &TeamCatalog,
    board: &[EspnGame],
    now_ms: i64,
    start_hint: Option<&str>,
) -> PersistedMapping {
    let Some(t0) = catalog.espn_id(&parsed.abbrevs[0]) else {
        return ambiguous(parsed, tickers, now_ms, "UNKNOWN_ABBREV_0");
    };
    let Some(t1) = catalog.espn_id(&parsed.abbrevs[1]) else {
        return ambiguous(parsed, tickers, now_ms, "UNKNOWN_ABBREV_1");
    };
    let ids = [t0.espn_id.as_str(), t1.espn_id.as_str()];
    let mut hits: Vec<&EspnGame> = board
        .iter()
        .filter(|g| {
            (g.home_id == ids[0] && g.away_id == ids[1])
                || (g.home_id == ids[1] && g.away_id == ids[0])
        })
        .collect();
    if let Some(hint) = start_hint {
        if let Some(want) = parse_start(hint) {
            hits.retain(|g| {
                g.start_utc
                    .as_deref()
                    .and_then(parse_start)
                    .is_some_and(|got| (got - want).num_minutes().abs() <= 180)
            });
        }
    }
    if hits.len() != 1 {
        return ambiguous(
            parsed,
            tickers,
            now_ms,
            if hits.is_empty() {
                "NO_ESPN_CANDIDATE"
            } else {
                "MULTIPLE_ESPN_CANDIDATES"
            },
        );
    }
    let g = hits[0];
    let home_first = g.home_id == t0.espn_id;
    PersistedMapping {
        event_id: parsed.event_ticker.clone(),
        sport: "NBA".into(),
        espn_event_id: g.event_id.clone(),
        espn_team_ids: if home_first {
            [t0.espn_id.clone(), t1.espn_id.clone()]
        } else {
            [t1.espn_id.clone(), t0.espn_id.clone()]
        },
        espn_home_id: Some(g.home_id.clone()),
        espn_away_id: Some(g.away_id.clone()),
        kalshi_tickers: tickers,
        momento_team_ids: if home_first {
            [t0.momento_id.clone(), t1.momento_id.clone()]
        } else {
            [t1.momento_id.clone(), t0.momento_id.clone()]
        },
        scheduled_start: g.start_utc.clone(),
        season_type: g.season_type.clone(),
        season: "2026-27".into(),
        status: MappingStatus::Verified,
        confidence: "EXACT_IDS_AND_DATE".into(),
        mapping_method: "KALSHI_ABBREV_ESPN_ID_START".into(),
        evidence: serde_json::json!({
            "abbrevs": parsed.abbrevs,
            "espn_event_id": g.event_id,
            "date": parsed.date.to_string(),
        }),
        created_ms: now_ms,
        updated_ms: now_ms,
    }
}

fn ambiguous(
    parsed: &ParsedKalshiEvent,
    tickers: [String; 2],
    now_ms: i64,
    why: &str,
) -> PersistedMapping {
    PersistedMapping {
        event_id: parsed.event_ticker.clone(),
        sport: "NBA".into(),
        espn_event_id: String::new(),
        espn_team_ids: [String::new(), String::new()],
        espn_home_id: None,
        espn_away_id: None,
        kalshi_tickers: tickers,
        momento_team_ids: parsed.abbrevs.clone(),
        scheduled_start: None,
        season_type: None,
        season: "2026-27".into(),
        status: MappingStatus::Ambiguous,
        confidence: why.into(),
        mapping_method: "KALSHI_ABBREV_ESPN_ID_START".into(),
        evidence: serde_json::json!({"reason": why, "abbrevs": parsed.abbrevs}),
        created_ms: now_ms,
        updated_ms: now_ms,
    }
}

fn parse_start(raw: &str) -> Option<chrono::DateTime<Utc>> {
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(raw) {
        return Some(dt.with_timezone(&Utc));
    }
    NaiveDateTime::parse_from_str(raw, "%Y-%m-%dT%H:%MZ")
        .ok()
        .or_else(|| NaiveDateTime::parse_from_str(raw, "%Y-%m-%dT%H:%M:%SZ").ok())
        .map(|n| Utc.from_utc_datetime(&n))
}

pub fn load_store(path: &Path) -> Vec<PersistedMapping> {
    let Ok(raw) = std::fs::read_to_string(path) else {
        return Vec::new();
    };
    serde_json::from_str(&raw).unwrap_or_default()
}

pub fn save_store(path: &Path, rows: &[PersistedMapping]) -> Result<(), String> {
    let v = serde_json::to_value(rows).map_err(|e| e.to_string())?;
    write_json_atomic(path, &v)
}

pub fn upsert(rows: &mut Vec<PersistedMapping>, next: PersistedMapping) {
    if let Some(old) = rows.iter_mut().find(|r| r.event_id == next.event_id) {
        if old.status == MappingStatus::Verified && next.status == MappingStatus::Ambiguous {
            return;
        }
        *old = next;
    } else {
        rows.push(next);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn catalog() -> TeamCatalog {
        TeamCatalog::parse(include_str!(
            "../../../../research/vital/bots/nba-001/strategy/nba_teams_v1.json"
        ))
        .unwrap()
    }

    #[test]
    fn catalog_load_falls_through_and_reports_every_path() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../research/vital/bots/nba-001/strategy/nba_teams_v1.json");
        let missing = Path::new("/nonexistent/nba_teams_v1.json");
        assert!(TeamCatalog::load_from(&[missing, repo.as_path()]).is_ok());
        let err = TeamCatalog::load_from(&[missing]).unwrap_err();
        assert!(err.starts_with("TEAM_CATALOG_UNREADABLE") && err.contains("nonexistent"));
    }

    #[test]
    fn ticker_and_unique_join_and_ambiguous() {
        let p = parse_kxnbagame_ticker("KXNBAGAME-26OCT20BOSDET").unwrap();
        assert_eq!(p.abbrevs, ["BOS".to_string(), "DET".to_string()]);
        assert_eq!(scoreboard_date(p.date), "20261020");
        let cat = catalog();
        let board = vec![EspnGame {
            event_id: "401".into(),
            home_id: "8".into(),
            away_id: "2".into(),
            start_utc: Some("2026-10-20T23:00Z".into()),
            season_type: Some("PRESEASON".into()),
        }];
        let ok = propose(
            &p,
            [
                "KXNBAGAME-26OCT20BOSDET-BOS".into(),
                "KXNBAGAME-26OCT20BOSDET-DET".into(),
            ],
            &cat,
            &board,
            1,
            None,
        );
        assert_eq!(ok.status, MappingStatus::Verified);
        assert_eq!(ok.espn_event_id, "401");
        let miss = propose(&p, ["A".into(), "B".into()], &cat, &[], 1, None);
        assert_eq!(miss.status, MappingStatus::Ambiguous);
        let two = propose(
            &p,
            ["A".into(), "B".into()],
            &cat,
            &[
                board[0].clone(),
                EspnGame {
                    event_id: "402".into(),
                    home_id: "2".into(),
                    away_id: "8".into(),
                    start_utc: Some("2026-10-20T01:00Z".into()),
                    season_type: Some("PRESEASON".into()),
                },
            ],
            1,
            None,
        );
        assert_eq!(two.status, MappingStatus::Ambiguous);
        let _ = json!({"ok": true});
    }
}
