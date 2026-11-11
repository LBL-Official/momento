//! nhl-h2: local NHL late-period-2 two-goal-lead bidder. SHADOW / DEMO ONLY.
//! Orders go to demo-api.kalshi.co (hard-coded). Decisions use PRODUCTION public Kalshi quotes, the ESPN NHL scoreboard
//! (period / clock / score) and the pinnodds ingestor board (Pinnacle de-vigged fair). Rules: rules.rs.
//! Controls: --dry (log only), file $NHL_DATA/DISARM (no new orders), NHL_BOT_USD (default 10 per game).
//! State: $NHL_DATA/bot/{state.json, live.json, decisions.jsonl}.
mod rules;
use base64::Engine;
use ed25519_dalek::{pkcs8::DecodePrivateKey, Signer, SigningKey};
use rules::*;
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const DEMO_HOST: &str = "https://demo-api.kalshi.co";
const PROD_PUBLIC: &str = "https://api.elections.kalshi.com/trade-api/v2";
const ESPN: &str = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard";
const MONTHS: [&str; 12] = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
static STOP: AtomicBool = AtomicBool::new(false);

const TEAMS: [(&str, &[&str]); 32] = [
    ("ANA", &["ducks"]), ("BOS", &["bruins"]), ("BUF", &["sabres"]), ("CGY", &["flames"]), ("CAR", &["hurricanes"]),
    ("CHI", &["blackhawks"]), ("COL", &["avalanche"]), ("CBJ", &["blue jackets"]), ("DAL", &["stars"]), ("DET", &["red wings"]),
    ("EDM", &["oilers"]), ("FLA", &["panthers"]), ("LA", &["kings"]), ("MIN", &["wild"]), ("MTL", &["canadiens"]),
    ("NSH", &["predators"]), ("NJ", &["devils"]), ("NYI", &["islanders"]), ("NYR", &["rangers"]), ("OTT", &["senators"]),
    ("PHI", &["flyers"]), ("PIT", &["penguins"]), ("SEA", &["kraken"]), ("SJ", &["sharks"]), ("STL", &["blues"]),
    ("TB", &["lightning"]), ("TOR", &["maple leafs"]), ("UTA", &["mammoth", "utah"]), ("VAN", &["canucks"]),
    ("VGK", &["golden knights"]), ("WPG", &["jets"]), ("WSH", &["capitals"]),
];

fn now() -> f64 { SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64() }

fn team_code(name: &str) -> Option<&'static str> {
    let n: String = name.to_lowercase().replace('-', " ").chars().filter(|c| c.is_ascii_lowercase() || *c == ' ').collect();
    let words: Vec<&str> = n.split_whitespace().collect();
    let padded = format!(" {} ", words.join(" "));
    TEAMS.iter().find(|(_, toks)| toks.iter().any(|t| padded.contains(&format!(" {t} ")))).map(|(c, _)| *c)
}

fn espn_code(a: &str) -> String {
    match a.to_uppercase().as_str() { "UTAH" => "UTA".into(), "WAS" => "WSH".into(), "LAK" => "LA".into(), "TBL" => "TB".into(),
        "NJD" => "NJ".into(), "SJS" => "SJ".into(), x => x.to_string() }
}

fn http_get(agent: &ureq::Agent, url: &str) -> Result<Value, String> {
    let r = agent.get(url).set("User-Agent", "momento-nhl-h2/1.0").set("Accept", "application/json").call().map_err(|e| format!("GET {url}: {e}"))?;
    serde_json::from_str(&r.into_string().map_err(|e| e.to_string())?).map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- signed DEMO client
struct Demo { key: SigningKey, id: String, agent: ureq::Agent }
impl Demo {
    fn load(home: &Path) -> Result<Demo, String> {
        let pem = fs::read_to_string(home.join(".kalshi/demo-nhl.pem")).map_err(|e| format!("demo-nhl.pem: {e}"))?;
        let id = fs::read_to_string(home.join(".kalshi/demo-nhl.id")).map_err(|e| format!("demo-nhl.id: {e}"))?.trim().to_string();
        let key = SigningKey::from_pkcs8_pem(&pem).map_err(|e| format!("key (Ed25519 PKCS8 expected): {e}"))?;
        Ok(Demo { key, id, agent: ureq::AgentBuilder::new().timeout(Duration::from_secs(15)).build() })
    }
    fn call(&self, method: &str, path: &str, body: Option<&Value>) -> (u16, Value) {
        let full = format!("/trade-api/v2{path}");
        let ts = format!("{}", (now() * 1000.0) as u64);
        let sig = base64::engine::general_purpose::STANDARD.encode(self.key.sign(format!("{ts}{method}{full}").as_bytes()).to_bytes());
        let req = self.agent.request(method, &format!("{DEMO_HOST}{full}")).set("KALSHI-ACCESS-KEY", &self.id)
            .set("KALSHI-ACCESS-TIMESTAMP", &ts).set("KALSHI-ACCESS-SIGNATURE", &sig).set("Accept", "application/json").set("User-Agent", "momento-nhl-h2/1.0");
        let res = match body { Some(b) => req.set("Content-Type", "application/json").send_string(&b.to_string()), None => req.call() };
        match res {
            Ok(r) => { let c = r.status(); (c, serde_json::from_str(&r.into_string().unwrap_or_default()).unwrap_or(json!({}))) }
            Err(ureq::Error::Status(c, r)) => (c, serde_json::from_str(&r.into_string().unwrap_or_default()).unwrap_or(json!({}))),
            Err(e) => (0, json!({"transport": e.to_string()})),
        }
    }
    fn bid(&self, ticker: &str, price_c: i64, count: i64, coid: &str) -> (u16, Value) {
        let b = json!({"ticker": ticker, "client_order_id": coid, "side": "bid", "count": format!("{count}.00"), "price": format!("{:.4}", price_c as f64 / 100.0),
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": true, "reduce_only": false});
        self.call("POST", "/portfolio/events/orders", Some(&b))
    }
    fn cancel(&self, oid: &str) -> (u16, Value) { self.call("DELETE", &format!("/portfolio/events/orders/{oid}"), None) }
    fn order(&self, oid: &str) -> (u16, Value) { self.call("GET", &format!("/portfolio/orders/{oid}"), None) }
}

// ---------------------------------------------------------------- feeds
#[derive(Clone, Debug)]
struct Game { home: String, away: String, state: String, period: i64, remaining: f64, hs: i64, as_: i64, start: String, clock: String }

fn espn_games(agent: &ureq::Agent) -> Result<Vec<Game>, String> {
    let d = http_get(agent, ESPN)?;
    let mut out = vec![];
    for e in d["events"].as_array().ok_or("espn: no events")? {
        let c = &e["competitions"][0];
        let st = &c["status"];
        let (mut h, mut a, mut hs, mut as_) = (String::new(), String::new(), 0, 0);
        for x in c["competitors"].as_array().unwrap_or(&vec![]) {
            let code = espn_code(x["team"]["abbreviation"].as_str().unwrap_or(""));
            let sc = x["score"].as_str().and_then(|s| s.parse().ok()).or(x["score"].as_i64()).unwrap_or(0);
            if x["homeAway"] == "home" { h = code; hs = sc } else { a = code; as_ = sc }
        }
        if h.is_empty() || a.is_empty() { continue; }
        out.push(Game { home: h, away: a, state: st["type"]["state"].as_str().unwrap_or("").into(), period: st["period"].as_i64().unwrap_or(0),
            remaining: st["clock"].as_f64().unwrap_or(0.0), hs, as_, start: e["date"].as_str().unwrap_or("").into(),
            clock: st["displayClock"].as_str().unwrap_or("").into() });
    }
    Ok(out)
}

fn event_ticker(g: &Game) -> Option<String> {
    use chrono::{NaiveDateTime, TimeZone, Datelike};
    let n = NaiveDateTime::parse_from_str(&g.start, "%Y-%m-%dT%H:%MZ").ok()?;
    let et = chrono::Utc.from_utc_datetime(&n).with_timezone(&chrono_tz::America::New_York);
    Some(format!("KXNHLGAME-{:02}{}{:02}{}{}", et.year() % 100, MONTHS[et.month0() as usize], et.day(), g.away, g.home))
}

#[derive(Clone, Debug)]
struct Quote { ticker: String, bid_c: i64, ask_c: i64 }

fn kalshi_quotes(agent: &ureq::Agent) -> Result<HashMap<String, HashMap<String, Quote>>, String> {
    let mut out: HashMap<String, HashMap<String, Quote>> = HashMap::new();
    let mut cursor = String::new();
    for _ in 0..6 {
        let url = format!("{PROD_PUBLIC}/markets?series_ticker=KXNHLGAME&status=open&limit=200{}", if cursor.is_empty() { String::new() } else { format!("&cursor={cursor}") });
        let d = http_get(agent, &url)?;
        for m in d["markets"].as_array().unwrap_or(&vec![]) {
            let f = |k: &str| m[k].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0);
            let t = m["ticker"].as_str().unwrap_or("");
            let code = t.rsplit('-').next().unwrap_or("").to_string();
            out.entry(m["event_ticker"].as_str().unwrap_or("").into()).or_default().insert(code,
                Quote { ticker: t.into(), bid_c: (f("yes_bid_dollars") * 100.0).round() as i64, ask_c: (f("yes_ask_dollars") * 100.0).round() as i64 });
        }
        cursor = d["cursor"].as_str().unwrap_or("").to_string();
        if cursor.is_empty() { break; }
    }
    Ok(out)
}

struct Pin { live: HashMap<(String, String), (f64, f64)>, pre: HashMap<(String, String), f64> }

fn read_pin(data: &Path, t: f64) -> Pin {
    let mut best: Option<(SystemTime, Value)> = None;
    for p in ["ingest/run/board.json", "hz/run/board.json"] {
        let path = data.join(p);
        if let (Ok(md), Ok(s)) = (fs::metadata(&path), fs::read_to_string(&path)) {
            if let (Ok(m), Ok(v)) = (md.modified(), serde_json::from_str::<Value>(&s)) {
                if best.as_ref().map_or(true, |b| m > b.0) { best = Some((m, v)); }
            }
        }
    }
    let mut pin = Pin { live: HashMap::new(), pre: HashMap::new() };
    let Some((_, board)) = best else { return pin };
    for ev in board["events"].as_array().unwrap_or(&vec![]) {
        if ev["league_name"] != "NHL" { continue; }
        let (Some(h), Some(a)) = (team_code(ev["home"].as_str().unwrap_or("")), team_code(ev["away"].as_str().unwrap_or(""))) else { continue };
        let p0 = &ev["periods"]["num_0"];
        let ml = &p0["money_line"];
        let (Some(oh), Some(oa)) = (ml["home"].as_f64(), ml["away"].as_f64()) else { continue };
        if p0["status"] != "open" { continue; }
        let Some(p) = devig_power(oh, oa) else { continue };
        let key = (h.to_string(), a.to_string());
        let age = t - ev["_rt"].as_f64().unwrap_or(0.0);
        if ev["event_type"] == "live" { pin.live.insert(key, (p, age)); } else { pin.pre.insert(key, p); }
    }
    pin
}

// ---------------------------------------------------------------- state, journal
struct Ctx {
    data: PathBuf, bot: PathBuf, dry: bool, usd: f64, demo: Option<Demo>, agent: ureq::Agent, state: Value,
    last_ok: Option<f64>, last_log: HashMap<String, f64>, hist: HashMap<String, VecDeque<(f64, i64, i64)>>, last_poll_orders: HashMap<String, f64>,
}

impl Ctx {
    fn journal(&mut self, kind: &str, mut row: Value) {
        row["ts"] = json!((now() * 1000.0).round() / 1000.0);
        row["kind"] = json!(kind);
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(self.bot.join("decisions.jsonl")) { let _ = writeln!(f, "{row}"); }
        println!("[nhl-h2] {kind} {}", row.as_object().map(|o| o.iter().filter(|(k, _)| !["ts", "kind", "hist"].contains(&k.as_str())).map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join(" ")).unwrap_or_default());
    }
    fn throttled(&mut self, key: &str, secs: f64) -> bool {
        let t = now();
        if self.last_log.get(key).map_or(true, |l| t - l >= secs) { self.last_log.insert(key.into(), t); true } else { false }
    }
    fn save(&self) {
        let tmp = self.bot.join("state.tmp");
        if fs::write(&tmp, serde_json::to_string_pretty(&self.state).unwrap()).is_ok() { let _ = fs::rename(&tmp, self.bot.join("state.json")); }
    }
    fn write_live(&self, rows: &[Value]) {
        let tmp = self.bot.join("live.tmp");
        if fs::write(&tmp, json!({"ts": now(), "games": rows}).to_string()).is_ok() { let _ = fs::rename(&tmp, self.bot.join("live.json")); }
    }
}

fn refresh_orders(c: &mut Ctx, key: &str, force: bool) {
    let t = now();
    if !force && c.last_poll_orders.get(key).map_or(false, |l| t - l < 10.0) { return; }
    c.last_poll_orders.insert(key.into(), t);
    let Some(demo) = c.demo.as_ref() else { return };
    let n = c.state["games"][key]["ladder"].as_array().map_or(0, |a| a.len());
    let mut updates = vec![];
    for i in 0..n {
        let r = &c.state["games"][key]["ladder"][i];
        if let Some(oid) = r["order_id"].as_str() {
            let (code, resp) = demo.order(oid);
            if code == 200 {
                let o = &resp["order"];
                let fill = o["fill_count_fp"].as_str().and_then(|s| s.parse::<f64>().ok()).unwrap_or(0.0);
                updates.push((i, o["status"].as_str().unwrap_or("").to_string(), fill, r["fill"].as_f64().unwrap_or(0.0)));
            }
        }
    }
    for (i, status, fill, old) in updates {
        c.state["games"][key]["ladder"][i]["status"] = json!(status);
        c.state["games"][key]["ladder"][i]["fill"] = json!(fill);
        if fill > old { let p = c.state["games"][key]["ladder"][i]["price_c"].clone(); c.journal("FILL_DEMO", json!({"game": key, "price_c": p, "fill": fill, "note": "demo fill = API mechanics only, not evidence"})); }
    }
}

fn cancel_ladder(c: &mut Ctx, key: &str, reason: &str) {
    let mut sent = vec![];
    if let Some(demo) = c.demo.as_ref() {
        let n = c.state["games"][key]["ladder"].as_array().map_or(0, |a| a.len());
        for i in 0..n {
            let r = &c.state["games"][key]["ladder"][i];
            let st = r["status"].as_str().unwrap_or("");
            if let (Some(oid), false) = (r["order_id"].as_str(), matches!(st, "canceled" | "executed")) {
                let (code, _) = demo.cancel(oid);
                sent.push((oid.to_string(), code));
            }
        }
    }
    c.state["games"][key]["cancelled"] = json!({"reason": reason, "ts": now()});
    c.journal("CANCEL", json!({"game": key, "reason": reason, "calls": sent}));
    refresh_orders(c, key, true);
    c.state["games"][key]["closed"] = json!(true);
}

fn tick(c: &mut Ctx) -> Result<(), String> {
    let t = now();
    let games = espn_games(&c.agent)?;
    let gap_ok = c.last_ok.map_or(true, |l| t - l <= MAX_POLL_GAP_S);
    c.last_ok = Some(t);
    let quotes = kalshi_quotes(&c.agent)?;
    let pin = read_pin(&c.data, t);
    let mut rows = vec![];
    for g in &games {
        let Some(key) = event_ticker(g) else { continue };
        let pk = (g.home.clone(), g.away.clone());
        // pregame closing line: last prematch Pinnacle fair seen before the game starts (frozen once live)
        if g.state == "pre" || c.state["pre"].get(&key).is_none() {
            if let Some(p) = pin.pre.get(&pk) { c.state["pre"][&key] = json!({"p_home": p, "ts": t}); }
        }
        let pre = c.state["pre"][&key]["p_home"].as_f64();
        let live = pin.live.get(&pk).copied();
        let evq = quotes.get(&key);
        let q = |code: &str| evq.and_then(|m| m.get(code)).cloned();
        let (qh, qa) = (q(&g.home), q(&g.away));
        for (code, qq) in [(&g.home, &qh), (&g.away, &qa)] {
            if let Some(qq) = qq { let h = c.hist.entry(qq.ticker.clone()).or_default(); h.push_back((t, qq.bid_c, qq.ask_c)); while h.front().map_or(false, |x| t - x.0 > 120.0) { h.pop_front(); } let _ = code; }
        }
        let leader_side = two_goal_leader(g.hs, g.as_);
        let lq = match leader_side { Some(Side::Home) => qh.clone(), Some(Side::Away) => qa.clone(), None => None };
        let entered = c.state["games"].get(&key).is_some();
        let inputs = Inputs { poll_gap_ok: gap_ok, period: g.period, remaining_s: g.remaining, hs: g.hs, as_: g.as_, pre_p_home: pre,
            pin_p_home: live.map(|x| x.0), pin_age_s: live.map(|x| x.1), bid_c: lq.as_ref().map(|x| x.bid_c), ask_c: lq.as_ref().map(|x| x.ask_c) };
        let ev = evaluate(&inputs, c.usd);
        let reason = if g.state != "in" { format!("GAME_{}", g.state.to_uppercase()) } else if entered { "ENTERED".to_string() } else { ev.reason.clone() };
        rows.push(json!({"event": key, "home": g.home, "away": g.away, "state": g.state, "period": g.period, "clock": g.clock, "hs": g.hs, "as": g.as_,
            "leader": leader_side.map(|s| if s == Side::Home { &g.home } else { &g.away }), "underdog": ev.underdog, "pre_p_home": pre,
            "ask_c": lq.as_ref().map(|x| x.ask_c), "bid_c": lq.as_ref().map(|x| x.bid_c), "pin_fair": ev.pin_fair, "div_pp": ev.div.map(|d| (d * 1000.0).round() / 10.0),
            "reason": reason, "ladder": ev.ladder, "entered": entered}));

        // ---- manage an existing entry
        if entered {
            if c.state["games"][&key]["closed"] == json!(true) { continue; }
            let posted = c.state["games"][&key]["posted_ts"].as_f64().unwrap_or(t);
            let sp = &c.state["games"][&key]["score_at_post"];
            if (sp[0].as_i64() != Some(g.hs) || sp[1].as_i64() != Some(g.as_)) && c.state["games"][&key]["goal_seen_ts"].is_null() {
                c.state["games"][&key]["goal_seen_ts"] = json!(t);
                c.journal("GOAL_SEEN", json!({"game": key, "score": format!("{}-{}", g.hs, g.as_)}));
            }
            let leader_ticker = c.state["games"][&key]["ticker"].as_str().unwrap_or("").to_string();
            let ask_now = evq.and_then(|m| m.values().find(|x| x.ticker == leader_ticker)).map(|x| x.ask_c);
            let m = ManageInputs { now: t, posted_ts: posted, goal_seen_ts: c.state["games"][&key]["goal_seen_ts"].as_f64(), ask_c: ask_now,
                game_state: g.state.clone(), period: g.period, remaining_s: g.remaining };
            if let Some(r) = cancel_reason(&m) { cancel_ladder(c, &key, r); } else { refresh_orders(c, &key, false); }
            continue;
        }
        // ---- entry
        if g.state != "in" || !in_window(g.period, g.remaining) { continue; }
        if !ev.ok {
            if matches!(ev.reason.as_str(), "NOT_TWO_GOAL_LEAD") { continue; }
            if c.throttled(&format!("{key}:{}", ev.reason), 30.0) {
                c.journal("SKIP", json!({"game": key, "reason": ev.reason, "score": format!("{}-{}", g.hs, g.as_), "remaining_s": g.remaining, "underdog": ev.underdog, "pin_fair": ev.pin_fair, "div": ev.div, "ask_c": inputs.ask_c, "bid_c": inputs.bid_c}));
            }
            continue;
        }
        let leader = ev.leader.unwrap();
        let lcode = if leader == Side::Home { &g.home } else { &g.away };
        let ticker = lq.as_ref().unwrap().ticker.clone();
        let hist: Vec<(f64, i64, i64)> = c.hist.get(&ticker).map(|h| h.iter().copied().collect()).unwrap_or_default();
        let plan = json!({"ticker": ticker, "leader": lcode, "score": [g.hs, g.as_], "remaining_s": g.remaining, "ask_c": inputs.ask_c, "bid_c": inputs.bid_c,
            "pin_fair": ev.pin_fair, "div_pp": ev.div.map(|d| d * 100.0), "pre_p_home": pre, "ladder": ev.ladder, "hist": hist, "usd": c.usd});
        if std::path::Path::new(&c.data.join("DISARM")).exists() {
            if c.throttled(&format!("{key}:DISARM"), 30.0) { c.journal("SKIP", json!({"game": key, "reason": "DISARM", "plan": plan})); }
            continue;
        }
        let ladder: Vec<Value> = ev.ladder.iter().map(|(p, n)| json!({"price_c": p, "count": n, "status": "pending", "fill": 0.0})).collect();
        // persist BEFORE sending: one entry per game even across a crash/restart
        c.state["games"][&key] = json!({"ticker": ticker, "leader": lcode, "posted_ts": t, "score_at_post": [g.hs, g.as_], "goal_seen_ts": null,
            "pin_fair": ev.pin_fair, "div_pp": ev.div.map(|d| d * 100.0), "ask_c": inputs.ask_c, "dry": c.dry, "closed": c.dry, "ladder": ladder});
        c.save();
        if c.dry { c.journal("WOULD_LADDER", plan); continue; }
        c.journal("LADDER", plan);
        let mut results = vec![];
        for (i, (p, n)) in ev.ladder.iter().enumerate() {
            let coid = format!("nhl-h2-{}-{}-{}", (t * 1000.0) as u64, p, i);
            let (code, resp) = c.demo.as_ref().unwrap().bid(&ticker, *p, *n, &coid);
            c.state["games"][&key]["ladder"][i]["client_order_id"] = json!(coid);
            c.state["games"][&key]["ladder"][i]["http"] = json!(code);
            if (code == 200 || code == 201) && resp["order_id"].is_string() {
                c.state["games"][&key]["ladder"][i]["order_id"] = resp["order_id"].clone();
                c.state["games"][&key]["ladder"][i]["status"] = json!("resting");
            } else { c.state["games"][&key]["ladder"][i]["status"] = json!("rejected"); c.state["games"][&key]["ladder"][i]["resp"] = resp.clone(); }
            results.push(json!({"price_c": p, "count": n, "http": code, "order_id": resp["order_id"]}));
            c.save();
        }
        c.journal("LADDER_SENT", json!({"game": key, "orders": results}));
    }
    c.write_live(&rows);
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let dry = args.iter().any(|a| a == "--dry");
    let home = PathBuf::from(std::env::var("HOME").expect("HOME"));
    let data = PathBuf::from(std::env::var("NHL_DATA").unwrap_or_else(|_| format!("{}/MomentoArchive/divergence/nhl", home.display())));
    let bot = data.join("bot");
    fs::create_dir_all(&bot).unwrap();
    let usd: f64 = std::env::var("NHL_BOT_USD").ok().and_then(|s| s.parse().ok()).unwrap_or(10.0);
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(12)).build();
    let demo = if dry { None } else {
        let d = Demo::load(&home).unwrap_or_else(|e| { eprintln!("{e}"); std::process::exit(1) });
        let (code, b) = d.call("GET", "/portfolio/balance", None);
        if code != 200 { eprintln!("demo auth failed: {code} {b}"); std::process::exit(1); }
        println!("[nhl-h2] start mode=DEMO balance={} usd_per_game={usd}", b["balance_dollars"]);
        Some(d)
    };
    if dry { println!("[nhl-h2] start mode=DRY usd_per_game={usd}"); }
    let state: Value = fs::read_to_string(bot.join("state.json")).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or(json!({}));
    let mut c = Ctx { data, bot, dry, usd, demo, agent, state, last_ok: None, last_log: HashMap::new(), hist: HashMap::new(), last_poll_orders: HashMap::new() };
    for k in ["games", "pre"] { if !c.state[k].is_object() { c.state[k] = json!({}); } }
    let mut errs = 0u32;
    let mut last_err: Option<String>;
    while !STOP.load(Ordering::SeqCst) {
        match tick(&mut c) {
            Ok(()) => { errs = 0; last_err = None; }
            Err(e) => { errs += 1; if matches!(errs, 1 | 10 | 100) { c.journal("ERROR", json!({"err": e})); } last_err = Some(e); }
        }
        c.state["hb"] = json!({"ts": now(), "pid": std::process::id(), "dry": c.dry, "armed": !c.data.join("DISARM").exists(), "err": last_err, "engine": "nhl-h2-rust"});
        c.save();
        std::thread::sleep(Duration::from_secs_f64(if errs == 0 { 2.0 } else { (2.0 * errs as f64).min(30.0) }));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn teams() { assert_eq!(team_code("Tampa Bay Lightning"), Some("TB")); assert_eq!(team_code("Toronto Maple Leafs"), Some("TOR"));
        assert_eq!(team_code("Utah Mammoth"), Some("UTA")); assert_eq!(team_code("Columbus Blue Jackets"), Some("CBJ")); assert_eq!(team_code("Quebec Remparts"), None);
        assert_eq!(espn_code("UTAH"), "UTA"); }
    #[test] fn ticker() {
        let g = Game { home: "BUF".into(), away: "TB".into(), state: "pre".into(), period: 0, remaining: 0.0, hs: 0, as_: 0, start: "2026-11-12T00:00Z".into(), clock: "".into() };
        assert_eq!(event_ticker(&g).unwrap(), "KXNHLGAME-26NOV11TBBUF");   // 00:00Z on the 12th is 7pm ET on the 11th
    }
}
