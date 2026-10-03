//! ESPN summary adapter. Explicit event/team IDs only; no name or home/away guessing.
//! ESPN's public site endpoint has no contracted freshness SLA. Receipt time is
//! not provider event time, so provider_ms remains None unless verified upstream.
use momento_strategy_nba::live_v1::{Mapping, Sport, SportsState};
use serde_json::Value;
use std::sync::atomic::{AtomicU64, Ordering};
use std::{io::Read, time::Duration};
/// Counters for the clock normalization (process-wide; shown in the Control Room).
pub static CLOCK_STRUCTURED_USED: AtomicU64 = AtomicU64::new(0);
pub static CLOCK_DISPLAY_FALLBACK_USED: AtomicU64 = AtomicU64::new(0);
pub static CLOCK_PARSE_FAILURE: AtomicU64 = AtomicU64::new(0);
pub static CLOCK_SOURCE_MISMATCH: AtomicU64 = AtomicU64::new(0);

pub fn clock_counters() -> Value {
    serde_json::json!({
        "ESPN_CLOCK_STRUCTURED_USED": CLOCK_STRUCTURED_USED.load(Ordering::Relaxed),
        "ESPN_CLOCK_DISPLAY_FALLBACK_USED": CLOCK_DISPLAY_FALLBACK_USED.load(Ordering::Relaxed),
        "ESPN_CLOCK_PARSE_FAILURE": CLOCK_PARSE_FAILURE.load(Ordering::Relaxed),
        "ESPN_CLOCK_SOURCE_MISMATCH": CLOCK_SOURCE_MISMATCH.load(Ordering::Relaxed),
    })
}

/// The structured clock and the display clock may differ by presentation rounding only.
const CLOCK_MISMATCH_TOLERANCE_MS: i64 = 1_100;

/// Parse a non-negative decimal into integer milliseconds without floating point. At most 9 digits
/// of integer part; any fraction is rounded half-up to the millisecond (ESPN sends tenths).
fn decimal_to_ms(raw: &str) -> Result<i64, String> {
    let (int_part, frac) = raw.split_once('.').unwrap_or((raw, ""));
    if int_part.is_empty()
        || int_part.len() > 9
        || !int_part.bytes().all(|b| b.is_ascii_digit())
        || !frac.bytes().all(|b| b.is_ascii_digit())
        || (raw.contains('.') && frac.is_empty())
    {
        return Err("ESPN_CLOCK_MALFORMED".into());
    }
    let whole: i64 = int_part.parse().map_err(|_| "ESPN_CLOCK_MALFORMED")?;
    let mut ms = whole * 1000;
    let digits: Vec<u32> = frac.bytes().map(|b| u32::from(b - b'0')).collect();
    let part = |i: usize| i64::from(digits.get(i).copied().unwrap_or(0));
    ms += part(0) * 100 + part(1) * 10 + part(2);
    if part(3) >= 5 {
        ms += 1;
    }
    Ok(ms)
}

/// Display clock forms: `m:ss`, `mm:ss` (optionally `.t`) and sub-minute `s.t` / `ss.t` / `0.0`.
pub fn parse_display_clock_ms(raw: &str) -> Result<i64, String> {
    let raw = raw.trim();
    if raw.is_empty() || raw.len() > 12 {
        return Err("ESPN_CLOCK_MALFORMED".into());
    }
    if let Some((min, rest)) = raw.split_once(':') {
        if min.is_empty() || min.len() > 2 || !min.bytes().all(|b| b.is_ascii_digit()) {
            return Err("ESPN_CLOCK_MALFORMED".into());
        }
        let (sec, frac) = rest.split_once('.').unwrap_or((rest, ""));
        if sec.len() != 2 || !sec.bytes().all(|b| b.is_ascii_digit()) {
            return Err("ESPN_CLOCK_MALFORMED".into());
        }
        let seconds: i64 = sec.parse().map_err(|_| "ESPN_CLOCK_MALFORMED")?;
        if seconds >= 60 || (rest.contains('.') && frac.is_empty()) {
            return Err("ESPN_CLOCK_INVALID".into());
        }
        let minutes: i64 = min.parse().map_err(|_| "ESPN_CLOCK_MALFORMED")?;
        let frac_ms = if frac.is_empty() {
            0
        } else {
            decimal_to_ms(&format!("0.{frac}"))?
        };
        return Ok(minutes * 60_000 + seconds * 1_000 + frac_ms);
    }
    // sub-minute decimal: strictly under one minute
    let ms = decimal_to_ms(raw)?;
    if ms >= 60_000 {
        return Err("ESPN_CLOCK_INVALID".into());
    }
    Ok(ms)
}

/// Structured clock: a JSON number of seconds remaining. Read through its decimal text so no
/// floating point arithmetic is involved.
fn structured_clock_ms(v: &Value) -> Result<i64, String> {
    let n = v.as_number().ok_or("ESPN_CLOCK_MALFORMED")?;
    let text = n.to_string();
    if text.starts_with('-') || text.contains(['e', 'E']) {
        return Err("ESPN_CLOCK_INVALID".into());
    }
    decimal_to_ms(&text)
}

/// Normalized clock for one status block, in milliseconds remaining in the period. The
/// structured numeric `clock` is canonical when present; `displayClock` is the fallback, and when
/// both exist and disagree beyond presentation rounding the state fails closed.
pub fn clock_ms(status: &Value) -> Result<Option<i64>, String> {
    let structured = status.get("clock").filter(|v| !v.is_null());
    let display = status.get("displayClock").and_then(Value::as_str);
    let result = match (structured, display) {
        (None, None) => return Ok(None),
        (Some(c), disp) => {
            let ms = structured_clock_ms(c);
            match (ms, disp.map(parse_display_clock_ms)) {
                (Ok(ms), Some(Ok(d))) => {
                    if (ms - d).abs() > CLOCK_MISMATCH_TOLERANCE_MS {
                        CLOCK_SOURCE_MISMATCH.fetch_add(1, Ordering::Relaxed);
                        Err("ESPN_CLOCK_SOURCE_MISMATCH".to_string())
                    } else {
                        CLOCK_STRUCTURED_USED.fetch_add(1, Ordering::Relaxed);
                        Ok(ms)
                    }
                }
                (Ok(ms), _) => {
                    CLOCK_STRUCTURED_USED.fetch_add(1, Ordering::Relaxed);
                    Ok(ms)
                }
                (Err(e), _) => Err(e),
            }
        }
        (None, Some(d)) => {
            let r = parse_display_clock_ms(d);
            if r.is_ok() {
                CLOCK_DISPLAY_FALLBACK_USED.fetch_add(1, Ordering::Relaxed);
            }
            r
        }
    };
    if result.is_err() && !matches!(&result, Err(e) if e == "ESPN_CLOCK_SOURCE_MISMATCH") {
        CLOCK_PARSE_FAILURE.fetch_add(1, Ordering::Relaxed);
    }
    result.map(Some)
}

pub fn parse_summary(raw: &Value, m: &Mapping, received_ms: i64) -> Result<SportsState, String> {
    let h = raw.get("header").ok_or("ESPN_HEADER_MISSING")?;
    if h.get("id").and_then(Value::as_str) != Some(m.espn_event_id.as_str()) {
        return Err("ESPN_EVENT_MISMATCH".into());
    }
    let competitions = h
        .get("competitions")
        .and_then(Value::as_array)
        .ok_or("ESPN_COMPETITION_MISSING")?;
    if competitions.len() != 1 {
        return Err("ESPN_COMPETITION_AMBIGUOUS".into());
    }
    let c = &competitions[0];
    let competitors = c
        .get("competitors")
        .and_then(Value::as_array)
        .ok_or("ESPN_TEAMS_MISSING")?;
    if competitors.len() != 2 || m.espn_team_ids[0] == m.espn_team_ids[1] {
        return Err("ESPN_TEAMS_AMBIGUOUS".into());
    }
    // A scheduled game carries no score, period or clock. Only `pre` may default them to zero.
    let pregame = c.pointer("/status/type/state").and_then(Value::as_str) == Some("pre");
    let mut scores = [0; 2];
    for (i, id) in m.espn_team_ids.iter().enumerate() {
        let matching: Vec<_> = competitors
            .iter()
            .filter(|t| t.pointer("/team/id").and_then(Value::as_str) == Some(id.as_str()))
            .collect();
        if matching.len() != 1 {
            return Err("ESPN_TEAM_MISMATCH".into());
        }
        scores[i] = match matching[0].get("score").and_then(Value::as_str) {
            Some(v) => v.parse().map_err(|_| "ESPN_SCORE_INVALID")?,
            None if pregame => 0,
            None => return Err("ESPN_SCORE_MISSING".into()),
        };
    }
    let s = c.get("status").ok_or("ESPN_STATUS_MISSING")?;
    let status = s
        .pointer("/type/state")
        .and_then(Value::as_str)
        .ok_or("ESPN_STATE_MISSING")?;
    if !["pre", "in", "post"].contains(&status) {
        return Err("ESPN_STATE_UNKNOWN".into());
    }
    // Delayed/postponed/suspended competitions may retain an 'in' state.
    if s.pointer("/type/name")
        .and_then(Value::as_str)
        .is_some_and(|name| {
            name.contains("POSTPONED")
                || name.contains("SUSPENDED")
                || name.contains("CANCELED")
                || name.contains("DELAYED")
        })
    {
        return Err("ESPN_GAME_NOT_ACTIVE".into());
    }
    let period = match s.get("period").and_then(Value::as_u64) {
        Some(p) => u8::try_from(p).map_err(|_| "ESPN_PERIOD_INVALID")?,
        None if status == "pre" => 0,
        None => return Err("ESPN_PERIOD_MISSING".into()),
    };
    let maximum_ms: i64 = match m.sport {
        Sport::NBA => 720_000,
        Sport::NCAAB => 1_200_000,
    };
    let clock_ms = match clock_ms(s)? {
        Some(ms) => ms,
        None if status == "pre" => 0,
        None => {
            CLOCK_PARSE_FAILURE.fetch_add(1, Ordering::Relaxed);
            return Err("ESPN_CLOCK_MISSING".into());
        }
    };
    if !(0..=maximum_ms).contains(&clock_ms) || (status == "in" && period == 0) {
        CLOCK_PARSE_FAILURE.fetch_add(1, Ordering::Relaxed);
        return Err("ESPN_CLOCK_INVALID".into());
    }
    // The reducer works in whole seconds. Round UP so a period with any time left is never read
    // as over: 0.1 s -> 1, only an exact 0.0 -> 0 (the quarter has ended).
    let clock_seconds = u16::try_from((clock_ms + 999) / 1000).map_err(|_| "ESPN_CLOCK_INVALID")?;
    Ok(SportsState {
        event_id: m.event_id.clone(),
        status: status.into(),
        period,
        clock_seconds,
        scores,
        received_ms,
        provider_ms: None,
    })
}

/// ESPN season type is observation only. It does not change Q3 eligibility.
/// 1 = preseason, 2 = regular, 3 = postseason. A calendar date is not a switch.
pub fn season_type(raw: &Value) -> Option<&'static str> {
    let n = raw
        .pointer("/header/season/type")
        .and_then(|v| v.as_u64())
        .or_else(|| {
            raw.pointer("/header/season/type")
                .and_then(|v| v.as_i64())
                .map(|i| i as u64)
        })?;
    match n {
        1 => Some("PRESEASON"),
        2 => Some("REGULAR"),
        3 => Some("POSTSEASON"),
        _ => Some("UNKNOWN"),
    }
}
pub fn fetch(m: &Mapping) -> Result<Value, String> {
    if m.espn_event_id.is_empty() || !m.espn_event_id.bytes().all(|b| b.is_ascii_digit()) {
        return Err("ESPN_EVENT_ID_INVALID".into());
    }
    let sport = match m.sport {
        Sport::NBA => "nba",
        Sport::NCAAB => "mens-college-basketball",
    };
    let url = format!(
        "https://site.api.espn.com/apis/site/v2/sports/basketball/{sport}/summary?event={}",
        m.espn_event_id
    );
    let response = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(5))
        .redirects(0)
        .build()
        .get(&url)
        .call()
        .map_err(|e| format!("ESPN_HTTP:{e}"))?;
    let mut bytes = Vec::new();
    response
        .into_reader()
        .take(4_194_305)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() > 4_194_304 {
        return Err("ESPN_RESPONSE_TOO_LARGE".into());
    }
    serde_json::from_slice(&bytes).map_err(|e| format!("ESPN_JSON:{e}"))
}

pub fn fetch_scoreboard(sport: &str, yyyymmdd: &str) -> Result<Value, String> {
    if sport != "nba" && sport != "mens-college-basketball" {
        return Err("ESPN_SPORT_REFUSED".into());
    }
    if yyyymmdd.len() != 8 || !yyyymmdd.bytes().all(|b| b.is_ascii_digit()) {
        return Err("ESPN_DATE_INVALID".into());
    }
    let url = format!(
        "https://site.api.espn.com/apis/site/v2/sports/basketball/{sport}/scoreboard?dates={yyyymmdd}"
    );
    let response = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(5))
        .redirects(0)
        .build()
        .get(&url)
        .call()
        .map_err(|e| format!("ESPN_HTTP:{e}"))?;
    let mut bytes = Vec::new();
    response
        .into_reader()
        .take(4_194_305)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() > 4_194_304 {
        return Err("ESPN_RESPONSE_TOO_LARGE".into());
    }
    serde_json::from_slice(&bytes).map_err(|e| format!("ESPN_JSON:{e}"))
}

pub fn probe(args: &[String]) -> Result<(), (i32, String)> {
    let run = || -> Result<(), String> {
        if args.len() != 1 {
            return Err("usage: v1-espn MAPPING_JSON".into());
        }
        let m: Mapping =
            serde_json::from_slice(&std::fs::read(&args[0]).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        let raw = fetch(&m)?;
        let s = parse_summary(&raw, &m, crate::engine::now_ms())?;
        println!(
            "{}",
            serde_json::json!({"mode":"OBSERVE_ONLY","state":s,"raw":raw})
        );
        Ok(())
    };
    run().map_err(|e| (78, e))
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    fn mapping() -> Mapping {
        Mapping {
            event_id: "KX-event".into(),
            sport: Sport::NBA,
            tickers: ["A".into(), "B".into()],
            espn_event_id: "123".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "2026-27".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "fixture".into(),
        }
    }
    fn raw() -> Value {
        json!({"header":{"id":"123","competitions":[{"competitors":[
        {"team":{"id":"2"},"score":"50"},{"team":{"id":"1"},"score":"60"}],
        "status":{"period":3,"displayClock":"10:05","type":{"state":"in","name":"STATUS_IN_PROGRESS"}}}]}})
    }
    #[test]
    fn identity_order_and_clock_are_explicit() {
        let s = parse_summary(&raw(), &mapping(), 100).unwrap();
        assert_eq!(s.scores, [60, 50]);
        assert_eq!(s.clock_seconds, 605);
        assert_eq!(s.provider_ms, None);
    }
    #[test]
    fn preseason_and_regular_are_labels_not_eligibility() {
        let mut r = raw();
        r["header"]["season"] = json!({"type": 1});
        assert_eq!(season_type(&r), Some("PRESEASON"));
        r["header"]["season"] = json!({"type": 2});
        assert_eq!(season_type(&r), Some("REGULAR"));
        let s = parse_summary(&r, &mapping(), 100).unwrap();
        assert_eq!(s.period, 3);
        assert!(momento_strategy_nba::live_v1::window(Sport::NBA, &s));
    }

    #[test]
    fn scheduled_game_without_score_period_or_clock_is_a_pregame_state() {
        let mut r = raw();
        r["header"]["competitions"][0]["status"] =
            serde_json::json!({"type":{"name":"STATUS_SCHEDULED","state":"pre"}});
        for t in r["header"]["competitions"][0]["competitors"]
            .as_array_mut()
            .unwrap()
        {
            t.as_object_mut().unwrap().remove("score");
        }
        let s = parse_summary(&r, &mapping(), 100).unwrap();
        assert_eq!(
            (s.status.as_str(), s.period, s.clock_seconds, s.scores),
            ("pre", 0, 0, [0, 0])
        );
        // The same omissions are malformed once the game is live.
        r["header"]["competitions"][0]["status"]["type"]["state"] = "in".into();
        assert!(parse_summary(&r, &mapping(), 100).is_err());
    }

    /// RECORDED_REPLAY: live ESPN summary header captured 2026-10-01 for MIA @ TOR (preseason).
    #[test]
    fn recorded_live_pregame_summary_parses() {
        let r: Value = serde_json::from_str(include_str!(
            "../../tests_data/espn_summary_pre_401902644.json"
        ))
        .unwrap();
        let mut m = mapping();
        m.espn_event_id = "401902644".into();
        m.espn_team_ids = ["28".into(), "14".into()];
        let s = parse_summary(&r, &m, 1).unwrap();
        assert_eq!((s.status.as_str(), s.period), ("pre", 0));
        assert_eq!(season_type(&r), Some("PRESEASON"));
    }

    fn live(period: u64, structured: Option<serde_json::Value>, display: Option<&str>) -> Value {
        let mut status =
            json!({"period": period, "type": {"state": "in", "name": "STATUS_IN_PROGRESS"}});
        if let Some(c) = structured {
            status["clock"] = c;
        }
        if let Some(d) = display {
            status["displayClock"] = json!(d);
        }
        json!({"header": {"id": "123", "competitions": [{"competitors": [
            {"team": {"id": "2"}, "score": "50"}, {"team": {"id": "1"}, "score": "60"}], "status": status}]}})
    }

    /// The scoreboard shape: one event whose competition carries the status, converted by the same
    /// adapter the supervisor uses.
    fn board_event(
        period: u64,
        structured: Option<serde_json::Value>,
        display: Option<&str>,
    ) -> Value {
        let comp = live(period, structured, display)["header"]["competitions"][0].clone();
        crate::v1::fastpoll::scoreboard_event_as_summary(
            &json!({"id": "123", "competitions": [comp]}),
        )
        .unwrap()
        .1
    }

    #[test]
    fn every_display_form_normalizes_to_integer_milliseconds() {
        for (raw, ms) in [
            ("12:00", 720_000),
            ("5:03", 303_000),
            ("0:59", 59_000),
            ("0:01", 1_000),
            ("0:00", 0),
            ("45.3", 45_300),
            ("9.8", 9_800),
            ("0.0", 0),
            ("59.9", 59_900),
            ("0.1", 100),
            ("1:01", 61_000),
            ("10:05", 605_000),
            ("0:09.8", 9_800),
            ("7", 7_000),
        ] {
            assert_eq!(parse_display_clock_ms(raw), Ok(ms), "{raw}");
        }
    }

    #[test]
    fn malformed_clock_text_is_rejected_never_interpreted() {
        for raw in [
            "",
            " ",
            "abc",
            ":",
            "1:",
            ":30",
            "1:5",
            "1:60",
            "10:99",
            "1:2:3",
            "-1",
            "-0.5",
            "1e2",
            "NaN",
            "inf",
            "infinity",
            "12.",
            ".5",
            "1..2",
            "60.0",
            "75",
            "5:03:",
            "5.03.1",
            "0:5x",
            "１２:00",
            "12:00 PM",
            "1:00.",
            "123:00",
            "1,5",
            "0.0.0",
        ] {
            assert!(parse_display_clock_ms(raw).is_err(), "must reject {raw:?}");
        }
    }

    #[test]
    fn the_structured_clock_is_canonical_and_the_display_clock_is_a_fallback_or_a_check() {
        let used = CLOCK_STRUCTURED_USED.load(Ordering::Relaxed);
        let fb = CLOCK_DISPLAY_FALLBACK_USED.load(Ordering::Relaxed);
        // structured only (a numeric number of seconds, float or integer)
        assert_eq!(clock_ms(&json!({"clock": 45.3})), Ok(Some(45_300)));
        assert_eq!(clock_ms(&json!({"clock": 303})), Ok(Some(303_000)));
        assert_eq!(clock_ms(&json!({"clock": 0.0})), Ok(Some(0)));
        assert_eq!(clock_ms(&json!({"clock": 719.9})), Ok(Some(719_900)));
        // both present and consistent (display is whole-second presentation of the same instant)
        assert_eq!(
            clock_ms(&json!({"clock": 302.6, "displayClock": "5:03"})),
            Ok(Some(302_600))
        );
        assert_eq!(
            clock_ms(&json!({"clock": 45.3, "displayClock": "45.3"})),
            Ok(Some(45_300))
        );
        // display only
        assert_eq!(clock_ms(&json!({"displayClock": "45.3"})), Ok(Some(45_300)));
        assert_eq!(
            clock_ms(&json!({"displayClock": "5:03"})),
            Ok(Some(303_000))
        );
        // nothing at all
        assert_eq!(clock_ms(&json!({})), Ok(None));
        assert!(CLOCK_STRUCTURED_USED.load(Ordering::Relaxed) >= used + 5);
        assert!(CLOCK_DISPLAY_FALLBACK_USED.load(Ordering::Relaxed) >= fb + 2);
    }

    #[test]
    fn a_disagreeing_pair_fails_closed_and_is_counted() {
        let mm = CLOCK_SOURCE_MISMATCH.load(Ordering::Relaxed);
        assert_eq!(
            clock_ms(&json!({"clock": 600.0, "displayClock": "5:03"})),
            Err("ESPN_CLOCK_SOURCE_MISMATCH".to_string())
        );
        assert_eq!(
            clock_ms(&json!({"clock": 45.3, "displayClock": "0:10"})),
            Err("ESPN_CLOCK_SOURCE_MISMATCH".to_string())
        );
        assert!(CLOCK_SOURCE_MISMATCH.load(Ordering::Relaxed) >= mm + 2);
        // through the full parser: no state is produced
        assert!(parse_summary(&live(3, Some(json!(600.0)), Some("5:03")), &mapping(), 1).is_err());
    }

    #[test]
    fn invalid_structured_or_display_clocks_fail_closed() {
        let pf = CLOCK_PARSE_FAILURE.load(Ordering::Relaxed);
        for v in [
            json!(-1.0),
            json!("12:00"),
            json!(true),
            json!(1e30),
            json!(721.0),
            json!(-0.001),
        ] {
            assert!(
                parse_summary(&live(3, Some(v.clone()), None), &mapping(), 1).is_err(),
                "{v}"
            );
        }
        for d in ["", "abc", "1:99", "-3", "NaN", "12:00 PM"] {
            assert!(
                parse_summary(&live(3, None, Some(d)), &mapping(), 1).is_err(),
                "{d:?}"
            );
        }
        // a live game with no clock at all is malformed
        assert!(parse_summary(&live(3, None, None), &mapping(), 1).is_err());
        assert!(CLOCK_PARSE_FAILURE.load(Ordering::Relaxed) > pf);
        // NaN/inf cannot even be expressed as a JSON number; the string forms are rejected above
        assert!(clock_ms(&json!({"clock": null, "displayClock": "1:30"})).is_ok());
    }

    /// Q3 eligibility and Q3 end under every representation, for both payload shapes.
    #[test]
    fn q3_window_and_end_follow_the_normalized_clock_for_summary_and_scoreboard_shapes() {
        use momento_strategy_nba::live_v1::{window, window_ended};
        let m = mapping();
        // (period, structured seconds, display, in window, ended)
        let cases: [(u64, f64, &str, bool, bool); 8] = [
            (3, 61.0, "1:01", true, false),
            (3, 60.0, "1:00", true, false),
            (3, 59.9, "59.9", true, false),
            (3, 45.3, "45.3", true, false),
            (3, 0.1, "0.1", true, false),
            (3, 0.0, "0.0", true, true), // window() is just "Q3 live"; window_ended() is what ends entry eligibility
            (4, 720.0, "12:00", false, true),
            (4, 600.5, "10:00", false, true),
        ];
        for (period, secs, disp, in_window, ended) in cases {
            for (name, raw) in [
                (
                    "summary structured+display",
                    live(period, Some(json!(secs)), Some(disp)),
                ),
                (
                    "summary structured only",
                    live(period, Some(json!(secs)), None),
                ),
                ("summary display only", live(period, None, Some(disp))),
                (
                    "scoreboard event",
                    board_event(period, Some(json!(secs)), Some(disp)),
                ),
            ] {
                let st = parse_summary(&raw, &m, 7)
                    .unwrap_or_else(|e| panic!("{name} P{period} {disp}: {e}"));
                assert_eq!(st.period as u64, period);
                assert_eq!(
                    window(Sport::NBA, &st),
                    in_window,
                    "{name} P{period} {disp}"
                );
                assert_eq!(
                    window_ended(Sport::NBA, &st),
                    ended,
                    "{name} P{period} {disp}"
                );
                // a live sub-minute display never turns a valid state into an error or a pause
                assert_eq!(st.status, "in");
            }
        }
    }

    #[test]
    fn a_q3_to_q4_transition_never_opens_q4_and_every_q4_clock_is_outside_the_window() {
        use momento_strategy_nba::live_v1::{window, window_ended};
        let m = mapping();
        let mut last_secs = u16::MAX;
        for secs in [4.0, 0.1, 0.0] {
            let st = parse_summary(&live(3, Some(json!(secs)), None), &m, 1).unwrap();
            assert!(
                st.clock_seconds <= last_secs,
                "clock never increases within a period"
            );
            last_secs = st.clock_seconds;
        }
        for clock in [json!(720.0), json!(719.9), json!(300.0), json!(0.0)] {
            let st = parse_summary(&live(4, Some(clock), None), &m, 1).unwrap();
            assert!(!window(Sport::NBA, &st) && window_ended(Sport::NBA, &st));
        }
    }

    #[test]
    fn finished_and_scheduled_games_with_decimal_zero_clocks_parse() {
        // recorded shape of a final game: clock 0.0, displayClock "0.0", period 4, state post
        let raw = json!({"header": {"id": "123", "competitions": [{"competitors": [
            {"team": {"id": "2"}, "score": "100"}, {"team": {"id": "1"}, "score": "101"}],
            "status": {"clock": 0.0, "displayClock": "0.0", "period": 4, "type": {"state": "post", "name": "STATUS_FINAL"}}}]}});
        let st = parse_summary(&raw, &mapping(), 1).unwrap();
        assert_eq!(
            (st.status.as_str(), st.period, st.clock_seconds),
            ("post", 4, 0)
        );
        // scheduled with the scoreboard's placeholder "0.0"
        let raw = json!({"header": {"id": "123", "competitions": [{"competitors": [
            {"team": {"id": "2"}, "score": "0"}, {"team": {"id": "1"}, "score": "0"}],
            "status": {"clock": 0.0, "displayClock": "0.0", "period": 0, "type": {"state": "pre", "name": "STATUS_SCHEDULED"}}}]}});
        let st = parse_summary(&raw, &mapping(), 1).unwrap();
        assert_eq!(
            (st.status.as_str(), st.period, st.clock_seconds),
            ("pre", 0, 0)
        );
    }

    #[test]
    fn mismatches_and_malformed_clock_block() {
        let mut r = raw();
        r["header"]["id"] = json!("456");
        assert!(parse_summary(&r, &mapping(), 100).is_err());
        let mut r = raw();
        r["header"]["competitions"][0]["status"]["displayClock"] = json!("10:99");
        assert!(parse_summary(&r, &mapping(), 100).is_err());
    }
}
