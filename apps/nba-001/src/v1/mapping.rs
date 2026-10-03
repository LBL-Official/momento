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
    if let Some(hint) = start_hint
        && let Some(want) = parse_start(hint)
    {
        hits.retain(|g| {
            g.start_utc
                .as_deref()
                .and_then(parse_start)
                .is_some_and(|got| (got - want).num_minutes().abs() <= 180)
        });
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
    // `Mapping` requires espn_team_ids[i] to be the team of tickers[i]. Each market's team comes
    // from its own ticker suffix, never from home/away order or from the event's abbreviation
    // order, and the pair must be exactly the event's two teams.
    let suffix = |t: &str| t.rsplit('-').next().unwrap_or("").to_string();
    let (Some(r0), Some(r1)) = (
        catalog.espn_id(&suffix(&tickers[0])),
        catalog.espn_id(&suffix(&tickers[1])),
    ) else {
        return ambiguous(parsed, tickers, now_ms, "TICKER_SUFFIX_UNKNOWN_TEAM");
    };
    let same = r0.espn_id == t0.espn_id && r1.espn_id == t1.espn_id;
    let swapped = r0.espn_id == t1.espn_id && r1.espn_id == t0.espn_id;
    if !(same || swapped) {
        return ambiguous(parsed, tickers, now_ms, "TICKER_TEAM_MISMATCH");
    }
    PersistedMapping {
        event_id: parsed.event_ticker.clone(),
        sport: "NBA".into(),
        espn_event_id: g.event_id.clone(),
        espn_team_ids: [r0.espn_id.clone(), r1.espn_id.clone()],
        espn_home_id: Some(g.home_id.clone()),
        espn_away_id: Some(g.away_id.clone()),
        kalshi_tickers: tickers,
        momento_team_ids: [r0.momento_id.clone(), r1.momento_id.clone()],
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

/// A persisted row is only usable if index i of every per-team array is the team of
/// kalshi_tickers[i]. Rows written before that rule (home-first order) fail this and are
/// regenerated by the next discovery pass instead of being trusted.
pub fn is_oriented(m: &PersistedMapping, cat: &TeamCatalog) -> bool {
    (0..2).all(|i| {
        let team = m.kalshi_tickers[i].rsplit('-').next().unwrap_or("");
        cat.espn_id(team).is_some_and(|r| {
            r.espn_id == m.espn_team_ids[i] && r.momento_id == m.momento_team_ids[i]
        })
    }) && m.espn_team_ids[0] != m.espn_team_ids[1]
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

    fn miatoor() -> (ParsedKalshiEvent, TeamCatalog) {
        (
            parse_kxnbagame_ticker("KXNBAGAME-26OCT03MIATOR").unwrap(),
            catalog(),
        )
    }
    fn game(home: &str, away: &str, start: &str) -> EspnGame {
        EspnGame {
            event_id: "401902644".into(),
            home_id: home.into(),
            away_id: away.into(),
            start_utc: Some(start.into()),
            season_type: Some("PRESEASON".into()),
        }
    }
    const MIA: &str = "KXNBAGAME-26OCT03MIATOR-MIA";
    const TOR: &str = "KXNBAGAME-26OCT03MIATOR-TOR";

    /// The defect that shipped: team ids were home-first while tickers kept market order, so
    /// scores/orientation attached to the wrong contract. Index i must always mean tickers[i].
    #[test]
    fn team_ids_follow_ticker_order_whatever_the_home_team_and_market_order() {
        let (p, cat) = miatoor();
        let mia = cat.espn_id("MIA").unwrap().clone();
        let tor = cat.espn_id("TOR").unwrap().clone();
        for (home, away) in [(&tor, &mia), (&mia, &tor)] {
            for tickers in [
                [MIA.to_string(), TOR.to_string()],
                [TOR.to_string(), MIA.to_string()],
            ] {
                let board = vec![game(&home.espn_id, &away.espn_id, "2026-10-03T23:00Z")];
                let m = propose(
                    &p,
                    tickers.clone(),
                    &cat,
                    &board,
                    1,
                    Some("2026-10-04T02:00:00Z"),
                );
                assert_eq!(m.status, MappingStatus::Verified, "{tickers:?}");
                #[allow(clippy::needless_range_loop)]
                for i in 0..2 {
                    let team = tickers[i].rsplit('-').next().unwrap();
                    assert_eq!(
                        m.espn_team_ids[i],
                        cat.espn_id(team).unwrap().espn_id,
                        "espn id {i} for {team}"
                    );
                    assert_eq!(
                        m.momento_team_ids[i],
                        cat.espn_id(team).unwrap().momento_id,
                        "momento id {i}"
                    );
                }
                // orientation is recorded separately and is never confused with ticker order
                assert_eq!(m.espn_home_id.as_deref(), Some(home.espn_id.as_str()));
                assert_eq!(m.espn_away_id.as_deref(), Some(away.espn_id.as_str()));
            }
        }
    }

    #[test]
    fn a_ticker_that_is_not_one_of_the_events_two_teams_is_ambiguous() {
        let (p, cat) = miatoor();
        let board = vec![game("28", "14", "2026-10-03T23:00Z")];
        // suffix names a different real team
        let m = propose(
            &p,
            [MIA.into(), "KXNBAGAME-26OCT03MIATOR-BOS".into()],
            &cat,
            &board,
            1,
            None,
        );
        assert_eq!(
            (m.status.clone(), m.evidence["reason"].as_str()),
            (MappingStatus::Ambiguous, Some("TICKER_TEAM_MISMATCH"))
        );
        // both tickers the same team
        let m = propose(
            &p,
            [MIA.into(), "KXNBAGAME-26OCT03MIATOR-MIA".into()],
            &cat,
            &board,
            1,
            None,
        );
        assert_eq!(m.status, MappingStatus::Ambiguous);
        // suffix not a known team
        let m = propose(
            &p,
            [MIA.into(), "KXNBAGAME-26OCT03MIATOR-ZZZ".into()],
            &cat,
            &board,
            1,
            None,
        );
        assert_eq!(m.status, MappingStatus::Ambiguous);
    }

    #[test]
    fn wrong_date_or_start_time_or_missing_event_is_never_verified() {
        let (p, cat) = miatoor();
        let t = [MIA.to_string(), TOR.to_string()];
        // ESPN game is 6 h away from Kalshi's expected start: a different game
        let far = vec![game("28", "14", "2026-10-03T12:00Z")];
        assert_eq!(
            propose(&p, t.clone(), &cat, &far, 1, Some("2026-10-04T02:00:00Z")).status,
            MappingStatus::Ambiguous
        );
        // no ESPN event at all
        assert_eq!(
            propose(&p, t.clone(), &cat, &[], 1, None).status,
            MappingStatus::Ambiguous
        );
        // a different pairing on the board
        let other = vec![game("1", "2", "2026-10-03T23:00Z")];
        assert_eq!(
            propose(&p, t, &cat, &other, 1, None).status,
            MappingStatus::Ambiguous
        );
    }

    #[test]
    fn a_verified_mapping_is_never_downgraded_by_a_later_ambiguous_pass() {
        let (p, cat) = miatoor();
        let t = [MIA.to_string(), TOR.to_string()];
        let good = propose(
            &p,
            t.clone(),
            &cat,
            &[game("28", "14", "2026-10-03T23:00Z")],
            1,
            None,
        );
        let bad = propose(&p, t, &cat, &[], 2, None);
        let mut store = vec![];
        upsert(&mut store, good);
        upsert(&mut store, bad);
        assert_eq!(store.len(), 1, "duplicate mapping collapses to one row");
        assert_eq!(store[0].status, MappingStatus::Verified);
    }

    #[test]
    fn rows_written_before_the_orientation_rule_are_not_trusted() {
        let (p, cat) = miatoor();
        let good = propose(
            &p,
            [MIA.into(), TOR.into()],
            &cat,
            &[game("28", "14", "2026-10-03T23:00Z")],
            1,
            None,
        );
        assert!(is_oriented(&good, &cat));
        // the old home-first row for the same game: ids [TOR, MIA] against tickers [MIA, TOR]
        let mut old = good.clone();
        old.espn_team_ids = ["28".into(), "14".into()];
        old.momento_team_ids = ["TOR".into(), "MIA".into()];
        assert!(!is_oriented(&old, &cat));
        old.espn_team_ids = ["14".into(), "14".into()];
        assert!(!is_oriented(&old, &cat), "duplicate team ids");
    }
}
